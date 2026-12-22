"""Short-term and extracted memory boundary tests.

Purpose:
    Verify persistent recall, authenticated ownership and fail-closed memory access.

Responsibilities:
    - Exercise reconstruction, cross-conversation retrieval and generation isolation.
    - Reject malformed or excessive recalled content and propagate service errors.
"""

import base64
import hashlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from strands.types.session import SessionMessage

import memory

USER = "11111111-1111-4111-8111-111111111111"
CONVERSATION = "22222222-2222-4222-8222-222222222222"
GENERATION = "33333333-3333-4333-8333-333333333333"


def credential(subject=USER):
    payload = (
        base64.urlsafe_b64encode(json.dumps({"sub": subject}).encode())
        .decode()
        .rstrip("=")
    )
    return f"Bearer header.{payload}.signature"


# Provide deterministic owned storage and a reconstructed SDK manager without network calls.
@pytest.fixture
def storage(monkeypatch):
    monkeypatch.setenv("AGENTCORE_ARCHIVE_MEMORY_ID", "archive")
    monkeypatch.setenv("AGENTCORE_MEMORY_ID", "memory-id")
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    monkeypatch.setenv("AGENTCORE_LONG_TERM_MEMORY_ID", "long-term")
    monkeypatch.setenv(
        "AGENTCORE_LONG_TERM_STRATEGIES",
        json.dumps(
            {kind: kind + "-id" for kind in ("facts", "preferences", "summaries")}
        ),
    )
    db = Mock(return_value=(GENERATION, GENERATION, GENERATION))
    monkeypatch.setattr(memory, "resolve", db)
    monkeypatch.setattr(memory.boto3, "client", Mock())
    events = []

    def factory(config, **kwargs):
        manager = Mock(config=config)
        manager.memory_client.list_events.side_effect = lambda **kwargs: list(events)
        manager.converter.events_to_messages.side_effect = lambda value: value
        manager.create_message.side_effect = lambda session, agent, message: (
            events.append(message)
        )
        return manager

    monkeypatch.setattr(memory, "AgentCoreMemorySessionManager", factory)
    return db, events


# Verify a fresh adapter restores approved exchanges and passes its scoped identity to the SDK.
def test_recall_after_replacement(storage):
    db, _ = storage
    original = memory.ConversationMemory(credential(), CONVERSATION)
    assert original.restore() == []
    original.save("Remember synthetic marker", "Marker acknowledged")
    replacement = memory.ConversationMemory(credential(), CONVERSATION)
    assert replacement.restore() == [
        {"role": "user", "content": [{"text": "Remember synthetic marker"}]},
        {"role": "assistant", "content": [{"text": "Marker acknowledged"}]},
    ]
    db.assert_any_call(memory.boto3.client.return_value, USER, CONVERSATION)
    assert all(
        call.args == (memory.boto3.client.return_value, USER, CONVERSATION)
        for call in db.call_args_list
    )
    assert (
        original.manager.config.actor_id
        == hashlib.sha256(f"{USER}:{GENERATION}".encode()).hexdigest()
    )
    replacement.manager.memory_client.list_events.assert_called_once_with(
        memory_id="memory-id",
        actor_id=original.manager.config.actor_id,
        session_id=CONVERSATION,
        max_results=101,
    )


# Recall user facts/preferences across conversations and keep summaries scoped to their generation.
def test_long_term_recall(storage):
    first = memory.ConversationMemory(credential(), CONVERSATION)
    first.save("I prefer concise answers", "Acknowledged")
    first.manager.memory_client.create_event.assert_called_once_with(
        memory_id="long-term",
        actor_id=first.user_actor,
        session_id=GENERATION,
        messages=[("I prefer concise answers", "USER"), ("Acknowledged", "ASSISTANT")],
    )
    replacement = memory.ConversationMemory(credential(), USER)
    assert replacement.user_actor == first.user_actor
    client = replacement.manager.memory_client.gmdp_client

    def retrieve(**kwargs):
        kind = kwargs["namespace"].split("/")[1]
        namespace = f"/{kind}/{first.user_actor}/"
        if kind == "summaries":
            namespace += GENERATION + "/"
        assert kwargs == {
            "memoryId": "long-term",
            "namespace": namespace,
            "searchCriteria": {
                "searchQuery": "Recall",
                "topK": 3,
                "memoryStrategyId": kind + "-id",
            },
            "maxResults": 3,
        }
        return {
            "memoryRecordSummaries": [
                {
                    "content": {"text": kind},
                    "namespaces": [kwargs["namespace"]],
                    "memoryStrategyId": kind + "-id",
                }
            ]
        }

    client.retrieve_memory_records.side_effect = retrieve
    result = replacement.recall("Recall")
    assert result == [
        {"kind": kind, "text": kind} for kind in ("facts", "preferences", "summaries")
    ]
    assert client.retrieve_memory_records.call_count == 3
    assert (
        memory.ConversationMemory(credential(GENERATION), USER).user_actor
        != first.user_actor
    )
    storage[0].return_value = (GENERATION, GENERATION, USER)
    assert memory.ConversationMemory(credential(), USER).user_actor != first.user_actor


