"""Authenticated synthetic MCP tools.

Purpose:
    Carry the original caller credential to the deployment-selected Gateway.

Responsibilities:
    - Bind two fixed tool schemas to a fresh invocation outside model messages.
    - Record the documents read so specialist citations can be verified.
    - Enforce bounded, sequential tool calls and validate Gateway responses.
    - Preserve policy denials and safety failures without exposing provider details.
"""

import http.client
import json
import logging
import re
from contextlib import closing
from typing import Literal
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.concurrency import run_in_threadpool
from strands import tool
from strands.hooks import BeforeModelCallEvent, BeforeToolCallEvent

from capabilities import resource
from safety import Decision, check

LOGGER = logging.getLogger(__name__)


class ToolDeniedError(Exception):
    pass


class ToolSafetyError(Exception):
    pass


def authorization(headers):
    values = [value for name, value in headers.raw if name.lower() == b"authorization"]
    if len(values) != 1 or len(values[0]) > 10240:
        raise ValueError("Invalid authorization header")
    value = values[0]
    if value[:7].lower() != b"bearer " or not re.fullmatch(
        rb"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", value[7:]
    ):
        raise ValueError("Invalid authorization header")
    return value.decode()


def gateway_call(credential, name, arguments):
    url = urlsplit(resource("tools_url"))
    region = resource("region")
    if (
        url.scheme != "https"
        or url.path != "/mcp"
        or url.query
        or url.fragment
        or not re.fullmatch(
            rf"[a-z0-9-]+\.gateway\.bedrock-agentcore\.{re.escape(region)}\.amazonaws\.com",
            url.netloc,
        )
    ):
        raise ValueError("Invalid Gateway configuration")
    request_id = str(uuid4())
    conn = http.client.HTTPSConnection(url.netloc, timeout=5)
    try:
        # AgentCore Gateway supports standalone MCP tools/call JSON-RPC requests.
        conn.request(
            "POST",
            "/mcp",
            body=json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "method": "tools/call",
                    "params": {"name": f"demo___{name}", "arguments": arguments},
                }
            ).encode(),
            headers={
                "Authorization": credential,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        with closing(conn.getresponse()) as response:
            if (
                response.status != 200
                or response.getheader("Content-Type", "").partition(";")[0].strip()
                != "application/json"
            ):
                raise ValueError("Gateway response failed")
            body = response.read(16385)
            if len(body) > 16384:
                raise ValueError("Gateway response too large")
            envelope = json.loads(body)
    finally:
        conn.close()
    if (
        not isinstance(envelope, dict)
        or envelope.get("jsonrpc") != "2.0"
        or envelope.get("id") != request_id
    ):
        raise ValueError("Invalid Gateway response")
    if "error" in envelope:
        error = envelope["error"]
        if isinstance(error, dict) and error.get("code") == -32002:
            raise ToolDeniedError
        raise ValueError("Gateway response failed")
    result = envelope["result"]
    content = result["content"]
    if (
        not isinstance(content, list)
        or len(content) != 1
        or content[0]["type"] != "text"
    ):
        raise ValueError("Invalid tool result")
    passage = content[0]["text"]
    failed = result.get("isError", False)
    if failed is True and passage.startswith(
        "AuthorizeActionException - Tool Execution Denied:"
    ):
        raise ToolDeniedError
    if failed is not False:
        raise ValueError("Tool execution failed")
    value = json.loads(passage)
    if name == "read_document":
        if (
            not isinstance(value, dict)
            or set(value) != {"document_id", "content"}
            or value["document_id"] != arguments["document_id"]
            or not isinstance(value["content"], str)
            or not value["content"].strip()
        ):
            raise ValueError("Invalid document response")
    elif (
        not isinstance(value, dict)
        or set(value) != {"titles"}
        or not isinstance(value["titles"], list)
        or not all(
            isinstance(title, str) and title.strip() for title in value["titles"]
        )
    ):
        raise ValueError("Invalid catalogue response")
    return json.dumps(value, ensure_ascii=False)


class ProtectedTools:
    def __init__(self, credential):
        self.credential = credential
        self.failure = None
        self.calls = 0
        self.model_calls = 0
        # Document IDs this request read successfully; research may cite only these.
        self.sources = set()

    def register_hooks(self, registry):
        registry.add_callback(BeforeModelCallEvent, self.before_model)
        registry.add_callback(BeforeToolCallEvent, self.before_tool)

    def before_model(self, event):
        self.model_calls += 1
        if self.failure is not None:
            raise self.failure
        if self.model_calls > 3:
            raise ValueError("Model call limit exceeded")

    def before_tool(self, event):
        name = event.tool_use["name"]
        arguments = event.tool_use["input"]
        if name not in ("list_demo_catalog", "read_document"):
            # Other agents' tools and structured output are bounded by their RoleGuard.
            return
        if self.failure is not None:
            event.cancel_tool = "Tool unavailable"
        elif not (
            (name == "list_demo_catalog" and arguments == {})
            or (
                name == "read_document"
                and isinstance(arguments, dict)
                and set(arguments) == {"document_id"}
                and arguments["document_id"] in ("doc-a", "doc-b")
            )
        ):
            LOGGER.warning("Rejected invalid model tool request")
            self.failure = ToolDeniedError()
            event.cancel_tool = "Invalid tool request"

    def call(self, name, arguments):
        if self.failure is not None:
            raise self.failure
        try:
            if self.calls >= 2:
                raise ValueError
            self.calls += 1
            passage = gateway_call(self.credential, name, arguments)
            decision = check(passage, "INPUT")
            if decision == Decision.BLOCKED:
                raise ToolSafetyError
            if decision != Decision.ALLOWED:
                raise ValueError
            if name == "read_document":
                self.sources.add(arguments["document_id"])
            return passage
        except ToolDeniedError:
            # Arguments were validated against the fixed tool schema before the call.
            LOGGER.warning(
                "Gateway denied model tool request: %s %s", name, json.dumps(arguments)
            )
            self.failure = ToolDeniedError()
        except ToolSafetyError:
            self.failure = ToolSafetyError()
        except (
            OSError,
            http.client.HTTPException,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
        ):
            self.failure = ValueError("Tool unavailable")
        raise self.failure

    def tools(self):
        @tool
        async def read_document(document_id: Literal["doc-a", "doc-b"]) -> str:
            """Read an authorized synthetic document with its source ID (doc-a or doc-b)."""
            return await run_in_threadpool(
                self.call, "read_document", {"document_id": document_id}
            )

        @tool
        async def list_demo_catalog() -> str:
            """List the titles of the authorized synthetic catalogue."""
            return await run_in_threadpool(self.call, "list_demo_catalog", {})

        return [read_document, list_demo_catalog]
