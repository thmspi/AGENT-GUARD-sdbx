"""History round trip tests.

Purpose:
    Verify chat history persistence and retrieval across requests.

Responsibilities:
    - Save an authenticated conversation through the API.
    - Verify that DynamoDB retrieval preserves the saved conversation and turn.
"""

import json
from copy import deepcopy
from types import SimpleNamespace

import boto3

import history
import runtime
from main import lambda_handler

CONVERSATION_ID = "01234567-89ab-cdef-0123-456789abcdef"
TURN_ID = "abcdef01-2345-6789-abcd-ef0123456789"


# Verify authenticated turn round trips through dynamodb.
def test_authenticated_turn_round_trips_through_dynamodb(monkeypatch):
    # Intercept at the wire boundary so boto3 still serializes and deserializes.

    database = boto3.resource(
        "dynamodb",
        region_name="eu-west-3",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    client = database.meta.client
    rows = {}

    def key(item):
        return (item["user_partition_key"]["S"], item["record_sort_key"]["S"])

    def transact(params, **_):
        profile, conversation, turn = json.loads(params["body"])["TransactItems"]
        profile_update = profile["Update"]
        rows.setdefault(
            key(profile_update["Key"]),
            {
                **profile_update["Key"],
                "memory_generation": profile_update["ExpressionAttributeValues"][
                    ":generation"
                ],
            },
        )
        update = conversation["Update"]
        assert update["TableName"] == turn["Put"]["TableName"] == "chat-memory"
        values = update["ExpressionAttributeValues"]
        rows.setdefault(
            key(update["Key"]),
            {**update["Key"], "id": values[":id"], "title": values[":title"]},
        )
        item = turn["Put"]["Item"]
        rows[key(item)] = item
        return SimpleNamespace(status_code=200), {}

    def query(params, **_):
        request = json.loads(params["body"])
        assert request["TableName"] == "chat-memory"
        values = request["ExpressionAttributeValues"]
        user, prefix = values[":v0"]["S"], values[":v1"]["S"]
        items = [
            item
            for (partition, sort_key), item in sorted(rows.items())
            if partition == user and sort_key.startswith(prefix)
        ]
        return SimpleNamespace(status_code=200), {"Items": deepcopy(items)}

    client.meta.events.register("before-call.dynamodb.TransactWriteItems", transact)
    client.meta.events.register("before-call.dynamodb.Query", query)
    monkeypatch.setenv("CHAT_MEMORY_TABLE", "chat-memory")
    monkeypatch.setattr(history, "database", lambda: database)

    def call(user, payload=None):
        result = lambda_handler(
            {
                "httpMethod": "GET" if payload is None else "POST",
                "path": "/api/v1/chat/history",
                "requestContext": {"authorizer": {"claims": {"sub": user}}},
                "body": None if payload is None else json.dumps(payload),
            },
            runtime.context({"Lambda-Runtime-Aws-Request-Id": "history-test"}),
        )
        return result["statusCode"], json.loads(result["body"])

    title = "a" * 47 + "🌱"
    conversation = {"id": CONVERSATION_ID, "title": title}
    initial = {
        "id": TURN_ID,
        "prompt": title + " garden notes",
        "reply": "",
        "state": "pending",
        "stage": 0,
        "createdAt": 42,
    }
    save = {"action": "save", "conversation": conversation, "turn": initial}
    invalid_title = {"id": CONVERSATION_ID, "title": "a" * 47 + "\ud83c"}
    assert call("alice", {**save, "conversation": invalid_title}) == (
        400,
        {"error": "Invalid history request"},
    )
    assert rows == {}
    assert call("alice", save) == (200, {"ok": True})
    generation = rows[("USER#alice", "MEMORY#PROFILE")]["memory_generation"]
    assert call("alice") == (200, [{**conversation, "turns": [initial]}])

    final = {**initial, "reply": "**The answer**", "state": "complete", "stage": 3}
    assert call("alice", {**save, "turn": final}) == (200, {"ok": True})
    assert call("alice") == (200, [{**conversation, "turns": [final]}])
    assert len(rows) == 3
    assert rows[("USER#alice", "MEMORY#PROFILE")]["memory_generation"] == generation
    assert call("bob") == (200, [])
