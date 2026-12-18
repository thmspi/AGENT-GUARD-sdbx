"""Ported services tests.

Purpose:
    Verify identity validation, Bedrock replies, and history service behavior.

Responsibilities:
    - Verify history partitioning, pagination, and conversation updates.
    - Check identity validation and Bedrock stream completion and cleanup.
"""

from unittest.mock import MagicMock, patch
from unittest.mock import call as mocked_call

import pytest
from boto3.dynamodb.conditions import Attr, Key

import history
import reply

ID = "01234567-89ab-cdef-0123-456789abcdef"
OTHER_ID = "fedcba98-7654-3210-fedc-ba9876543210"


@pytest.fixture
def table(monkeypatch):
    db = MagicMock()
    db.name = "table"
    monkeypatch.setattr(history, "table", lambda: db)
    return db


# Verify history queries all pages with user and conversation prefixes.
def test_history_queries_all_pages_with_user_and_conversation_prefixes(table):
    client = table.meta.client
    paginator = client.get_paginator.return_value
    conversations = [{"id": ID, "title": "First"}, {"id": OTHER_ID, "title": "Second"}]
    turns = [
        {"id": ID, "prompt": "First prompt"},
        {"id": OTHER_ID, "prompt": "Second prompt"},
    ]
    paginator.paginate.side_effect = [
        [{"Items": [conversations[0]]}, {}, {"Items": [conversations[1]]}],
        [{"Items": [turns[0]]}, {"Items": [turns[1]]}],
    ]
    assert history.list_conversations("alice") == conversations
    assert history.list_turns("alice", ID) == turns
    assert client.get_paginator.call_args_list == [mocked_call("query")] * 2
    partition = Key("user_partition_key").eq("USER#alice")
    assert paginator.paginate.call_args_list == [
        mocked_call(
            TableName="table",
            KeyConditionExpression=partition
            & Key("record_sort_key").begins_with(prefix),
            ConsistentRead=True,
        )
        for prefix in ("CONV#", f"TURN#{ID}#")
    ]


# Verify history saves summary and full turn atomically.
def test_history_saves_summary_and_full_turn_atomically(table):
    turn = chat_turn(OTHER_ID, "A prompt", "A reply")
    history.save_turn("alice", {"id": ID, "title": "Conversation title"}, turn)
    table.meta.client.transact_write_items.assert_called_once_with(
        TransactItems=[
            {
                "Update": {
                    "TableName": "table",
                    "Key": {
                        "user_partition_key": "USER#alice",
                        "record_sort_key": f"CONV#{ID}",
                    },
                    "UpdateExpression": "SET #id = if_not_exists(#id, :id), #title = if_not_exists(#title, :title)",
                    "ExpressionAttributeNames": {"#id": "id", "#title": "title"},
                    "ExpressionAttributeValues": {
                        ":id": ID,
                        ":title": "Conversation title",
                    },
                },
            },
            {
                "Put": {
                    "TableName": "table",
                    "Item": {
                        "user_partition_key": "USER#alice",
                        "record_sort_key": f"TURN#{ID}#0000000000000042#{OTHER_ID}",
                        **turn,
                    },
                },
            },
        ],
    )


# Verify rename only updates an existing conversation in user partition.
def test_rename_only_updates_an_existing_conversation_in_user_partition(table):
    history.rename_conversation("alice", ID, "New title")
    table.update_item.assert_called_once_with(
        Key={"user_partition_key": "USER#alice", "record_sort_key": f"CONV#{ID}"},
        UpdateExpression="SET #title = :title",
        ExpressionAttributeNames={"#title": "title"},
        ExpressionAttributeValues={":title": "New title"},
        ConditionExpression=Attr("user_partition_key").exists(),
    )


# Verify delete uses user partition for turns and summary.
def test_delete_uses_user_partition_for_turns_and_summary(table):
    sort_keys = [f"TURN#{ID}#0000000000000042#{turn_id}" for turn_id in (ID, OTHER_ID)]
    with patch(
        "history.list_turns",
        return_value=[{"record_sort_key": key} for key in sort_keys],
    ) as list_turns:
        history.delete_conversation("alice", ID)
    list_turns.assert_called_once_with("alice", ID)
    batch = table.batch_writer.return_value.__enter__.return_value
    assert batch.delete_item.call_args_list == [
        mocked_call(Key={"user_partition_key": "USER#alice", "record_sort_key": key})
        for key in sort_keys
    ]
    table.delete_item.assert_called_once_with(
        Key={"user_partition_key": "USER#alice", "record_sort_key": f"CONV#{ID}"}
    )


