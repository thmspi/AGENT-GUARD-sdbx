"""AgentCore API adapter tests.

Purpose:
    Verify chat reaches the approved Runtime without disclosing unchecked responses.

Responsibilities:
    - Check the endpoint, session isolation and bounded SDK configuration.
    - Reject failed, oversized and malformed responses and close every stream.
"""

import io
import json
from unittest.mock import Mock
from urllib.parse import quote
from uuid import UUID

import pytest

import reply


@pytest.fixture
def runtime(monkeypatch):
    monkeypatch.setenv("AGENTCORE_RUNTIME_HOST", "runtime.example.invalid")
    monkeypatch.setenv(
        "AGENTCORE_RUNTIME_ARN",
        "arn:aws:bedrock-agentcore:eu-west-3:000000000000:runtime/test",
    )
    monkeypatch.setenv("AGENTCORE_RUNTIME_ENDPOINT", "live")
    conn = Mock()
    factory = Mock(return_value=conn)
    monkeypatch.setattr(reply.http.client, "HTTPSConnection", factory)
    return conn


def response(body=b'{"reply":"Checked answer"}', **overrides):
    stream = overrides.get(
        "response", Mock(read=Mock(side_effect=io.BytesIO(body).read))
    )
    stream.status = overrides.get("statusCode", 200)
    stream.getheader.return_value = overrides.get(
        "contentType", "application/json; charset=utf-8"
    )
    return stream


