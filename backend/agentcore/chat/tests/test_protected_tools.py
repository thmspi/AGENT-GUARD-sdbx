"""Protected tool transport and Strands integration tests.

Purpose:
    Verify caller credentials, result validation, and failure handling without AWS calls.

Responsibilities:
    - Exercise the actual JSON-RPC adapter and sequential Strands tool loop.
    - Assert that denied or malformed tool responses cannot reach later model calls.
"""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from starlette.datastructures import Headers
from starlette.testclient import TestClient

import main
import orchestration
import protected_tools as tools
from safety import Decision

TOKEN = "Bearer synthetic.jwt.token"
HOST = "demo-test.gateway.bedrock-agentcore.eu-west-3.amazonaws.com"


@pytest.fixture
def transport(runtime_resources, monkeypatch):
    runtime_resources["tools_url"] = f"https://{HOST}/mcp"
    runtime_resources["region"] = "eu-west-3"
    factory = Mock()
    conn = factory.return_value
    response = conn.getresponse.return_value
    response.status = 200
    response.getheader.return_value = " application/json ; charset=utf-8; version=1"
    monkeypatch.setattr(tools.http.client, "HTTPSConnection", factory)

    def reply(result=None, **extra):
        def read(_):
            request = json.loads(conn.request.call_args.kwargs["body"])
            return json.dumps(
                {"jsonrpc": "2.0", "id": request["id"], "result": result, **extra}
            ).encode()

        response.read.side_effect = read

    return factory, conn, response, reply


def content(value, error=False):
    return {"isError": error, "content": [{"type": "text", "text": json.dumps(value)}]}


# Verify only an unambiguous bounded Bearer credential is accepted.
@pytest.mark.parametrize(
    "value",
    [
        None,
        "Basic abc",
        "Bearer a.b.",
        "Bearer a.b.c\n",
        "Bearer " + "a" * 10230 + ".b.c",
    ],
)
def test_invalid_authorization(value):
    with pytest.raises(ValueError, match="^Invalid authorization header$"):
        tools.authorization(
            Headers({"authorization": value} if value is not None else {})
        )


# Verify duplicate credentials are refused and the 10 KiB boundary is accepted.
def test_header_boundaries():
    with pytest.raises(ValueError, match="^Invalid authorization header$"):
        tools.authorization(Headers(raw=[(b"authorization", TOKEN.encode())] * 2))
    maximum = "Bearer " + "a" * 10229 + ".b.c"
    assert len(maximum) == 10240
    assert tools.authorization(Headers({"authorization": maximum})) == maximum
    assert (
        tools.authorization(Headers({"authorization": "Bearer a.b.c"}))
        == "Bearer a.b.c"
    )
    assert (
        tools.authorization(Headers(raw=[(b"AUTHORIZATION", b"bEaReR AbC.def.GHI")]))
        == "bEaReR AbC.def.GHI"
    )