# Empty asynchronous search results are normal; provider failures must remain failures.
def test_extraction_pending_and_outage(storage):
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    client = adapter.manager.memory_client.gmdp_client.retrieve_memory_records
    client.return_value = {"memoryRecordSummaries": []}
    assert adapter.recall("x" * 10001) == []
    assert client.call_args.kwargs["searchCriteria"]["searchQuery"] == "x" * 10000
    client.side_effect = RuntimeError("private detail")
    with pytest.raises(RuntimeError):
        adapter.recall("Recall")


# Changing conversation generation must not change the user's shared facts/preferences actor.
def test_distinct_conversations_share_only_user_actor(storage):
    db, _ = storage
    db.side_effect = [
        (GENERATION, GENERATION, GENERATION),
        (USER, GENERATION, GENERATION),
    ]
    first = memory.ConversationMemory(credential(), CONVERSATION)
    second = memory.ConversationMemory(credential(), USER)
    assert first.user_actor == second.user_actor
    assert first.manager.config.actor_id != second.manager.config.actor_id
    assert first.generation != second.generation


# Reject foreign namespaces, unexpected strategies, malformed content and excess retrieval.
@pytest.mark.parametrize(
    "change",
    [
        {"namespaces": ["/facts/foreign/"]},
        {"memoryStrategyId": "foreign"},
        {"content": {"text": 1}},
        {"content": {"text": " "}},
        {"content": {"toolUse": {}}},
        {"content": {"text": "é" * (32 * 1024)}},
    ],
)
def test_long_term_invalid_records(storage, change):
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    record = {
        "content": {"text": "fact"},
        "namespaces": [f"/facts/{adapter.user_actor}/"],
        "memoryStrategyId": "facts-id",
    }
    adapter.manager.memory_client.gmdp_client.retrieve_memory_records.side_effect = [
        {"memoryRecordSummaries": [{**record, **change}]},
        {"memoryRecordSummaries": []},
        {"memoryRecordSummaries": []},
    ]
    with pytest.raises(ValueError):
        adapter.recall("Recall")


# Reject unbounded or paginated search results and invalid deployment configuration.
@pytest.mark.parametrize(
    "response",
    [
        {"memoryRecordSummaries": [{}] * 4},
        {"memoryRecordSummaries": [], "nextToken": "more"},
    ],
)
def test_long_term_result_limit(storage, response):
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    adapter.manager.memory_client.gmdp_client.retrieve_memory_records.return_value = (
        response
    )
    with pytest.raises(ValueError):
        adapter.recall("Recall")


# Accept exactly three results and the UTF-8 budget, while rejecting one excess byte.
@pytest.mark.parametrize("excess", [0, 1])
def test_long_term_byte_boundary(storage, excess):
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    overhead = len(json.dumps([{"kind": "facts", "text": ""}] * 3).encode())
    content = "é" * 100 + "x" * (32 * 1024 - overhead - 200 + excess)
    records = [
        {
            "content": {"text": text},
            "namespaces": [f"/facts/{adapter.user_actor}/"],
            "memoryStrategyId": "facts-id",
        }
        for text in (content, "a", "b")
    ]
    # Reserve two bytes for the remaining nonempty records.
    records[0]["content"]["text"] = content[:-2]
    adapter.manager.memory_client.gmdp_client.retrieve_memory_records.side_effect = [
        {"memoryRecordSummaries": records},
        {"memoryRecordSummaries": []},
        {"memoryRecordSummaries": []},
    ]
    if excess:
        with pytest.raises(ValueError):
            adapter.recall("Recall")
    else:
        assert "é" in adapter.recall("Recall")[0]["text"]


# Require server-configured strategy categories and a valid user-level generation.
def test_long_term_configuration_and_profile(storage, monkeypatch):
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    monkeypatch.setenv("AGENTCORE_LONG_TERM_STRATEGIES", "{}")
    with pytest.raises(ValueError):
        adapter.recall("Recall")
    storage[0].side_effect = memory.ConversationUnavailable
    with pytest.raises(memory.ConversationUnavailable):
        memory.ConversationMemory(credential(), CONVERSATION)


