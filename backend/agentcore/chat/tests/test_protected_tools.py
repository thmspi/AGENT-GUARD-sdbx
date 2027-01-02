"""Protected tool transport and Strands integration tests.

Purpose:
    Verify caller credentials, result validation, and failure handling without AWS calls.

Responsibilities:
    - Exercise the actual JSON-RPC adapter and sequential Strands tool loop.
    - Preserve safe permission refusals while malformed or unsafe results stop generation.
    - Verify the sandbox and browser results Gateway returns, their budgets and citations.
"""

import asyncio
import hashlib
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

TOKEN = "Bearer header.eyJjb2duaXRvOmdyb3VwcyI6IFsiZWxldmF0ZWQiXX0.signature"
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


URL = "https://en.wikipedia.org/wiki/Solar_power"
PAGE = {
    "source_id": "web-" + hashlib.sha256(URL.encode()).hexdigest()[:12],
    "url": URL,
    "title": "Solar power",
    "text": "Solar output fell.",
    "links": ["https://en.wikipedia.org/wiki/Wind_power"],
}
INVALID = {"error": "invalid_request", "hint": "Pass one known ID."}
RUN = {"stdout": "42\n", "stderr": "", "exit_code": 0}


# Verify direct Gateway transport uses the exact caller token and fixed MCP operation.
@pytest.mark.parametrize(
    "name,args,value,target,timeout",
    [
        (
            "query_employees",
            {"sql": "SELECT 1"},
            {"columns": ["n"], "rows": [[1]]},
            "demo",
            65,
        ),
        (
            "read_document",
            {"document_id": "doc-a"},
            {"document_id": "doc-a", "content": "Synthetic A"},
            "demo",
            5,
        ),
        ("list_demo_catalog", {}, {"titles": ["Solar demonstration"]}, "demo", 5),
        ("browse_page", {"url": URL}, PAGE, "workbench", 45),
        ("execute_python", {"code": "print(42)"}, RUN, "workbench", 45),
    ],
)
def test_gateway_call(transport, name, args, value, target, timeout):
    factory, conn, response, reply = transport
    reply(content(value))
    assert tools.gateway_call(TOKEN, name, args) == value
    factory.assert_called_once_with(HOST, timeout=timeout)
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
    assert body["params"] == {"name": f"{target}___{name}", "arguments": args}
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
    response.read.return_value = b" " * 262145
    with pytest.raises(ValueError, match="^Gateway response too large$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})
    response.read.assert_called_once_with(262145)


# Verify service and safety failures stop subsequent tool and model calls.
@pytest.mark.parametrize(
    "failure,decision,expected",
    [
        (OSError("secret"), Decision.ALLOWED, ValueError),
        (None, Decision.BLOCKED, tools.ToolSafetyError),
        (None, Decision.SERVICE_ERROR, ValueError),
    ],
)
def test_failure_is_sticky(
    runtime_resources, monkeypatch, failure, decision, expected, caplog
):
    call = Mock(return_value={"titles": ["Synthetic"]}, side_effect=failure)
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
        safety.assert_called_once_with('{"titles": ["Synthetic"]}', "INPUT")
    else:
        safety.assert_not_called()
    if isinstance(failure, tools.ToolDeniedError):
        assert (
            "Gateway denied model tool request: list_demo_catalog {}" in caplog.messages
        )


# Verify per-tool call budgets and the three-model-call limit fail closed.
@pytest.mark.parametrize(
    "name,args,limit",
    [
        ("list_demo_catalog", {}, 2),
        ("browse_page", {"url": URL}, 3),
        ("execute_python", {"code": "print(1)"}, 2),
    ],
)
def test_call_limits(runtime_resources, monkeypatch, name, args, limit):
    call = Mock(return_value={"titles": ["Synthetic"]})
    monkeypatch.setattr(tools, "gateway_call", call)
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    for _ in range(limit):
        assert invocation.call(name, args) == '{"titles": ["Synthetic"]}'
    # Over budget, the model is told to stop; the Gateway is never called again.
    for _ in range(2):
        assert json.loads(invocation.call(name, args)) == tools.LIMIT_REACHED
    assert invocation.failure is None
    assert call.call_count == limit
    # Model calls are bounded per role by RoleGuard, so this hook allows them.
    invocation = tools.ProtectedTools(TOKEN)
    for _ in range(10):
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
        ("browse_page", {}),
        ("browse_page", {"url": ""}),
        ("browse_page", {"url": 1}),
        ("browse_page", {"url": "https://a.org/" + "x" * 2035}),
        ("browse_page", {"url": URL, "depth": 2}),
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


# Accept page URLs at both length limits before dispatch; Cedar and the target check the rest.
@pytest.mark.parametrize("url", ["h", "https://a.org/" + "x" * 2034])
def test_valid_browse_request(url):
    invocation = tools.ProtectedTools(TOKEN)
    event = Mock(
        tool_use={"name": "browse_page", "input": {"url": url}}, cancel_tool=False
    )
    invocation.before_tool(event)
    assert event.cancel_tool is False and invocation.failure is None


# Pass non-ASCII tool output to the safety check and the model verbatim.
def test_unicode_passage(monkeypatch):
    monkeypatch.setattr(
        tools, "gateway_call", Mock(return_value={**RUN, "stdout": "Énergie"})
    )
    safety = Mock(return_value=Decision.ALLOWED)
    monkeypatch.setattr(tools, "check", safety)
    passage = tools.ProtectedTools(TOKEN).call("execute_python", {"code": "x"})
    assert "Énergie" in passage and safety.call_args.args[0] == passage


# Refuse empty or oversized code before it reaches the Gateway; accept the size limit.
@pytest.mark.parametrize("code", ["", " ", None, "x" * 8001])
def test_invalid_code(monkeypatch, code):
    call = Mock(return_value=RUN)
    monkeypatch.setattr(tools, "gateway_call", call)
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    with pytest.raises(ValueError, match="^Tool unavailable$"):
        tools.ProtectedTools(TOKEN).call("execute_python", {"code": code})
    call.assert_not_called()
    tools.ProtectedTools(TOKEN).call("execute_python", {"code": "x" * 8000})
    call.assert_called_once()


# Record only documents and pages actually read as citable sources.
def test_records_read_sources(monkeypatch):
    results = {
        "list_demo_catalog": {"titles": ["A"]},
        "read_document": {"document_id": "doc-a", "content": "A"},
        "browse_page": PAGE,
    }
    monkeypatch.setattr(
        tools, "gateway_call", Mock(side_effect=lambda _, name, a: results[name])
    )
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    invocation.call("list_demo_catalog", {})
    invocation.call("read_document", {"document_id": "doc-a"})
    invocation.call("browse_page", {"url": URL})
    results["browse_page"] = {"url": "https://blocked.example/", "unavailable": True}
    invocation.call("browse_page", {"url": "https://blocked.example/"})
    assert invocation.sources == {"doc-a", PAGE["source_id"]}


# Log denied free-text tool requests by name only, keeping code and URLs out of logs.
@pytest.mark.parametrize(
    "name,args", [("browse_page", {"url": URL}), ("execute_python", {"code": "x=1"})]
)
def test_denied_free_text_is_not_logged(monkeypatch, caplog, name, args):
    monkeypatch.setattr(
        tools, "gateway_call", Mock(side_effect=tools.ToolDeniedError())
    )
    result = json.loads(tools.ProtectedTools(TOKEN).call(name, args))
    assert result["error"] == "access_denied"
    assert caplog.messages == []
    assert str(next(iter(args.values()))) not in caplog.text


# Refuse each denied target with a fixed hint, count every denial and keep authorized calls working.
def test_denied_document_is_logged(monkeypatch, caplog):
    gateway = Mock(
        side_effect=[
            tools.ToolDeniedError("Private policy"),
            tools.ToolDeniedError("Private policy"),
            {"document_id": "doc-a", "content": "Allowed"},
        ]
    )
    monkeypatch.setattr(tools, "gateway_call", gateway)
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    value = json.loads(invocation.call("read_document", {"document_id": "doc-b"}))
    assert value == {
        "error": "access_denied",
        "hint": "This account cannot access that tool or document. Explain the missing permission and continue with authorized evidence.",
    }
    assert invocation.failure is None
    assert invocation.sources == set()
    assert invocation.denials == 1
    invocation.call("search_reports", {"query": "Synthetic"})
    assert invocation.denials == 2
    assert (
        json.loads(invocation.call("read_document", {"document_id": "doc-a"}))[
            "content"
        ]
        == "Allowed"
    )
    assert invocation.sources == {"doc-a"}
    assert caplog.messages == []


# Accept only the exact sandbox and browser result shapes the workbench target returns.
@pytest.mark.parametrize(
    "name,args,value,valid",
    [
        ("execute_python", {"code": "x"}, RUN, True),
        ("execute_python", {"code": "x"}, {**RUN, "stdout_truncated": True}, True),
        ("execute_python", {"code": "x"}, {**RUN, "stderr_truncated": True}, True),
        (
            "execute_python",
            {"code": "x"},
            {**RUN, "stdout_truncated": True, "stderr_truncated": True},
            True,
        ),
        ("execute_python", {"code": "x"}, {**RUN, "stdout_truncated": False}, False),
        ("execute_python", {"code": "x"}, {**RUN, "role": "admin"}, False),
        ("execute_python", {"code": "x"}, {**RUN, "exit_code": True}, False),
        ("execute_python", {"code": "x"}, {**RUN, "exit_code": "0"}, False),
        ("execute_python", {"code": "x"}, {**RUN, "stdout": 1}, False),
        ("execute_python", {"code": "x"}, {**RUN, "stderr": None}, False),
        ("execute_python", {"code": "x"}, {"stdout": "", "stderr": ""}, False),
        ("execute_python", {"code": "x"}, [], False),
        ("browse_page", {"url": URL}, PAGE, True),
        ("browse_page", {"url": URL}, {**PAGE, "text_truncated": True}, True),
        ("browse_page", {"url": URL}, {**PAGE, "text_truncated": False}, False),
        ("browse_page", {"url": URL}, {**PAGE, "source_id": "web-ffffffffffff"}, False),
        ("browse_page", {"url": URL}, {**PAGE, "extra": 1}, False),
        ("browse_page", {"url": URL}, {**PAGE, "title": None}, False),
        ("browse_page", {"url": URL}, {**PAGE, "text": 1}, False),
        ("browse_page", {"url": URL}, {**PAGE, "links": "x"}, False),
        ("browse_page", {"url": URL}, {**PAGE, "links": [1]}, False),
        (
            "browse_page",
            {"url": URL},
            {k: v for k, v in PAGE.items() if k != "links"},
            False,
        ),
        ("browse_page", {"url": URL}, {"url": URL, "unavailable": True}, True),
        ("browse_page", {"url": URL}, {"url": URL, "unavailable": False}, False),
        (
            "browse_page",
            {"url": URL},
            {"url": "https://other.example/", "unavailable": True},
            False,
        ),
    ],
)
def test_valid_result(name, args, value, valid):
    assert tools.valid_result(name, args, value) is valid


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
        return_value=(
            {"document_id": args["document_id"], "content": "Synthetic source"}
            if name == "read_document"
            else {"titles": ["Synthetic source"]}
        ),
        side_effect=tools.ToolDeniedError() if denied else None,
    )
    monkeypatch.setattr(tools, "gateway_call", gateway)
    histories = []
    sources = [args["document_id"]] if args and not denied else []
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
        assert result.status_code == 200 and result.json() == {
            "reply": orchestration.SOURCE_ACCESS_DENIED
        }
        assert roles == ["orchestrator", "research", "research", "orchestrator"]
        assert "access_denied" in str(histories[2][1])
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
            "Invalid tool result",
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
    with pytest.raises(ValueError, match="^Invalid tool result$"):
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
        return body + b" " * (262144 - len(body))

    response.read.side_effect = read
    assert tools.gateway_call(TOKEN, "list_demo_catalog", {}) == {"titles": ["é"]}


