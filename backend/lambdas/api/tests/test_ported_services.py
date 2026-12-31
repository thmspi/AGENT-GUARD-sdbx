"""AgentCore archive operations.

Purpose:
    Verify complete history and lifecycle behavior across service instances.

Responsibilities:
    - Test state revisions, pagination, title updates and expiry.
    - Exercise revocation, retries, generation rotation and ownership isolation.
"""

import json
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError
from conftest import NOW

import archive_records as archive
import history

ID = "01234567-89ab-cdef-0123-456789abcdef"
OTHER_ID = "fedcba98-7654-3210-fedc-ba9876543210"
CONV = {"id": ID, "title": "Conversation title"}


def chat_turn(turn_id=OTHER_ID, prompt="A prompt", reply="A reply", **kwargs):
    return {
        "id": turn_id,
        "prompt": prompt,
        "reply": reply,
        "state": "complete",
        "stage": 3,
        "createdAt": NOW,
        **kwargs,
    }


# Preserve state revisions, exact Unicode content and order across paginated events.
def test_history_round_trip(memory_service):
    pending = chat_turn(reply="", state="pending", stage=0)
    history.save_turn("alice", CONV, pending)
    final = {**pending, "reply": "é🌱" * 30000, "state": "complete", "stage": 3}
    history.save_turn("alice", CONV, final)
    history.save_turn("alice", CONV, pending)
    history.save_turn("alice", CONV, final)
    earlier = chat_turn(ID, prompt="earlier", createdAt=NOW - 1)
    history.save_turn("alice", CONV, earlier)
    history.rename_conversation("alice", ID, "New 🌱 title")
    assert history.read_history("alice") == [
        {"id": ID, "title": "New 🌱 title", "turns": [earlier, final]}
    ]
    assert history.read_history("bob") == []
    assert not history.owns_conversation("bob", ID)
    assert history.owns_conversation("alice", ID)
    assert history.get_conversation("alice", ID)["turns"] == [earlier, final]
    assert len({k[0] for k in memory_service.events}) == 1
    assert all(
        "conversational" not in item
        for event in memory_service.events.values()
        for item in event["payload"]
    )


# Reject invalid identifiers and conflicting immutable turn identity.
def test_invalid_history(memory_service):
    assert history.valid_id(ID)
    assert not history.valid_id(ID.upper())
    assert not history.valid_id("bad")
    assert not history.owns_conversation("alice", "bad")
    with pytest.raises(ValueError):
        history.get_conversation("alice", "bad")
    with pytest.raises(ValueError):
        archive.actor("")
    with pytest.raises(ValueError):
        history.rename_conversation("alice", ID, "missing")
    history.save_turn("alice", CONV, chat_turn())
    with pytest.raises(ValueError):
        history.save_turn("alice", CONV, chat_turn(prompt="changed"))


# Expire old turns independently of explicit deletion or newer messages.
def test_retention(memory_service, monkeypatch):
    first = chat_turn(createdAt=NOW - history.RETENTION_MS)
    history.save_turn("alice", CONV, first)
    history.save_turn("alice", CONV, chat_turn(ID))
    monkeypatch.setattr(history, "now_ms", lambda: NOW + 1)
    assert history.get_conversation("alice", ID)["turns"] == [chat_turn(ID)]
    with pytest.raises(ValueError):
        history.save_turn("alice", CONV, first)
    monkeypatch.setattr(history, "now_ms", lambda: NOW + history.RETENTION_MS + 1)
    assert history.read_history("alice") == []
    assert not history.owns_conversation("alice", ID)


def recalled_record(service, memory_id, namespace, record_id):
    service.records[(memory_id, record_id)] = {
        "memoryRecordId": record_id,
        "namespaces": [namespace],
        "content": {"text": "synthetic"},
    }