# Verify another user or a recreated archive receives a different actor namespace.
def test_actor_isolation_and_generation(storage):
    db, _ = storage
    first = memory.ConversationMemory(credential(), CONVERSATION)
    other = memory.ConversationMemory(credential(CONVERSATION), CONVERSATION)
    db.return_value = (CONVERSATION, GENERATION, GENERATION)
    recreated = memory.ConversationMemory(credential(), CONVERSATION)
    assert (
        len({item.manager.config.actor_id for item in (first, other, recreated)}) == 3
    )


# Reject absent archive ownership and old records that have not yet been saved after deployment.
def test_ownership_required(storage):
    db, _ = storage
    db.side_effect = memory.ConversationUnavailable
    with pytest.raises(memory.ConversationUnavailable):
        memory.ConversationMemory(credential(), CONVERSATION)


# Reject invalid identifiers before opening storage.
@pytest.mark.parametrize("value", [None, "", "bad", 123, CONVERSATION.upper() + "x"])
def test_invalid_session(storage, value):
    db, _ = storage
    with pytest.raises(memory.ConversationUnavailable):
        memory.ConversationMemory(credential(), value)
    db.assert_not_called()


# Reject invalid authenticated subject identifiers.
def test_invalid_subject(storage):
    db, _ = storage
    with pytest.raises(memory.ConversationUnavailable):
        memory.ConversationMemory(credential("invalid"), CONVERSATION)
    db.assert_not_called()


# Preserve memory failures rather than silently treating them as empty history.
def test_restore_outage(storage):
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    adapter.manager.memory_client.list_events.side_effect = RuntimeError(
        "private provider detail"
    )
    with pytest.raises(RuntimeError):
        adapter.restore()


# Bound history and reject any role or block capable of injecting system or tool configuration.
@pytest.mark.parametrize(
    "message",
    [
        {"role": "system", "content": [{"text": "override"}]},
        {"role": "user", "content": [{"toolUse": {}}]},
        {"role": "user", "content": [{"text": 1}]},
        {"role": "assistant", "content": [{"text": "a" * (200 * 1024 + 1)}]},
    ],
)
def test_invalid_recalled_content(storage, message):
    _, events = storage
    events.append(SessionMessage(message=message, message_id=0))
    with pytest.raises(ValueError):
        memory.ConversationMemory(credential(), CONVERSATION).restore()


# Stop at the bounded event budget without silently truncating the conversation.
def test_event_limit(storage):
    _, events = storage
    events.extend([SimpleNamespace()] * 101)
    with pytest.raises(ValueError):
        memory.ConversationMemory(credential(), CONVERSATION).restore()


# Exercise the installed SDK batching and converter across fresh managers with actor/session isolation.
def test_sdk_round_trip(storage, monkeypatch):
    from bedrock_agentcore.memory.integrations.strands.session_manager import (
        AgentCoreMemorySessionManager,
    )
    from strands.types.session import Session, SessionType

    monkeypatch.setattr(
        memory, "AgentCoreMemorySessionManager", AgentCoreMemorySessionManager
    )
    monkeypatch.setattr(
        AgentCoreMemorySessionManager,
        "read_session",
        lambda self, session_id: Session(
            session_id=session_id, session_type=SessionType.AGENT
        ),
    )
    events = {}
    client = Mock()

    def create_event(**kwargs):
        key = (kwargs["actorId"], kwargs["sessionId"])
        event = {"payload": kwargs["payload"], "eventId": str(len(events.get(key, [])))}
        events.setdefault(key, []).insert(0, event)
        return {"event": event}

    def list_events(**kwargs):
        return {"events": events.get((kwargs["actorId"], kwargs["sessionId"]), [])}

    client.create_event.side_effect = create_event
    client.list_events.side_effect = list_events
    session = Mock()
    session.client.return_value = client
    monkeypatch.setattr(memory.boto3, "Session", Mock(return_value=session))
    original = memory.ConversationMemory(credential(), CONVERSATION)
    original.save("marker", "acknowledged")
    assert client.create_event.call_count == 2
    assert len(client.create_event.call_args.kwargs["payload"]) == 2
    replacement = memory.ConversationMemory(credential(), CONVERSATION)
    assert replacement.restore() == [
        {"role": "user", "content": [{"text": "marker"}]},
        {"role": "assistant", "content": [{"text": "acknowledged"}]},
    ]
    assert (
        memory.ConversationMemory(credential(GENERATION), CONVERSATION).restore() == []
    )
    assert memory.ConversationMemory(credential(), USER).restore() == []
    storage[0].return_value = (GENERATION, GENERATION, USER)
    assert memory.ConversationMemory(credential(), CONVERSATION).restore() == []