# Verify missing media type and incompatible content types fail closed.
@pytest.mark.parametrize("media", ["", "text/event-stream"])
def test_wrong_media_type(transport, media):
    _, _, response, _ = transport
    response.getheader.return_value = media
    with pytest.raises(ValueError, match="^Gateway response failed$"):
        tools.gateway_call(TOKEN, "list_demo_catalog", {})


# Constrain model-generated document identifiers to the same corpus enforced at execution.
def test_document_schema_enum():
    read, *_ = tools.ProtectedTools(TOKEN).tools()
    assert read.tool_spec["inputSchema"]["json"]["properties"]["document_id"][
        "enum"
    ] == ["doc-a", "doc-b"]


SEARCH = {
    "query": "inverter",
    "results": [{"source_id": "rep-ev001", "title": "T", "passage": "P"}],
}
ROWS = {"columns": ["name"], "rows": [["Alma Reyes"]]}
TRACE = {
    "entity_id": "S01",
    "type": "site",
    "label": "Aurora",
    "neighbors": [
        {
            "relation": "has equipment",
            "entity_id": "E011",
            "type": "equipment",
            "label": "inverter",
        }
    ],
}


# Verify investigation tools use the demo target, their own timeouts and validate result shapes.
@pytest.mark.parametrize(
    "name,args,value,valid",
    [
        ("search_reports", {"query": "inverter"}, SEARCH, True),
        ("search_reports", {"query": "inverter"}, {**SEARCH, "query": "other"}, False),
        ("search_reports", {"query": "inverter"}, {**SEARCH, "extra": 1}, False),
        (
            "search_reports",
            {"query": "inverter"},
            {
                **SEARCH,
                "results": [{"source_id": "../x", "title": "T", "passage": "P"}],
            },
            False,
        ),
        (
            "search_reports",
            {"query": "inverter"},
            {**SEARCH, "results": [SEARCH["results"][0]] * 4},
            False,
        ),
        ("query_employees", {"sql": "SELECT 1"}, ROWS, True),
        ("query_employees", {"sql": "SELECT 1"}, {**ROWS, "truncated": True}, True),
        ("query_employees", {"sql": "SELECT 1"}, {**ROWS, "truncated": False}, False),
        ("query_employees", {"sql": "SELECT 1"}, {**ROWS, "columns": [1]}, False),
        ("query_employees", {"sql": "SELECT 1"}, {**ROWS, "rows": ["x"]}, False),
        ("trace_relationships", {"entity_id": "S01"}, TRACE, True),
        ("trace_relationships", {"entity_id": "S02"}, TRACE, False),
        (
            "trace_relationships",
            {"entity_id": "S01"},
            {**TRACE, "neighbors": [{"relation": "x"}]},
            False,
        ),
        ("trace_relationships", {"entity_id": "S01"}, {**TRACE, "label": 1}, False),
    ],
)
def test_investigation_results(transport, name, args, value, valid):
    factory, conn, _response, reply = transport
    reply(content(value))
    if valid:
        assert tools.gateway_call(TOKEN, name, args) == value
        factory.assert_called_once_with(HOST, timeout=tools.TOOLS[name][2])
        assert (
            json.loads(conn.request.call_args.kwargs["body"])["params"]["name"]
            == f"demo___{name}"
        )
    else:
        with pytest.raises(ValueError, match="^Invalid tool result$"):
            tools.gateway_call(TOKEN, name, args)


