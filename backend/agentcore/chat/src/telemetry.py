"""GenAI observability records.

Purpose:
    Describe each Runtime request as OpenTelemetry log records and keep the
    content behind each security alert in a separate, restricted log group.

Responsibilities:
    - Emit request, agent, tool and guardrail records without prompts, replies or identifiers.
    - Estimate model cost from reported token usage and a deployment-supplied price.
    - Capture the prompt and flagged content of each security alert in the restricted group.
    - Keep telemetry failures from changing the response to the caller.
"""

import hashlib
import json
import logging
import os
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from uuid import uuid4

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from opentelemetry import trace
from opentelemetry._logs import LogRecord, SeverityNumber, get_logger
from starlette.concurrency import run_in_threadpool

LOGGER = logging.getLogger(__name__)
SERVICE = "agent-guard-chat"
# Alert content is a bounded excerpt; the complete prompt stays in the conversation archive.
EXCERPT_BYTES = 8192
TOKENS = ("input", "output", "cache_read", "cache_write")
USAGE_KEYS = {
    "input": "inputTokens",
    "output": "outputTokens",
    "cache_read": "cacheReadInputTokens",
    "cache_write": "cacheWriteInputTokens",
}


@dataclass
class Request:
    """Measurements gathered while one authenticated request runs."""

    prompt: str
    conversation_id: str | None
    started: float = field(default_factory=time.monotonic)
    outcome: str = "ok"
    timed_out: bool = False
    configuration: str = ""
    tokens: dict = field(default_factory=lambda: dict.fromkeys(TOKENS, 0))
    cost: float = 0.0
    cost_known: bool = True
    model_latency_ms: int = 0
    tool_calls: int = 0
    tool_failures: int = 0
    tool_timeouts: int = 0
    guardrail_checks: int = 0
    guardrail_blocks: int = 0
    alerts: list = field(default_factory=list)

    @property
    def session(self):
        # A one-way digest links one conversation's requests without exposing its identifier.
        if self.conversation_id is None:
            return "none"
        return hashlib.sha256(self.conversation_id.encode()).hexdigest()[:16]


current = ContextVar("telemetry_request", default=None)
stage_name = ContextVar("telemetry_stage", default="unspecified")
TRACER = trace.get_tracer(SERVICE)


@contextmanager
def stage(name):
    """Name the pipeline step whose content the guardrail is about to check."""
    token = stage_name.set(name)
    try:
        yield
    finally:
        stage_name.reset(token)


def begin(prompt, conversation_id):
    return current.set(Request(prompt, conversation_id))


def outcome(code):
    request = current.get()
    if request is not None:
        request.outcome = code


def timeout():
    request = current.get()
    if request is not None:
        request.timed_out = True


def emit(name, attributes, severity=SeverityNumber.INFO):
    """Send one OpenTelemetry log record; never raise into the request."""
    try:
        get_logger(SERVICE).emit(
            LogRecord(
                timestamp=time.time_ns(),
                body=name,
                severity_number=severity,
                severity_text=severity.name,
                attributes={
                    "event.name": name,
                    **{k: v for k, v in attributes.items() if v is not None},
                },
            )
        )
    except Exception:  # noqa: BLE001 - telemetry must never fail a request
        LOGGER.warning("Telemetry record failed")


def excerpt(text):
    return text.encode()[:EXCERPT_BYTES].decode(errors="ignore")


def price():
    """Read USD per million input, output and cached-input tokens from the deployment."""
    try:
        values = [
            float(item)
            for item in os.environ["MODEL_PRICE_USD_PER_MILLION_TOKENS"].split(",")
        ]
        if len(values) != 3 or min(values) < 0:
            raise ValueError
        return values
    except KeyError, ValueError:
        return None


def usage(role, result):
    """Record the tokens, estimated cost and model latency of one finished agent."""
    request = current.get()
    metrics = getattr(result, "metrics", None)
    reported = getattr(metrics, "accumulated_usage", None)
    if request is None or not isinstance(reported, dict):
        return
    tokens = {
        name: value if type(value := reported.get(key)) is int else 0
        for name, key in USAGE_KEYS.items()
    }
    latency = getattr(metrics, "accumulated_metrics", None)
    latency = latency.get("latencyMs", 0) if isinstance(latency, dict) else 0
    prices = price()
    cost = None
    if prices is not None:
        rate_in, rate_out, rate_cached = prices
        cost = (
            (tokens["input"] + tokens["cache_write"]) * rate_in
            + tokens["output"] * rate_out
            + tokens["cache_read"] * rate_cached
        ) / 1_000_000
        request.cost += cost
    else:
        request.cost_known = False
    for name, value in tokens.items():
        request.tokens[name] += value
    request.model_latency_ms += latency if type(latency) is int else 0
    emit(
        "agent_guard.agent",
        {
            "agent.role": role,
            "gen_ai.request.model": os.environ.get("MODEL_NAME"),
            **{f"gen_ai.usage.{name}_tokens": value for name, value in tokens.items()},
            "cost.estimated_usd": cost,
            "model.latency_ms": latency,
            "session.id": request.session,
        },
    )


def tool(role, name, result, seconds):
    """Record one tool call as ok, denied, blocked, timeout, error or cancelled."""
    request = current.get()
    if request is None:
        return
    request.tool_calls += 1
    request.tool_failures += result not in {"ok", "cancelled"}
    request.tool_timeouts += result == "timeout"
    emit(
        "agent_guard.tool_call",
        {
            "agent.role": role,
            "tool.name": name,
            "tool.outcome": result,
            "duration_ms": round(seconds * 1000),
            "session.id": request.session,
        },
        SeverityNumber.INFO if result in {"ok", "cancelled"} else SeverityNumber.WARN,
    )


