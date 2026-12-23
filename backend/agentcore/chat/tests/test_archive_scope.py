"""Runtime AgentCore ownership tests.

Purpose:
    Verify runtime authorization is based solely on retained archive metadata.

Responsibilities:
    - Reject missing, foreign, expired, deleted and obsolete scopes.
    - Exercise pagination and user-generation rotation without loading archive text.
"""

import hashlib
import json
from unittest.mock import Mock

import pytest

from archive_scope import ConversationUnavailable, resolve

USER = "11111111-1111-4111-8111-111111111111"
CONV = "22222222-2222-4222-8222-222222222222"
GEN = "33333333-3333-4333-8333-333333333333"
NEW = "44444444-4444-4444-8444-444444444444"


@pytest.fixture
def service(runtime_resources, monkeypatch):
    runtime_resources["archive_memory_id"] = "archive"
    monkeypatch.setattr("archive_scope.time.time_ns", lambda: 10**18)
    actor = hashlib.sha256(USER.encode()).hexdigest()
    turn = {
        "kind": "turn",
        "generation": GEN,
        "profile": GEN,
        "createdAt": "1000000000000",
    }
    profile = {"kind": "profile", "generation": GEN, "issued": "1"}
    by_session = {
        CONV: [turn, {**turn, "kind": "create"}, {**turn, "kind": "rename"}],
        "profile": [profile],
    }
    ledger = []

    def paginator(operation):
        assert operation in {"list_memory_records", "list_events"}
        mock = Mock()

        def paginate(**kwargs):
            assert kwargs["maxResults"] == 100
            assert kwargs["memoryId"] == "archive"
            if operation == "list_memory_records":
                assert kwargs["namespace"] == f"/archive/{actor}/generations/"
                return [{"memoryRecordSummaries": ledger}]
            assert kwargs["includePayloads"] is False
            return [
                {
                    "events": [
                        {
                            "memoryId": "archive",
                            "actorId": actor,
                            "sessionId": kwargs["sessionId"],
                            "metadata": {k: {"stringValue": v} for k, v in m.items()},
                        }
                    ]
                }
                for m in by_session.get(kwargs["sessionId"], [])
            ]

        mock.paginate.side_effect = paginate
        return mock

    client = Mock()
    client.get_paginator.side_effect = paginator
    return client, by_session, ledger


# Resolve an owned conversation and use the latest user generation across pages.
def test_scope_rotation(service):
    client, events, _ = service
    assert resolve(client, USER, CONV) == (GEN, GEN, GEN)
    events["profile"].append({"kind": "profile", "generation": NEW, "issued": "2"})
    assert resolve(client, USER, CONV) == (GEN, GEN, NEW)


# Reject absent, expired, deleted, contradictory and malformed ownership metadata.
@pytest.mark.parametrize(
    "change",
    [
        "missing",
        "expired",
        "deleted",
        "conflict",
        "invalid",
        "kind",
        "no-profile",
        "bad-profile",
    ],
)
def test_rejected_scope(service, change):
    client, events, _ = service
    turn = events[CONV][0]
    if change == "missing":
        events[CONV] = []
    elif change == "expired":
        turn["createdAt"] = "0"
    elif change == "deleted":
        events[CONV].append({"kind": "delete"})
    elif change == "conflict":
        events[CONV].append({**turn, "generation": NEW})
    elif change == "invalid":
        turn["generation"] = "bad"
    elif change == "kind":
        turn["kind"] = "unknown"
    elif change == "no-profile":
        events["profile"] = []
    else:
        events["profile"][0]["generation"] = "bad"
    with pytest.raises(ConversationUnavailable):
        resolve(client, USER, CONV)


# A durable record may revoke a stale generation but cannot authorize a replacement.
def test_retired_scope(service):
    client, _, ledger = service
    namespace = f"/archive/{hashlib.sha256(USER.encode()).hexdigest()}/generations/"
    ledger.append(
        {
            "namespaces": [namespace],
            "content": {"text": json.dumps({"generation": NEW, "issued": 2})},
        }
    )
    with pytest.raises(ConversationUnavailable):
        resolve(client, USER, CONV)


# Reject provider results from a different authenticated actor.
def test_foreign_actor(service):
    client, _, _ = service
    with pytest.raises(ConversationUnavailable):
        resolve(client, NEW, CONV)


# Accept the exact expiry boundary and matching durable generation while refusing foreign records.
def test_matching_ledger_and_boundary(service, runtime_resources, monkeypatch):
    from archive_scope import RETENTION_MS

    client, events, ledger = service
    monkeypatch.setattr("archive_scope.time.time_ns", lambda: 10**18 + 999999)
    events[CONV][0]["createdAt"] = str(10**12 - RETENTION_MS)
    namespace = f"/archive/{hashlib.sha256(USER.encode()).hexdigest()}/generations/"
    record = {
        "namespaces": [namespace],
        "content": {"text": json.dumps({"generation": GEN, "issued": 1})},
    }
    ledger.append(record)
    assert resolve(client, USER, CONV) == (GEN, GEN, GEN)
    events[CONV][0]["createdAt"] = str(10**12 - RETENTION_MS - 1)
    with pytest.raises(ConversationUnavailable):
        resolve(client, USER, CONV)
    events[CONV][0]["createdAt"] = str(10**12 - RETENTION_MS)
    record["namespaces"] = ["/foreign/"]
    with pytest.raises(ConversationUnavailable):
        resolve(client, USER, CONV)
    record["namespaces"] = [namespace]
    record["content"]["text"] = json.dumps({"generation": "bad", "issued": 1})
    with pytest.raises(ConversationUnavailable):
        resolve(client, USER, CONV)
    record["content"]["text"] = json.dumps({"generation": GEN, "issued": True})
    with pytest.raises(ConversationUnavailable):
        resolve(client, USER, CONV)
