"""Controlled browser regressions.

Purpose:
    Verify bounded browsing of public pages without AWS or a real browser.

Responsibilities:
    - Verify session lifecycle, signed stream connection and CDP command handling.
    - Verify URL, redirect, link and size limits, blocked-domain results and fail-closed errors.
"""

import asyncio
import hashlib
import json
from unittest.mock import Mock

import pytest

import web_browser
from protected_tools import ToolSafetyError
from safety import Decision

URL = "https://en.wikipedia.org/wiki/Solar_power"
ENDPOINT = "wss://bedrock-agentcore.eu-west-3.amazonaws.com/browser-streams/b/sessions/s1/automation"


class FakeStream:
    """Answer CDP commands like the AgentCore automation stream."""

    def __init__(self, page=None, targets=None):
        self.page = page or {}
        self.targets = (
            targets if targets is not None else [{"type": "page", "targetId": "t1"}]
        )
        self.sent = []
        self.pending = []
        self.ready = ["loading", "complete"]
        self.closed = False
        self.navigate = {"frameId": "f1"}

    def send(self, text):
        message = json.loads(text)
        self.sent.append(message)
        method = message["method"]
        if method == "Target.getTargets":
            result = {"targetInfos": self.targets}
        elif method == "Target.createTarget":
            result = {"targetId": "created"}
        elif method == "Target.attachToTarget":
            result = {"sessionId": "page-session"}
        elif method == "Page.navigate":
            result = self.navigate
        elif message["params"]["expression"] == "document.readyState":
            state = self.ready.pop(0) if len(self.ready) > 1 else self.ready[0]
            result = {"result": {"value": state}}
        else:
            result = {"result": {"value": json.dumps(self.page)}}
        # An unrelated event precedes every reply.
        self.pending += [
            json.dumps({"method": "Page.frameNavigated"}),
            json.dumps({"id": message["id"], "result": result}),
        ]

    def recv(self, timeout):
        assert 0 < timeout <= web_browser.COMMAND_SECONDS
        return self.pending.pop(0)

    def close(self):
        self.closed = True


def source(url):
    return "web-" + hashlib.sha256(url.encode()).hexdigest()[:12]


def page(url=URL, **changes):
    value = {
        "url": url,
        "title": "Solar power",
        "text": "Solar output fell in March.",
        "links": [
            "https://en.wikipedia.org/wiki/Wind_power",
            "https://en.wikipedia.org/wiki/Wind_power#History",
            "http://example.com/plain",
            "https://192.168.1.10/admin",
            "javascript:void(0)",
            "https://en.wikipedia.org/" + "x" * 276,
            "https://en.wikipedia.org/" + "y" * 275,
            "https://www.bbc.com/news",
        ],
    }
    value.update(changes)
    return value


@pytest.fixture
def service(monkeypatch):
    fake = Mock()
    fake.start_browser_session.return_value = {
        "sessionId": "s1",
        "streams": {"automationStream": {"streamEndpoint": ENDPOINT}},
    }
    factory = Mock(return_value=fake)
    monkeypatch.setattr(web_browser.boto3, "client", factory)
    credentials = Mock(access_key="AKIDEXAMPLE", secret_key="secret", token="token")
    session = Mock()
    session.return_value.get_credentials.return_value.get_frozen_credentials.return_value = credentials
    monkeypatch.setattr(web_browser.boto3, "Session", session)
    stream = FakeStream(page())
    connect = Mock(return_value=stream)
    monkeypatch.setattr(web_browser, "connect", connect)
    monkeypatch.setattr(web_browser, "AWSRequest", Mock(wraps=web_browser.AWSRequest))
    monkeypatch.setattr(web_browser.time, "sleep", Mock())
    # Keep a mutated readiness loop from stalling the suite.
    monkeypatch.setattr(web_browser, "COMMAND_SECONDS", 0.5)
    check = Mock(return_value=Decision.ALLOWED)
    monkeypatch.setattr(web_browser, "check", check)
    return fake, factory, connect, stream, check


