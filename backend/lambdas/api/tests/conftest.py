"""AgentCore archive test service.

Purpose:
    Model the Memory data plane without AWS access.

Responsibilities:
    - Preserve immutable events, idempotency and separate memory resources.
    - Exercise pagination, metadata-only reads and cleanup across invocations.
"""

import copy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

import archive_records
import history
import runtime

NOW = 1_800_000_000_000


# Keep stream heartbeat waits short so a stalled reply fails fast instead of hanging.
@pytest.fixture(autouse=True)
def fast_heartbeats(monkeypatch):
    monkeypatch.setattr(runtime, "HEARTBEAT_SECONDS", 0.01)
    monkeypatch.setattr(runtime, "IDLE_LIMIT_SECONDS", 0.3)


@pytest.fixture
def memory_service(monkeypatch):
    monkeypatch.setenv("AGENTCORE_ARCHIVE_MEMORY_ID", "archive")
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "short")
    monkeypatch.setenv("AGENTCORE_LONG_TERM_MEMORY_ID", "long")
    monkeypatch.setattr(history, "now_ms", lambda: NOW)
    monkeypatch.setattr(
        "cleanup_jobs.enqueue",
        Mock(return_value="00000000-0000-4000-8000-000000000001"),
    )
    events, records, tokens, record_tokens = {}, {}, {}, {}
    reads = []
    client = Mock()
    sequence = 0

    def create_event(**kwargs):
        nonlocal sequence
        assert set(kwargs) == {
            "memoryId",
            "actorId",
            "sessionId",
            "eventTimestamp",
            "payload",
            "metadata",
            "extractionMode",
            "clientToken",
        }
        assert kwargs["memoryId"] == "archive"
        assert kwargs["eventTimestamp"].tzinfo is not None
        token = (kwargs["clientToken"], kwargs["eventTimestamp"])
        if token in tokens:
            return {"event": copy.deepcopy(tokens[token])}
        sequence += 1
        event = {
            k: kwargs[k]
            for k in ("memoryId", "actorId", "sessionId", "payload", "metadata")
        }
        event.update(
            eventId=str(sequence),
            eventTimestamp=kwargs["eventTimestamp"],
        )
        assert kwargs["extractionMode"] == "SKIP"
        events[
            (event["memoryId"], event["actorId"], event["sessionId"], event["eventId"])
        ] = event
        tokens[token] = event
        return {"event": copy.deepcopy(event)}

    def batch_create(**kwargs):
        nonlocal sequence
        assert kwargs["memoryId"] == "archive"
        for record in kwargs["records"]:
            assert set(record) == {
                "requestIdentifier",
                "namespaces",
                "content",
                "timestamp",
            }
            assert record["timestamp"].tzinfo is not None
        token = kwargs["clientToken"]
        if token in record_tokens:
            return record_tokens[token]
        results = []
        for record in kwargs["records"]:
            sequence += 1
            rid = str(sequence)
            records[(kwargs["memoryId"], rid)] = {**record, "memoryRecordId": rid}
            results.append(
                {
                    "requestIdentifier": record["requestIdentifier"],
                    "memoryRecordId": rid,
                }
            )
        result = {"successfulRecords": results, "failedRecords": []}
        record_tokens[token] = result
        return result

    def paginate(operation, **kwargs):
        reads.append((operation, kwargs))
        assert operation in {"list_events", "list_sessions", "list_memory_records"}
        assert kwargs["memoryId"] in {"archive", "short", "long"}
        assert kwargs["maxResults"] == 100
        if operation == "list_events":
            assert type(kwargs["includePayloads"]) is bool
            assert isinstance(kwargs["actorId"], str) and isinstance(
                kwargs["sessionId"], str
            )
            selected = [
                copy.deepcopy(event)
                for key, event in events.items()
                if key[:3]
                == (kwargs["memoryId"], kwargs["actorId"], kwargs["sessionId"])
            ]
            if not kwargs["includePayloads"]:
                for event in selected:
                    event.pop("payload", None)
            field = "events"
        elif operation == "list_sessions":
            assert isinstance(kwargs["actorId"], str)
            selected = [
                {"actorId": a, "sessionId": s}
                for a, s in sorted(
                    {
                        (key[1], key[2])
                        for key in events
                        if key[:2] == (kwargs["memoryId"], kwargs["actorId"])
                    }
                )
            ]
            if not selected:
                raise ClientError(
                    {
                        "Error": {
                            "Code": "ResourceNotFoundException",
                            "Message": f"Actor {kwargs['actorId']} not found",
                        }
                    },
                    "ListSessions",
                )
            field = "sessionSummaries"
        else:
            selected = [
                copy.deepcopy(record)
                for (mem, _), record in records.items()
                if mem == kwargs["memoryId"]
                and (
                    record["namespaces"][0].startswith(kwargs["namespacePath"])
                    if "namespacePath" in kwargs
                    else record["namespaces"] == [kwargs["namespace"]]
                )
            ]
            field = "memoryRecordSummaries"
        return [
            {field: selected[i : i + 1]} for i in range(len(selected) - 1, -1, -1)
        ] or [{field: []}]

    client.create_event.side_effect = create_event
    client.batch_create_memory_records.side_effect = batch_create
    client.get_paginator.side_effect = lambda operation: SimpleNamespace(
        paginate=lambda **kwargs: paginate(operation, **kwargs)
    )
    client.delete_event.side_effect = lambda **kwargs: events.pop(
        (kwargs["memoryId"], kwargs["actorId"], kwargs["sessionId"], kwargs["eventId"]),
        None,
    )
    client.delete_memory_record.side_effect = lambda **kwargs: records.pop(
        (kwargs["memoryId"], kwargs["memoryRecordId"]), None
    )
    monkeypatch.setattr(archive_records, "client", lambda: client)
    return SimpleNamespace(client=client, events=events, records=records, reads=reads)