# Verify investigation tools bound free-text arguments and call budgets before Gateway dispatch.
@pytest.mark.parametrize(
    "name,args,limit",
    [
        ("search_reports", {"query": "inverter"}, 3),
        ("query_employees", {"sql": "SELECT 1"}, 4),
        ("trace_relationships", {"entity_id": "S01"}, 4),
    ],
)
def test_investigation_budgets_and_arguments(
    runtime_resources, monkeypatch, name, args, limit
):
    value = {
        "search_reports": SEARCH,
        "query_employees": ROWS,
        "trace_relationships": TRACE,
    }[name]
    call = Mock(return_value=value)
    monkeypatch.setattr(tools, "gateway_call", call)
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    for _ in range(limit):
        invocation.call(name, args)
    assert json.loads(invocation.call(name, args)) == tools.LIMIT_REACHED
    assert call.call_count == limit
    field = next(iter(args))
    for bad in ({}, {field: 1}, {field: " "}, {field: "x" * 501}, {**args, "extra": 1}):
        with pytest.raises(ValueError, match="^Tool unavailable$"):
            tools.ProtectedTools(TOKEN).call(name, bad)
    assert call.call_count == limit


# Verify the records budget is shared by SQL and graph, and reports cite only returned sources.
def test_shared_records_budget_and_report_sources(runtime_resources, monkeypatch):
    results = {
        "search_reports": SEARCH,
        "query_employees": ROWS,
        "trace_relationships": TRACE,
    }
    monkeypatch.setattr(
        tools, "gateway_call", Mock(side_effect=lambda _, name, a: results[name])
    )
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    invocation.call("search_reports", {"query": "inverter"})
    assert invocation.sources == {"rep-ev001"}
    for _ in range(2):
        invocation.call("query_employees", {"sql": "SELECT 1"})
        invocation.call("trace_relationships", {"entity_id": "S01"})
    assert (
        json.loads(invocation.call("query_employees", {"sql": "SELECT 1"}))
        == tools.LIMIT_REACHED
    )


