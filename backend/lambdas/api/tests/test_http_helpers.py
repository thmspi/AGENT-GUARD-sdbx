"""Http helpers tests.

Purpose:
    Verify request validation and JSON response formatting.

Responsibilities:
    - Verify JSON serialization and bounded request parsing.
    - Check chat history validation at invalid and boundary values.
"""

import json

import pytest

from http_helpers import history_request, request_body, response

ID = "01234567-89ab-cdef-0123-456789abcdef"


@pytest.fixture
def saved_turn():
    return {
        "action": "save",
        "conversation": {"id": ID, "title": "Conversation title"},
        "turn": {
            "id": "fedcba98-7654-3210-fedc-ba9876543210",
            "prompt": "A question",
            "reply": "An answer",
            "state": "complete",
            "stage": 3,
            "createdAt": 42,
        },
    }


def parse_history(payload):
    return history_request({"body": json.dumps(payload)})


# Verify response serializes large integers for json clients.
def test_response_serializes_large_integers_for_json_clients():
    result = response(200, {"createdAt": 9007199254740991, "title": "Chat"})
    assert result.status_code == 200
    assert result.content_type == "application/json"
    assert json.loads(result.body) == {"createdAt": 9007199254740991, "title": "Chat"}


# Verify response rejects unsupported values.
def test_response_rejects_unsupported_values():
    class IntLike:
        def __int__(self):
            return 42

    with pytest.raises((TypeError, ValueError)):
        response(200, {"unexpected": IntLike()})


# Verify request body limit counts UTF-8 bytes.
def test_request_body_limit_counts_utf8_bytes():
    body = '{"x":"' + "é" * 249996 + '"}'
    assert request_body({"body": body}) == {"x": "é" * 249996}
    assert request_body({"body": body + " "}) is None


# Verify rename checks title size but delete needs only id.
def test_rename_checks_title_size_but_delete_needs_only_id():
    title = "é" * 512
    rename = {"action": "rename", "id": ID, "title": title}
    assert parse_history(rename) == rename
    assert parse_history({**rename, "title": title + "a"}) is None
    delete = {"action": "delete", "id": ID}
    assert parse_history(delete) == delete


# Verify save requires both objects.
@pytest.mark.parametrize("field", ["conversation", "turn"])
def test_save_requires_both_objects(saved_turn, field):
    del saved_turn[field]
    assert parse_history(saved_turn) is None


# Verify rejects unknown history action.
def test_rejects_unknown_history_action(saved_turn):
    saved_turn["action"] = "overwrite"
    assert parse_history(saved_turn) is None


# Verify save rejects invalid conversation field.
@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("id", "bad", id="invalid-conversation-id"),
        pytest.param("title", "é" * 512 + "a", id="title-one-byte-over-limit"),
    ],
)
def test_save_rejects_invalid_conversation_field(saved_turn, field, value):
    saved_turn["conversation"][field] = value
    assert parse_history(saved_turn) is None


# Verify save rejects invalid turn field.
@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param("id", "bad", id="invalid-turn-id"),
        pytest.param("prompt", " ", id="blank-prompt"),
        pytest.param("prompt", "é" * 24576 + "a", id="prompt-one-byte-over-limit"),
        pytest.param("reply", "é" * 102400 + "a", id="reply-one-byte-over-limit"),
        pytest.param("state", "unknown", id="unknown-state"),
        pytest.param("stage", False, id="boolean-stage"),
        pytest.param("stage", -1, id="negative-stage"),
        pytest.param("stage", 4, id="stage-above-max"),
        pytest.param("createdAt", False, id="boolean-timestamp"),
        pytest.param("createdAt", -1, id="negative-timestamp"),
        pytest.param("createdAt", 9007199254740992, id="unsafe-integer-timestamp"),
    ],
)
def test_save_rejects_invalid_turn_field(saved_turn, field, value):
    saved_turn["turn"][field] = value
    payload = {"body": json.dumps(saved_turn, ensure_ascii=False)}
    assert history_request(payload) is None


# Verify save accepts nonfinal states and empty reply.
@pytest.mark.parametrize(
    "state", ["pending", "checking", "generating", "stopped", "failed"]
)
def test_save_accepts_nonfinal_states_and_empty_reply(saved_turn, state):
    saved_turn["turn"].update(state=state, reply="", stage=0, createdAt=0)
    assert parse_history(saved_turn) == saved_turn


# Verify save accepts boundary values and ignores extra fields.
def test_save_accepts_boundary_values_and_ignores_extra_fields(saved_turn):
    saved_turn["conversation"]["title"] = "é" * 512
    saved_turn["turn"].update(
        prompt="é" * 24576,
        reply="r" * 204800,
        createdAt=9007199254740991,
    )
    payload = {
        "body": json.dumps(
            {
                **saved_turn,
                "conversation": {**saved_turn["conversation"], "user_id": "bob"},
                "turn": {**saved_turn["turn"], "user_partition_key": "USER#bob"},
            },
            ensure_ascii=False,
        )
    }
    assert history_request(payload) == saved_turn


# Accept every published activity value without changing its spelling or meaning.
@pytest.mark.parametrize(
    ("field", "values"),
    [
        (
            "kind",
            "configuration safety_input memory_restore memory_recall memory_check generation delegation model tool safety_handoff safety_tool safety_output memory_save delivery",
        ),
        ("state", "running succeeded denied blocked failed cancelled timed_out"),
        ("agent", "orchestrator research analysis"),
        (
            "tool",
            "delegate_research delegate_analysis read_document list_demo_catalog browse_page search_reports execute_python query_employees trace_relationships",
        ),
    ],
)
def test_activity_public_vocabulary(saved_turn, field, values):
    for value in values.split():
        saved_turn["turn"]["activity"] = [
            {
                "id": "a1",
                "kind": "tool",
                "state": "succeeded",
                "elapsedMs": 25,
                field: value,
            }
        ]
        assert parse_history(saved_turn) == saved_turn


# Accept exact activity limits and reject values immediately outside them.
def test_activity_boundaries(saved_turn):
    from http_helpers import valid_activity

    entries = [
        {"id": f"a{i}", "kind": "model", "state": "running", "elapsedMs": 0}
        for i in range(1, 1002)
    ]
    assert valid_activity(entries[:1000])
    assert not valid_activity(entries)
    for elapsed in (0, 3600000):
        saved_turn["turn"]["activity"] = [{**entries[0], "elapsedMs": elapsed}]
        assert parse_history(saved_turn) == saved_turn
    for identifier in ("", "a0", "a01", "a10000", "A1", "a1\n"):
        saved_turn["turn"]["activity"] = [{**entries[0], "id": identifier}]
        assert parse_history(saved_turn) is None
