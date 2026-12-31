"""Integration tests.

Purpose:
    Verify API and streaming runtime integration with simulated dependencies.

Responsibilities:
    - Exercise history operations and streaming responses across service boundaries.
    - Verify runtime polling, invocation metadata, and incremental HTTP delivery.
"""

import itertools
import json
import os
import time
from contextlib import nullcontext
from unittest.mock import Mock, patch
from unittest.mock import call as mocked_call

import pytest

import history_capacity
import runtime
from http_helpers import request_body, valid_text
from main import lambda_handler

ID = "01234567-89ab-cdef-0123-456789abcdef"
CTX = runtime.context({"Lambda-Runtime-Aws-Request-Id": "test"})


def event(method="POST", body=None, path="/api/v1/chat/history", auth=True):
    return {
        "httpMethod": method,
        "path": path,
        "headers": {"Authorization": "synthetic.jwt.token"},
        "requestContext": {"authorizer": {"claims": {"sub": "alice"} if auth else {}}},
        "body": json.dumps(body) if body is not None else None,
    }


def call(body=None, method="POST", auth=True):
    return lambda_handler(event(method, body, auth=auth), CTX)


@pytest.fixture(autouse=True)
def available_history_capacity(monkeypatch):
    monkeypatch.setattr(history_capacity, "slot", lambda _user: nullcontext())


# Reject a busy history request before it can revoke or enqueue cleanup.
def test_history_capacity_rejects_before_deletion():
    with (
        patch("history_capacity.slot", side_effect=history_capacity.CapacityExceeded),
        patch("history.revoke_conversation") as revoke,
        patch("cleanup_jobs.enqueue") as enqueue,
    ):
        result = call({"action": "delete", "id": ID})
    assert result["statusCode"] == 429
    revoke.assert_not_called()
    enqueue.assert_not_called()


# Fail closed when history capacity cannot be checked, without starting a write.
def test_history_capacity_storage_failure():
    with (
        patch(
            "history_capacity.slot",
            side_effect=history_capacity.CapacityUnavailable("private detail"),
        ),
        patch("history.read_history") as read,
    ):
        result = call(method="GET")
    assert result["statusCode"] == 503
    assert "private detail" not in result["body"]
    read.assert_not_called()


# Verify history route save load rename delete.
def test_history_route_save_load_rename_delete():
    turn = {
        "id": ID,
        "prompt": "hi",
        "reply": "yes",
        "state": "complete",
        "stage": 3,
        "createdAt": 1,
    }
    conversation = {"id": ID, "title": "title"}
    with (
        patch("history.save_turn") as save,
        patch("history.rename_conversation") as rename,
        patch("history.revoke_conversation") as delete,
        patch("cleanup_jobs.enqueue", return_value=ID),
        patch("history.list_conversations") as conversations,
    ):
        assert (
            call({"action": "save", "conversation": conversation, "turn": turn})[
                "statusCode"
            ]
            == 200
        )
        save.assert_called_once_with("alice", conversation, turn)
        conversations.return_value = [{**conversation, "turns": [turn]}]
        assert json.loads(call(method="GET")["body"]) == [
            {**conversation, "turns": [turn]}
        ]
        assert call({"action": "rename", "id": ID, "title": "new"})["statusCode"] == 200
        rename.assert_called_once_with("alice", ID, "new")
        assert call({"action": "delete", "id": ID})["statusCode"] == 200
        delete.assert_called_once_with("alice", ID)
        conversations.side_effect = ValueError("secret")
        assert json.loads(call(method="GET")["body"]) == {
            "error": "History unavailable"
        }
    assert call(auth=False)["statusCode"] == 401


# Verify malformed chat history requests are rejected.
@pytest.mark.parametrize(
    "body",
    [
        None,
        {},
        {"action": "delete", "id": "bad"},
        {"action": "rename", "id": ID, "title": " "},
        {"action": "save", "conversation": {}, "turn": {}},
    ],
)
def test_invalid_history(body):
    assert call(body)["statusCode"] == 400


