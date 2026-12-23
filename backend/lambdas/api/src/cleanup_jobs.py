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
    jobs = (
        session.removeprefix(prefix)
        for session in archive.sessions(user)
        if session.startswith(prefix)
    )
    return [job for job in jobs if status(user, job) == "pending"]


def enqueue(user):
    job = str(uuid4())
    archive.put(
        user,
        f"{history.CLEANUP}-{job}",
        {"kind": "cleanup", "jobId": job, "state": "pending"},
        {},
    )
    client = boto3.client(
        "lambda",
        config=Config(
            connect_timeout=3, read_timeout=3, retries={"total_max_attempts": 1}
        ),
    )
    result = client.invoke(
        FunctionName=os.environ["CLEANUP_FUNCTION_ARN"],
        InvocationType="Event",
        Payload=json.dumps({"user": user, "jobId": job}).encode(),
    )
    if result.get("Payload") is not None:
        result["Payload"].close()
    if result["StatusCode"] != 202:
        raise RuntimeError
    return job


def run(event):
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
        # Cleanup is user-wide, so it also satisfies every job queued before it started.
        covered = pending(event["user"])
        history.cleanup(event["user"])
        for job in covered:
            archive.put(
                event["user"],
                f"{history.CLEANUP}-{job}",
                {"kind": "cleanup", "jobId": job, "state": "complete"},
                {},
            )
    return {"ok": True}