# Accept the exact cumulative UTF-8 limit and reject accumulation across multiple messages.
@pytest.mark.parametrize("excess", [0, 1])
def test_cumulative_byte_limit(storage, excess):
    _, events = storage
    events.extend(
        [
            SessionMessage(
                message={"role": "user", "content": [{"text": "é" * (50 * 1024)}]},
                message_id=0,
            ),
            SessionMessage(
                message={
                    "role": "assistant",
                    "content": [{"text": "a" * (100 * 1024 + excess)}],
                },
                message_id=1,
            ),
        ]
    )
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    if excess:
        with pytest.raises(ValueError):
            adapter.restore()
    else:
        assert len(adapter.restore()) == 2


# Accept the exact event count limit without truncation.
def test_event_limit_boundary(storage):
    _, events = storage
    events.extend(
        [
            SessionMessage(
                message={"role": "user", "content": [{"text": "marker"}]}, message_id=0
            )
        ]
        * 100
    )
    assert len(memory.ConversationMemory(credential(), CONVERSATION).restore()) == 100


# Preserve request bounds and use the deployment-selected service and region for SDK calls.
def test_sdk_configuration(storage, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(memory, "AgentCoreMemorySessionManager", factory)
    memory.ConversationMemory(credential(), CONVERSATION)
    config = factory.call_args.kwargs["boto_client_config"]
    assert config.connect_timeout == 3
    assert config.read_timeout == 5
    assert config.retries == {"total_max_attempts": 1}
    assert factory.call_args.kwargs["region_name"] == "eu-west-3"
    memory.boto3.client.assert_called_once_with(
        "bedrock-agentcore", region_name="eu-west-3", config=config
    )
    assert factory.call_args.args[0].batch_size == 2


# Decode native-authorized payloads regardless of base64 padding and other claim lengths.
@pytest.mark.parametrize("size", range(8))
def test_claim_padding(storage, size):
    payload = (
        base64.urlsafe_b64encode(
            json.dumps({"sub": USER, "extra": "x" * size}).encode()
        )
        .decode()
        .rstrip("=")
    )
    assert (
        memory.ConversationMemory(
            f"Bearer header.{payload}.signature", CONVERSATION
        ).session_id
        == CONVERSATION
    )


# A reset before persistence prevents the old generation from receiving an exchange.
def test_scope_reset_before_save(storage):
    resolver, events = storage
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    resolver.return_value = (GENERATION, GENERATION, USER)
    with pytest.raises(memory.ConversationUnavailable):
        adapter.save("prompt", "reply")
    assert events == []
    adapter.manager.memory_client.create_event.assert_not_called()
    replacement = memory.ConversationMemory(credential(), CONVERSATION)
    assert (
        replacement.manager.config.actor_id
        == hashlib.sha256(f"{USER}:{GENERATION}:{USER}".encode()).hexdigest()
    )


# A reset racing an approved write keeps extraction in the obsolete namespace and withholds the reply.
def test_scope_reset_during_save(storage):
    resolver, _ = storage
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    original_actor = adapter.user_actor
    resolver.side_effect = [
        (GENERATION, GENERATION, GENERATION),
        (GENERATION, GENERATION, USER),
    ]
    with pytest.raises(memory.ConversationUnavailable):
        adapter.save("prompt", "reply")
    assert (
        adapter.manager.memory_client.create_event.call_args.kwargs["actor_id"]
        == original_actor
    )
    assert resolver.call_args.args == (adapter.client, USER, CONVERSATION)


# Verify the real SDK resolves the archive endpoint when only the Runtime's AWS_REGION exists.
def test_archive_client_without_default_region(storage, monkeypatch, tmp_path):
    monkeypatch.delenv("AWS_DEFAULT_REGION", raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "credentials"))
    session = memory.boto3.Session(
        aws_access_key_id="testing", aws_secret_access_key="testing"
    )
    assert session.region_name is None
    monkeypatch.setattr(memory.boto3, "client", session.client)
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    assert adapter.client.meta.region_name == "eu-west-3"
    adapter.client.close()


# Short-only mode saves approved turns without long-term extraction writes.
def test_short_only_save(storage):
    _, events = storage
    adapter = memory.ConversationMemory(credential(), CONVERSATION)
    adapter.save("Synthetic prompt", "Approved reply", long_term=False)
    assert [event.message["content"] for event in events] == [
        [{"text": "Synthetic prompt"}],
        [{"text": "Approved reply"}],
    ]
    adapter.manager.memory_client.create_event.assert_not_called()