def chat_turn(turn_id, prompt, reply_text):
    return {
        "id": turn_id,
        "prompt": prompt,
        "reply": reply_text,
        "state": "complete",
        "stage": 3,
        "createdAt": 42,
    }


# Verify read history keeps turns in their user partition and conversation.
def test_read_history_keeps_turns_in_their_user_partition_and_conversation():
    first = {"id": ID, "title": "Alice first"}
    second = {"id": OTHER_ID, "title": "Alice second"}
    shared_id = {"id": ID, "title": "Bob first"}
    conversations = {"alice": [first, second], "bob": [shared_id]}
    turns = {
        ("alice", ID): chat_turn(OTHER_ID, "Alice question", "Alice answer"),
        ("alice", OTHER_ID): chat_turn(ID, "Another question", "Another answer"),
        ("bob", ID): chat_turn(OTHER_ID, "Bob question", "Bob answer"),
    }

    def stored_turns(user_id, conversation_id):
        return [
            {"user_partition_key": f"USER#{user_id}", **turns[user_id, conversation_id]}
        ]

    with (
        patch("history.list_conversations", side_effect=conversations.__getitem__),
        patch("history.list_turns", side_effect=stored_turns),
    ):
        assert history.read_history("alice") == [
            {**first, "turns": [turns["alice", ID]]},
            {**second, "turns": [turns["alice", OTHER_ID]]},
        ]
        assert history.read_history("bob") == [
            {**shared_id, "turns": [turns["bob", ID]]}
        ]


# Verify the cached database factory creates the DynamoDB resource.
def test_database_factory(monkeypatch):
    monkeypatch.setenv("CHAT_MEMORY_TABLE", "table")
    history.database.cache_clear()
    with patch("history.boto3.resource") as resource:
        assert history.table() == resource.return_value.Table.return_value
        resource.assert_called_once_with("dynamodb")
        resource.return_value.Table.assert_called_once_with("table")
    history.database.cache_clear()


# Verify invalid history identifiers.
def test_invalid_history_identifiers():
    assert history.valid_id(ID)
    assert history.valid_id(ID.upper())
    assert not history.valid_id("bad")
    with pytest.raises(ValueError, match="^Invalid conversation identifier$"):
        history.list_turns("alice", "bad")
    with pytest.raises(ValueError, match="^Missing user identity$"):
        history.query("", "CONV#")


class Stream(list):
    def close(self):
        self.closed = True


# Verify reply streams and closes.
@pytest.mark.parametrize("stop_reason", ["end_turn", "max_tokens", "stop_sequence"])
def test_reply_streams_and_closes(monkeypatch, stop_reason):
    monkeypatch.setenv("BEDROCK_INFERENCE_PROFILE_ARN", "profile")
    stream = Stream(
        [
            {"contentBlockDelta": {"delta": {"text": "hi"}}},
            {"messageStop": {"stopReason": stop_reason}},
        ]
    )
    with patch("reply.client") as client:
        client.return_value.converse_stream.return_value = {"stream": stream}
        assert list(reply.reply("hello")) == ["hi"]
        assert stream.closed
        client.return_value.converse_stream.assert_called_once_with(
            modelId="profile",
            messages=[{"role": "user", "content": [{"text": "hello"}]}],
            inferenceConfig={"maxTokens": 2048},
        )


# Verify the cached reply client uses Bedrock Runtime.
def test_reply_client():
    reply.client.cache_clear()
    with patch("reply.boto3.client") as client:
        assert reply.client() == client.return_value
        client.assert_called_once_with("bedrock-runtime")
    reply.client.cache_clear()


# Verify reply rejects incomplete or failed streams.
@pytest.mark.parametrize(
    ("events", "error"),
    [
        ([], "Incomplete model response"),
        (
            [{"messageStop": {"stopReason": "guardrail_intervened"}}],
            "Model response interrupted",
        ),
        (
            [
                {"messageStop": {"stopReason": "end_turn"}},
                {"internalServerException": {}},
            ],
            "Model stream failed",
        ),
    ],
)
def test_reply_rejects_incomplete_or_failed_streams(monkeypatch, events, error):
    monkeypatch.setenv("BEDROCK_INFERENCE_PROFILE_ARN", "profile")
    stream = Stream(events)
    with patch("reply.client") as client:
        client.return_value.converse_stream.return_value = {"stream": stream}
        with pytest.raises(ValueError, match=f"^{error}$"):
            list(reply.reply("hello"))
    assert stream.closed