STREAM_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Content-Type": "text/event-stream; charset=utf-8",
}
STREAM_PATH = "/api/v1/chat/messages/stream"
RESPONSE_PATH = "/2018-06-01/runtime/invocation/abc/response"


# Verify stream rejects invalid requests.
@pytest.mark.parametrize(
    ("request_event", "code", "error"),
    [
        (event(auth=False), 401, "Authentication required"),
        (event(), 400, "Invalid message"),
        (
            event(body={"message": " "}),
            400,
            "Message must be non-empty and at most 48 KiB",
        ),
        (
            event(body={"message": "é" * 24576 + "a"}),
            400,
            "Message must be non-empty and at most 48 KiB",
        ),
    ],
    ids=["unauthenticated", "missing body", "blank message", "one byte over limit"],
)
def test_stream_rejects_invalid_requests(request_event, code, error):
    with patch("runtime.reply") as reply:
        status, headers, chunks = runtime.stream_response(request_event)
        assert status == code
        assert headers == {**STREAM_HEADERS, "Content-Type": "application/json"}
        assert json.loads(b"".join(chunks)) == {"error": error}
        reply.assert_not_called()


# Verify streaming emits incremental chat events and completion.
def test_stream_events():
    message = "é" * 24576
    with patch("runtime.reply", return_value=iter(["first", "second"])) as reply:
        status, headers, chunks = runtime.stream_response(
            event(body={"message": message})
        )
        assert status == 200
        assert headers == STREAM_HEADERS
        assert list(chunks) == [
            b'event: delta\ndata: {"text": "first"}\n\n',
            b'event: delta\ndata: {"text": "second"}\n\n',
            b"event: done\ndata: {}\n\n",
        ]
        reply.assert_called_once_with(
            message, "synthetic.jwt.token", runtime.session_id("alice", None), None
        )


# Verify stream emits sanitized error after partial reply.
def test_stream_emits_sanitized_error_after_partial_reply():
    def generate(*_args):
        yield "first"
        raise ValueError("private")

    with patch("runtime.reply", generate):
        status, _, chunks = runtime.stream_response(event(body={"message": "hi"}))
        assert status == 200
        assert list(chunks) == [
            b'event: delta\ndata: {"text": "first"}\n\n',
            b'event: error\ndata: {"message": "Response interrupted. Please try again."}\n\n',
        ]


# Verify a slow Runtime reply keeps the stream alive with SSE comments before its answer.
def test_stream_sends_keepalive_while_waiting():
    def generate(*_args):
        time.sleep(0.1)
        yield "late"

    with patch("runtime.reply", generate):
        _, _, chunks = runtime.stream_response(event(body={"message": "hi"}))
        # Bound the read so a stream that never finishes fails instead of hanging.
        frames = list(itertools.islice(chunks, 30))
    assert frames[0] == b": keepalive\n\n"
    assert set(frames[:-2]) == {b": keepalive\n\n"}
    assert frames[-2:] == [
        b'event: delta\ndata: {"text": "late"}\n\n',
        b"event: done\ndata: {}\n\n",
    ]


# Verify each received chunk restarts the idle limit, so only silence ends the stream.
def test_stream_idle_limit_restarts_after_each_chunk():
    def generate(*_args):
        time.sleep(0.2)
        yield "first"
        time.sleep(0.2)
        yield "second"

    with patch("runtime.reply", generate):
        _, _, chunks = runtime.stream_response(event(body={"message": "hi"}))
        frames = [
            item for item in itertools.islice(chunks, 100) if item != runtime.KEEPALIVE
        ]
    assert frames == [
        b'event: delta\ndata: {"text": "first"}\n\n',
        b'event: delta\ndata: {"text": "second"}\n\n',
        b"event: done\ndata: {}\n\n",
    ]


