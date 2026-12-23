"""Authenticated archive scope lookup.

Purpose:
    Resolve runtime memory ownership and generation without reading archive text.

Responsibilities:
    - Validate immutable AgentCore lifecycle metadata for the authenticated actor.
    - Reject missing, expired, deleted or retired conversation scopes.
    - Use durable generation references only to revoke stale raw profile events.
"""

import hashlib
import json
import time
from uuid import UUID

from capabilities import resource

RETENTION_MS = 365 * 24 * 60 * 60 * 1000


class ConversationUnavailable(ValueError):
    pass


def valid_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except ValueError:
        return False


def metadata(client, actor, session):
    scope = {
        "memoryId": resource("archive_memory_id"),
        "actorId": actor,
        "sessionId": session,
    }
    pages = client.get_paginator("list_events").paginate(
        **scope, includePayloads=False, maxResults=100
    )
    for page in pages:
        for event in page["events"]:
            if any(event[key] != value for key, value in scope.items()):
                raise ConversationUnavailable
            yield {
                key: value["stringValue"] for key, value in event["metadata"].items()
            }


def resolve(client, subject, conversation):
    actor = hashlib.sha256(subject.encode()).hexdigest()
    cutoff = time.time_ns() // 1_000_000 - RETENTION_MS
    scope = None
    retained = False
    for event in metadata(client, actor, conversation):
        if event["kind"] == "delete":
            raise ConversationUnavailable
        coordinate = (event["generation"], event["profile"])
        if not all(valid_id(value) for value in coordinate) or (
            scope is not None and coordinate != scope
        ):
            raise ConversationUnavailable
        scope = coordinate
        if event["kind"] not in {"create", "rename", "turn"}:
            raise ConversationUnavailable
        if event["kind"] == "turn" and int(event["createdAt"]) >= cutoff:
            retained = True
    if scope is None or not retained:
        raise ConversationUnavailable
    profiles = []
    for event in metadata(client, actor, "profile"):
        if event["kind"] != "profile" or not valid_id(event["generation"]):
            raise ConversationUnavailable
        profiles.append((int(event["issued"]), event["generation"]))
    if not profiles:
        raise ConversationUnavailable
    active = max(profiles)
    namespace = f"/archive/{actor}/generations/"
    pages = client.get_paginator("list_memory_records").paginate(
        memoryId=resource("archive_memory_id"),
        namespace=namespace,
        maxResults=100,
    )
    for page in pages:
        for record in page["memoryRecordSummaries"]:
            value = json.loads(record["content"]["text"])
            if (
                record["namespaces"] != [namespace]
                or not valid_id(value["generation"])
                or type(value["issued"]) is not int
                or (value["issued"], value["generation"]) > active
            ):
                raise ConversationUnavailable
    return (*scope, active[1])
