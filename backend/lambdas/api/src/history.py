"""Chat history persistence.

Purpose:
    Read, write, and delete user-partitioned chat history in DynamoDB.

Responsibilities:
    - Query chat summaries and turns within the authenticated user partition.
    - Save, rename, and delete conversation records.
    - Initialize immutable server-owned conversation and user memory generations.
"""

import os
import re
from functools import lru_cache
from uuid import uuid4

import boto3
from boto3.dynamodb.conditions import Attr, Key


@lru_cache
def database():
    return boto3.resource("dynamodb")


def table():
    return database().Table(os.environ["CHAT_MEMORY_TABLE"])


def valid_id(value):
    return isinstance(value, str) and bool(
        re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            value,
            re.IGNORECASE,
        )
    )


def query(user_id, prefix):
    if not isinstance(user_id, str) or not user_id:
        raise ValueError("Missing user identity")
    db = table()
    pages = db.meta.client.get_paginator("query").paginate(
        TableName=db.name,
        KeyConditionExpression=Key("user_partition_key").eq(f"USER#{user_id}")
        & Key("record_sort_key").begins_with(prefix),
        ConsistentRead=True,
    )
    return [item for page in pages for item in page.get("Items", [])]


def list_conversations(user_id):
    return query(user_id, "CONV#")


def owns_conversation(user_id, conversation_id):
    if not valid_id(conversation_id):
        return False
    return bool(
        table()
        .get_item(
            Key={
                "user_partition_key": f"USER#{user_id}",
                "record_sort_key": f"CONV#{conversation_id}",
            },
            ConsistentRead=True,
        )
        .get("Item")
    )


def list_turns(user_id, conversation_id):
    if not valid_id(conversation_id):
        raise ValueError("Invalid conversation identifier")
    return query(user_id, f"TURN#{conversation_id}#")


def save_turn(user_id, conversation, turn):
    db = table()
    user_partition_key = f"USER#{user_id}"
    db.meta.client.transact_write_items(
        TransactItems=[
            {
                "Update": {
                    "TableName": db.name,
                    "Key": {
                        "user_partition_key": user_partition_key,
                        "record_sort_key": "MEMORY#PROFILE",
                    },
                    "UpdateExpression": "SET memory_generation = if_not_exists(memory_generation, :generation)",
                    "ExpressionAttributeValues": {":generation": str(uuid4())},
                }
            },
            {
                "Update": {
                    "TableName": db.name,
                    "Key": {
                        "user_partition_key": user_partition_key,
                        "record_sort_key": f"CONV#{conversation['id']}",
                    },
                    "UpdateExpression": "SET #id = if_not_exists(#id, :id), #title = if_not_exists(#title, :title), memory_generation = if_not_exists(memory_generation, :generation)",
                    "ExpressionAttributeNames": {"#id": "id", "#title": "title"},
                    "ExpressionAttributeValues": {
                        ":id": conversation["id"],
                        ":title": conversation["title"],
                        ":generation": str(uuid4()),
                    },
                }
            },
            {
                "Put": {
                    "TableName": db.name,
                    "Item": {
                        "user_partition_key": user_partition_key,
                        "record_sort_key": f"TURN#{conversation['id']}#{turn['createdAt']:016d}#{turn['id']}",
                        **turn,
                    },
                }
            },
        ]
    )


def rename_conversation(user_id, conversation_id, title):
    table().update_item(
        Key={
            "user_partition_key": f"USER#{user_id}",
            "record_sort_key": f"CONV#{conversation_id}",
        },
        UpdateExpression="SET #title = :title",
        ExpressionAttributeNames={"#title": "title"},
        ExpressionAttributeValues={":title": title},
        ConditionExpression=Attr("user_partition_key").exists(),
    )


def delete_conversation(user_id, conversation_id):
    db = table()
    user_partition_key = f"USER#{user_id}"
    with db.batch_writer() as batch:
        for turn in list_turns(user_id, conversation_id):
            batch.delete_item(
                Key={
                    "user_partition_key": user_partition_key,
                    "record_sort_key": turn["record_sort_key"],
                }
            )
    db.delete_item(
        Key={
            "user_partition_key": user_partition_key,
            "record_sort_key": f"CONV#{conversation_id}",
        }
    )


def read_history(user_id):
    result = []
    for conversation in list_conversations(user_id):
        turns = [
            {
                key: turn[key]
                for key in ("id", "prompt", "reply", "state", "stage", "createdAt")
            }
            for turn in list_turns(user_id, conversation["id"])
        ]
        result.append(
            {"id": conversation["id"], "title": conversation["title"], "turns": turns}
        )
    return result


def write_history(user_id, request):
    if request["action"] == "save":
        save_turn(user_id, request["conversation"], request["turn"])
    elif request["action"] == "rename":
        rename_conversation(user_id, request["id"], request["title"])
    else:
        delete_conversation(user_id, request["id"])