# Verify a reply that stays silent past the idle limit ends with a sanitized error.
def test_stream_stops_after_idle_limit():
    def generate(*_args):
        time.sleep(1)
        yield "too late"

    with patch("runtime.reply", generate):
        _, _, chunks = runtime.stream_response(event(body={"message": "hi"}))
        frames = list(itertools.islice(chunks, 100))
    assert set(frames[:-1]) == {b": keepalive\n\n"}
    assert frames[-1] == (
        b'event: error\ndata: {"message": "Response interrupted. Please try again."}\n\n'
    )


# Verify an explicit Gateway denial produces an error event without answer text.
def test_stream_tool_denial():
    with patch(
        "runtime.reply", side_effect=runtime.ToolDeniedError("Private policy detail")
    ):
        status, _, chunks = runtime.stream_response(
            event(body={"message": "Read doc-b"})
        )
        assert status == 200
        assert list(chunks) == [
            b'event: error\ndata: {"message": "Tool access denied.", "code": "tool_denied"}\n\n'
        ]


# Verify runtime posts stream and buffered.
def test_runtime_posts_stream_and_buffered(monkeypatch):
    conn = Mock()
    conn.getresponse.return_value.status = 299
    connect = Mock(return_value=conn)
    monkeypatch.setattr(runtime.http.client, "HTTPConnection", connect)
    monkeypatch.setenv("_X_AMZN_TRACE_ID", "previous-invocation")
    headers = {"Lambda-Runtime-Aws-Request-Id": "abc"}
    sent = []
    conn.request.side_effect = lambda *args, **kwargs: (
        sent.extend(kwargs["body"]) if "body" in kwargs else None
    )
    with patch("runtime.reply", return_value=iter(["hi"])):
        runtime.invoke(
            "localhost",
            event(body={"message": "hey"}, path=STREAM_PATH),
            {**headers, "Lambda-Runtime-Trace-Id": "trace"},
        )
        request = conn.request.call_args.kwargs
        metadata, delta, done = sent
    assert os.environ["_X_AMZN_TRACE_ID"] == "trace"
    connect.assert_called_once_with("localhost")
    assert conn.request.call_args.args == ("POST", RESPONSE_PATH)
    assert request["headers"] == {
        "Lambda-Runtime-Function-Response-Mode": "streaming",
        "Transfer-Encoding": "chunked",
        "Content-Type": "application/vnd.awslambda.http-integration-response",
    }
    assert request["encode_chunked"] is True
    encoded_metadata, separator, tail = metadata.partition(b"\0" * 8)
    assert separator and not tail
    assert json.loads(encoded_metadata) == {
        "statusCode": 200,
        "headers": STREAM_HEADERS,
    }
    assert delta == b'event: delta\ndata: {"text": "hi"}\n\n'
    assert done == b"event: done\ndata: {}\n\n"

    conn.reset_mock()
    runtime.invoke(
        "localhost",
        event(method="GET", path="/api/v1/healthz"),
        headers,
    )
    assert "_X_AMZN_TRACE_ID" not in os.environ
    method, path, body, response_headers = conn.request.call_args.args
    assert (method, path, response_headers) == (
        "POST",
        RESPONSE_PATH,
        {"Content-Type": "application/json"},
    )
    assert conn.request.call_args.kwargs == {}
    assert json.loads(body)["statusCode"] == 200
    conn.getresponse.return_value.read.assert_called_once_with()
    conn.close.assert_called_once_with()


# Verify runtime only streams post to stream path.
@pytest.mark.parametrize(
    ("method", "path"), [("POST", "/api/v1/chat/history"), ("GET", STREAM_PATH)]
)
def test_runtime_only_streams_post_to_stream_path(monkeypatch, method, path):
    conn = Mock()
    conn.getresponse.return_value.status = 202
    monkeypatch.setattr(runtime.http.client, "HTTPConnection", Mock(return_value=conn))
    request_event = event(method=method, path=path)
    with patch("runtime.lambda_handler", return_value={"statusCode": 400}) as handler:
        runtime.invoke(
            "localhost", request_event, {"Lambda-Runtime-Aws-Request-Id": "abc"}
        )
    handled_event, context = handler.call_args.args
    assert handled_event == request_event
    assert context.aws_request_id == "abc"
    conn.request.assert_called_once_with(
        "POST",
        RESPONSE_PATH,
        b'{"statusCode": 400}',
        {"Content-Type": "application/json"},
    )