def guardrail(source, decision, text, seconds):
    """Record safety decisions; rejected memory is omitted rather than escalated as an attack."""
    request = current.get()
    if request is None:
        return
    request.guardrail_checks += 1
    request.guardrail_blocks += decision.value == "blocked"
    emit(
        "agent_guard.guardrail",
        {
            # INPUT checks run before generation; OUTPUT checks run on generated text.
            "guardrail.phase": "pre" if source == "INPUT" else "post",
            "guardrail.source": source,
            "guardrail.stage": stage_name.get(),
            "guardrail.decision": decision.value,
            "duration_ms": round(seconds * 1000),
            "session.id": request.session,
        },
        SeverityNumber.INFO if decision.value == "allowed" else SeverityNumber.WARN,
    )
    if decision.value == "blocked" and stage_name.get() != "memory":
        alert("guardrail", text)


def alert(kind, content):
    """Queue a security alert; its content is written once, when the request ends."""
    request = current.get()
    if request is None:
        return
    context = trace.get_current_span().get_span_context()
    record = {
        "id": uuid4().hex,
        "kind": kind,
        "stage": stage_name.get(),
        "content": excerpt(content),
        "time": time.time_ns(),
        "trace": format(context.trace_id, "032x") if context.is_valid else None,
        "span": format(context.span_id, "016x") if context.is_valid else None,
    }
    request.alerts.append(record)
    # The ordinary record carries identifiers only; the id leads to the restricted content.
    emit(
        "agent_guard.security_alert",
        {
            "alert.id": record["id"],
            "alert.kind": kind,
            "alert.stage": record["stage"],
            "session.id": request.session,
        },
        SeverityNumber.WARN,
    )


def write_alerts(request):
    group = os.environ.get("SECURITY_ALERT_LOG_GROUP")
    if not request.alerts or not group:
        return
    environment = os.environ.get("DEPLOYMENT_ENVIRONMENT")
    events = [
        {
            "timestamp": item["time"] // 1_000_000,
            "message": json.dumps(
                {
                    "timeUnixNano": str(item["time"]),
                    "severityNumber": SeverityNumber.WARN.value,
                    "severityText": "WARN",
                    "body": {
                        "prompt": excerpt(request.prompt),
                        "content": item["content"],
                    },
                    "attributes": {
                        "event.name": "agent_guard.security_alert",
                        "alert.id": item["id"],
                        "alert.kind": item["kind"],
                        "alert.stage": item["stage"],
                        "session.id": request.session,
                        "conversation.id": request.conversation_id,
                        "configuration.version": request.configuration,
                    },
                    "traceId": item["trace"],
                    "spanId": item["span"],
                    "resource": {
                        "service.name": SERVICE,
                        "deployment.environment.name": environment,
                    },
                },
                ensure_ascii=False,
            ),
        }
        for item in request.alerts
    ]
    try:
        client = boto3.client(
            "logs",
            region_name=os.environ["AWS_REGION"],
            config=Config(
                connect_timeout=2,
                read_timeout=3,
                retries={"total_max_attempts": 2, "mode": "standard"},
            ),
        )
        stream = f"{time.strftime('%Y-%m-%d', time.gmtime())}/{request.session}-{uuid4().hex[:8]}"
        client.create_log_stream(logGroupName=group, logStreamName=stream)
        client.put_log_events(
            logGroupName=group,
            logStreamName=stream,
            logEvents=sorted(events, key=lambda e: e["timestamp"]),
        )
    except BotoCoreError, ClientError, KeyError:
        # Alerts stay visible as ordinary records; the restricted content is lost for this request.
        LOGGER.warning("Security alert content export failed")
        emit(
            "agent_guard.alert_export_failed",
            {"alerts": len(request.alerts)},
            SeverityNumber.ERROR,
        )


async def finish(span):
    """Close the request: emit its summary, annotate its span and store alert content."""
    request = current.get()
    if request is None:
        return
    result = (
        "timeout"
        if request.timed_out and request.outcome == "generation_unavailable"
        else request.outcome
    )
    attributes = {
        "outcome": result,
        "duration_ms": round((time.monotonic() - request.started) * 1000),
        "session.id": request.session,
        "gen_ai.request.model": os.environ.get("MODEL_NAME"),
        **{
            f"gen_ai.usage.{name}_tokens": value
            for name, value in request.tokens.items()
        },
        "cost.estimated_usd": request.cost if request.cost_known else None,
        "model.latency_ms": request.model_latency_ms,
        "tool.calls": request.tool_calls,
        "tool.failures": request.tool_failures,
        "tool.timeouts": request.tool_timeouts,
        "guardrail.checks": request.guardrail_checks,
        "guardrail.blocks": request.guardrail_blocks,
        "alerts": len(request.alerts),
        "configuration.version": request.configuration,
    }
    emit(
        "agent_guard.request",
        attributes,
        SeverityNumber.WARN if request.alerts else SeverityNumber.INFO,
    )
    try:
        span.set_attributes(
            {f"agent_guard.{k}": v for k, v in attributes.items() if v is not None}
        )
    except Exception:  # noqa: BLE001 - telemetry must never fail a request
        LOGGER.warning("Telemetry span annotation failed")
    await run_in_threadpool(write_alerts, request)
