"""Authenticated archive integration tests.

Purpose:
    Verify the existing history route uses the new AgentCore event store.

Responsibilities:
    - Exercise JSON request validation and full history round trips.
    - Keep user identity, archive state and memory reset separate.
"""

import json
from contextlib import nullcontext

from conftest import NOW

from main import lambda_handler
from runtime import context

CONVERSATION_ID = "01234567-89ab-cdef-0123-456789abcdef"
TURN_ID = "abcdef01-2345-6789-abcd-ef0123456789"


def call(user, payload=None):
    result = lambda_handler(
        {
            "httpMethod": "GET" if payload is None else "POST",
            "path": "/api/v1/chat/history",
            "requestContext": {"authorizer": {"claims": {"sub": user}}},
            "body": None if payload is None else json.dumps(payload),
        },
        context({"Lambda-Runtime-Aws-Request-Id": "history-test"}),
    )
    return result["statusCode"], json.loads(result["body"])


# Round-trip authenticated pending and completed turns, even after memory reset.
def test_authenticated_history(memory_service, monkeypatch):
    monkeypatch.setattr("history_capacity.slot", lambda _user: nullcontext())
    title = "a" * 47 + "🌱"
    conversation = {"id": CONVERSATION_ID, "title": title}
    initial = {
        "id": TURN_ID,
        "prompt": title + " garden notes",
        "reply": "",
        "state": "pending",
        "stage": 0,
        "createdAt": NOW,
    }
    save = {"action": "save", "conversation": conversation, "turn": initial}
    assert call(
        "alice", {**save, "conversation": {**conversation, "title": "\ud83c"}}
    ) == (400, {"error": "Invalid history request"})
    assert call("alice", save) == (200, {"ok": True})
    assert call("alice") == (200, [{**conversation, "turns": [initial]}])
    final = {**initial, "reply": "**The answer**", "state": "complete", "stage": 3}
    assert call("alice", {**save, "turn": final}) == (200, {"ok": True})
    assert call("alice", {"action": "forget", "actor": "bob"})[0] == 400
    assert call("alice", {"action": "forget"}) == (
        200,
        {
            "ok": True,
            "cleanupPending": True,
            "jobId": "00000000-0000-4000-8000-000000000001",
        },
    )
    assert call("alice") == (200, [{**conversation, "turns": [final]}])
    assert call("bob") == (200, [])
    assert call("alice", {"action": "delete", "id": CONVERSATION_ID}) == (
        200,
        {
            "ok": True,
            "cleanupPending": True,
            "jobId": "00000000-0000-4000-8000-000000000001",
        },
    )
    assert call("alice") == (200, [])
    assert call("alice", {"action": "cleanup"}) == (
        200,
        {
            "ok": True,
            "cleanupPending": True,
            "jobId": "00000000-0000-4000-8000-000000000001",
        },
    )


# Persist bounded public activity with its owning turn and reject extra data.
def test_activity_history(memory_service, monkeypatch):
    monkeypatch.setattr("history_capacity.slot", lambda _user: nullcontext())
    turn = {
        "id": TURN_ID,
        "prompt": "Question",
        "reply": "Answer",
        "state": "complete",
        "stage": 3,
        "createdAt": NOW,
        "activity": [
            {
                "id": "a1",
                "kind": "tool",
                "state": "succeeded",
                "agent": "research",
                "tool": "read_document",
                "elapsedMs": 25,
            }
        ],
    }
    save = {
        "action": "save",
        "conversation": {"id": CONVERSATION_ID, "title": "Question"},
        "turn": turn,
    }
    assert call("alice", save) == (200, {"ok": True})
    assert call("alice")[1][0]["turns"][0]["activity"] == turn["activity"]
    assert call("bob") == (200, [])
    invalid = {**turn, "activity": [{**turn["activity"][0], "secret": "private"}]}
    assert call("alice", {**save, "turn": invalid})[0] == 400


# Reject malformed, duplicated, unbounded and non-public activity metadata.
def test_invalid_activity():
    from http_helpers import valid_activity

    entry = {"id": "a1", "kind": "tool", "state": "succeeded", "elapsedMs": 25}
    assert valid_activity([entry, {**entry, "id": "a2", "parentId": "a1"}])
    for value in (
        None,
        [entry] * 1001,
        [entry, entry],
        [{**entry, "parentId": "a2"}],
        [{**entry, "parentId": None}],
        [{**entry, "kind": "private"}],
        [{**entry, "state": "unknown"}],
        [{**entry, "agent": "unknown"}],
        [{**entry, "tool": "unknown"}],
        [{**entry, "elapsedMs": True}],
        [{**entry, "elapsedMs": 3600001}],
        [{**entry, "content": "private"}],
    ):
        assert not valid_activity(value)