# Delete only owned conversation events and summaries; retain user facts until forget-all.
def test_delete_and_forget(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    history.save_turn("bob", CONV, chat_turn())
    scope = history.get_conversation("alice", ID)
    profile = history.active_profile("alice")["generation"]
    user_actor = history.actor("alice", profile)
    summary_path = f"/summaries/{user_actor}/{scope['generation']}/"
    fact_path = f"/facts/{user_actor}/"
    recalled_record(memory_service, "long", summary_path, "summary")
    recalled_record(memory_service, "long", fact_path, "fact")
    history.delete_conversation("alice", ID)
    assert history.read_history("alice") == []
    assert not history.owns_conversation("alice", ID)
    assert history.owns_conversation("bob", ID)
    assert ("long", "summary") not in memory_service.records
    assert ("long", "fact") in memory_service.records
    with pytest.raises(ValueError):
        history.save_turn("alice", CONV, chat_turn())
    history.forget("alice")
    assert history.active_profile("alice")["generation"] != profile
    assert ("long", "fact") not in memory_service.records
    # Extraction arriving after deletion remains outside the active generation and retryable.
    recalled_record(memory_service, "long", summary_path, "late")
    history.cleanup("alice")
    assert ("long", "late") not in memory_service.records


# Preserve visible history while revoking both short-term and long-term actor scopes.
def test_reset_keeps_archive(memory_service):
    turn = chat_turn()
    history.save_turn("alice", CONV, turn)
    before = history.active_profile("alice")["generation"]
    item = history.get_conversation("alice", ID)
    history.forget("alice")
    after = history.active_profile("alice")["generation"]
    assert before != after
    assert history.short_actor("alice", item, before) != history.short_actor(
        "alice", item, after
    )
    assert history.read_history("alice") == [{**CONV, "turns": [turn]}]


# Persist revocation despite a cleanup error and retry from the marker.
def test_delete_retry(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    with (
        patch("history.clean_conversation", side_effect=RuntimeError("failure")),
        pytest.raises(RuntimeError),
    ):
        history.delete_conversation("alice", ID)
    assert not history.owns_conversation("alice", ID)
    history.cleanup("alice")
    assert history.read_history("alice") == []
    assert [archive.metadata(e)["kind"] for e in archive.events("alice", ID)] == [
        "delete"
    ]
    with patch("archive_records.put", wraps=archive.put) as put:
        history.delete_conversation("alice", ID)
        put.assert_not_called()
    history.delete_conversation("alice", OTHER_ID)


# Reject foreign service responses and incomplete writes.
def test_provider_validation(memory_service):
    with patch("archive_records.client") as client:
        client.return_value.get_paginator.return_value.paginate.return_value = [
            {"events": [{"memoryId": "archive", "actorId": "foreign", "sessionId": ID}]}
        ]
        with pytest.raises(ValueError):
            archive.events("alice", ID)
    memory_service.client.batch_create_memory_records.side_effect = None
    memory_service.client.batch_create_memory_records.return_value = {
        "successfulRecords": [],
        "failedRecords": [{}],
    }
    with pytest.raises(RuntimeError):
        history.save_turn("alice", CONV, chat_turn())


# Retry cleanup of records already removed by a concurrent worker.
def test_idempotent_delete(memory_service):
    error = ClientError({"Error": {"Code": "ResourceNotFoundException"}}, "DeleteEvent")
    memory_service.client.delete_event.side_effect = error
    archive.delete_event("short", "actor", ID, "event")
    memory_service.client.delete_event.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "DeleteEvent"
    )
    with pytest.raises(ClientError):
        archive.delete_event("short", "actor", ID, "event")


# Preserve configuration and the native client factory.
def test_client_factory():
    with patch("archive_records.boto3.client") as factory:
        archive.client.cache_clear()
        assert archive.client() is factory.return_value
        assert factory.call_args.args == ("bedrock-agentcore",)
        archive.client.cache_clear()


# Reject a stale raw profile when the durable generation reference records a reset.
def test_stale_profile(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    old = history.active_profile("alice")
    newer = {"generation": ID, "issued": old["issued"] + 1}
    archive.remember_generation("alice", newer)
    assert history.active_profile("alice") is None
    with pytest.raises(ValueError):
        history.cleanup("alice")
    history.save_turn("alice", CONV, chat_turn(ID))
    assert history.active_profile("alice")["generation"] not in {old["generation"], ID}


# Verify timestamp ordering and cleanup use provider-scope metadata.
def test_native_scope(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    assert archive.events("alice", ID)[0]["eventTimestamp"] > datetime(
        2026, 1, 1, tzinfo=UTC
    )
    ledger = archive.generation_ledger("alice")
    assert json.dumps(ledger) and len(ledger) == 1


# Stable event timestamp and canonical encoding preserve idempotency across requests.
def test_archive_retry_contract(memory_service):
    value = {"z": "🌱", "a": 1}
    assert archive.encode(value) == '{"a":1,"z":"🌱"}'.encode()
    meta = {"kind": "create", "generation": OTHER_ID, "profile": ID}
    first = archive.put("alice", ID, meta, value, key="create", timestamp=NOW)
    second = archive.put("alice", ID, meta, {"a": 2}, key="create", timestamp=NOW)
    assert first["eventId"] == second["eventId"]
    assert len(archive.events("alice", ID)) == 1
    assert first["eventTimestamp"] == datetime.fromtimestamp(NOW / 1000, UTC)
    assert archive.content(first) == value
    with pytest.raises(ValueError):
        archive.content({"payload": [{"json": {"content": {"part": "!e30="}}}]})


# Reject a write response or generation record from a foreign scope.
def test_foreign_write_and_ledger(memory_service):
    memory_service.client.create_event.side_effect = None
    memory_service.client.create_event.return_value = {
        "event": {"actorId": "foreign", "sessionId": ID}
    }
    with pytest.raises(ValueError):
        archive.put("alice", ID, {}, {})
    path = archive.generation_path("alice")
    recalled_record(memory_service, "archive", path, "invalid")
    memory_service.records[("archive", "invalid")]["content"]["text"] = json.dumps(
        {"generation": "bad", "issued": 1}
    )
    with pytest.raises(ValueError):
        history.profile_generations("alice")
    with patch("archive_records.client") as client:
        client.return_value.get_paginator.return_value.paginate.return_value = [
            {"memoryRecordSummaries": [{"namespaces": ["/foreign/"]}]}
        ]
        with pytest.raises(ValueError):
            list(archive.records("archive", path))


# Delete real short-term and extraction source events only in the revoked scope.
def test_physical_cleanup_scope(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    scope = history.get_conversation("alice", ID)
    old = history.active_profile("alice")["generation"]
    user_actor = archive.digest(f"alice:{old}".encode())
    short_actor = archive.digest(f"alice:{scope['generation']}".encode())
    background = [
        ("short", short_actor, ID, "short-event"),
        ("long", user_actor, scope["generation"], "long-event"),
        ("long", user_actor, OTHER_ID, "other-session"),
        ("long", "foreign", OTHER_ID, "foreign-event"),
    ]
    for key in background:
        memory_service.events[key] = dict(
            zip(("memoryId", "actorId", "sessionId", "eventId"), key, strict=True)
        )
    recalled_record(memory_service, "long", f"/preferences/{user_actor}/", "preference")
    recalled_record(
        memory_service, "long", f"/summaries/{user_actor}/{OTHER_ID}/", "other-summary"
    )
    recalled_record(memory_service, "long", "/facts/foreign/", "foreign-fact")
    history.delete_conversation("alice", ID)
    assert background[0] not in memory_service.events
    assert background[1] not in memory_service.events
    assert background[2] in memory_service.events
    assert ("long", "preference") in memory_service.records
    history.forget("alice")
    assert background[2] not in memory_service.events
    assert background[3] in memory_service.events
    assert ("long", "preference") not in memory_service.records
    assert ("long", "other-summary") not in memory_service.records
    assert ("long", "foreign-fact") in memory_service.records
    current = history.active_profile("alice")["generation"]
    current_actor = archive.digest(f"alice:{current}".encode())
    recalled_record(memory_service, "long", f"/facts/{current_actor}/", "active-fact")
    history.cleanup("alice")
    assert ("long", "active-fact") in memory_service.records


# Cleanup handles already-deleted records, but propagates permission failures.
def test_record_cleanup_failure(memory_service):
    recalled_record(memory_service, "long", "/facts/actor/", "fact")
    memory_service.client.delete_memory_record.side_effect = ClientError(
        {"Error": {"Code": "ResourceNotFoundException"}}, "DeleteMemoryRecord"
    )
    archive.delete_records("long", "/facts/actor/")
    memory_service.client.delete_memory_record.assert_called_with(
        memoryId="long", memoryRecordId="fact", namespace="/facts/actor/"
    )
    memory_service.client.delete_memory_record.side_effect = ClientError(
        {"Error": {"Code": "AccessDeniedException"}}, "DeleteMemoryRecord"
    )
    with pytest.raises(ClientError):
        archive.delete_records("long", "/facts/actor/")


# Renames with the same clock tick remain ordered and a deleted archive cannot be renamed.
def test_rename_order(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    history.rename_conversation("alice", ID, "Z")
    history.rename_conversation("alice", ID, "A")
    assert history.read_history("alice")[0]["title"] == "A"
    history.delete_conversation("alice", ID)
    with pytest.raises(ValueError):
        history.rename_conversation("alice", ID, "new")
    with pytest.raises(ValueError):
        history.save_turn(
            "alice",
            {"id": OTHER_ID, "title": "future"},
            chat_turn(createdAt=NOW + 300001),
        )


# Keep the active profile and conversation scope stable between turns and daily refreshes.
def test_stable_recall_generation(memory_service, monkeypatch):
    first = chat_turn(reply="", state="pending", stage=0)
    history.save_turn("alice", CONV, first)
    profile = history.active_profile("alice")
    scope = history.get_conversation("alice", ID)
    history.save_turn("alice", CONV, chat_turn())
    assert history.active_profile("alice") == profile
    assert history.get_conversation("alice", ID)["generation"] == scope["generation"]
    assert archive.generation_ledger("alice") == [profile]
    day = 86400000
    monkeypatch.setattr(history, "now_ms", lambda: NOW + day)
    history.save_turn("alice", CONV, chat_turn(ID, createdAt=NOW + day))
    assert history.active_profile("alice") == profile
    events = archive.events("alice", history.PROFILE, payloads=False)
    assert any(
        event["eventTimestamp"]
        == datetime.fromtimestamp((NOW + day) // day * day / 1000, UTC)
        for event in events
    )


# Reconstruct a terminal revision even if a stale pending event was committed concurrently.
def test_concurrent_revision_reconstruction(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    scope = history.get_conversation("alice", ID)
    stale = chat_turn(reply="", state="pending", stage=0)
    history.put_conversation(
        "alice",
        scope,
        "turn",
        {"title": CONV["title"], "titleVersion": 0, "turn": stale},
        timestamp=NOW + 1,
        createdAt=NOW,
        turnId=OTHER_ID,
    )
    history.save_turn("alice", CONV, chat_turn(ID, createdAt=NOW + 2))
    assert history.get_conversation("alice", ID)["turns"] == [
        chat_turn(),
        chat_turn(ID, createdAt=NOW + 2),
    ]


# Malformed archive metadata never grants ownership after a provider response.
def test_malformed_lifecycle(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    item = next(
        event
        for event in memory_service.events.values()
        if archive.metadata(event)["kind"] == "turn"
    )
    item["metadata"]["profile"]["stringValue"] = "bad"
    with pytest.raises(ValueError):
        history.owns_conversation("alice", ID)
    profile = next(
        event
        for event in memory_service.events.values()
        if archive.metadata(event)["kind"] == "profile"
    )
    profile["metadata"]["kind"]["stringValue"] = "invalid"
    with pytest.raises(ValueError):
        history.active_profile("alice")
    with pytest.raises(ValueError):
        history.profile_generations("alice")


# A partially successful generation ledger response is still a failure.
def test_partial_generation_write(memory_service):
    memory_service.client.batch_create_memory_records.side_effect = None
    memory_service.client.batch_create_memory_records.return_value = {
        "successfulRecords": [{"requestIdentifier": "generation"}],
        "failedRecords": [{"requestIdentifier": "generation"}],
    }
    with pytest.raises(RuntimeError):
        archive.remember_generation("alice", {"generation": ID, "issued": NOW})


# Compute the retention cutoff in whole epoch milliseconds.
def test_clock_milliseconds(monkeypatch):
    monkeypatch.setattr(history.time, "time_ns", lambda: 1_800_000_000_000_999_999)
    assert history.now_ms() == 1_800_000_000_000


def event_request(service, kind, session=None):
    return [
        call.kwargs
        for call in service.client.create_event.call_args_list
        if call.kwargs["metadata"]["kind"]["stringValue"] == kind
        and (session is None or call.kwargs["sessionId"] == session)
    ]


def token(user, session, value):
    return archive.digest(archive.encode([archive.actor(user), session, value]))


# Stable event keys, timestamps and non-conversational metadata match the service contract.
def test_lifecycle_write_contract(memory_service):
    turn = chat_turn()
    history.save_turn("alice", CONV, turn)
    prof = history.active_profile("alice")
    create = event_request(memory_service, "create")[0]
    profile = event_request(memory_service, "profile")[0]
    saved = event_request(memory_service, "turn")[0]
    assert profile["clientToken"] == token("alice", "profile", "initialize-initial")
    assert profile["eventTimestamp"] == datetime.fromtimestamp(
        prof["issued"] / 1000, UTC
    )
    assert archive.content(profile) == {}
    assert create["clientToken"] == token("alice", ID, "create")
    assert create["eventTimestamp"] == datetime.fromtimestamp(NOW / 1000, UTC)
    assert archive.content(create) == {"title": CONV["title"], "titleVersion": 0}
    assert saved["eventTimestamp"] == datetime.fromtimestamp(NOW / 1000, UTC)
    assert saved["metadata"]["turnId"] == {"stringValue": OTHER_ID}
    assert saved["metadata"]["createdAt"] == {"stringValue": str(NOW)}
    ledger = memory_service.client.batch_create_memory_records.call_args.kwargs[
        "records"
    ][0]
    assert ledger["timestamp"] == datetime.fromtimestamp(prof["issued"] / 1000, UTC)
    assert ledger["requestIdentifier"] == "generation"
    # Retrying the identical turn must not emit a duplicate revision.
    history.save_turn("alice", CONV, turn)
    assert len(event_request(memory_service, "turn")) == 1
    refreshed = event_request(memory_service, "profile")[-1]
    day = NOW // 86400000
    assert refreshed["clientToken"] == token(
        "alice", "profile", f"refresh-{prof['generation']}-{day}"
    )
    assert refreshed["eventTimestamp"] == datetime.fromtimestamp(
        day * 86400000 / 1000, UTC
    )
    assert archive.content(refreshed) == {}
    history.rename_conversation("alice", ID, "first")
    history.rename_conversation("alice", ID, "second")
    assert (
        archive.content(event_request(memory_service, "rename")[-1])["titleVersion"]
        == NOW + 1
    )
    history.delete_conversation("alice", ID)
    deleted = event_request(memory_service, "delete")[0]
    assert deleted["clientToken"] == token("alice", ID, "delete")
    assert archive.content(deleted) == {}
    history.forget("alice")
    reset = event_request(memory_service, "profile")[-1]
    generation = reset["metadata"]["generation"]["stringValue"]
    assert reset["metadata"]["issued"]["stringValue"] == str(prof["issued"] + 1)
    assert reset["clientToken"] == token("alice", "profile", f"profile-{generation}")
    assert reset["eventTimestamp"] == datetime.fromtimestamp(
        (prof["issued"] + 1) / 1000, UTC
    )


# Read payloads only for displaying history, and never during ownership or cleanup.
def test_metadata_read_contract(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    for operation in (
        lambda: history.owns_conversation("alice", ID),
        lambda: history.active_profile("alice"),
        lambda: history.profile_generations("alice"),
        lambda: history.forget("alice"),
        lambda: history.delete_conversation("alice", ID),
        lambda: history.cleanup("alice"),
    ):
        memory_service.reads.clear()
        operation()
        assert all(
            not args["includePayloads"]
            for method, args in memory_service.reads
            if method == "list_events"
        )
    assert archive.events("alice", "profile")[0]["payload"]


# Exact namespace deletion cannot remove a descendant or return a foreign record.
def test_exact_namespace_contract(memory_service):
    recalled_record(memory_service, "long", "/facts/actor/", "exact")
    recalled_record(memory_service, "long", "/facts/actor/nested/", "nested")
    assert [r["memoryRecordId"] for r in archive.records("long", "/facts/actor/")] == [
        "exact"
    ]
    archive.delete_records("long", "/facts/actor/")
    assert ("long", "nested") in memory_service.records
    with patch("archive_records.client") as client:
        client.return_value.get_paginator.return_value.paginate.return_value = [
            {"memoryRecordSummaries": [{"namespaces": ["/facts/actor/nested/"]}]}
        ]
        with pytest.raises(ValueError):
            list(archive.records("long", "/facts/actor/"))


# When raw profile events expire, initialize using the latest durable issuance, not UUID ordering.
def test_expired_profile_reinitialization(memory_service, monkeypatch):
    archive.remember_generation("alice", {"generation": OTHER_ID, "issued": NOW})
    archive.remember_generation("alice", {"generation": ID, "issued": NOW + 1})
    monkeypatch.setattr(history, "now_ms", lambda: NOW + 1)
    profile = history.refresh_profile("alice")
    assert profile["issued"] == NOW + 2
    request = event_request(memory_service, "profile")[0]
    assert request["clientToken"] == token("alice", "profile", f"initialize-{ID}")


# A missing or already-deleted creation is rejected before the first turn can be written.
@pytest.mark.parametrize("result", [None, {"deleted": True}])
def test_creation_race(memory_service, result):
    with (
        patch("history.get_conversation", return_value=result),
        pytest.raises(ValueError),
    ):
        history.initialize_conversation("alice", CONV, {"generation": ID}, chat_turn())


# Cleanup of a new account is harmless and does not create an ownership record.
def test_empty_cleanup(memory_service):
    history.cleanup("alice")
    assert history.active_profile("alice") is None
    assert not memory_service.events
    history.forget("alice")
    assert history.active_profile("alice")["issued"] == NOW


# A reset also erases short-term events of a still-visible conversation, preserving the active scope.
def test_reset_physical_short_term_scope(memory_service):
    history.save_turn("alice", CONV, chat_turn())
    scope = history.get_conversation("alice", ID)
    old = history.active_profile("alice")["generation"]
    actor = archive.digest(f"alice:{scope['generation']}".encode())
    key = ("short", actor, ID, "event")
    memory_service.events[key] = dict(
        zip(("memoryId", "actorId", "sessionId", "eventId"), key, strict=True)
    )
    history.forget("alice")
    assert key not in memory_service.events
    assert history.active_profile("alice")["generation"] != old
    assert history.read_history("alice")[0]["id"] == ID


# Invalid persisted turn metadata or mismatching scopes fail closed at history reads.
@pytest.mark.parametrize("change", ["id", "fields", "generation", "deleted-generation"])
def test_archive_corruption(memory_service, change):
    history.save_turn("alice", CONV, chat_turn())
    item = next(
        event
        for event in memory_service.events.values()
        if archive.metadata(event)["kind"] == "turn"
    )
    if change == "generation":
        item["metadata"]["generation"]["stringValue"] = "bad"
    elif change == "deleted-generation":
        item["metadata"]["kind"]["stringValue"] = "delete"
        item["metadata"]["profile"]["stringValue"] = "bad"
    else:
        value = archive.content(item)
        if change == "id":
            value["turn"]["id"] = "bad"
        else:
            value["turn"]["extra"] = True
        import base64

        item["payload"] = [
            {
                "json": {
                    "content": {
                        "part": base64.b64encode(archive.encode(value)).decode()
                    }
                }
            }
        ]
    with pytest.raises(ValueError):
        history.get_conversation("alice", ID)


# The largest permitted clock skew remains accepted.
def test_future_boundary(memory_service):
    history.save_turn("alice", CONV, chat_turn(createdAt=NOW + 300000))
    assert history.read_history("alice")[0]["turns"][0]["createdAt"] == NOW + 300000


# A malformed first profile page cannot be authorized by a later clean read.
def test_invalid_raw_profile_first_read(memory_service):
    invalid = {
        "metadata": {
            "kind": {"stringValue": "foreign"},
            "generation": {"stringValue": ID},
            "issued": {"stringValue": str(NOW)},
        }
    }
    with (
        patch("history.archive.events", side_effect=[[invalid], []]),
        pytest.raises(ValueError),
    ):
        history.active_profile("alice")


# Daily refresh uses the UTC day boundary and never rotates the active generation.
def test_profile_refresh_exact_day_boundary(memory_service, monkeypatch):
    history.save_turn("alice", CONV, chat_turn())
    profile = history.active_profile("alice")
    day = 86400000
    boundary = (NOW // day + 1) * day
    monkeypatch.setattr(history, "now_ms", lambda: boundary)
    assert history.refresh_profile("alice") == profile
    request = event_request(memory_service, "profile")[-1]
    assert request["eventTimestamp"] == datetime.fromtimestamp(boundary / 1000, UTC)


# Consistent but invalid metadata on every event must still reject ownership.
@pytest.mark.parametrize("field", ["generation", "profile"])
def test_consistent_invalid_scope(memory_service, field):
    history.save_turn("alice", CONV, chat_turn())
    for event in memory_service.events.values():
        if event["sessionId"] == ID:
            event["metadata"][field]["stringValue"] = "invalid"
    with pytest.raises(ValueError):
        history.get_conversation("alice", ID, payloads=False)


# Distinguish the service's empty actor from a missing memory or an unrelated actor.
@pytest.mark.parametrize(
    "code,message",
    [
        ("ResourceNotFoundException", "Memory not found"),
        ("ResourceNotFoundException", "Actor another-actor not found"),
        ("AccessDeniedException", "Actor synthetic not found"),
    ],
)
def test_list_sessions_keeps_unexpected_errors(memory_service, code, message):
    memory_service.client.get_paginator.side_effect = None
    memory_service.client.get_paginator.return_value.paginate.side_effect = ClientError(
        {"Error": {"Code": code, "Message": message}}, "ListSessions"
    )
    with pytest.raises(ClientError):
        list(archive.actor_sessions("archive", "synthetic"))


# Treat the observed native empty-actor response as an empty history and retryable cleanup.
def test_empty_actor_list_sessions(memory_service):
    assert history.read_history("new-user") == []
    history.save_turn("new-user", CONV, chat_turn())
    history.delete_conversation("new-user", ID)
    history.forget("new-user")
    history.cleanup("new-user")
    assert history.read_history("new-user") == []


# Verify repeated cleanup scans only possible short-term generations and deletes retired long-term data once.
def test_cleanup_reuses_generation_scope(memory_service):
    history.forget("alice")
    first = history.active_profile("alice")["generation"]
    history.forget("alice")
    second = history.active_profile("alice")["generation"]
    history.save_turn("alice", CONV, chat_turn())
    item = history.get_conversation("alice", ID)
    history.delete_conversation("alice", ID)
    history.forget("alice")
    active = history.active_profile("alice")["generation"]
    history.save_turn("alice", {"id": OTHER_ID, "title": "Visible"}, chat_turn(ID))
    visible = history.get_conversation("alice", OTHER_ID)
    for generation in [second, active]:
        recall_actor = history.short_actor("alice", item, generation)
        key = ("short", recall_actor, ID, "late")
        memory_service.events[key] = dict(
            zip(("memoryId", "actorId", "sessionId", "eventId"), key, strict=True)
        )
        user_actor = history.actor("alice", generation)
        recalled_record(
            memory_service,
            "long",
            f"/summaries/{user_actor}/{item['generation']}/",
            generation,
        )
    visible_key = (
        "short",
        history.short_actor("alice", visible, active),
        OTHER_ID,
        "visible",
    )
    memory_service.events[visible_key] = dict(
        zip(("memoryId", "actorId", "sessionId", "eventId"), visible_key, strict=True)
    )
    with (
        patch("history.remove_events", wraps=history.remove_events) as remove,
        patch(
            "archive_records.delete_records", wraps=archive.delete_records
        ) as records,
    ):
        history.cleanup("alice")
    assert sorted(
        call.args for call in remove.call_args_list if call.args[0] == "short"
    ) == sorted(
        [
            ("short", history.short_actor("alice", item, second), ID),
            ("short", history.short_actor("alice", item, active), ID),
        ]
    )
    assert ("long", second) not in memory_service.records
    assert ("long", active) not in memory_service.records
    assert visible_key in memory_service.events
    assert len([key for key in memory_service.events if key[0] == "short"]) == 1
    assert all(
        call.args[1]
        != f"/summaries/{history.actor('alice', first)}/{item['generation']}/"
        for call in records.call_args_list
    )
    assert all(
        call.args[1]
        != f"/summaries/{history.actor('alice', second)}/{item['generation']}/"
        for call in records.call_args_list
    )
    assert (
        len(
            [
                call
                for call in records.call_args_list
                if call.args[1] == f"/summaries/{history.actor('alice', second)}/"
            ]
        )
        == 1
    )


# Preserve the baseline generation and break equal-issuance ties exactly as the active profile does.
@pytest.mark.parametrize("known_baseline", [True, False])
def test_cleanup_baseline_order(memory_service, known_baseline):
    earlier = "10000000-0000-4000-8000-000000000000"
    baseline = "20000000-0000-4000-8000-000000000000"
    later = "30000000-0000-4000-8000-000000000000"
    item = {"id": ID, "generation": OTHER_ID, "profile": baseline, "deleted": True}
    generations = {earlier: NOW, later: NOW}
    if known_baseline:
        generations[baseline] = NOW
    expected = [baseline, later] if known_baseline else [earlier, later]
    with (
        patch("history.remove_events") as remove,
        patch("archive_records.delete_records"),
    ):
        history.clean_conversation("alice", item, generations)
    assert sorted(
        call.args for call in remove.call_args_list if call.args[0] == "short"
    ) == sorted(
        ("short", history.short_actor("alice", item, generation), ID)
        for generation in expected
    )


# Keep the first saved activity when otherwise identical revisions arrive concurrently.
def test_equal_revision_preserves_activity(memory_service):
    first = chat_turn(
        activity=[{"id": "a1", "kind": "model", "state": "succeeded", "elapsedMs": 25}]
    )
    history.save_turn("alice", CONV, first)
    scope = history.get_conversation("alice", ID)
    later = {**first, "activity": []}
    history.put_conversation(
        "alice",
        scope,
        "turn",
        {"title": CONV["title"], "titleVersion": 0, "turn": later},
        timestamp=NOW + 1,
        createdAt=NOW,
        turnId=first["id"],
    )
    assert history.get_conversation("alice", ID)["turns"] == [first]
