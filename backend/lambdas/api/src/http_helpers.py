"""HTTP request and response helpers.

Purpose:
    Validate API requests and format JSON responses without caching.

Responsibilities:
    - Parse bounded request bodies and validate chat history operations.
    - Serialize values into safe JSON responses.
"""

import json
import re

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
        if len(body.encode()) > 500000:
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


def valid_activity(entries):
    if not isinstance(entries, list) or len(entries) > 1000:
        return False
    kinds = {
        "configuration",
        "safety_input",
        "memory_restore",
        "memory_recall",
        "memory_check",
        "generation",
        "delegation",
        "model",
        "tool",
        "safety_handoff",
        "safety_tool",
        "safety_output",
        "memory_save",
        "delivery",
    }
    states = {
        "running",
        "succeeded",
        "denied",
        "blocked",
        "failed",
        "cancelled",
        "timed_out",
    }
    agents = {"orchestrator", "research", "analysis"}
    tools = {
        "delegate_research",
        "delegate_analysis",
        "read_document",
        "list_demo_catalog",
        "browse_page",
        "search_reports",
        "execute_python",
        "query_employees",
        "trace_relationships",
    }
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {
            "id",
            "parentId",
            "kind",
            "state",
            "agent",
            "tool",
            "elapsedMs",
        }:
            return False
        identifier = entry.get("id")
        parent = entry.get("parentId")
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(r"a[1-9][0-9]{0,3}", identifier)
            or identifier in seen
            or (
                "parentId" in entry
                and (not isinstance(parent, str) or parent not in seen)
            )
            or not isinstance(entry.get("kind"), str)
            or entry["kind"] not in kinds
            or not isinstance(entry.get("state"), str)
            or entry["state"] not in states
            or (
                "agent" in entry
                and (
                    not isinstance(entry["agent"], str) or entry["agent"] not in agents
                )
            )
            or (
                "tool" in entry
                and (not isinstance(entry["tool"], str) or entry["tool"] not in tools)
            )
            or type(entry.get("elapsedMs")) is not int
            or not 0 <= entry["elapsedMs"] <= 3600000
        ):
            return False
        seen.add(identifier)
    return True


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
        or ("activity" in t and not valid_activity(t["activity"]))
        or type(t.get("createdAt")) is not int
        or not 0 <= t["createdAt"] <= 9007199254740991
    ):
        return None
    return {
        "action": "save",
        "conversation": {key: c[key] for key in ("id", "title")},
        "turn": {
            key: t[key]
            for key in (
                "id",
                "prompt",
                "reply",
                "state",
                "stage",
                "createdAt",
                "activity",
            )
            if key in t
        },
    }