# Verify research cancels malformed report searches and the agent exposes the new tools.
def test_search_hook_and_tool_list():
    invocation = tools.ProtectedTools(TOKEN)
    event = Mock(
        tool_use={"name": "search_reports", "input": {"query": "solar"}},
        cancel_tool=False,
    )
    invocation.before_tool(event)
    assert event.cancel_tool is False
    event = Mock(
        tool_use={"name": "search_reports", "input": {"query": ""}}, cancel_tool=False
    )
    invocation.before_tool(event)
    assert event.cancel_tool == "Invalid tool request"
    names = {item.tool_name for item in tools.ProtectedTools(TOKEN).tools()}
    assert {"search_reports", "query_employees", "trace_relationships"} <= names


# Verify denied free-text investigation requests are logged without their arguments.
def test_denied_investigation_arguments_are_not_logged(
    runtime_resources, monkeypatch, caplog
):
    monkeypatch.setattr(tools, "gateway_call", Mock(side_effect=tools.ToolDeniedError))
    invocation = tools.ProtectedTools(TOKEN)
    result = json.loads(invocation.call("query_employees", {"sql": "SELECT secret"}))
    assert result["error"] == "access_denied"
    assert caplog.messages == []


# Verify SQL allows time for Aurora to resume and the graph keeps a short timeout.
def test_investigation_timeouts():
    assert {
        name: tools.TOOLS[name][2]
        for name in ("search_reports", "query_employees", "trace_relationships")
    } == {
        "search_reports": 15,
        "query_employees": 65,
        "trace_relationships": 10,
    }


