"""Public activity boundary checks.

Purpose:
    Verify request-local stage metadata and lifecycle cleanup without model content.

Responsibilities:
    - Reject unknown public enums and bound event counts.
    - Preserve nested IDs and fixed failure outcomes through stage exceptions.
"""

import asyncio
from unittest.mock import Mock

import pytest

import activity
from protected_tools import ToolDeniedError, ToolSafetyError, ToolTimeoutError
from safety import Decision


# Reject metadata that could carry arbitrary model-generated names or values.
@pytest.mark.parametrize(
    "metadata",
    [
        {"kind": "private"},
        {"kind": "model", "agent": "private"},
        {"kind": "tool", "tool": "private"},
    ],
)
def test_metadata_allowlists(metadata):
    sink = Mock()
    with pytest.raises(ValueError):
        activity.Timeline(sink).start(**metadata)
    sink.assert_not_called()


# Correlate nested scopes and finish cancellation without leaking exception messages.
def test_stage_cancellation():
    events = []
    timeline = activity.Timeline(lambda name, value: events.append(value))
    token = activity.current.set(timeline)
    try:
        with (
            pytest.raises(asyncio.CancelledError),
            activity.stage("generation"),
            activity.stage("model", agent="orchestrator"),
        ):
            raise asyncio.CancelledError("Private detail")
    finally:
        activity.current.reset(token)
    assert events[1]["parentId"] == events[0]["id"]
    assert [item["state"] for item in events] == [
        "running",
        "running",
        "cancelled",
        "cancelled",
    ]
    assert "Private" not in str(events)
    assert activity.parent.get() is None


# Retain a blocked safety verdict as a fixed outcome without exposing checked content.
def test_checked_block_and_failure():
    events = []
    timeline = activity.Timeline(lambda name, value: events.append(value))
    token = activity.current.set(timeline)
    try:
        assert (
            activity.checked(
                lambda *_: Decision.BLOCKED, "Private text", "OUTPUT", "safety_output"
            )
            == Decision.BLOCKED
        )
        with pytest.raises(RuntimeError):
            activity.checked(
                Mock(side_effect=RuntimeError("Private")),
                "Private",
                "OUTPUT",
                "safety_output",
            )
    finally:
        activity.current.reset(token)
    assert events[1]["state"] == "blocked"
    assert events[-1]["state"] == "failed"
    assert "Private" not in str(events)


# Bound request-local history and reject invalid terminal states.
def test_activity_limits():
    timeline = activity.Timeline(Mock())
    for _ in range(1000):
        timeline.start("model")
    with pytest.raises(ValueError, match="limit"):
        timeline.start("model")
    with pytest.raises(ValueError, match="state"):
        timeline.finish("a1", "private")


# Translate only exception types into fixed public outcomes.
@pytest.mark.parametrize(
    "error,state",
    [
        (ToolDeniedError(), "denied"),
        (ToolSafetyError(), "blocked"),
        (ToolTimeoutError(), "timed_out"),
        (TimeoutError(), "timed_out"),
        (ValueError(), "failed"),
    ],
)
def test_failure_states(error, state):
    assert activity.outcome(error) == state


# Lifecycle metadata starts at zero and terminal durations use bounded milliseconds.
@pytest.mark.parametrize(
    "elapsed,expected", [(1.0, 1000), (-1.0, 0), (4000.0, 3600000)]
)
def test_timeline_metadata_and_durations(monkeypatch, elapsed, expected):
    now = [100.0]
    monkeypatch.setattr(activity.time, "monotonic", lambda: now[0])
    events = []
    timeline = activity.Timeline(lambda name, value: events.append((name, value)))
    identifier = timeline.start("generation", agent="orchestrator")
    assert identifier == "a1"
    assert events == [
        (
            "status",
            {
                "id": "a1",
                "kind": "generation",
                "state": "running",
                "elapsedMs": 0,
                "agent": "orchestrator",
            },
        )
    ]
    now[0] = 100.0 + elapsed
    timeline.finish(identifier)
    assert events[-1][1] == {
        **events[0][1],
        "state": "succeeded",
        "elapsedMs": expected,
    }
    timeline.finish(identifier, "failed")
    assert len(events) == 2
    second = timeline.start("model", agent="research", parent_id=identifier)
    assert second == "a2"
    timeline.close("cancelled")
    assert events[-1][1]["state"] == "cancelled"
    assert events[-1][1]["parentId"] == identifier
    with pytest.raises(ValueError):
        timeline.finish(second, "running")


# Service outages and exceptional checks finish safety as failed or timed out, never successful.
def test_safety_service_outcomes():
    events = []
    token = activity.current.set(
        activity.Timeline(lambda name, value: events.append(value))
    )
    try:
        assert (
            activity.checked(
                lambda *_: Decision.SERVICE_ERROR,
                "Synthetic",
                "OUTPUT",
                "safety_output",
            )
            == Decision.SERVICE_ERROR
        )
        with pytest.raises(TimeoutError):
            activity.checked(
                Mock(side_effect=TimeoutError()), "Synthetic", "OUTPUT", "safety_output"
            )
    finally:
        activity.current.reset(token)
    assert [item["state"] for item in events] == [
        "running",
        "failed",
        "running",
        "timed_out",
    ]


# SDK timeout and access-denial types map to the fixed public states.
def test_provider_error_outcomes():
    from botocore.exceptions import ConnectTimeoutError, ReadTimeoutError

    from archive_scope import ConversationUnavailable

    assert (
        activity.outcome(ConnectTimeoutError(endpoint_url="https://synthetic.invalid"))
        == "timed_out"
    )
    assert (
        activity.outcome(ReadTimeoutError(endpoint_url="https://synthetic.invalid"))
        == "timed_out"
    )
    assert activity.outcome(ConversationUnavailable()) == "denied"


# Real hook failures preserve each model and tool outcome and its role attribution.
@pytest.mark.parametrize(
    "failure,state",
    [(None, "succeeded"), (ValueError(), "failed"), (ToolTimeoutError(), "timed_out")],
)
def test_hook_activity_outcomes(monkeypatch, failure, state):
    from types import SimpleNamespace

    import orchestration

    monkeypatch.setattr(orchestration.telemetry, "tool", Mock())
    invocation = Mock(
        recorded=Mock(return_value=failure), protected=SimpleNamespace(denials=0)
    )
    events = []
    token = activity.current.set(
        activity.Timeline(lambda name, value: events.append(value))
    )
    try:
        root = activity.start("generation", agent="orchestrator")
        parent_token = activity.parent.set(root)
        hook = orchestration.ToolMonitor(invocation, "research")
        hook.before_model(None)
        hook.after_model(SimpleNamespace(exception=failure))
        event = SimpleNamespace(
            tool_use={"toolUseId": "synthetic", "name": "read_document"},
            cancel_message=None,
            result={"status": "error" if failure else "success"},
            duration=0,
        )
        hook.before_tool(event)
        hook.after_tool(event)
        assert activity.parent.get() == root
        hook.after_tool(event)
        assert activity.parent.get() == root
        activity.parent.reset(parent_token)
    finally:
        activity.current.reset(token)
    completed = [
        item
        for item in events
        if item["kind"] in {"model", "tool"} and item["state"] != "running"
    ]
    assert len(completed) == 2
    assert all(
        item["state"] == state and item["agent"] == "research" for item in completed
    )