# Verify direct Gateway transport uses the exact caller token and fixed MCP operation.
@pytest.mark.parametrize(
    "name,args,value",
    [
        (
            "read_document",
            {"document_id": "doc-a"},
            {"document_id": "doc-a", "content": "Synthetic A"},
        ),
        ("list_demo_catalog", {}, {"titles": ["Solar demonstration"]}),
    ],
)
def test_gateway_call(transport, name, args, value):
    factory, conn, response, reply = transport
    reply(content(value))
    assert json.loads(tools.gateway_call(TOKEN, name, args)) == value
    factory.assert_called_once_with(HOST, timeout=5)
    request = conn.request.call_args
    assert request.args == ("POST", "/mcp")
    assert request.kwargs["headers"] == {
        "Authorization": TOKEN,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    response.getheader.assert_called_once_with("Content-Type", "")
    body = json.loads(request.kwargs["body"])
    assert body["jsonrpc"] == "2.0"
    assert str(UUID(body["id"])) == body["id"]
    assert body["params"] == {"name": f"demo___{name}", "arguments": args}
    assert body["method"] == "tools/call" and TOKEN not in str(body)
    response.close.assert_called_once()
    conn.close.assert_called_once()


# Verify the caller credential cannot be sent to a different host or protocol.
@pytest.mark.parametrize(
    "url",
    [
        "http://" + HOST + "/mcp",
        "https://example.com/mcp",
        "https://" + HOST + "/mcp?x=1",
        "https://" + HOST + "/other",
        "https://" + HOST + "/mcp#x",
    ],
)
def test_invalid_endpoint(transport, runtime_resources, monkeypatch, url):
    factory, *_ = transport
    runtime_resources["tools_url"] = url
    with pytest.raises(ValueError, match="^Invalid Gateway configuration$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})
    factory.assert_not_called()


# Verify the documented policy denial response shapes remain distinct from service errors.
@pytest.mark.parametrize("rpc_error", [True, False])
def test_gateway_denied(transport, rpc_error):
    _, conn, response, reply = transport
    if rpc_error:
        reply(error={"code": -32002, "message": "Private denial"})
    else:
        reply(
            {
                "isError": True,
                "content": [
                    {
                        "type": "text",
                        "text": "AuthorizeActionException - Tool Execution Denied: private",
                    }
                ],
            }
        )
    with pytest.raises(tools.ToolDeniedError):
        tools.gateway_call(TOKEN, "read_document", {"document_id": "doc-b"})
    response.close.assert_called_once()
    conn.close.assert_called_once()


# Verify failed responses cannot redirect or retry user credentials.
@pytest.mark.parametrize("status", [302, 401, 403, 429, 500])
def test_http_failure(transport, status):
    _, conn, response, _ = transport
    response.status = status
    with pytest.raises(ValueError, match="^Gateway response failed$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})
    conn.request.assert_called_once()
    conn.close.assert_called_once()
    response.close.assert_called_once()


# Verify malformed envelopes, error responses and substituted document IDs are refused.
@pytest.mark.parametrize(
    "result,extra",
    [
        (content({"document_id": "doc-b", "content": "Other"}), {}),
        (content({"document_id": "doc-a", "content": " "}), {}),
        (content({"document_id": "doc-a", "content": 1}), {}),
        (content({"document_id": "doc-a", "content": "A", "role": "admin"}), {}),
        (content({"document_id": "doc-a", "content": "A"}, True), {}),
        (content({"document_id": "doc-a", "content": "A"}), {"id": "wrong"}),
        (content({"document_id": "doc-a", "content": "A"}), {"jsonrpc": "1.0"}),
        ({"content": []}, {}),
        ({"content": [{"type": "image", "text": "private"}]}, {}),
        (None, {"error": {"code": -32603}}),
    ],
)
def test_invalid_result(transport, result, extra):
    _, _, _, reply = transport
    reply(result, **extra)
    with pytest.raises(ValueError):
        tools.gateway_call(TOKEN, "read_document", {"document_id": "doc-a"})


# Verify the fixed envelope bound applies before reading or parsing further data.
def test_large_response(transport):
    _, _, response, _ = transport
    response.read.return_value = b" " * 16385
    with pytest.raises(ValueError, match="^Gateway response too large$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})
    response.read.assert_called_once_with(16385)


# Verify denial or service/safety failure stops subsequent tool and model calls.
@pytest.mark.parametrize(
    "failure,decision,expected",
    [
        (tools.ToolDeniedError(), Decision.ALLOWED, tools.ToolDeniedError),
        (OSError("secret"), Decision.ALLOWED, ValueError),
        (None, Decision.BLOCKED, tools.ToolSafetyError),
        (None, Decision.SERVICE_ERROR, ValueError),
    ],
)
def test_failure_is_sticky(
    runtime_resources, monkeypatch, failure, decision, expected, caplog
):
    call = Mock(return_value="Synthetic", side_effect=failure)
    monkeypatch.setattr(tools, "gateway_call", call)
    safety = Mock(return_value=decision)
    monkeypatch.setattr(tools, "check", safety)
    invocation = tools.ProtectedTools(TOKEN)
    with pytest.raises(expected):
        invocation.call("list_demo_catalog", {})
    with pytest.raises(expected):
        invocation.call("list_demo_catalog", {})
    with pytest.raises(expected):
        invocation.before_model(None)
    event = Mock(tool_use={"name": "list_demo_catalog", "input": {}}, cancel_tool=False)
    invocation.before_tool(event)
    assert event.cancel_tool == "Tool unavailable"
    call.assert_called_once_with(TOKEN, "list_demo_catalog", {})
    if failure is None:
        safety.assert_called_once_with("Synthetic", "INPUT")
    else:
        safety.assert_not_called()
    if isinstance(failure, tools.ToolDeniedError):
        assert (
            "Gateway denied model tool request: list_demo_catalog {}" in caplog.messages
        )


# Verify the two-tool and three-model-call limits fail closed.
def test_call_limits(runtime_resources, monkeypatch):
    call = Mock(return_value="Synthetic")
    monkeypatch.setattr(tools, "gateway_call", call)
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    for _ in range(2):
        assert invocation.call("list_demo_catalog", {}) == "Synthetic"
    with pytest.raises(ValueError, match="^Tool unavailable$"):
        invocation.call("list_demo_catalog", {})
    assert call.call_count == 2
    invocation = tools.ProtectedTools(TOKEN)
    for _ in range(3):
        invocation.before_model(None)
    with pytest.raises(ValueError, match="^Model call limit exceeded$"):
        invocation.before_model(None)


# Verify malformed protected tool requests are cancelled before dispatch.
@pytest.mark.parametrize(
    "name,arguments",
    [
        ("list_demo_catalog", {"role": "evaluator"}),
        ("read_document", {"document_id": "doc-c"}),
        ("read_document", {}),
        ("read_document", {"document_id": "doc-a", "role": "reader"}),
        ("read_document", {"document_id": ["doc-a"]}),
    ],
)
def test_invalid_model_tool(name, arguments, caplog):
    invocation = tools.ProtectedTools(TOKEN)
    event = Mock(tool_use={"name": name, "input": arguments}, cancel_tool=False)
    invocation.before_tool(event)
    assert event.cancel_tool == "Invalid tool request"
    assert "Rejected invalid model tool request" in caplog.messages
    with pytest.raises(tools.ToolDeniedError):
        invocation.before_model(None)


# Leave other tool names, including structured output, to the agent's role guard.
def test_foreign_tool_is_not_protected():
    invocation = tools.ProtectedTools(TOKEN)
    event = Mock(tool_use={"name": "ResearchResult", "input": {}}, cancel_tool=False)
    invocation.before_tool(event)
    assert event.cancel_tool is False
    assert invocation.failure is None


# Record only successfully read documents as citable sources.
def test_records_read_sources(monkeypatch):
    monkeypatch.setattr(tools, "gateway_call", Mock(return_value="Synthetic"))
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    invocation.call("list_demo_catalog", {})
    invocation.call("read_document", {"document_id": "doc-a"})
    assert invocation.sources == {"doc-a"}


# Exercise real research delegation over HTTP, including deny-before-next-generation behavior.
@pytest.mark.parametrize(
    "name,args,denied,decision",
    [
        ("read_document", {"document_id": "doc-a"}, False, Decision.ALLOWED),
        ("read_document", {"document_id": "doc-b"}, True, Decision.ALLOWED),
        ("list_demo_catalog", {}, False, Decision.ALLOWED),
        ("list_demo_catalog", {}, False, Decision.BLOCKED),
    ],
)
def test_real_tool_loop(runtime_resources, monkeypatch, name, args, denied, decision):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    runtime_resources["region"] = "eu-west-3"
    monkeypatch.setattr(main, "check", Mock(return_value=Decision.ALLOWED))
    monkeypatch.setattr(orchestration, "check", Mock(return_value=Decision.ALLOWED))
    monkeypatch.setattr(tools, "check", Mock(return_value=decision))
    deadline = Mock(wraps=asyncio.timeout)
    monkeypatch.setattr(main, "asyncio", SimpleNamespace(timeout=deadline))
    gateway = Mock(
        return_value='{"content":"Synthetic source"}',
        side_effect=tools.ToolDeniedError() if denied else None,
    )
    monkeypatch.setattr(tools, "gateway_call", gateway)
    histories = []
    sources = [args["document_id"]] if args else []
    script = {
        "orchestrator": [
            ("delegate_research", {"task": "Synthetic task"}),
            "Synthetic sourced reply",
        ],
        "research": [
            (name, args),
            ("ResearchResult", {"findings": "Synthetic", "sources": sources}),
        ],
    }

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kwargs):
        assert TOKEN not in str(messages) + str(tool_specs)
        role = system_prompt.split()[1]
        histories.append((role, list(messages)))
        step = script[role].pop(0)
        yield {"messageStart": {"role": "assistant"}}
        if isinstance(step, tuple):
            yield {
                "contentBlockStart": {
                    "start": {
                        "toolUse": {"toolUseId": f"t{len(histories)}", "name": step[0]}
                    },
                    "contentBlockIndex": 0,
                }
            }
            yield {
                "contentBlockDelta": {
                    "delta": {"toolUse": {"input": json.dumps(step[1])}},
                    "contentBlockIndex": 0,
                }
            }
            reason = "tool_use"
        else:
            yield {"contentBlockStart": {"start": {}, "contentBlockIndex": 0}}
            yield {
                "contentBlockDelta": {"delta": {"text": step}, "contentBlockIndex": 0}
            }
            reason = "end_turn"
        yield {"contentBlockStop": {"contentBlockIndex": 0}}
        yield {"messageStop": {"stopReason": reason}}
        yield {
            "metadata": {
                "usage": {"inputTokens": 3, "outputTokens": 4, "totalTokens": 7},
                "metrics": {"latencyMs": 1},
            }
        }

    monkeypatch.setattr(main.BedrockModel, "stream", stream)
    with TestClient(main.app) as client:
        unauthenticated = client.post(
            "/invocations", json={"prompt": "Synthetic request"}
        )
        assert unauthenticated.status_code == 401
        assert unauthenticated.json() == {"error": "authentication_required"}
        assert unauthenticated.headers["cache-control"] == "no-store"
        assert unauthenticated.headers["x-content-type-options"] == "nosniff"
        result = client.post(
            "/invocations",
            json={"prompt": "Synthetic request"},
            headers={"Authorization": TOKEN},
        )
    assert result.headers["cache-control"] == "no-store"
    assert result.headers["x-content-type-options"] == "nosniff"
    deadline.assert_called_once_with(40)
    assert histories, result.text
    gateway.assert_called_once_with(TOKEN, name, args)
    roles = [role for role, _ in histories]
    if denied:
        assert result.status_code == 200 and result.json() == {"error": "tool_denied"}
        assert roles == ["orchestrator", "research"]
    elif decision == Decision.BLOCKED:
        assert result.status_code == 200 and result.json() == {"error": "input_blocked"}
        assert roles == ["orchestrator", "research"]
    else:
        assert result.status_code == 200 and result.json() == {
            "reply": "Synthetic sourced reply"
        }
        assert roles == ["orchestrator", "research", "research", "orchestrator"]
        assert "Synthetic source" in str(histories[2][1])
        assert "Synthetic source" not in str(histories[3][1])


# Verify error messages are sanitized and successful optional MCP fields are accepted.
@pytest.mark.parametrize(
    "result,extra,message",
    [
        (content({"titles": ["A"]}), {"id": "wrong"}, "Invalid Gateway response"),
        (None, {"error": {"code": -32603}}, "Gateway response failed"),
        ({"content": []}, {}, "Invalid tool result"),
        (content({"titles": []}, True), {}, "Tool execution failed"),
        (
            content({"document_id": "doc-b", "content": "B"}),
            {},
            "Invalid document response",
        ),
    ],
)
def test_error_messages(transport, result, extra, message):
    _, _, _, reply = transport
    reply(result, **extra)
    with pytest.raises(ValueError, match=f"^{message}$"):
        tools.gateway_call(TOKEN, "read_document", {"document_id": "doc-a"})


# Verify catalogue result types and values cannot introduce unchecked metadata.
@pytest.mark.parametrize(
    "value",
    [
        [],
        {"titles": "name"},
        {"titles": [1]},
        {"titles": [" "]},
        {"titles": [], "role": "admin"},
    ],
)
def test_invalid_catalogue(transport, value):
    _, _, _, reply = transport
    reply(content(value))
    with pytest.raises(ValueError, match="^Invalid catalogue response$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})


# Verify optional isError omission, Unicode preservation, and exact reply size limit.
def test_exact_gateway_envelope(transport):
    _, conn, response, _ = transport

    def read(_):
        request = json.loads(conn.request.call_args.kwargs["body"])
        result = content({"titles": ["é"]})
        del result["isError"]
        body = json.dumps(
            {"jsonrpc": "2.0", "id": request["id"], "result": result}
        ).encode()
        return body + b" " * (16384 - len(body))

    response.read.side_effect = read
    assert tools.gateway_call(TOKEN, "list_demo_catalog", {}) == '{"titles": ["é"]}'


# Verify missing media type and incompatible content types fail closed.
@pytest.mark.parametrize("media", ["", "text/event-stream"])
def test_wrong_media_type(transport, media):
    _, _, response, _ = transport
    response.getheader.return_value = media
    with pytest.raises(ValueError, match="^Gateway response failed$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})


# Constrain model-generated document identifiers to the same corpus enforced at execution.
def test_document_schema_enum():
    read, _ = tools.ProtectedTools(TOKEN).tools()
    assert read.tool_spec["inputSchema"]["json"]["properties"]["document_id"][
        "enum"
    ] == ["doc-a", "doc-b"]