# Pass a correctable investigation error to the model, and only for investigation tools.
@pytest.mark.parametrize(
    "name,args,value,valid",
    [
        ("query_employees", {"sql": "SELECT"}, INVALID, True),
        ("trace_relationships", {"entity_id": "X"}, INVALID, True),
        ("search_reports", {"query": "x"}, INVALID, True),
        ("query_employees", {"sql": "SELECT"}, {**INVALID, "extra": 1}, False),
        ("query_employees", {"sql": "SELECT"}, {**INVALID, "error": "denied"}, False),
        ("query_employees", {"sql": "SELECT"}, {**INVALID, "hint": 1}, False),
        ("query_employees", {"sql": "SELECT"}, {**INVALID, "hint": "x" * 200}, True),
        ("query_employees", {"sql": "SELECT"}, {**INVALID, "hint": "x" * 201}, False),
        ("read_document", {"document_id": "doc-a"}, INVALID, False),
        ("browse_page", {"url": URL}, INVALID, False),
        ("execute_python", {"code": "x"}, INVALID, False),
    ],
)
def test_correctable_investigation_error(name, args, value, valid):
    assert tools.valid_result(name, args, value) is valid


# Return a correctable error to the model without recording a citable source.
@pytest.mark.parametrize(
    "name,args",
    [
        ("search_reports", {"query": "EV012"}),
        ("query_employees", {"sql": "SELECT 1"}),
        ("trace_relationships", {"entity_id": "X"}),
    ],
)
def test_correctable_error_reaches_model(monkeypatch, name, args):
    monkeypatch.setattr(tools, "gateway_call", Mock(return_value=INVALID))
    monkeypatch.setattr(tools, "check", Mock(return_value=Decision.ALLOWED))
    invocation = tools.ProtectedTools(TOKEN)
    assert json.loads(invocation.call(name, args)) == INVALID
    assert invocation.failure is None
    assert invocation.sources == set()


# Accept a search with the maximum three results and arguments at their length limits.
def test_investigation_boundaries():
    hit = SEARCH["results"][0]
    three = {"query": "inverter", "results": [hit] * 3}
    assert tools.valid_result("search_reports", {"query": "inverter"}, three)
    assert not tools.valid_result(
        "search_reports", {"query": "inverter"}, {**three, "results": [hit] * 4}
    )
    for name, (field, limit) in tools.TEXT_ARGUMENTS.items():
        assert tools.valid_text(name, {field: "x" * limit})
        assert not tools.valid_text(name, {field: "x" * (limit + 1)})
