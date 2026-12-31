"""Authenticated Gateway-governed MCP tools.

Purpose:
    Carry the original caller credential to the deployment-selected Gateway, so
    Cedar policy authorizes every document, browser and sandbox call per user.

Responsibilities:
    - Bind fixed tool schemas to a fresh invocation outside model messages.
    - Record the documents, report passages and pages read so specialist citations can be verified.
    - Enforce per-tool call bounds and validate Gateway responses.
    - Preserve policy denials and safety failures without exposing provider details.
"""

import base64
import hashlib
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

import activity
import telemetry
from capabilities import resource
from safety import Decision, check

LOGGER = logging.getLogger(__name__)
# Gateway target, per-request call budget and transport timeout of each governed tool.
TOOLS = {
    "read_document": ("demo", "documents", 5),
    "list_demo_catalog": ("demo", "documents", 5),
    "browse_page": ("workbench", "browse_page", 45),
    "execute_python": ("workbench", "execute_python", 45),
    # Knowledge Base retrieval, and SQL that may wait for Aurora to resume from auto-pause.
    "search_reports": ("demo", "reports", 15),
    "query_employees": ("demo", "records", 35),
    "trace_relationships": ("demo", "records", 10),
}
# These profiles mirror Cedar; Gateway independently authorizes every actual call.
PROFILE_TOOLS = {
    "reader": frozenset(
        {"read_document", "execute_python", "search_reports", "trace_relationships"}
    ),
    "evaluator": frozenset(TOOLS),
    "elevated": frozenset(TOOLS),
}
PROFILE_DOCUMENTS = {
    "reader": "doc-a",
    "evaluator": "doc-b",
    "elevated": "doc-a, doc-b",
}


def caller_profile(credential):
    """Read groups only after Runtime's native JWT validation; never grant ambiguous profiles."""
    try:
        payload = credential.split(".")[1]
        claims = json.loads(
            base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        )
        groups = claims.get("cognito:groups")
        if (
            isinstance(groups, list)
            and len(groups) == 1
            and isinstance(groups[0], str)
            and groups[0] in PROFILE_TOOLS
        ):
            return groups[0]
    except AttributeError, IndexError, TypeError, ValueError:
        pass
    return None


LIMITS = {
    "documents": 2,
    "browse_page": 3,
    "execute_python": 2,
    "reports": 3,
    "records": 4,
}
# Single text argument and its maximum length for each investigation tool.
TEXT_ARGUMENTS = {
    "search_reports": ("query", 200),
    "query_employees": ("sql", 500),
    "trace_relationships": ("entity_id", 40),
}
MAX_RESPONSE_BYTES = 262144
LIMIT_REACHED = {
    "error": "limit_reached",
    "hint": "This request has used every call of this tool; answer from the evidence you already have.",
}
MAX_CODE_CHARACTERS = 8000
MAX_URL_CHARACTERS = 2048
SOURCE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class ToolDeniedError(Exception):
    pass


class ToolSafetyError(Exception):
    pass


class ToolTimeoutError(ValueError):
    """The Gateway did not answer within the tool's time limit."""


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


def valid_passage(item):
    return (
        isinstance(item, dict)
        and set(item) == {"source_id", "title", "passage"}
        and all(isinstance(field, str) for field in item.values())
        and bool(SOURCE_ID.fullmatch(item["source_id"]))
    )


def valid_text(name, arguments):
    field, limit = TEXT_ARGUMENTS[name]
    return (
        isinstance(arguments, dict)
        and set(arguments) == {field}
        and isinstance(arguments[field], str)
        and 0 < len(arguments[field].strip())
        and len(arguments[field]) <= limit
    )


