"""AgentCore archive event transport.

Purpose:
    Preserve complete application history in a non-extracting Memory resource.

Responsibilities:
    - Page through authenticated actors and sessions.
    - Write immutable, idempotent events with bounded non-conversational payloads.
    - Retain durable generation references for cleanup of extracted memory.
"""

import base64
import hashlib
import json
import os
from datetime import UTC, datetime
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()


def digest(value):
    return hashlib.sha256(value).hexdigest()


@lru_cache
def client():
    return boto3.client(
        "bedrock-agentcore", config=Config(connect_timeout=3, read_timeout=10)
    )


def memory_id():
    return os.environ["AGENTCORE_ARCHIVE_MEMORY_ID"]


def actor(user):
    if not isinstance(user, str) or not user:
        raise ValueError("Missing user identity")
    return digest(user.encode())


def actor_sessions(mem, actor_id):
    paginator = client().get_paginator("list_sessions")
    try:
        for page in paginator.paginate(memoryId=mem, actorId=actor_id, maxResults=100):
            for item in page["sessionSummaries"]:
                if item["actorId"] != actor_id:
                    raise ValueError("Unexpected memory actor")
                yield item["sessionId"]
    except ClientError as error:
        detail = error.response["Error"]
        # AgentCore returns 404 for an actor without sessions, including after deletion.
        if (
            detail.get("Code") != "ResourceNotFoundException"
            or detail.get("Message") != f"Actor {actor_id} not found"
        ):
            raise


def sessions(user):
    return actor_sessions(memory_id(), actor(user))


def events(user, session, *, payloads=True):
    scope = {"memoryId": memory_id(), "actorId": actor(user), "sessionId": session}
    pages = (
        client()
        .get_paginator("list_events")
        .paginate(**scope, includePayloads=payloads, maxResults=100)
    )
    results = []
    for page in pages:
        for event in page["events"]:
            if any(event[key] != value for key, value in scope.items()):
                raise ValueError("Unexpected archive event scope")
            results.append(event)
    return sorted(results, key=lambda e: (e["eventTimestamp"], e["eventId"]))


def metadata(event):
    return {key: value["stringValue"] for key, value in event["metadata"].items()}


def content(event):
    # Each JSON item is below 100 KiB; the entire immutable event is atomic.
    data = b"".join(
        base64.b64decode(item["json"]["content"]["part"], validate=True)
        for item in event["payload"]
    )
    return json.loads(data)


def put(user, session, meta, value, *, key=None, timestamp=None):
    data = encode(value)
    payload = [
        {
            "json": {
                "content": {
                    "part": base64.b64encode(data[offset : offset + 60000]).decode()
                }
            }
        }
        for offset in range(0, len(data), 60000)
    ]
    token = digest(
        encode([actor(user), session, key if key is not None else [meta, value]])
    )
    response = client().create_event(
        memoryId=memory_id(),
        actorId=actor(user),
        sessionId=session,
        eventTimestamp=datetime.fromtimestamp(timestamp / 1000, UTC)
        if timestamp is not None
        else datetime.now(UTC),
        payload=payload,
        metadata={key: {"stringValue": str(value)} for key, value in meta.items()},
        extractionMode="SKIP",
        clientToken=token,
    )
    event = response["event"]
    if event["actorId"] != actor(user) or event["sessionId"] != session:
        raise ValueError("Unexpected archive write scope")
    return event


def delete_event(mem, actor_id, session, event_id):
    try:
        client().delete_event(
            memoryId=mem, actorId=actor_id, sessionId=session, eventId=event_id
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ResourceNotFoundException":
            raise


def records(mem, path, *, descendants=False):
    pages = (
        client()
        .get_paginator("list_memory_records")
        .paginate(
            memoryId=mem,
            **({"namespacePath": path} if descendants else {"namespace": path}),
            maxResults=100,
        )
    )
    for page in pages:
        for record in page["memoryRecordSummaries"]:
            actual = record["namespaces"]
            if len(actual) != 1 or not (
                actual[0].startswith(path) if descendants else actual[0] == path
            ):
                raise ValueError("Unexpected memory namespace")
            yield record


def generation_path(user):
    return f"/archive/{actor(user)}/generations/"


def remember_generation(user, generation):
    # Generation references are durable, contain no conversation text, and are
    # used for cleanup even after raw archive events expire.
    path = generation_path(user)
    text = encode(generation).decode()
    result = client().batch_create_memory_records(
        memoryId=memory_id(),
        records=[
            {
                "requestIdentifier": "generation",
                "namespaces": [path],
                "content": {"text": text},
                "timestamp": datetime.fromtimestamp(generation["issued"] / 1000, UTC),
            }
        ],
        clientToken=digest(encode([path, generation])),
    )
    if result.get("failedRecords") or len(result.get("successfulRecords", [])) != 1:
        raise RuntimeError("Generation reference write incomplete")


def generation_ledger(user):
    return [
        json.loads(record["content"]["text"])
        for record in records(memory_id(), generation_path(user))
    ]


def delete_records(memory_id, path, *, descendants=False):
    for record in list(records(memory_id, path, descendants=descendants)):
        try:
            client().delete_memory_record(
                memoryId=memory_id,
                memoryRecordId=record["memoryRecordId"],
                namespace=record["namespaces"][0],
            )
        except ClientError as error:
            if error.response["Error"]["Code"] != "ResourceNotFoundException":
                raise
