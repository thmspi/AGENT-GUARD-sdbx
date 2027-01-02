"""Deferred physical memory cleanup.

Purpose:
    Keep revocation responsive while a private worker removes retired memory data.

Responsibilities:
    - Enqueue only the authenticated subject supplied by the API boundary.
    - Validate private worker events and propagate failures for Lambda retries.
    - Coalesce queued jobs so one user-wide cleanup completes the backlog.
"""

import json
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import boto3
from botocore.config import Config

import archive_records as archive
import history


def status(user, job):
    found = None
    for event in archive.events(user, f"{history.CLEANUP}-{job}", payloads=False):
        meta = archive.metadata(event)
        if (
            meta["kind"] != "cleanup"
            or meta["state"] not in {"pending", "complete"}
            or not history.valid_id(meta["jobId"])
        ):
            raise ValueError
        if meta["jobId"] == job:
            if meta["state"] == "complete":
                return "complete"
            found = "pending"
    return found


def pending(user):
    prefix = f"{history.CLEANUP}-"
    jobs = [
        session.removeprefix(prefix)
        for session in archive.sessions(user)
        if session.startswith(prefix)
    ]
    with ThreadPoolExecutor(max_workers=4) as executor:
        return [
            job
            for job, state in zip(
                jobs, executor.map(lambda job: status(user, job), jobs)
            )
            if state == "pending"
        ]


def enqueue(user):
    job = str(uuid4())
    archive.put(
        user,
        f"{history.CLEANUP}-{job}",
        {"kind": "cleanup", "jobId": job, "state": "pending"},
        {},
    )
    client = boto3.client(
        "sqs",
        config=Config(
            connect_timeout=3, read_timeout=3, retries={"total_max_attempts": 1}
        ),
    )
    client.send_message(
        QueueUrl=os.environ["CLEANUP_QUEUE_URL"],
        MessageBody=json.dumps({"user": user, "jobId": job}),
        MessageGroupId=archive.actor(user),
        MessageDeduplicationId=job,
    )
    return job


def run(event):
    if isinstance(event, dict) and "Records" in event:
        records = event["Records"]
        if (
            not isinstance(records, list)
            or len(records) != 1
            or records[0].get("eventSource") != "aws:sqs"
        ):
            raise ValueError
        event = json.loads(records[0]["body"])
    if (
        not isinstance(event, dict)
        or set(event) != {"user", "jobId"}
        or not history.valid_id(event["user"])
        or not history.valid_id(event["jobId"])
    ):
        raise ValueError
    current = status(event["user"], event["jobId"])
    if current is None:
        raise ValueError
    if current == "pending":
        client = boto3.client("dynamodb")
        lock = f"cleanup#{archive.actor(event['user'])}"
        owner = secrets.token_hex(16)
        now = int(time.time())
        client.put_item(
            TableName=os.environ["COORDINATION_TABLE"],
            Item={
                "id": {"S": lock},
                "owner": {"S": owner},
                "expires_at": {"N": str(now + 960)},
            },
            ConditionExpression="attribute_not_exists(id) OR expires_at < :now",
            ExpressionAttributeValues={":now": {"N": str(now)}},
        )
        try:
            locked_status = status(event["user"], event["jobId"])
            if locked_status == "complete":
                return {"ok": True}
            if locked_status != "pending":
                raise ValueError
            # Cleanup covers the jobs observed before the sweep began.
            covered = pending(event["user"])
            history.cleanup(event["user"])
            for job in covered:
                archive.put(
                    event["user"],
                    f"{history.CLEANUP}-{job}",
                    {"kind": "cleanup", "jobId": job, "state": "complete"},
                    {},
                )
        finally:
            client.delete_item(
                TableName=os.environ["COORDINATION_TABLE"],
                Key={"id": {"S": lock}},
                ConditionExpression="#owner = :owner",
                ExpressionAttributeNames={"#owner": "owner"},
                ExpressionAttributeValues={":owner": {"S": owner}},
            )
    return {"ok": True}