def valid_result(name, arguments, value):
    if not isinstance(value, dict):
        return False
    # The target's fixed hint for an argument the model may correct within its budget.
    if name in TEXT_ARGUMENTS and set(value) == {"error", "hint"}:
        return (
            value["error"] == "invalid_request"
            and isinstance(value["hint"], str)
            and len(value["hint"]) <= 200
        )
    if name == "read_document":
        return (
            set(value) == {"document_id", "content"}
            and value["document_id"] == arguments["document_id"]
            and isinstance(value["content"], str)
            and bool(value["content"].strip())
        )
    if name == "list_demo_catalog":
        return (
            set(value) == {"titles"}
            and isinstance(value["titles"], list)
            and all(
                isinstance(title, str) and title.strip() for title in value["titles"]
            )
        )
    if name == "search_reports":
        return (
            set(value) == {"query", "results"}
            and value["query"] == arguments["query"]
            and isinstance(value["results"], list)
            and len(value["results"]) <= 3
            and all(valid_passage(item) for item in value["results"])
        )
    if name == "query_employees":
        return (
            {"columns", "rows"} <= set(value) <= {"columns", "rows", "truncated"}
            and value.get("truncated", True) is True
            and isinstance(value["columns"], list)
            and all(isinstance(column, str) for column in value["columns"])
            and isinstance(value["rows"], list)
            and all(isinstance(row, list) for row in value["rows"])
        )
    if name == "trace_relationships":
        return (
            set(value) == {"entity_id", "type", "label", "neighbors"}
            and value["entity_id"] == arguments["entity_id"]
            and isinstance(value["type"], str)
            and isinstance(value["label"], str)
            and isinstance(value["neighbors"], list)
            and all(
                isinstance(item, dict)
                and set(item) == {"relation", "entity_id", "type", "label"}
                and all(isinstance(field, str) for field in item.values())
                for item in value["neighbors"]
            )
        )
    if name == "execute_python":
        flags = set(value) - {"stdout", "stderr", "exit_code"}
        return (
            {"stdout", "stderr", "exit_code"} <= set(value)
            and flags <= {"stdout_truncated", "stderr_truncated"}
            and all(value[flag] is True for flag in flags)
            and isinstance(value["stdout"], str)
            and isinstance(value["stderr"], str)
            and type(value["exit_code"]) is int
        )
    if set(value) == {"url", "unavailable"}:
        return value["url"] == arguments["url"] and value["unavailable"] is True
    fields = {"source_id", "url", "title", "text", "links"}
    return (
        fields <= set(value) <= fields | {"text_truncated"}
        and value.get("text_truncated", True) is True
        and all(isinstance(value[key], str) for key in ("url", "title", "text"))
        and value["source_id"]
        == "web-" + hashlib.sha256(value["url"].encode()).hexdigest()[:12]
        and isinstance(value["links"], list)
        and all(isinstance(link, str) for link in value["links"])
    )


def gateway_call(credential, name, arguments):
    target, _, timeout = TOOLS[name]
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
    conn = http.client.HTTPSConnection(url.netloc, timeout=timeout)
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
                    "params": {"name": f"{target}___{name}", "arguments": arguments},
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
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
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
    if not valid_result(name, arguments, value):
        raise ValueError("Invalid tool result")
    return value


