"""Controlled browsing for the research specialist.

Purpose:
    Read public reference pages through the deployment's VPC-hosted AgentCore
    Browser, whose DNS Firewall allows only reviewed domains.

Responsibilities:
    - Accept only HTTPS URLs on named hosts, before and after redirects.
    - Drive the browser over its signed automation stream with bounded commands.
    - Bound visits, page text and links, safety-check output and always stop the session.
"""

import hashlib
import json
import logging
import re
import time
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from starlette.concurrency import run_in_threadpool
from strands import tool
from websockets.sync.client import connect

from capabilities import resource
from protected_tools import ToolSafetyError
from safety import Decision, check

LOGGER = logging.getLogger(__name__)
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
MAX_VISITS = 3
MAX_TEXT_CHARACTERS = 8000
MAX_LINKS = 20
SESSION_SECONDS = 120
COMMAND_SECONDS = 10
# Read only rendered text and same-site link targets; pages cannot pass data back otherwise.
EXTRACT = (
    "JSON.stringify({url: location.href, title: document.title,"
    " text: document.body ? document.body.innerText : '',"
    " links: Array.from(document.links, a => a.href)})"
)


def public_url(url):
    """Accept only HTTPS URLs on a named public host; DNS Firewall decides the domain."""
    if not isinstance(url, str) or len(url) > 2048:
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    # IP literals fail HOST because the last label must be alphabetic.
    return (
        parts.scheme == "https"
        and port is None
        and parts.username is None
        and parts.password is None
        and HOST.fullmatch(parts.hostname or "") is not None
    )


def client():
    return boto3.client(
        "bedrock-agentcore",
        region_name=resource("region"),
        config=Config(
            connect_timeout=3,
            read_timeout=10,
            retries={"total_max_attempts": 1},
        ),
    )


def signed_headers(endpoint, credentials):
    request = AWSRequest(method="GET", url="https://" + endpoint.removeprefix("wss://"))
    SigV4Auth(credentials, "bedrock-agentcore", resource("region")).add_auth(request)
    return {key: value for key, value in request.headers.items()}


class WebBrowser:
    """One request's browser session; page content is untrusted model input."""

    def __init__(self):
        self.client = None
        self.session = None
        self.stream = None
        self.page = None
        self.message_id = 0
        self.visits = 0
        self.failure = None
        # Page IDs this request read successfully; research may cite only these.
        self.sources = set()

    def command(self, method, params=None, session=None):
        self.message_id += 1
        message = {"id": self.message_id, "method": method, "params": params or {}}
        if session is not None:
            message["sessionId"] = session
        self.stream.send(json.dumps(message))
        deadline = time.monotonic() + COMMAND_SECONDS
        while True:
            reply = json.loads(self.stream.recv(timeout=deadline - time.monotonic()))
            # Events and replies to other commands share the stream.
            if reply.get("id") == self.message_id:
                if "error" in reply:
                    raise ValueError
                return reply["result"]

    def open(self):
        self.client = client()
        response = self.client.start_browser_session(
            browserIdentifier=resource("browser_id"),
            name=f"research-{uuid4().hex[:12]}",
            sessionTimeoutSeconds=SESSION_SECONDS,
        )
        self.session = response["sessionId"]
        endpoint = response["streams"]["automationStream"]["streamEndpoint"]
        if urlsplit(endpoint).scheme != "wss":
            raise ValueError
        credentials = boto3.Session().get_credentials().get_frozen_credentials()
        self.stream = connect(
            endpoint,
            additional_headers=signed_headers(endpoint, credentials),
            open_timeout=COMMAND_SECONDS,
            max_size=2**21,
            proxy=None,
        )
        targets = self.command("Target.getTargets")["targetInfos"]
        page = next((t["targetId"] for t in targets if t["type"] == "page"), None)
        if page is None:
            page = self.command("Target.createTarget", {"url": "about:blank"})[
                "targetId"
            ]
        self.page = self.command(
            "Target.attachToTarget", {"targetId": page, "flatten": True}
        )["sessionId"]

    def evaluate(self, expression):
        result = self.command(
            "Runtime.evaluate",
            {"expression": expression, "returnByValue": True},
            self.page,
        )
        if "exceptionDetails" in result:
            raise ValueError
        return result["result"]["value"]

    def visit(self, url):
        if self.failure is not None:
            raise self.failure
        try:
            if not public_url(url) or self.visits >= MAX_VISITS:
                raise ValueError
            self.visits += 1
            if self.session is None:
                self.open()
            # DNS Firewall and the Chrome allowlist surface as a navigation errorText.
            if "errorText" in self.command("Page.navigate", {"url": url}, self.page):
                return json.dumps({"url": url, "unavailable": True})
            deadline = time.monotonic() + COMMAND_SECONDS
            while self.evaluate("document.readyState") != "complete":
                if time.monotonic() > deadline:
                    raise TimeoutError
                time.sleep(0.2)
            page = json.loads(self.evaluate(EXTRACT))
            if not public_url(page["url"]) or not all(
                isinstance(page[key], str) for key in ("title", "text")
            ):
                raise ValueError
            links = []
            for link in page["links"]:
                link = link.partition("#")[0]
                if public_url(link) and len(link) <= 300 and link not in links:
                    links.append(link)
            output = {
                "source_id": "web-"
                + hashlib.sha256(page["url"].encode()).hexdigest()[:12],
                "url": page["url"],
                "title": page["title"][:200],
                "text": page["text"][:MAX_TEXT_CHARACTERS],
                "links": links[:MAX_LINKS],
            }
            if len(page["text"]) > MAX_TEXT_CHARACTERS:
                output["text_truncated"] = True
            text = json.dumps(output, ensure_ascii=False)
            decision = check(text, "INPUT")
            if decision == Decision.BLOCKED:
                raise ToolSafetyError
            if decision != Decision.ALLOWED:
                raise ValueError
            self.sources.add(output["source_id"])
            return text
        except ToolSafetyError:
            self.failure = ToolSafetyError()
        except Exception as error:  # noqa: BLE001 - browser failures must stop the request
            LOGGER.warning("Browsing failed: %s", type(error).__name__)
            self.failure = ValueError()
        raise self.failure

    def close(self):
        stream, self.stream = self.stream, None
        session, self.session = self.session, None
        # The session timeout still bounds a browser that cannot be stopped here.
        if session is not None:
            try:
                self.client.stop_browser_session(
                    browserIdentifier=resource("browser_id"), sessionId=session
                )
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the reply
                LOGGER.warning("Browser session stop failed: %s", type(error).__name__)
        if stream is not None:
            try:
                stream.close()
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the reply
                LOGGER.warning("Browser stream close failed: %s", type(error).__name__)

    def tools(self):
        @tool
        async def browse_page(url: str) -> str:
            """Open one public HTTPS page and return its source_id, final url, title, text and links. Only Wikipedia, dictionaries, known news media and technical documentation sites are reachable; other pages return unavailable."""
            return await run_in_threadpool(self.visit, url)

        return [browse_page]