# Open one signed session on the configured browser and return bounded public content.
def test_visit(service):
    fake, factory, connect, stream, check = service
    browser = web_browser.WebBrowser()
    value = json.loads(browser.visit(URL))
    assert value == {
        "source_id": source(URL),
        "url": URL,
        "title": "Solar power",
        "text": "Solar output fell in March.",
        "links": [
            "https://en.wikipedia.org/wiki/Wind_power",
            "https://en.wikipedia.org/" + "y" * 275,
            "https://www.bbc.com/news",
        ],
    }
    assert browser.sources == {source(URL)}
    check.assert_called_once_with(json.dumps(value), "INPUT")
    assert factory.call_args.args == ("bedrock-agentcore",)
    assert factory.call_args.kwargs["region_name"] == "eu-west-3"
    config = factory.call_args.kwargs["config"]
    assert (config.connect_timeout, config.read_timeout) == (3, 10)
    assert config.retries == {"total_max_attempts": 1}
    start = fake.start_browser_session.call_args.kwargs
    assert start["browserIdentifier"] == "research_browser-abcdefghij"
    assert start["sessionTimeoutSeconds"] == 120
    assert start["name"].startswith("research-") and len(start["name"]) == 21
    assert connect.call_args.args == (ENDPOINT,)
    options = connect.call_args.kwargs
    headers = options["additional_headers"]
    assert headers["Authorization"].startswith(
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/"
    )
    assert "/eu-west-3/bedrock-agentcore/aws4_request" in headers["Authorization"]
    assert headers["X-Amz-Security-Token"] == "token"
    assert "X-Amz-Date" in headers
    assert (options["open_timeout"], options["max_size"], options["proxy"]) == (
        0.5,
        2**21,
        None,
    )
    methods = [(m["method"], m.get("sessionId")) for m in stream.sent]
    assert methods[:3] == [
        ("Target.getTargets", None),
        ("Target.attachToTarget", None),
        ("Page.navigate", "page-session"),
    ]
    assert stream.sent[1]["params"] == {"targetId": "t1", "flatten": True}
    assert stream.sent[2]["params"] == {"url": URL}
    assert [m["id"] for m in stream.sent] == list(range(1, len(stream.sent) + 1))
    assert stream.sent[-1]["params"] == {
        "expression": web_browser.EXTRACT,
        "returnByValue": True,
    }
    assert [m["params"]["expression"] for m in stream.sent[3:-1]] == [
        "document.readyState",
        "document.readyState",
    ]
    assert {m["sessionId"] for m in stream.sent[2:]} == {"page-session"}
    web_browser.time.sleep.assert_called_once_with(0.2)
    request = web_browser.AWSRequest.call_args
    assert request.kwargs == {"method": "GET", "url": ENDPOINT.replace("wss", "https")}


# Reuse the session across visits, create a page target when none exists and stop on close.
def test_session_reuse_and_close(service):
    fake, _, connect, stream, _ = service
    stream.targets = [{"type": "worker", "targetId": "w1"}]
    browser = web_browser.WebBrowser()
    browser.visit(URL)
    other = "https://www.merriam-webster.com/dictionary/solar"
    stream.page = page(other)
    browser.visit(other)
    assert stream.sent[1]["params"] == {"url": "about:blank"}
    assert stream.sent[2]["params"] == {"targetId": "created", "flatten": True}
    connect.assert_called_once()
    fake.start_browser_session.assert_called_once()
    assert browser.sources == {source(URL), source(other)}
    browser.close()
    browser.close()
    fake.stop_browser_session.assert_called_once_with(
        browserIdentifier="research_browser-abcdefghij", sessionId="s1"
    )
    assert stream.closed


# Keep cleanup going when stopping or disconnecting fails, without exposing details.
def test_close_failures(service, caplog):
    fake, _, _, stream, _ = service
    browser = web_browser.WebBrowser()
    browser.visit(URL)
    fake.stop_browser_session.side_effect = RuntimeError("Private")
    stream.close = Mock(side_effect=OSError("Private"))
    browser.close()
    stream.close.assert_called_once_with()
    assert caplog.messages[-2:] == [
        "Browser session stop failed: RuntimeError",
        "Browser stream close failed: OSError",
    ]
    assert "Private" not in caplog.text
    caplog.clear()
    web_browser.WebBrowser().close()
    assert caplog.messages == []


# Refuse non-HTTPS, IP-literal, credentialed, ported and malformed URLs before navigating.
@pytest.mark.parametrize(
    "url",
    [
        "",
        None,
        "http://en.wikipedia.org/wiki/Solar",
        "https://169.254.169.254/latest/meta-data",
        "https://[::1]/",
        "https://localhost/",
        "https://user:pass@en.wikipedia.org/",
        "https://en.wikipedia.org:8443/",
        "https://en.wikipedia.org:bad/",
        "file:///etc/passwd",
        "https://-bad-.org/",
        "https://en.wikipedia.org/" + "x" * 2024,
    ],
)
def test_rejects_urls(service, url):
    fake, _, _, _, _ = service
    browser = web_browser.WebBrowser()
    with pytest.raises(ValueError):
        browser.visit(url)
    fake.start_browser_session.assert_not_called()
    with pytest.raises(ValueError):
        browser.visit(URL)


# Accept the longest allowed URL and stop after the visit limit.
def test_visit_bounds(service):
    _, _, _, stream, _ = service
    longest = "https://en.wikipedia.org/" + "x" * 2023
    assert len(longest) == 2048
    stream.page = page(longest)
    browser = web_browser.WebBrowser()
    for _ in range(3):
        browser.visit(longest)
    with pytest.raises(ValueError):
        browser.visit(longest)