# Verify only the server-selected endpoint receives prompts in fresh sessions.
def test_runtime_invocations_are_isolated(runtime):
    responses = [response(), response()]
    runtime.getresponse.side_effect = responses
    for _ in range(2):
        assert list(reply.reply("Synthetic question", "synthetic.jwt.token")) == [
            "Checked answer"
        ]
    calls = runtime.request.call_args_list
    sessions = []
    for call in calls:
        assert call.args == (
            "POST",
            "/runtimes/"
            + quote(
                "arn:aws:bedrock-agentcore:eu-west-3:000000000000:runtime/test", safe=""
            )
            + "/invocations?qualifier=live",
        )
        assert call.kwargs["body"] == b'{"prompt": "Synthetic question"}'
        headers = call.kwargs["headers"].copy()
        session = headers.pop("X-Amzn-Bedrock-AgentCore-Runtime-Session-Id")
        assert str(UUID(session)) == session
        sessions.append(session)
        assert headers == {
            "Authorization": "Bearer synthetic.jwt.token",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
    assert sessions[0] != sessions[1]
    for stream in responses:
        stream.getheader.assert_called_once_with("Content-Type", "")
        stream.close.assert_called_once_with()
    assert runtime.close.call_count == 2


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
        (b'{"error":"unknown"}', {}, "^Invalid Runtime response$"),
        (b'{"error":null}', {}, "^Invalid Runtime response$"),
        (b'{"error":[]}', {}, "^Invalid Runtime response$"),
        (
            b'{"error":"tool_denied","reply":"private"}',
            {},
            "^Invalid Runtime response$",
        ),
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
    runtime.getresponse.return_value = value
    with pytest.raises((ValueError, UnicodeError), match=error):
        next(reply.reply("question", "synthetic.jwt.token"))
    value.close.assert_called_once_with()
    runtime.close.assert_called_once_with()


# Verify all Content-Type parameters are ignored after its media type.
def test_content_type_parameters(runtime):
    value = response(contentType=" application/json ; charset=utf-8; version=1")
    runtime.getresponse.return_value = value
    assert list(reply.reply("question", "synthetic.jwt.token")) == ["Checked answer"]
    value.close.assert_called_once_with()
    runtime.close.assert_called_once_with()


# Verify the exact JSON envelope size limit remains accepted.
def test_exact_envelope_limit(runtime):
    body = b'{"reply":"ok"}'
    value = response(b" " * (1300000 - len(body)) + body)
    runtime.getresponse.return_value = value
    assert list(reply.reply("question", "synthetic.jwt.token")) == ["ok"]
    value.close.assert_called_once_with()
    runtime.close.assert_called_once_with()


# Verify the largest valid UTF-8 reply can be decoded from escaped JSON.
def test_utf8_response_limit(runtime):
    value = response(json.dumps({"reply": "é" * 102400}).encode())
    runtime.getresponse.return_value = value
    assert list(reply.reply("question", "synthetic.jwt.token")) == ["é" * 102400]
    value.close.assert_called_once_with()
    runtime.close.assert_called_once_with()


# Verify the adapter bounds reading before parsing even if the body keeps growing.
def test_body_read_is_bounded(runtime):
    stream = Mock()
    stream.read.return_value = b" " * 1300001
    runtime.getresponse.return_value = response(response=stream)
    with pytest.raises(ValueError, match="too large"):
        next(reply.reply("question", "synthetic.jwt.token"))
    stream.read.assert_called_once_with(1300001)
    stream.close.assert_called_once_with()


# Verify TLS uses bounded connection/read timeouts and exactly one request.
def test_connection_configuration(runtime):
    runtime.getresponse.return_value = response()
    assert list(reply.reply("question", "synthetic.jwt.token")) == ["Checked answer"]
    reply.http.client.HTTPSConnection.assert_called_once_with(
        "runtime.example.invalid", timeout=3
    )
    runtime.connect.assert_called_once_with()
    runtime.sock.settimeout.assert_called_once_with(100)
    runtime.request.assert_called_once()
    runtime.close.assert_called_once_with()


# Verify redirects cannot forward the user's credential to a different host.
@pytest.mark.parametrize("status", [301, 302, 307, 308, 401, 403])
def test_redirects_and_auth_failures_are_not_retried(runtime, status):
    value = response(statusCode=status)
    runtime.getresponse.return_value = value
    with pytest.raises(ValueError, match="^Runtime response failed$"):
        next(reply.reply("question", "synthetic.jwt.token"))
    runtime.request.assert_called_once()
    value.close.assert_called_once_with()
    runtime.close.assert_called_once_with()


# Verify transport failures close the connection without repeating a non-idempotent invocation.
@pytest.mark.parametrize("method", ["connect", "request", "getresponse"])
def test_transport_failure_cleanup(runtime, method):
    getattr(runtime, method).side_effect = OSError("private provider detail")
    with pytest.raises(OSError):
        next(reply.reply("question", "synthetic.jwt.token"))
    runtime.close.assert_called_once_with()
    assert runtime.request.call_count <= 1


# Verify the adapter consumes and closes the standard library's actual HTTP response parser.
def test_real_http_response_parser(runtime):
    from types import SimpleNamespace

    body = b'{"reply":"Checked answer"}'
    wire = (
        b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        + str(len(body)).encode()
        + b"\r\n\r\n"
        + body
    )
    stream = reply.http.client.HTTPResponse(
        SimpleNamespace(makefile=lambda mode: io.BytesIO(wire))
    )
    stream.begin()
    runtime.getresponse.return_value = stream
    assert list(reply.reply("question", "synthetic.jwt.token")) == ["Checked answer"]
    assert stream.closed
    runtime.close.assert_called_once_with()


# Verify the exact Runtime policy denial becomes a distinct sanitized exception.
def test_tool_denial(runtime):
    stream = response(b'{"error":"tool_denied"}', statusCode=403)
    runtime.getresponse.return_value = stream
    with pytest.raises(reply.ToolDeniedError, match="^Tool access denied$"):
        next(reply.reply("question", "synthetic.jwt.token"))
    stream.read.assert_called_once_with(1025)
    stream.close.assert_called_once_with()
    runtime.close.assert_called_once_with()


# Verify a denial must have a valid bounded error envelope.
@pytest.mark.parametrize("size", [1024, 1025])
def test_denial_body_limit(runtime, size):
    body = b'{"error":"tool_denied"}'
    stream = response(body + b" " * (size - len(body)), statusCode=403)
    runtime.getresponse.return_value = stream
    expected = reply.ToolDeniedError if size == 1024 else ValueError
    message = "Tool access denied" if size == 1024 else "Runtime response failed"
    with pytest.raises(expected, match=f"^{message}$"):
        next(reply.reply("question", "synthetic.jwt.token"))
    stream.read.assert_called_once_with(1025)


# Verify non-JSON errors do not become policy denials.
def test_invalid_denial_body(runtime):
    runtime.getresponse.return_value = response(b"invalid", statusCode=403)
    with pytest.raises(ValueError, match="^Runtime response failed$"):
        next(reply.reply("question", "synthetic.jwt.token"))


# Carry conversation scope outside the prompt while retaining fresh Runtime sandbox sessions.
def test_conversation_payload(runtime):
    runtime.getresponse.return_value = response()
    conversation = "22222222-2222-4222-8222-222222222222"
    assert list(reply.reply("Recall", "synthetic.jwt.token", conversation)) == [
        "Checked answer"
    ]
    assert json.loads(runtime.request.call_args.kwargs["body"]) == {
        "prompt": "Recall",
        "conversation_id": conversation,
    }
    assert (
        runtime.request.call_args.kwargs["headers"][
            "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"
        ]
        != conversation
    )


# Verify authenticated application failures survive AgentCore's native HTTP envelope.
@pytest.mark.parametrize(
    "code",
    [
        "tool_denied",
        "configuration_unavailable",
        "input_blocked",
        "output_blocked",
        "safety_unavailable",
        "conversation_unavailable",
        "memory_unavailable",
        "generation_unavailable",
    ],
)
def test_application_error(runtime, code):
    stream = response(json.dumps({"error": code}).encode())
    runtime.getresponse.return_value = stream
    expected = (
        reply.ToolDeniedError if code == "tool_denied" else reply.RuntimeReplyError
    )
    message = "Tool access denied" if code == "tool_denied" else code
    with pytest.raises(expected, match=f"^{message}$"):
        next(reply.reply("question", "synthetic.jwt.token"))
    stream.close.assert_called_once_with()
    runtime.close.assert_called_once_with()
