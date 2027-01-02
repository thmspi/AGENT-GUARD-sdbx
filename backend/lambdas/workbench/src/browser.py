"""Controlled browsing behind the tool Gateway.

Purpose:
    Read one public reference page through the deployment's VPC-hosted AgentCore
    Browser, whose DNS Firewall allows only reviewed domains, after Gateway
    policy authorizes the caller.

Responsibilities:
    - Accept only HTTPS URLs on named hosts, before and after redirects.
    - Drive the browser over its signed automation stream with bounded commands.
    - Bound page text and links, and stop the session after every call.
"""

import hashlib
import json
import logging
import os
import re
import time
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.config import Config
from websockets.sync.client import connect

LOGGER = logging.getLogger(__name__)
HOST = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
MAX_TEXT_CHARACTERS = 8000
MAX_LINKS = 20
SESSION_SECONDS = 60
COMMAND_SECONDS = 10
# Read only rendered text and same-site link targets; pages cannot pass data back otherwise.
EXTRACT = Path(__file__).with_name("page_content.js").read_text()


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


def source_id(url):
    return "web-" + hashlib.sha256(url.encode()).hexdigest()[:12]


def client():
    return boto3.client(
        "bedrock-agentcore",
        region_name=os.environ["AWS_REGION"],
        config=Config(
            connect_timeout=3,
            read_timeout=10,
            retries={"total_max_attempts": 1},
        ),
    )


def signed_headers(endpoint, credentials):
    request = AWSRequest(method="GET", url="https://" + endpoint.removeprefix("wss://"))
    SigV4Auth(credentials, "bedrock-agentcore", os.environ["AWS_REGION"]).add_auth(
        request
    )
    return {key: value for key, value in request.headers.items()}


class Session:
    """One browser session for one call; page content is untrusted model input."""

    def __init__(self):
        self.client = None
        self.session = None
        self.stream = None
        self.page = None
        self.message_id = 0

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
            browserIdentifier=os.environ["BROWSER_ID"],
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

    def read(self, url):
        self.open()
        # DNS Firewall and the Chrome allowlist surface as a navigation errorText.
        if "errorText" in self.command("Page.navigate", {"url": url}, self.page):
            return {"url": url, "unavailable": True}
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
            "source_id": source_id(page["url"]),
            "url": page["url"],
            "title": page["title"][:200],
            "text": page["text"][:MAX_TEXT_CHARACTERS],
            "links": links[:MAX_LINKS],
        }
        if len(page["text"]) > MAX_TEXT_CHARACTERS:
            output["text_truncated"] = True
        return output

    def close(self):
        stream, self.stream = self.stream, None
        session, self.session = self.session, None
        stop_failed = False
        # The session timeout still bounds a browser that cannot be stopped here.
        if session is not None:
            try:
                self.client.stop_browser_session(
                    browserIdentifier=os.environ["BROWSER_ID"], sessionId=session
                )
            except Exception as error:  # noqa: BLE001 - retain the quota slot if session cleanup fails
                LOGGER.warning("Browser session stop failed: %s", type(error).__name__)
                stop_failed = True
        if stream is not None:
            try:
                stream.close()
            except Exception as error:  # noqa: BLE001 - cleanup must not mask the result
                LOGGER.warning("Browser stream close failed: %s", type(error).__name__)
        if stop_failed:
            raise RuntimeError("Session cleanup failed")


def visit(url):
    """Open one page in a fresh session and return its bounded public content."""
    if not public_url(url):
        raise ValueError
    session = Session()
    try:
        return session.read(url)
    finally:
        session.close()