# Verify runtime propagates rejected response.
def test_runtime_propagates_rejected_response(monkeypatch):
    conn = Mock()
    conn.getresponse.return_value.status = 300
    monkeypatch.setattr(runtime.http.client, "HTTPConnection", Mock(return_value=conn))
    with pytest.raises(RuntimeError, match="^Runtime API rejected response$"):
        runtime.invoke(
            "localhost",
            event(method="GET", path="/api/v1/healthz"),
            {"Lambda-Runtime-Aws-Request-Id": "abc"},
        )
    conn.getresponse.return_value.read.assert_called_once_with()
    conn.close.assert_called_once_with()


# Verify runtime polls and dispatches multiple invocations.
def test_runtime_polls_and_dispatches_multiple_invocations(monkeypatch):
    monkeypatch.setenv("AWS_LAMBDA_RUNTIME_API", "localhost:9001")
    first, second = Mock(), Mock()
    events = [{"path": "/api/v1/healthz"}, {"path": "/api/v1/me"}]
    headers = [
        {"Lambda-Runtime-Aws-Request-Id": "first"},
        {"Lambda-Runtime-Aws-Request-Id": "second"},
    ]
    for connection, current_event, current_headers in zip(
        (first, second), events, headers, strict=True
    ):
        connection.getresponse.return_value.read.return_value = json.dumps(
            current_event
        ).encode()
        connection.getresponse.return_value.headers = current_headers
    connect = Mock(side_effect=[first, second, OSError("Runtime API disconnected")])
    monkeypatch.setattr(runtime.http.client, "HTTPConnection", connect)
    with (
        patch("runtime.invoke") as invoke,
        pytest.raises(OSError, match="^Runtime API disconnected$"),
    ):
        runtime.main()
    assert connect.call_args_list == [mocked_call("localhost:9001", timeout=None)] * 3
    for connection in (first, second):
        connection.request.assert_called_once_with(
            "GET", "/2018-06-01/runtime/invocation/next"
        )
        connection.close.assert_called_once_with()
    assert invoke.call_args_list == [
        mocked_call("localhost:9001", events[0], headers[0]),
        mocked_call("localhost:9001", events[1], headers[1]),
    ]


# Verify runtime context metadata and deadline.
def test_runtime_context_metadata_and_deadline(monkeypatch):
    metadata = {
        "AWS_LAMBDA_FUNCTION_NAME": ("function_name", "agent-guard"),
        "AWS_LAMBDA_FUNCTION_VERSION": ("function_version", "12"),
        "AWS_LAMBDA_FUNCTION_MEMORY_SIZE": ("memory_limit_in_mb", "384"),
        "AWS_LAMBDA_LOG_GROUP_NAME": ("log_group_name", "/aws/lambda/agent-guard"),
        "AWS_LAMBDA_LOG_STREAM_NAME": ("log_stream_name", "stream-id"),
    }
    for name, (_, value) in metadata.items():
        monkeypatch.setenv(name, value)
    now = Mock(return_value=1.25)
    monkeypatch.setattr(runtime.time, "time", now)
    headers = {"Lambda-Runtime-Aws-Request-Id": "abc"}
    context = runtime.context(
        {
            **headers,
            "Lambda-Runtime-Invoked-Function-Arn": "arn:aws:lambda:region:account:function:agent-guard",
            "Lambda-Runtime-Deadline-Ms": "1500",
        }
    )
    assert context.aws_request_id == "abc"
    assert (
        context.invoked_function_arn
        == "arn:aws:lambda:region:account:function:agent-guard"
    )
    assert context.get_remaining_time_in_millis() == 250
    now.return_value = 2
    assert context.get_remaining_time_in_millis() == 0
    for name, (attribute, value) in metadata.items():
        assert getattr(context, attribute) == value
        monkeypatch.delenv(name)
    context = runtime.context(headers)
    assert context.invoked_function_arn == ""
    assert context.get_remaining_time_in_millis() == 0
    for attribute, _ in metadata.values():
        assert getattr(context, attribute) == ""