# Report a domain blocked by DNS Firewall or Chrome policy as unavailable, not as a failure.
def test_blocked_domain(service):
    _, _, _, stream, check = service
    stream.navigate = {"errorText": "net::ERR_NAME_NOT_RESOLVED"}
    browser = web_browser.WebBrowser()
    blocked = "https://www.example-games.com/"
    assert json.loads(browser.visit(blocked)) == {"url": blocked, "unavailable": True}
    assert browser.failure is None and browser.sources == set()
    check.assert_not_called()


# Truncate long text and link lists and mark truncated text.
def test_truncation(service):
    _, _, _, stream, _ = service
    stream.page = page(
        title="t" * 300,
        text="a" * 8001,
        links=[f"https://en.wikipedia.org/wiki/P{i}" for i in range(25)],
    )
    value = json.loads(web_browser.WebBrowser().visit(URL))
    assert value["title"] == "t" * 200
    assert value["text"] == "a" * 8000 and value["text_truncated"] is True
    assert value["links"] == [f"https://en.wikipedia.org/wiki/P{i}" for i in range(20)]
    stream.page = page(text="a" * 8000)
    assert "text_truncated" not in json.loads(web_browser.WebBrowser().visit(URL))


# Fail closed on redirects to unsafe URLs, malformed pages and load timeouts.
@pytest.mark.parametrize(
    "setup",
    [
        lambda s: setattr(s, "page", page(url="http://en.wikipedia.org/wiki/Solar")),
        lambda s: setattr(s, "page", page(url="https://10.0.0.5/")),
        lambda s: setattr(s, "page", page(title=None)),
        lambda s: setattr(s, "page", page(text=1)),
        lambda s: setattr(s, "ready", ["loading"]),
    ],
)
def test_page_failures(service, setup, caplog, monkeypatch):
    _, _, _, stream, check = service
    monkeypatch.setattr(web_browser, "COMMAND_SECONDS", 10)
    clock = iter(range(1000))
    monkeypatch.setattr(web_browser.time, "monotonic", lambda: next(clock))
    setup(stream)
    browser = web_browser.WebBrowser()
    with pytest.raises(ValueError):
        browser.visit(URL)
    check.assert_not_called()
    assert browser.sources == set()
    assert caplog.messages[-1] in {
        "Browsing failed: ValueError",
        "Browsing failed: TimeoutError",
    }


# Fail closed on CDP errors, script exceptions and unexpected stream endpoints.
@pytest.mark.parametrize("case", ["error", "exception", "scheme"])
def test_protocol_failures(service, case, caplog):
    fake, _, connect, stream, _ = service
    send = stream.send

    def failing(text):
        send(text)
        message = json.loads(text)
        if message["method"] == "Runtime.evaluate":
            reply = json.loads(stream.pending[-1])
            if case == "error":
                reply = {"id": reply["id"], "error": {"message": "Private"}}
            else:
                reply["result"]["exceptionDetails"] = {"text": "Private"}
            stream.pending[-1] = json.dumps(reply)

    stream.send = failing
    if case == "scheme":
        fake.start_browser_session.return_value["streams"]["automationStream"][
            "streamEndpoint"
        ] = "https://example.com/automation"
    browser = web_browser.WebBrowser()
    with pytest.raises(ValueError):
        browser.visit(URL)
    assert caplog.messages[-1] in {"Browsing failed: ValueError"}
    assert "Private" not in caplog.text
    if case == "scheme":
        connect.assert_not_called()
        browser.close()
        fake.stop_browser_session.assert_called_once()


# Block unsafe page content and treat an unavailable safety check as a failure.
@pytest.mark.parametrize(
    "decision,error",
    [(Decision.BLOCKED, ToolSafetyError), (Decision.SERVICE_ERROR, ValueError)],
)
def test_output_safety(service, decision, error):
    _, _, _, _, check = service
    check.return_value = decision
    browser = web_browser.WebBrowser()
    with pytest.raises(error):
        browser.visit(URL)
    assert type(browser.failure) is error
    assert browser.sources == set()
    with pytest.raises(error):
        browser.visit(URL)


# Preserve non-ASCII page text verbatim.
def test_unicode(service):
    _, _, _, stream, check = service
    stream.page = page(text="Énergie")
    text = web_browser.WebBrowser().visit(URL)
    assert "Énergie" in text and check.call_args.args[0] == text


# Expose one browsing tool through the bounded adapter.
def test_tool(service):
    (browse,) = web_browser.WebBrowser().tools()
    assert browse.tool_name == "browse_page"
    assert json.loads(asyncio.run(browse(URL)))["source_id"] == source(URL)