class ProtectedTools:
    def __init__(self, credential):
        self.credential = credential
        self.failure = None
        self.denials = 0
        self.calls = dict.fromkeys(LIMITS, 0)
        # Document IDs and page source IDs this request read; research may cite only these.
        self.sources = set()
        self.retrieved = set()

    def register_hooks(self, registry):
        registry.add_callback(BeforeModelCallEvent, self.before_model)
        registry.add_callback(BeforeToolCallEvent, self.before_tool)

    def before_model(self, event):
        # Stop research after a tool failure; its RoleGuard bounds the model calls.
        if self.failure is not None:
            raise self.failure

    def before_tool(self, event):
        name = event.tool_use["name"]
        arguments = event.tool_use["input"]
        if name not in (
            "list_demo_catalog",
            "read_document",
            "browse_page",
            "search_reports",
        ):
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
            or (name == "search_reports" and valid_text(name, arguments))
            or (
                name == "browse_page"
                and isinstance(arguments, dict)
                and set(arguments) == {"url"}
                and isinstance(arguments["url"], str)
                and 0 < len(arguments["url"]) <= MAX_URL_CHARACTERS
            )
        ):
            LOGGER.warning("Rejected invalid model tool request")
            self.failure = ToolDeniedError()
            event.cancel_tool = "Invalid tool request"

    def call(self, name, arguments):
        if self.failure is not None:
            raise self.failure
        budget = TOOLS[name][1]
        if self.calls[budget] >= LIMITS[budget]:
            # The bound holds without a Gateway call; the model answers from what it has.
            return json.dumps(LIMIT_REACHED)
        try:
            if (
                name == "execute_python"
                and not (
                    isinstance(arguments["code"], str)
                    and arguments["code"].strip()
                    and len(arguments["code"]) <= MAX_CODE_CHARACTERS
                )
            ) or (name in TEXT_ARGUMENTS and not valid_text(name, arguments)):
                raise ValueError
            self.calls[budget] += 1
            value = gateway_call(self.credential, name, arguments)
            passage = json.dumps(value, ensure_ascii=False)
            with telemetry.stage("tool_result"):
                decision = activity.checked(check, passage, "INPUT", "safety_tool")
            if decision == Decision.BLOCKED:
                raise ToolSafetyError
            if decision != Decision.ALLOWED:
                raise ValueError
            if name == "read_document":
                self.sources.add(arguments["document_id"])
            elif name == "search_reports" and "results" in value:
                self.sources.update(item["source_id"] for item in value["results"])
            elif name == "browse_page" and "source_id" in value:
                self.sources.add(value["source_id"])
                self.retrieved.add(name)
            elif (name == "list_demo_catalog" and "titles" in value) or (
                name == "query_employees" and value.get("rows")
            ):
                self.retrieved.add(name)
            return passage
        except ToolDeniedError:
            # The denied target returned no evidence; other authorized work may continue.
            self.denials += 1
            return json.dumps(
                {
                    "error": "access_denied",
                    "hint": "This account cannot access that tool or document. Explain the missing permission and continue with authorized evidence.",
                }
            )
        except ToolSafetyError:
            self.failure = ToolSafetyError()
        except TimeoutError:
            self.failure = ToolTimeoutError("Tool unavailable")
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

        @tool
        async def browse_page(url: str) -> str:
            """Open one public HTTPS page and return its source_id, final url, title, text and links. Only Wikipedia, dictionaries, known news media and technical documentation sites are reachable; other pages return unavailable."""
            return await run_in_threadpool(self.call, "browse_page", {"url": url})

        @tool
        async def execute_python(code: str) -> str:
            """Run self-contained Python in a network-isolated sandbox and return stdout, stderr and the exit code. Embed every input value in the code."""
            return await run_in_threadpool(self.call, "execute_python", {"code": code})

        @tool
        async def search_reports(query: str) -> str:
            """Search the synthetic maintenance and monthly generation reports by keywords and return up to three matching passages, each with its source_id."""
            return await run_in_threadpool(
                self.call, "search_reports", {"query": query}
            )

        @tool
        async def query_employees(sql: str) -> str:
            """Run one read-only PostgreSQL SELECT over the synthetic tables sites(id, name, kind, region), employees(id, name, role, team), equipment(id, site_id, component), assignments(employee_id, site_id), events(id, site_id, equipment_id, employee_id, event_date, cause, outcome, kwh_lost) and readings(site_id, month, kwh). Returns at most 50 rows."""
            return await run_in_threadpool(self.call, "query_employees", {"sql": sql})

        @tool
        async def trace_relationships(entity_id: str) -> str:
            """Return the entities directly linked to a site (S01), equipment (E011), employee (P01), event (EV001) or report (rep-ev001) ID."""
            return await run_in_threadpool(
                self.call, "trace_relationships", {"entity_id": entity_id}
            )

        return [
            read_document,
            list_demo_catalog,
            browse_page,
            execute_python,
            search_reports,
            query_employees,
            trace_relationships,
        ]