# Verify malformed request bodies fail validation.
def test_body_validation():
    assert request_body({"body": "[]"}) is None
    assert request_body({"body": "{"}) is None
    assert request_body({"body": "{}", "isBase64Encoded": True}) is None
    assert not valid_text("é" * 5, 9)


# Verify runtime HTTP protocol streams incrementally.
def test_runtime_http_protocol_streams_incrementally(monkeypatch):
    import http.server
    import threading

    first_chunk = threading.Event()
    release = threading.Event()
    captured = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            while True:
                size = int(self.rfile.readline().strip(), 16)
                if not size:
                    self.rfile.readline()
                    break
                captured.append(self.rfile.read(size))
                self.rfile.read(2)
                if len(captured) == 2:
                    first_chunk.set()
            self.send_response(202)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server_thread = threading.Thread(target=server.handle_request)
    server_thread.start()

    def generate(*_args):
        yield "first"
        assert release.wait(5)
        yield "second"

    monkeypatch.setattr(runtime, "reply", generate)
    worker = threading.Thread(
        target=runtime.invoke,
        args=(
            f"127.0.0.1:{server.server_port}",
            event(body={"message": "hi"}, path="/api/v1/chat/messages/stream"),
            {"Lambda-Runtime-Aws-Request-Id": "id"},
        ),
    )
    worker.start()
    try:
        assert first_chunk.wait(5)
        assert b"first" in captured[1]
    finally:
        release.set()
        worker.join(5)
        server_thread.join(5)
        server.server_close()
    assert b"second" in captured[2]
    assert b"event: done" in captured[3]


# Verify invalid Unicode and state are rejected.
def test_invalid_unicode_and_state_are_rejected():
    assert request_body({"body": "\ud800"}) is None
    assert not valid_text("\ud800", 10)
    turn = {
        "id": ID,
        "prompt": "hi",
        "reply": "yes",
        "state": [],
        "stage": 3,
        "createdAt": 1,
    }
    assert (
        call(
            {"action": "save", "conversation": {"id": ID, "title": "x"}, "turn": turn}
        )["statusCode"]
        == 400
    )


# Require ownership before invoking Runtime and pass only the authenticated conversation identifier.
@pytest.mark.parametrize("owned", [True, False])
def test_owned_conversation_stream(owned):
    with (
        patch("history.owns_conversation", return_value=owned) as owns,
        patch("runtime.reply", return_value=iter(["answer"])) as generate,
    ):
        status, headers, chunks = runtime.stream_response(
            event(body={"message": "Recall", "conversationId": ID})
        )
        payload = b"".join(chunks)
        if not owned:
            assert headers == {
                "Content-Type": "application/json",
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            }
            assert json.loads(payload) == {"error": "Conversation unavailable"}
        owns.assert_called_once_with("alice", ID)
        assert status == (200 if owned else 403)
        if owned:
            generate.assert_called_once_with(
                "Recall", "synthetic.jwt.token", runtime.session_id("alice", ID), ID
            )
        else:
            generate.assert_not_called()


# Withhold inference and private details when the ownership store is unavailable.
def test_ownership_store_unavailable():
    with (
        patch("history.owns_conversation", side_effect=RuntimeError("private detail")),
        patch("runtime.reply") as generate,
    ):
        status, headers, chunks = runtime.stream_response(
            event(body={"message": "Recall", "conversationId": ID})
        )
        assert status == 503
        assert headers == {
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        }
        assert json.loads(b"".join(chunks)) == {"error": "History unavailable"}
        generate.assert_not_called()


