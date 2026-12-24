"""GenAI telemetry tests.

Purpose:
    Verify the OpenTelemetry records and restricted alert content the Runtime emits.

Responsibilities:
    - Check request, agent, tool and guardrail records against known fixtures.
    - Check that ordinary records exclude content while alerts keep prompt and trace links.
    - Check that telemetry failures never change a response.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from botocore.exceptions import ClientError
from opentelemetry import trace
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import (
    InMemoryLogRecordExporter,
    SimpleLogRecordProcessor,
)
from opentelemetry.sdk.trace import TracerProvider
from starlette.testclient import TestClient

import main
import orchestration
import protected_tools as tools
import safety
import telemetry
from capabilities import active_configuration
from safety import Decision

GROUP = "/synthetic/security-alerts"


# Capture OpenTelemetry log records in memory and configure the deployment inputs.
@pytest.fixture
def records(monkeypatch):
    exporter = InMemoryLogRecordExporter()
    provider = LoggerProvider()
    provider.add_log_record_processor(SimpleLogRecordProcessor(exporter))
    monkeypatch.setattr(telemetry, "get_logger", provider.get_logger)
    monkeypatch.setenv("MODEL_NAME", "synthetic-model")
    monkeypatch.setenv("MODEL_PRICE_USD_PER_MILLION_TOKENS", "1.00,3.00,0.03")
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    monkeypatch.setenv("DEPLOYMENT_ENVIRONMENT", "test")
    monkeypatch.setenv("SECURITY_ALERT_LOG_GROUP", GROUP)

    def named(name):
        return [
            dict(item.log_record.attributes)
            for item in exporter.get_finished_logs()
            if item.log_record.body == name
        ]

    return named


# Replace the CloudWatch Logs client used for restricted alert content.
@pytest.fixture
def logs(monkeypatch):
    client = Mock()
    monkeypatch.setattr(telemetry.boto3, "client", Mock(return_value=client))
    return client


def finished(prompt="Synthetic prompt", conversation="conversation-1", work=None):
    """Run one request through begin, optional work and finish."""

    async def scenario():
        token = telemetry.begin(prompt, conversation)
        span = TracerProvider().get_tracer("test").start_span("request")
        try:
            if work:
                work()
        finally:
            await telemetry.finish(span)
            telemetry.current.reset(token)

    asyncio.run(scenario())


def agent_result(**usage):
    return SimpleNamespace(
        metrics=SimpleNamespace(
            accumulated_usage=usage, accumulated_metrics={"latencyMs": 1200}
        )
    )


# Report tokens, latency and cost once per agent and sum them in the request record.
def test_usage_and_cost(records, logs):
    def work():
        telemetry.usage(
            "orchestrator",
            agent_result(inputTokens=1000, outputTokens=500, cacheReadInputTokens=2000),
        )
        telemetry.usage("research", agent_result(inputTokens=1000, outputTokens=0))

    finished(work=work)
    first, second = records("agent_guard.agent")
    assert first["agent.role"] == "orchestrator"
    assert first["gen_ai.usage.input_tokens"] == 1000
    assert first["gen_ai.usage.cache_read_tokens"] == 2000
    assert first["model.latency_ms"] == 1200
    # (1000 * 1.00 + 500 * 3.00 + 2000 * 0.03) per million tokens.
    assert first["cost.estimated_usd"] == pytest.approx(0.00256)
    assert second["cost.estimated_usd"] == pytest.approx(0.001)
    (request,) = records("agent_guard.request")
    assert request["gen_ai.usage.input_tokens"] == 2000
    assert request["gen_ai.usage.output_tokens"] == 500
    assert request["cost.estimated_usd"] == pytest.approx(0.00356)
    assert request["model.latency_ms"] == 2400
    assert request["gen_ai.request.model"] == "synthetic-model"
    assert request["outcome"] == "ok"
    assert request["alerts"] == 0


# Report cost as unavailable instead of zero when the deployment gives no valid price.
@pytest.mark.parametrize("value", [None, "1,2", "a,b,c", "1,-2,3"])
def test_cost_unavailable(records, logs, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("MODEL_PRICE_USD_PER_MILLION_TOKENS")
    else:
        monkeypatch.setenv("MODEL_PRICE_USD_PER_MILLION_TOKENS", value)
    finished(
        work=lambda: telemetry.usage(
            "orchestrator", agent_result(inputTokens=10, outputTokens=5)
        )
    )
    assert "cost.estimated_usd" not in records("agent_guard.agent")[0]
    (request,) = records("agent_guard.request")
    assert "cost.estimated_usd" not in request
    assert request["gen_ai.usage.input_tokens"] == 10


# Ignore results that report no usable token counts.
def test_usage_ignores_unreported_results(records, logs):
    def work():
        telemetry.usage("research", Mock())
        telemetry.usage("research", SimpleNamespace())
        telemetry.usage("research", agent_result(inputTokens="many", outputTokens=True))

    finished(work=work)
    assert [
        item["gen_ai.usage.input_tokens"] for item in records("agent_guard.agent")
    ] == [0]


# Name the phase, source, stage and decision of each guardrail check without content.
def test_guardrail_records(records, logs):
    def work():
        with telemetry.stage("prompt"):
            telemetry.guardrail("INPUT", Decision.ALLOWED, "Secret prompt", 0.012)
        with telemetry.stage("reply"):
            telemetry.guardrail("OUTPUT", Decision.SERVICE_ERROR, "Secret reply", 0.5)

    finished(work=work)
    first, second = records("agent_guard.guardrail")
    assert first["guardrail.phase"] == "pre"
    assert first["guardrail.stage"] == "prompt"
    assert first["guardrail.decision"] == "allowed"
    assert first["duration_ms"] == 12
    assert second["guardrail.phase"] == "post"
    assert second["guardrail.decision"] == "service_error"
    assert records("agent_guard.security_alert") == []
    logs.put_log_events.assert_not_called()
    (request,) = records("agent_guard.request")
    assert request["guardrail.checks"] == 2
    assert request["guardrail.blocks"] == 0
    assert "Secret" not in json.dumps([first, second, request])


# Keep the prompt and flagged content only in the restricted alert, linked by alert and trace ID.
def test_blocked_check_raises_alert_with_content(records, logs):
    seen = {}

    async def scenario():
        token = telemetry.begin("Synthetic prompt", "conversation-1")
        telemetry.current.get().configuration = "v7"
        span = TracerProvider().get_tracer("test").start_span("request")
        with trace.use_span(span), telemetry.stage("tool_result"):
            telemetry.guardrail("INPUT", Decision.BLOCKED, "Flagged passage", 0.01)
        seen["trace"] = format(span.get_span_context().trace_id, "032x")
        await telemetry.finish(span)
        telemetry.current.reset(token)

    asyncio.run(scenario())
    (alert,) = records("agent_guard.security_alert")
    assert alert["alert.kind"] == "guardrail"
    assert alert["alert.stage"] == "tool_result"
    assert "Synthetic prompt" not in json.dumps(alert)
    assert "Flagged passage" not in json.dumps(alert)
    assert "conversation-1" not in json.dumps(alert)
    (request,) = records("agent_guard.request")
    assert request["alerts"] == 1
    assert request["guardrail.blocks"] == 1
    assert request["configuration.version"] == "v7"
    logs.create_log_stream.assert_called_once()
    call = logs.put_log_events.call_args.kwargs
    assert call["logGroupName"] == GROUP
    (event,) = call["logEvents"]
    stored = json.loads(event["message"])
    assert stored["body"] == {
        "prompt": "Synthetic prompt",
        "content": "Flagged passage",
    }
    assert stored["severityText"] == "WARN"
    assert stored["traceId"] == seen["trace"]
    assert len(stored["spanId"]) == 16
    assert stored["attributes"]["alert.id"] == alert["alert.id"]
    assert stored["attributes"]["conversation.id"] == "conversation-1"
    assert stored["attributes"]["session.id"] == alert["session.id"] != "conversation-1"
    assert stored["resource"]["deployment.environment.name"] == "test"


# Bound stored content and keep multibyte text valid.
def test_excerpt_is_bounded(records, logs):
    finished(
        prompt="é" * 10000,
        work=lambda: telemetry.alert("guardrail", "x" * 20000),
    )
    stored = json.loads(logs.put_log_events.call_args.kwargs["logEvents"][0]["message"])
    assert len(stored["body"]["content"]) == telemetry.EXCERPT_BYTES
    assert len(stored["body"]["prompt"].encode()) <= telemetry.EXCERPT_BYTES
    assert stored["traceId"] is None


# Leave alerts visible and the request unchanged when the restricted group is unavailable.
@pytest.mark.parametrize("configured", [True, False])
def test_alert_export_failure(records, logs, monkeypatch, configured):
    if configured:
        logs.put_log_events.side_effect = ClientError(
            {"Error": {"Code": "AccessDenied", "Message": "Private"}}, "PutLogEvents"
        )
    else:
        monkeypatch.delenv("SECURITY_ALERT_LOG_GROUP")
    finished(work=lambda: telemetry.alert("tool_denied", "{}"))
    assert len(records("agent_guard.security_alert")) == 1
    assert len(records("agent_guard.alert_export_failed")) == configured
    assert logs.put_log_events.called == configured


# Never raise when the telemetry pipeline itself is broken.
def test_emit_failure_is_contained(monkeypatch, caplog):
    monkeypatch.setattr(
        telemetry, "get_logger", Mock(side_effect=RuntimeError("Private"))
    )
    finished(work=lambda: telemetry.tool("research", "read_document", "ok", 0.1))
    assert "Telemetry record failed" in caplog.messages
    assert "Private" not in caplog.text


# Count tool outcomes, durations and timeouts.
def test_tool_records(records, logs):
    def work():
        telemetry.tool("research", "read_document", "ok", 0.25)
        telemetry.tool("research", "browse_page", "timeout", 5)
        telemetry.tool("analysis", "execute_python", "denied", 0.01)
        telemetry.tool("analysis", "query_employees", "cancelled", 0)

    finished(work=work)
    calls = records("agent_guard.tool_call")
    assert [(c["tool.name"], c["tool.outcome"], c["duration_ms"]) for c in calls] == [
        ("read_document", "ok", 250),
        ("browse_page", "timeout", 5000),
        ("execute_python", "denied", 10),
        ("query_employees", "cancelled", 0),
    ]
    (request,) = records("agent_guard.request")
    assert request["tool.calls"] == 4
    assert request["tool.failures"] == 2
    assert request["tool.timeouts"] == 1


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
    assert one == telemetry.Request("q", "conversation-1").session
    assert one != telemetry.Request("p", "conversation-2").session
    assert len(one) == 16 and "conversation" not in one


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
    with TestClient(
        main.app, headers={"Authorization": "Bearer synthetic.jwt.token"}
    ) as client:
        yield client, invocation, evaluate


# Summarize a successful request with its checks and no alert.
def test_http_success(http, records, logs):
    client, _, _ = http
    result = client.post("/invocations", json={"prompt": "Synthetic input"})
    assert result.json() == {"reply": "Synthetic reply"}
    (request,) = records("agent_guard.request")
    assert request["outcome"] == "ok"
    assert request["session.id"] == "none"
    assert request["guardrail.checks"] == 2
    assert request["configuration.version"] == "baseline"
    assert [g["guardrail.stage"] for g in records("agent_guard.guardrail")] == [
        "prompt",
        "reply",
    ]
    logs.put_log_events.assert_not_called()


# Alert on a blocked prompt, keeping the prompt only in the restricted record.
def test_http_blocked_prompt(http, records, logs):
    client, _, evaluate = http
    evaluate.return_value = Decision.BLOCKED
    result = client.post("/invocations", json={"prompt": "Synthetic attack"})
    assert result.json() == {"error": "input_blocked"}
    (request,) = records("agent_guard.request")
    assert request["outcome"] == "input_blocked"
    assert request["alerts"] == 1
    (alert,) = records("agent_guard.security_alert")
    assert alert["alert.stage"] == "prompt"
    stored = json.loads(logs.put_log_events.call_args.kwargs["logEvents"][0]["message"])
    assert stored["body"]["prompt"] == "Synthetic attack"


# Distinguish generation timeouts from other generation failures.
@pytest.mark.parametrize(
    "error,outcome",
    [(TimeoutError(), "timeout"), (RuntimeError("Private"), "generation_unavailable")],
)
def test_http_generation_outcome(http, records, error, outcome):
    client, invocation, _ = http
    invocation.run.side_effect = error
    result = client.post("/invocations", json={"prompt": "Synthetic input"})
    assert result.json() == {"error": "generation_unavailable"}
    (request,) = records("agent_guard.request")
    assert request["outcome"] == outcome


# Count authentication failures without storing the unauthenticated prompt.
def test_http_unauthenticated(http, records, logs):
    client, _, _ = http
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
        tool_use={"name": "execute_python", "input": {"code": "print(1)"}},
        result=result if result is not None else {"status": "success"},
        cancel_message=cancel,
        duration=duration,
    )


# Classify each tool result and alert only on a denial.
@pytest.mark.parametrize(
    "event,failure,expected,alerts",
    [
        (tool_event(), None, "ok", 0),
        (tool_event(cancel="Invalid tool request", duration=None), None, "denied", 1),
        (tool_event(cancel="Tool unavailable"), None, "cancelled", 0),
        ({"status": "error"}, tools.ToolDeniedError(), "denied", 1),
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
    assert call["tool.outcome"] == expected
    assert call["agent.role"] == "research"
    assert len(records("agent_guard.security_alert")) == alerts
    if alerts:
        stored = json.loads(
            logs.put_log_events.call_args.kwargs["logEvents"][0]["message"]
        )
        assert json.loads(stored["body"]["content"])["tool"] == "execute_python"


# Register the monitor on the Strands event it reads.
def test_tool_monitor_registration(resolved_prompts):
    _, hook = monitor(resolved_prompts)
    registry = Mock()
    hook.register_hooks(registry)
    registry.add_callback.assert_called_once_with(
        orchestration.AfterToolCallEvent, hook.after_tool
    )


# Alert when an agent calls a tool outside its allowlist.
def test_allowlist_violation_alert(resolved_prompts, records, logs):
    invocation, _ = monitor(resolved_prompts)
    guard = orchestration.RoleGuard(invocation, "analysis", {"AnalysisResult"})
    event = Mock(tool_use={"name": "read_document"}, cancel_tool=False)
    finished(work=lambda: guard.before_tool(event))
    (alert,) = records("agent_guard.security_alert")
    assert alert["alert.kind"] == "tool_outside_allowlist"


# Classify a Gateway timeout separately from other tool failures.
def test_gateway_timeout_is_recorded(runtime_resources, monkeypatch):
    monkeypatch.setattr(tools, "gateway_call", Mock(side_effect=TimeoutError()))
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools("Bearer synthetic.jwt.token")
    with pytest.raises(tools.ToolTimeoutError):
        invocation.call("list_demo_catalog", {})
    assert isinstance(invocation.failure, ValueError)


# Report each specialist's usage once after it finishes.
def test_specialist_usage_is_recorded(resolved_prompts, records, logs, monkeypatch):
    result = agent_result(inputTokens=7, outputTokens=3)
    result.structured_output = orchestration.AnalysisResult(analysis="Done")
    factory = Mock()
    factory.return_value.invoke_async = AsyncMock(return_value=result)
    monkeypatch.setattr(orchestration, "Agent", factory)
    monkeypatch.setattr(orchestration, "check", Mock(return_value=Decision.ALLOWED))
    invocation, _ = monitor(resolved_prompts)

    async def scenario():
        token = telemetry.begin("Synthetic prompt", None)
        await invocation.delegate("analysis", "Compare", Mock())
        telemetry.current.reset(token)

    asyncio.run(scenario())
    (agent,) = records("agent_guard.agent")
    assert (agent["agent.role"], agent["gen_ai.usage.input_tokens"]) == ("analysis", 7)


# Keep the response when the span cannot take attributes.
def test_span_failure_is_contained(records, logs, caplog):
    async def scenario():
        token = telemetry.begin("Synthetic prompt", None)
        await telemetry.finish(Mock(set_attributes=Mock(side_effect=ValueError)))
        telemetry.current.reset(token)

    asyncio.run(scenario())
    assert "Telemetry span annotation failed" in caplog.messages
    assert len(records("agent_guard.request")) == 1
