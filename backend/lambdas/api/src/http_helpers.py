"""HTTP request and response helpers.

Purpose:
    Validate API requests and format JSON responses without caching.

Responsibilities:
    - Parse bounded request bodies and validate chat history operations.
    - Serialize values into safe JSON responses.
"""

import json

from aws_lambda_powertools.event_handler import Response

import history

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def response(status, body):
    return Response(
        status_code=status,
        content_type="application/json",
        headers=HEADERS,
        body=json.dumps(body),
    )


def request_body(event):
    body = event.get("body")
    if event.get("isBase64Encoded") or not isinstance(body, str):
        return None
    try:
        if len(body.encode()) > 300000:
            return None
        value = json.loads(body)
        return value if isinstance(value, dict) else None
    except ValueError, UnicodeError:
        return None


def valid_text(value, limit, nonempty=True):
    if not isinstance(value, str) or (nonempty and not value.strip()):
        return False
    try:
        return len(value.encode()) <= limit
    except UnicodeError:
        return False


def history_request(event):
    value = request_body(event)
    if not value:
        return None
    action = value.get("action")
    if action == "cleanup_status":
        return (
            value
            if set(value) == {"action", "jobId"} and history.valid_id(value["jobId"])
            else None
        )
    if action in ("forget", "cleanup"):
        return {"action": action} if set(value) == {"action"} else None
    if action in ("delete", "rename"):
        if history.valid_id(value.get("id")) and (
            action == "delete" or valid_text(value.get("title"), 1024)
        ):
            return value
        return None
    c, t = value.get("conversation"), value.get("turn")
    if not isinstance(c, dict) or not isinstance(t, dict):
        return None
    if (
        action != "save"
        or not history.valid_id(c.get("id"))
        or not valid_text(c.get("title"), 1024)
        or not history.valid_id(t.get("id"))
        or not valid_text(t.get("prompt"), 48 * 1024)
        or not valid_text(t.get("reply"), 200 * 1024, False)
        or not isinstance(t.get("state"), str)
        or t.get("state")
        not in {"pending", "checking", "generating", "complete", "stopped", "failed"}
        or type(t.get("stage")) is not int
        or not 0 <= t["stage"] <= 3
        or type(t.get("createdAt")) is not int
        or not 0 <= t["createdAt"] <= 9007199254740991
    ):
        return None
    return {
        "action": "save",
        "conversation": {key: c[key] for key in ("id", "title")},
        "turn": {
            key: t[key]
            for key in ("id", "prompt", "reply", "state", "stage", "createdAt")
        },
    }
