"""AgentCore API adapter tests.

Purpose:
    Verify chat reaches the approved Runtime without disclosing unchecked responses.

Responsibilities:
    - Check the endpoint, session isolation and bounded SDK configuration.
    - Reject failed, oversized and malformed responses and close every stream.
"""

import io
import json
from unittest.mock import Mock, patch
from uuid import UUID

import pytest

import reply


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.setenv("AGENTCORE_RUNTIME_ARN", "runtime-arn")
    monkeypatch.setenv("AGENTCORE_RUNTIME_ENDPOINT", "live")
    client = Mock()
    monkeypatch.setattr(reply, "client", lambda: client)
    return client


def response(body=b'{"reply":"Checked answer"}', **overrides):
    return {
        "statusCode": 200,
        "contentType": "application/json; charset=utf-8",
        "response": io.BytesIO(body),
        **overrides,
    }


# Verify only the server-selected endpoint receives prompts in fresh sessions.
def test_runtime_invocations_are_isolated(runtime):
    responses = [response(), response()]
    runtime.invoke_agent_runtime.side_effect = responses
    for _ in range(2):
        assert list(reply.reply("Synthetic question")) == ["Checked answer"]
    calls = runtime.invoke_agent_runtime.call_args_list
    sessions = []
    for call in calls:
        args = call.kwargs.copy()
        session = args.pop("runtimeSessionId")
        assert str(UUID(session)) == session
        sessions.append(session)
        assert args == {
            "agentRuntimeArn": "runtime-arn",
            "qualifier": "live",
            "contentType": "application/json",
            "accept": "application/json",
            "payload": b'{"prompt": "Synthetic question"}',
        }
    assert sessions[0] != sessions[1]
    assert all(value["response"].closed for value in responses)


# Verify failures disclose no partial text and always close the response body.
@pytest.mark.parametrize(
    ("body", "overrides", "error"),
    [
        (b'{"reply":"ok"}', {"statusCode": 403}, "^Runtime response failed$"),
        (b'{"reply":"ok"}', {"statusCode": 503}, "^Runtime response failed$"),
        (
            b'{"reply":"ok"}',
            {"contentType": "text/event-stream"},
            "^Runtime response failed$",
        ),
        (b'{"error":"input_blocked"}', {}, "^Invalid Runtime response$"),
        (b"not JSON", {}, None),
        (b"null", {}, "^Invalid Runtime response$"),
        (b"[]", {}, "^Invalid Runtime response$"),
        (b'"text"', {}, "^Invalid Runtime response$"),
        (b'{"reply":null}', {}, "^Invalid Runtime response$"),
        (b'{"reply":42}', {}, "^Invalid Runtime response$"),
        (b'{"reply":" "}', {}, "^Invalid Runtime response$"),
        (b'{"reply":"\\ud800"}', {}, None),
        (b'{"reply":"ok","actor":"admin"}', {}, "^Invalid Runtime response$"),
        (
            json.dumps({"reply": "a" * 204801}).encode(),
            {},
            "^Invalid Runtime response$",
        ),
        (b" " * 1300001, {}, "^Runtime response too large$"),
    ],
)
def test_invalid_responses_are_withheld(runtime, body, overrides, error):
    value = response(body, **overrides)
    runtime.invoke_agent_runtime.return_value = value
    with pytest.raises((ValueError, UnicodeError), match=error):
        next(reply.reply("question"))
    assert value["response"].closed


# Verify all Content-Type parameters are ignored after its media type.
def test_content_type_parameters(runtime):
    value = response(contentType=" application/json ; charset=utf-8; version=1")
    runtime.invoke_agent_runtime.return_value = value
    assert list(reply.reply("question")) == ["Checked answer"]
    assert value["response"].closed


# Verify the exact JSON envelope size limit remains accepted.
def test_exact_envelope_limit(runtime):
    body = b'{"reply":"ok"}'
    value = response(b" " * (1300000 - len(body)) + body)
    runtime.invoke_agent_runtime.return_value = value
    assert list(reply.reply("question")) == ["ok"]
    assert value["response"].closed


# Verify the largest valid UTF-8 reply can be decoded from escaped JSON.
def test_utf8_response_limit(runtime):
    value = response(json.dumps({"reply": "é" * 102400}).encode())
    runtime.invoke_agent_runtime.return_value = value
    assert list(reply.reply("question")) == ["é" * 102400]
    assert value["response"].closed


# Verify the adapter bounds reading before parsing even if the body keeps growing.
def test_body_read_is_bounded(runtime):
    stream = Mock()
    stream.read.return_value = b" " * 1300001
    runtime.invoke_agent_runtime.return_value = response(response=stream)
    with pytest.raises(ValueError, match="too large"):
        next(reply.reply("question"))
    stream.read.assert_called_once_with(1300001)
    stream.close.assert_called_once_with()


# Verify the SDK does not retry completed non-idempotent agent runs.
def test_client_configuration():
    reply.client.cache_clear()
    with patch("reply.boto3.client") as client:
        assert reply.client() == client.return_value
    assert client.call_args.args == ("bedrock-agentcore",)
    config = client.call_args.kwargs["config"]
    assert config.connect_timeout == 3
    assert config.read_timeout == 50
    assert config.retries == {"total_max_attempts": 1, "mode": "standard"}
    reply.client.cache_clear()