# Verify each Runtime application error maps to its fixed browser message without exposing input or output.
@pytest.mark.parametrize(
    ("code", "message"),
    [
        (
            "input_blocked",
            "This message was blocked by the content safety policy. Try rephrasing it.",
        ),
        (
            "output_blocked",
            "The answer was blocked by the content safety policy. Try a narrower question.",
        ),
        (
            "safety_unavailable",
            "The safety service is unavailable. Please try again shortly.",
        ),
        (
            "configuration_unavailable",
            "The assistant configuration is unavailable. Please try again shortly.",
        ),
        (
            "memory_unavailable",
            "Conversation memory is unavailable. Please try again shortly.",
        ),
        (
            "conversation_unavailable",
            "This conversation is unavailable. Start a new conversation.",
        ),
        ("unexpected_code", "Response interrupted. Please try again."),
    ],
)
def test_stream_application_error(code, message):
    with patch("runtime.reply", side_effect=runtime.RuntimeReplyError(code)):
        status, _, chunks = runtime.stream_response(event(body={"message": "hi"}))
        assert status == 200
        assert [json.loads(item.split(b"data: ", 1)[1]) for item in chunks] == [
            {"message": message, "code": code}
        ]


# Report the Runtime quota as an actionable streaming error.
def test_stream_rate_limit():
    with patch("runtime.reply", side_effect=runtime.RuntimeReplyError("rate_limited")):
        status, _, chunks = runtime.stream_response(event(body={"message": "hi"}))
        assert status == 200
        assert list(chunks) == [
            b'event: error\ndata: {"message": "Too many requests. Please try again later.", "code": "rate_limited"}\n\n'
        ]


# Closing a downstream iterator cancels its blocking source and joins its worker.
def test_heartbeat_consumer_cleanup():
    import threading

    class Source:
        def __init__(self):
            self.started = False
            self.release = threading.Event()
            self.closed = threading.Event()

        def __iter__(self):
            return self

        def __next__(self):
            if not self.started:
                self.started = True
                return "first"
            self.release.wait(2)
            raise StopIteration

        def cancel(self):
            self.release.set()

        def close(self):
            self.closed.set()

    source = Source()
    chunks = runtime.heartbeats(lambda: source)
    assert next(chunks) == "first"
    chunks.close()
    assert source.release.is_set()
    assert source.closed.wait(1)


# A downstream write failure deterministically closes the source generator and Runtime API connection.
def test_downstream_write_failure_closes_source(monkeypatch):
    closed = []

    def source():
        try:
            yield b"metadata"
            yield b"delta"
        finally:
            closed.append(True)

    def send(*args, **kwargs):
        body = iter(kwargs["body"])
        next(body)
        next(body)
        raise OSError("downstream disconnected")

    connection = Mock(request=Mock(side_effect=send))
    monkeypatch.setattr(
        runtime.http.client, "HTTPConnection", Mock(return_value=connection)
    )
    monkeypatch.setattr(runtime, "stream_response", lambda _: (200, {}, source()))
    with pytest.raises(OSError):
        runtime.invoke(
            "localhost",
            event(body={"message": "Synthetic"}, path=STREAM_PATH),
            {"Lambda-Runtime-Aws-Request-Id": "synthetic"},
        )
    assert closed == [True]
    connection.close.assert_called_once()


# Invalid streaming requests send bounded JSON and close cleanly without a generator-only close method.
def test_runtime_invalid_stream_request_cleanup(monkeypatch):
    sent = []
    connection = Mock()
    connection.getresponse.return_value.status = 200
    connection.request.side_effect = lambda *args, **kwargs: sent.extend(kwargs["body"])
    monkeypatch.setattr(
        runtime.http.client, "HTTPConnection", Mock(return_value=connection)
    )
    runtime.invoke(
        "localhost",
        event(body={}, path=STREAM_PATH),
        {"Lambda-Runtime-Aws-Request-Id": "synthetic"},
    )
    assert json.loads(sent[0].partition(b"\0" * 8)[0])["statusCode"] == 400
    assert json.loads(sent[1])["error"]
    connection.close.assert_called_once()
