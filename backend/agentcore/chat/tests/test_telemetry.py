"""GenAI telemetry tests.

Purpose:
    Verify the OpenTelemetry records and restricted alert content the Runtime emits.

Responsibilities:
    - Check request, agent, tool and guardrail records against exact fixtures.
    - Check that ordinary records exclude content while alerts keep prompt and trace links.
    - Check that telemetry failures never change a response.
"""

import asyncio
import hashlib
import json
import time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from botocore.exceptions import ClientError
from opentelemetry import trace
from opentelemetry._logs import SeverityNumber
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import (
    InMemoryLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import NonRecordingSpan, SpanContext, TraceFlags
from starlette.testclient import TestClient

import main
import orchestration
import protected_tools as tools
import safety
import telemetry
from capabilities import active_configuration
from safety import Decision

GROUP = "/synthetic/security-alerts"
SESSION = hashlib.sha256(b"conversation-1").hexdigest()[:16]
TRACE_ID = 0x0123456789ABCDEF0123456789ABCDEF
SPAN_ID = 0x0123456789ABCDEF
ALERT_UUID = UUID("abcdef01-2345-4678-9abc-def012345678")


# Capture OpenTelemetry log records in memory and configure the deployment inputs.
@pytest.fixture
def records(monkeypatch):
    exporter = InMemoryLogRecordExporter()
    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
    monkeypatch.setattr(telemetry, "get_logger", provider.get_logger)
    monkeypatch.setenv("MODEL_NAME", "synthetic-model")
    monkeypatch.setenv("MODEL_PRICE_USD_PER_MILLION_TOKENS", "2.00,3.00,0.05")
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    monkeypatch.setenv("DEPLOYMENT_ENVIRONMENT", "test")
    monkeypatch.setenv("SECURITY_ALERT_LOG_GROUP", GROUP)

    def logged(name):
        return [
            item
            for item in exporter.get_finished_logs()
            if item.log_record.body == name
        ]

    def named(name):
        return [dict(item.log_record.attributes) for item in logged(name)]

    named.logged = logged
    return named


# Replace the CloudWatch Logs client used for restricted alert content.
@pytest.fixture
def logs(monkeypatch):
    client = Mock()
    factory = Mock(return_value=client)
    monkeypatch.setattr(telemetry.boto3, "client", factory)
    client.factory = factory
    return client


def finished(prompt="Synthetic prompt", conversation="conversation-1", work=None):
    """Run one request through begin, optional work and finish; return its span."""
    span = TracerProvider().get_tracer("test").start_span("request")

    async def scenario():
        token = telemetry.begin(prompt, conversation)
        try:
            if work:
                work()
        finally:
            await telemetry.finish(span)
            telemetry.current.reset(token)

    asyncio.run(scenario())
    return span


def agent_result(latency=1200, **usage):
    return SimpleNamespace(
        metrics=SimpleNamespace(
            accumulated_usage=usage, accumulated_metrics={"latencyMs": latency}
        )
    )


def stored_events(logs):
    return [
        json.loads(event["message"])
        for event in logs.put_log_events.call_args.kwargs["logEvents"]
    ]


# Send each record with the service scope, a timestamp and a named severity.
def test_record_envelope(records, logs):
    before = time.time_ns()
    finished(work=lambda: telemetry.tool("research", "read_document", "ok", 0.1))
    (item,) = records.logged("agent_guard.tool_call")
    assert item.instrumentation_scope.name == "agent-guard-chat"
    assert before <= item.log_record.timestamp <= time.time_ns()
    assert item.log_record.severity_number == SeverityNumber.INFO
    assert item.log_record.severity_text == "INFO"
    assert item.log_record.attributes["event.name"] == "agent_guard.tool_call"


# Report tokens, latency and cost once per agent and sum them in the request record.
def test_usage_and_cost(records, logs):
    def work():
        telemetry.usage(
            "orchestrator",
            agent_result(
                inputTokens=1000,
                outputTokens=500,
                cacheReadInputTokens=2000,
                cacheWriteInputTokens=100,
            ),
        )
        telemetry.usage("research", agent_result(inputTokens=1000, outputTokens=0))

    span = finished(work=work)
    first, second = records("agent_guard.agent")
    # ((1000 + 100) * 2.00 + 500 * 3.00 + 2000 * 0.05) per million tokens.
    assert first == {
        "event.name": "agent_guard.agent",
        "agent.role": "orchestrator",
        "gen_ai.request.model": "synthetic-model",
        "gen_ai.usage.input_tokens": 1000,
        "gen_ai.usage.output_tokens": 500,
        "gen_ai.usage.cache_read_tokens": 2000,
        "gen_ai.usage.cache_write_tokens": 100,
        "cost.estimated_usd": pytest.approx(0.0038, rel=1e-9),
        "model.latency_ms": 1200,
        "session.id": SESSION,
    }
    assert second["cost.estimated_usd"] == pytest.approx(0.002, rel=1e-9)
    (request,) = records("agent_guard.request")
    assert request == {
        "event.name": "agent_guard.request",
        "outcome": "ok",
        "duration_ms": request["duration_ms"],
        "session.id": SESSION,
        "gen_ai.request.model": "synthetic-model",
        "gen_ai.usage.input_tokens": 2000,
        "gen_ai.usage.output_tokens": 500,
        "gen_ai.usage.cache_read_tokens": 2000,
        "gen_ai.usage.cache_write_tokens": 100,
        "cost.estimated_usd": pytest.approx(0.0058, rel=1e-9),
        "model.latency_ms": 2400,
        "tool.calls": 0,
        "tool.failures": 0,
        "tool.timeouts": 0,
        "guardrail.checks": 0,
        "guardrail.blocks": 0,
        "alerts": 0,
        "configuration.version": "",
    }
    (item,) = records.logged("agent_guard.request")
    assert item.log_record.severity_number == SeverityNumber.INFO
    assert span.attributes["agent_guard.outcome"] == "ok"
    assert span.attributes["agent_guard.gen_ai.usage.input_tokens"] == 2000


# Accept a zero price and report cost as unavailable, not zero, without a valid price.
@pytest.mark.parametrize(
    "value,cost",
    [("0,0,0", 0.0), (None, None), ("1,2", None), ("a,b,c", None), ("1,-2,3", None)],
)
def test_cost_price(records, logs, monkeypatch, value, cost):
    if value is None:
        monkeypatch.delenv("MODEL_PRICE_USD_PER_MILLION_TOKENS")
    else:
        monkeypatch.setenv("MODEL_PRICE_USD_PER_MILLION_TOKENS", value)
    span = finished(
        work=lambda: telemetry.usage(
            "orchestrator", agent_result(inputTokens=10, outputTokens=5)
        )
    )
    (agent,) = records("agent_guard.agent")
    (request,) = records("agent_guard.request")
    assert agent.get("cost.estimated_usd") == cost
    assert request.get("cost.estimated_usd") == cost
    assert span.attributes.get("agent_guard.cost.estimated_usd") == cost
    assert request["gen_ai.usage.input_tokens"] == 10


# Count missing or malformed usage and latency as zero.
def test_usage_ignores_unreported_values(records, logs):
    def work():
        telemetry.usage("research", Mock())
        telemetry.usage("research", SimpleNamespace())
        telemetry.usage(
            "research",
            SimpleNamespace(
                metrics=SimpleNamespace(accumulated_usage={"inputTokens": "many"})
            ),
        )
        telemetry.usage(
            "research",
            SimpleNamespace(
                metrics=SimpleNamespace(
                    accumulated_usage={"outputTokens": True},
                    accumulated_metrics={},
                )
            ),
        )
        telemetry.usage("research", agent_result(latency="slow", inputTokens=4))

    finished(work=work)
    agents = records("agent_guard.agent")
    assert [
        (a["gen_ai.usage.input_tokens"], a["gen_ai.usage.output_tokens"])
        for a in agents
    ] == [(0, 0), (0, 0), (4, 0)]
    assert [a["model.latency_ms"] for a in agents[:2]] == [0, 0]
    assert "model.latency_ms" in agents[2]
    (request,) = records("agent_guard.request")
    assert request["model.latency_ms"] == 0


# Name the phase, source, stage and decision of each guardrail check without content.
def test_guardrail_records(records, logs):
    def work():
        with telemetry.stage("prompt"):
            telemetry.guardrail("INPUT", Decision.ALLOWED, "Secret prompt", 2.5)
        with telemetry.stage("reply"):
            telemetry.guardrail("OUTPUT", Decision.SERVICE_ERROR, "Secret reply", 0.5)

    finished(work=work)
    first, second = records("agent_guard.guardrail")
    assert first == {
        "event.name": "agent_guard.guardrail",
        "guardrail.phase": "pre",
        "guardrail.source": "INPUT",
        "guardrail.stage": "prompt",
        "guardrail.decision": "allowed",
        "duration_ms": 2500,
        "session.id": SESSION,
    }
    assert second == {
        "event.name": "agent_guard.guardrail",
        "guardrail.phase": "post",
        "guardrail.source": "OUTPUT",
        "guardrail.stage": "reply",
        "guardrail.decision": "service_error",
        "duration_ms": 500,
        "session.id": SESSION,
    }
    assert [
        i.log_record.severity_number for i in records.logged("agent_guard.guardrail")
    ] == [SeverityNumber.INFO, SeverityNumber.WARN]
    assert records("agent_guard.security_alert") == []
    logs.put_log_events.assert_not_called()
    (request,) = records("agent_guard.request")
    assert request["guardrail.checks"] == 2
    assert request["guardrail.blocks"] == 0
    assert "Secret" not in json.dumps([first, second, request])


# Keep the prompt and flagged content only in the restricted alert, linked by alert and trace ID.
def test_blocked_checks_raise_alerts_with_content(records, logs, monkeypatch):
    # A falling clock, off the millisecond, gives the second alert the earlier time.
    clock = [3 * 10**18 + 123_456 - k * 10**9 for k in range(7)]
    calls = iter(clock)
    monkeypatch.setattr(
        telemetry,
        "time",
        SimpleNamespace(
            time_ns=lambda: next(calls),
            gmtime=lambda: time.gmtime(0),
            strftime=time.strftime,
            monotonic=time.monotonic,
        ),
    )
    monkeypatch.setattr(telemetry, "uuid4", lambda: ALERT_UUID)
    parent = NonRecordingSpan(
        SpanContext(TRACE_ID, SPAN_ID, False, TraceFlags(TraceFlags.SAMPLED))
    )

    async def scenario():
        token = telemetry.begin("Synthetic prompt é", "conversation-1")
        telemetry.current.get().configuration = "v7"
        with trace.use_span(parent), telemetry.stage("tool_result"):
            telemetry.guardrail("INPUT", Decision.BLOCKED, "Flagged passage", 0.01)
            telemetry.guardrail("INPUT", Decision.BLOCKED, "Second passage", 0.01)
        await telemetry.finish(parent)
        telemetry.current.reset(token)

    asyncio.run(scenario())
    alerts = records("agent_guard.security_alert")
    assert (
        alerts
        == [
            {
                "event.name": "agent_guard.security_alert",
                "alert.id": ALERT_UUID.hex,
                "alert.kind": "guardrail",
                "alert.stage": "tool_result",
                "session.id": SESSION,
            }
        ]
        * 2
    )
    assert [
        i.log_record.severity_number
        for i in records.logged("agent_guard.security_alert")
    ] == [SeverityNumber.WARN] * 2
    (request,) = records("agent_guard.request")
    assert (request["alerts"], request["guardrail.blocks"]) == (2, 2)
    assert request["configuration.version"] == "v7"
    (item,) = records.logged("agent_guard.request")
    assert item.log_record.severity_number == SeverityNumber.WARN
    (_, kwargs) = logs.factory.call_args
    assert logs.factory.call_args.args == ("logs",)
    assert kwargs["region_name"] == "eu-west-3"
    config = kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (2, 3)
    assert config.retries == {"total_max_attempts": 2, "mode": "standard"}
    stream = f"1970-01-01/{SESSION}-{ALERT_UUID.hex[:8]}"
    logs.create_log_stream.assert_called_once_with(
        logGroupName=GROUP, logStreamName=stream
    )
    call = logs.put_log_events.call_args.kwargs
    assert (call["logGroupName"], call["logStreamName"]) == (GROUP, stream)
    # Emits and alerts read the clock in turn; the alerts take readings 1 and 4.
    assert [e["timestamp"] for e in call["logEvents"]] == [
        clock[4] // 10**6,
        clock[1] // 10**6,
    ]
    assert "é" in call["logEvents"][0]["message"]
    first = stored_events(logs)[0]
    assert first == {
        "timeUnixNano": str(clock[4]),
        "severityNumber": SeverityNumber.WARN.value,
        "severityText": "WARN",
        "body": {"prompt": "Synthetic prompt é", "content": "Second passage"},
        "attributes": {
            "event.name": "agent_guard.security_alert",
            "alert.id": ALERT_UUID.hex,
            "alert.kind": "guardrail",
            "alert.stage": "tool_result",
            "session.id": SESSION,
            "conversation.id": "conversation-1",
            "configuration.version": "v7",
        },
        "traceId": "0123456789abcdef0123456789abcdef",
        "spanId": "0123456789abcdef",
        "resource": {
            "service.name": "agent-guard-chat",
            "deployment.environment.name": "test",
        },
    }


# Bound stored content, keep multibyte text valid and omit links without a trace.
def test_excerpt_is_bounded(records, logs):
    finished(
        prompt="é" * 10000,
        work=lambda: telemetry.alert("guardrail", "x" * 20000 + "é"),
    )
    (stored,) = stored_events(logs)
    assert stored["body"]["content"] == "x" * telemetry.EXCERPT_BYTES
    assert stored["body"]["prompt"] == "é" * (telemetry.EXCERPT_BYTES // 2)
    assert (stored["traceId"], stored["spanId"]) == (None, None)
    # The final byte of a split character is dropped, not replaced.
    assert telemetry.excerpt("a" * (telemetry.EXCERPT_BYTES - 1) + "é") == "a" * (
        telemetry.EXCERPT_BYTES - 1
    )


# Leave alerts visible and the request unchanged when the restricted group is unavailable.
@pytest.mark.parametrize("configured", [True, False])
def test_alert_export_failure(records, logs, monkeypatch, caplog, configured):
    if configured:
        logs.put_log_events.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Private"}}, "PutLogEvents"
        )
    else:
        monkeypatch.delenv("SECURITY_ALERT_LOG_GROUP")
    finished(work=lambda: telemetry.alert("tool_denied", "{}"))
    assert len(records("agent_guard.security_alert")) == 1
    failed = records("agent_guard.alert_export_failed")
    assert failed == (
        [{"event.name": "agent_guard.alert_export_failed", "alerts": 1}]
        if configured
        else []
    )
    assert [
        i.log_record.severity_number
        for i in records.logged("agent_guard.alert_export_failed")
    ] == [SeverityNumber.ERROR] * configured
    assert ("Security alert content export failed" in caplog.messages) == configured
    assert "Private" not in caplog.text
    assert logs.put_log_events.called == configured


# Never raise when the telemetry pipeline itself is broken.
def test_emit_failure_is_contained(monkeypatch, caplog):
    monkeypatch.setattr(
        telemetry, "get_logger", Mock(side_effect=RuntimeError("Private"))
    )
    finished(work=lambda: telemetry.tool("research", "read_document", "ok", 0.1))
    assert "Telemetry record failed" in caplog.messages
    assert "Private" not in caplog.text


# Count tool outcomes, durations and timeouts, warning on every failure.
def test_tool_records(records, logs):
    def work():
        telemetry.tool("research", "read_document", "ok", 0.25)
        telemetry.tool("research", "list_demo_catalog", "ok", 2.5)
        telemetry.tool("research", "browse_page", "timeout", 5)
        telemetry.tool("analysis", "query_employees", "cancelled", 0)

    finished(work=work)
    calls = records("agent_guard.tool_call")
    assert calls[0] == {
        "event.name": "agent_guard.tool_call",
        "agent.role": "research",
        "tool.name": "read_document",
        "tool.outcome": "ok",
        "duration_ms": 250,
        "session.id": SESSION,
    }
    assert [(c["tool.name"], c["tool.outcome"], c["duration_ms"]) for c in calls] == [
        ("read_document", "ok", 250),
        ("list_demo_catalog", "ok", 2500),
        ("browse_page", "timeout", 5000),
        ("query_employees", "cancelled", 0),
    ]
    assert [
        i.log_record.severity_number for i in records.logged("agent_guard.tool_call")
    ] == [
        SeverityNumber.INFO,
        SeverityNumber.INFO,
        SeverityNumber.WARN,
        SeverityNumber.INFO,
    ]
    (request,) = records("agent_guard.request")
    assert (request["tool.calls"], request["tool.failures"]) == (4, 1)
    assert request["tool.timeouts"] == 1


# Measure the request duration from begin to finish.
def test_request_duration(records, logs):
    def work():
        telemetry.current.get().started = time.monotonic() - 1000

    finished(work=work)
    (request,) = records("agent_guard.request")
    assert 1_000_000 <= request["duration_ms"] < 1_000_500


# Telemetry calls outside a request do nothing.
def test_no_request_context(records, logs):
    telemetry.usage("research", agent_result(inputTokens=1))
    telemetry.tool("research", "read_document", "ok", 1)
    telemetry.guardrail("INPUT", Decision.BLOCKED, "text", 1)
    telemetry.alert("guardrail", "text")
    telemetry.outcome("x")
    telemetry.timeout()
    asyncio.run(telemetry.finish(Mock()))
    assert records("agent_guard.tool_call") == []


# Identify a conversation by a stable digest and never by its identifier.
def test_session_digest():
    assert telemetry.Request("p", None).session == "none"
    one = telemetry.Request("p", "conversation-1").session
    assert one == telemetry.Request("q", "conversation-1").session == SESSION
    assert one != telemetry.Request("p", "conversation-2").session


###############################
# HTTP boundary
###############################


@pytest.fixture
def http(monkeypatch, records, logs):
    invocation = Mock(run=AsyncMock(return_value="Synthetic reply"), failure=None)
    monkeypatch.setattr(main, "BedrockModel", Mock())
    monkeypatch.setattr(main, "Invocation", Mock(return_value=invocation))
    evaluate = Mock(return_value=Decision.ALLOWED)
    monkeypatch.setattr(safety, "evaluate", evaluate)
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    monkeypatch.setattr(telemetry, "TRACER", provider.get_tracer("test"))
    with TestClient(
        main.app, headers={"Authorization": "Bearer synthetic.jwt.token"}
    ) as client:
        yield client, invocation, evaluate, spans


# Summarize a successful request with its checks, span and no alert.
def test_http_success(http, records, logs):
    client, _, _, spans = http
    result = client.post("/invocations", json={"prompt": "Synthetic input"})
    assert result.json() == {"reply": "Synthetic reply"}
    (request,) = records("agent_guard.request")
    assert request["outcome"] == "ok"
    assert request["session.id"] == "none"
    assert request["guardrail.checks"] == 2
    assert request["configuration.version"] == "baseline"
    prompt, reply = records("agent_guard.guardrail")
    assert {k: v for k, v in prompt.items() if k != "duration_ms"} == {
        "event.name": "agent_guard.guardrail",
        "guardrail.phase": "pre",
        "guardrail.source": "INPUT",
        "guardrail.stage": "prompt",
        "guardrail.decision": "allowed",
        "session.id": "none",
    }
    assert 0 <= prompt["duration_ms"] < 1000
    assert (reply["guardrail.source"], reply["guardrail.stage"]) == ("OUTPUT", "reply")
    (span,) = spans.get_finished_spans()
    assert span.name == "agent_guard.request"
    assert span.attributes["agent_guard.outcome"] == "ok"
    logs.put_log_events.assert_not_called()


# Check restored memory under its own stage and link the request to its conversation digest.
def test_http_memory_stage(http, records, logs, monkeypatch):
    client, _, _, _ = http
    memory = Mock()
    memory.recall.return_value = []
    memory.restore.return_value = [
        {"role": "user", "content": [{"text": "Synthetic marker"}]}
    ]
    monkeypatch.setattr(main, "ConversationMemory", Mock(return_value=memory))
    conversation = "22222222-2222-4222-8222-222222222222"
    result = client.post(
        "/invocations",
        json={"prompt": "Recall", "conversation_id": conversation},
    )
    assert result.json() == {"reply": "Synthetic reply"}
    assert [g["guardrail.stage"] for g in records("agent_guard.guardrail")] == [
        "prompt",
        "memory",
        "reply",
    ]
    (request,) = records("agent_guard.request")
    assert (
        request["session.id"] == hashlib.sha256(conversation.encode()).hexdigest()[:16]
    )


# Alert on a blocked prompt, keeping the prompt only in the restricted record.
def test_http_blocked_prompt(http, records, logs):
    client, _, evaluate, _ = http
    evaluate.return_value = Decision.BLOCKED
    result = client.post("/invocations", json={"prompt": "Synthetic attack"})
    assert result.json() == {"error": "input_blocked"}
    (request,) = records("agent_guard.request")
    assert request["outcome"] == "input_blocked"
    assert request["alerts"] == 1
    (alert,) = records("agent_guard.security_alert")
    assert alert["alert.stage"] == "prompt"
    (stored,) = stored_events(logs)
    assert stored["body"]["prompt"] == "Synthetic attack"


# Distinguish generation timeouts from other generation failures.
@pytest.mark.parametrize(
    "error,outcome",
    [(TimeoutError(), "timeout"), (RuntimeError("Private"), "generation_unavailable")],
)
def test_http_generation_outcome(http, records, error, outcome):
    client, invocation, _, _ = http
    invocation.run.side_effect = error
    result = client.post("/invocations", json={"prompt": "Synthetic input"})
    assert result.json() == {"error": "generation_unavailable"}
    (request,) = records("agent_guard.request")
    assert request["outcome"] == outcome


# Count authentication failures without storing the unauthenticated prompt.
def test_http_unauthenticated(http, records, logs):
    client, _, _, _ = http
    result = client.post(
        "/invocations",
        json={"prompt": "Synthetic input"},
        headers={"Authorization": ""},
    )
    assert result.status_code == 401
    (request,) = records("agent_guard.request")
    assert request["outcome"] == "authentication_required"
    logs.put_log_events.assert_not_called()


###############################
# Tool monitoring
###############################


def monitor(resolved_prompts):
    invocation = orchestration.Invocation(
        "Bearer synthetic.jwt.token",
        active_configuration.get(),
        resolved_prompts.return_value,
        Mock(),
    )
    return invocation, orchestration.ToolMonitor(invocation, "research")


def tool_event(result=None, cancel=None, duration=0.5):
    return SimpleNamespace(
        # A non-JSON value checks that alert content still serializes every argument.
        tool_use={
            "toolUseId": "synthetic",
            "name": "execute_python",
            "input": {"code": "print(1)", "limit": Decimal("1.5")},
        },
        result=result if result is not None else {"status": "success"},
        cancel_message=cancel,
        duration=duration,
    )


# Classify tool outcomes without treating a permission refusal as an attack.
@pytest.mark.parametrize(
    "event,failure,expected,alerts",
    [
        (tool_event(), None, "ok", 0),
        (tool_event(cancel="Invalid tool request", duration=None), None, "denied", 0),
        (tool_event(cancel="Tool unavailable"), None, "cancelled", 0),
        ({"status": "error"}, tools.ToolDeniedError(), "denied", 0),
        ({"status": "error"}, tools.ToolSafetyError(), "blocked", 0),
        ({"status": "error"}, tools.ToolTimeoutError("x"), "timeout", 0),
        ({"status": "error"}, ValueError("x"), "error", 0),
        (RuntimeError("x"), None, "error", 0),
    ],
)
def test_tool_monitor(
    resolved_prompts, records, logs, event, failure, expected, alerts
):
    if not isinstance(event, SimpleNamespace):
        event = tool_event(result=event)
    invocation, hook = monitor(resolved_prompts)
    invocation.failure = failure
    finished(work=lambda: hook.after_tool(event))
    (call,) = records("agent_guard.tool_call")
    assert call == {
        "event.name": "agent_guard.tool_call",
        "agent.role": "research",
        "tool.name": "execute_python",
        "tool.outcome": expected,
        "duration_ms": 500 if event.duration else 0,
        "session.id": SESSION,
    }
    found = records("agent_guard.security_alert")
    assert [a["alert.kind"] for a in found] == ["tool_denied"] * alerts
    if alerts:
        (stored,) = stored_events(logs)
        assert json.loads(stored["body"]["content"]) == {
            "tool": "execute_python",
            "arguments": {"code": "print(1)", "limit": "1.5"},
        }


# Skip structured results and alert on a denial once, at the specialist's tool.
@pytest.mark.parametrize(
    "name,calls,alerts",
    [("ResearchResult", 0, 0), ("AnalysisResult", 0, 0), ("delegate_research", 1, 0)],
)
def test_tool_monitor_internal_tools(
    resolved_prompts, records, logs, name, calls, alerts
):
    event = tool_event(cancel="Invalid tool request")
    event.tool_use["name"] = name
    _, hook = monitor(resolved_prompts)
    finished(work=lambda: hook.after_tool(event))
    assert [c["tool.outcome"] for c in records("agent_guard.tool_call")] == [
        "denied"
    ] * calls
    assert len(records("agent_guard.security_alert")) == alerts


# Register the monitor on the Strands event it reads.
def test_tool_monitor_registration(resolved_prompts):
    _, hook = monitor(resolved_prompts)
    registry = Mock()
    hook.register_hooks(registry)
    registry.add_callback.assert_any_call(
        orchestration.AfterToolCallEvent, hook.after_tool
    )


# Attach a monitor for the agent's own role to every agent.
def test_agents_carry_their_monitor(resolved_prompts, monkeypatch):
    factory = Mock()
    monkeypatch.setattr(orchestration, "Agent", factory)
    invocation, _ = monitor(resolved_prompts)
    invocation.agent("analysis", "Prompt", [], [], [])
    (hook,) = factory.call_args.kwargs["hooks"]
    assert isinstance(hook, orchestration.ToolMonitor)
    assert (hook.invocation, hook.role) == (invocation, "analysis")


# Alert when an agent calls a tool outside its allowlist.
def test_allowlist_violation_alert(resolved_prompts, records, logs):
    invocation, _ = monitor(resolved_prompts)
    guard = orchestration.RoleGuard(invocation, "analysis", {"AnalysisResult"})
    event = Mock(tool_use={"name": "read_document"}, cancel_tool=False)
    finished(work=lambda: guard.before_tool(event))
    (alert,) = records("agent_guard.security_alert")
    assert alert["alert.kind"] == "tool_outside_allowlist"


# Check tool results under their stage and classify a Gateway timeout separately.
def test_gateway_stage_and_timeout(runtime_resources, monkeypatch):
    stages = []

    def check(text, source):
        stages.append(telemetry.stage_name.get())
        return Decision.ALLOWED

    monkeypatch.setattr(tools, "check", check)
    monkeypatch.setattr(tools, "gateway_call", Mock(return_value={"titles": []}))
    invocation = tools.ProtectedTools("Bearer synthetic.jwt.token")
    invocation.call("list_demo_catalog", {})
    assert stages == ["tool_result"]
    tools.gateway_call.side_effect = TimeoutError()
    with pytest.raises(tools.ToolTimeoutError, match="^Tool unavailable$"):
        invocation.call("list_demo_catalog", {})
    assert isinstance(invocation.failure, tools.ToolTimeoutError)


# Report each specialist's usage once and check its task and result under their stages.
def test_specialist_usage_is_recorded(resolved_prompts, records, logs, monkeypatch):
    result = agent_result(inputTokens=7, outputTokens=3)
    result.structured_output = orchestration.AnalysisResult(analysis="Done")
    factory = Mock()
    factory.return_value.invoke_async = AsyncMock(return_value=result)
    monkeypatch.setattr(orchestration, "Agent", factory)
    stages = []

    def check(text, source):
        stages.append(telemetry.stage_name.get())
        return Decision.ALLOWED

    monkeypatch.setattr(orchestration, "check", check)
    invocation, _ = monitor(resolved_prompts)

    async def scenario():
        token = telemetry.begin("Synthetic prompt", None)
        await invocation.delegate("analysis", "Compare", Mock())
        telemetry.current.reset(token)

    asyncio.run(scenario())
    (agent,) = records("agent_guard.agent")
    assert (agent["agent.role"], agent["gen_ai.usage.input_tokens"]) == ("analysis", 7)
    assert stages == ["handoff_task", "handoff_result"]


# Report the orchestrator's usage under its role.
def test_orchestrator_usage_is_recorded(resolved_prompts, records, logs, monkeypatch):
    result = agent_result(inputTokens=11, outputTokens=2)
    result.stop_reason = "end_turn"
    result.message = {"content": [{"text": "Answer"}]}
    factory = Mock()
    factory.return_value.invoke_async = AsyncMock(return_value=result)
    monkeypatch.setattr(orchestration, "Agent", factory)
    invocation, _ = monitor(resolved_prompts)

    async def scenario():
        token = telemetry.begin("Synthetic prompt", None)
        reply = await invocation.run("Hi", [])
        telemetry.current.reset(token)
        return reply

    assert asyncio.run(scenario()) == "Answer"
    (agent,) = records("agent_guard.agent")
    assert (agent["agent.role"], agent["gen_ai.usage.input_tokens"]) == (
        "orchestrator",
        11,
    )


# Keep the response when the span cannot take attributes.
def test_span_failure_is_contained(records, logs, caplog):
    async def scenario():
        token = telemetry.begin("Synthetic prompt", None)
        await telemetry.finish(Mock(set_attributes=Mock(side_effect=ValueError)))
        telemetry.current.reset(token)

    asyncio.run(scenario())
    assert "Telemetry span annotation failed" in caplog.messages
    assert len(records("agent_guard.request")) == 1


# Rejected context remains measurable while safe omission avoids repeated security alerts.
def test_omitted_memory_is_not_an_attack(records, logs):
    def work():
        with telemetry.stage("memory"):
            telemetry.guardrail("INPUT", Decision.BLOCKED, "Rejected history", 0.1)

    finished(work=work)
    assert records("agent_guard.guardrail")[0]["guardrail.decision"] == "blocked"
    assert records("agent_guard.security_alert") == []
    logs.put_log_events.assert_not_called()
