"""Custom Lambda runtime.

Purpose:
    Process Lambda Runtime API invocations and stream chat responses.

Responsibilities:
    - Poll the Lambda Runtime API and dispatch invocations.
    - Send buffered or incremental streaming responses with invocation metadata.
"""

import http.client
import itertools
import json
import os
import queue
import threading
import time
from contextlib import closing
from types import SimpleNamespace

import history
from http_helpers import request_body, valid_text
from main import lambda_handler
from reply import RuntimeReplyError, ToolDeniedError, reply, session_id
from services import UnauthorizedError, bearer_token, identity


def frame(name, data):
    return f"event: {name}\ndata: {json.dumps(data)}\n\n".encode()


# CloudFront closes an origin response after 60 idle seconds; comments keep it open.
HEARTBEAT_SECONDS = 15
# Stop waiting once the Runtime adapter's own 100-second read timeout should have fired.
IDLE_LIMIT_SECONDS = 105
KEEPALIVE = b": keepalive\n\n"


def heartbeats(produce):
    """Yield items from a blocking iterator, and None after each idle interval."""
    items = queue.Queue(maxsize=128)
    stopped = threading.Event()
    source = produce()

    def put(value):
        while not stopped.is_set():
            try:
                items.put(value, timeout=0.1)
                return
            except queue.Full:
                continue

    def pump():
        try:
            for item in source:
                if stopped.is_set():
                    break
                put((True, item))
            put((False, None))
        except Exception as error:  # noqa: BLE001 - re-raised on the stream thread
            put((False, error))
        finally:
            if hasattr(source, "close"):
                source.close()

    worker = threading.Thread(target=pump, daemon=True)
    worker.start()
    deadline = time.monotonic() + IDLE_LIMIT_SECONDS
    try:
        while True:
            try:
                more, value = items.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                if time.monotonic() > deadline:
                    raise TimeoutError from None
                yield None
                continue
            deadline = time.monotonic() + IDLE_LIMIT_SECONDS
            if more:
                yield value
            elif value is None:
                return
            else:
                raise value
    finally:
        stopped.set()
        if worker.is_alive() and hasattr(source, "cancel"):
            source.cancel()
        worker.join(timeout=0.2)


def stream_response(event):
    headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
    try:
        user = identity(event)["id"]
        token = bearer_token(event)
    except UnauthorizedError:
        return (
            401,
            {**headers, "Content-Type": "application/json"},
            iter([b'{"error":"Authentication required"}']),
        )
    body = request_body(event)
    if body is None:
        return (
            400,
            {**headers, "Content-Type": "application/json"},
            iter([b'{"error":"Invalid message"}']),
        )
    message = body.get("message")
    conversation_id = body.get("conversationId")
    if "conversationId" in body:
        try:
            if not history.owns_conversation(user, conversation_id):
                return (
                    403,
                    {**headers, "Content-Type": "application/json"},
                    iter([b'{"error":"Conversation unavailable"}']),
                )
        except Exception:  # noqa: BLE001 - sanitize archive failures before streaming
            return (
                503,
                {**headers, "Content-Type": "application/json"},
                iter([b'{"error":"History unavailable"}']),
            )
    if not valid_text(message, 48 * 1024):
        return (
            400,
            {**headers, "Content-Type": "application/json"},
            iter([b'{"error":"Message must be non-empty and at most 48 KiB"}']),
        )

    def events():
        try:
            source = reply(
                message, token, session_id(user, conversation_id), conversation_id
            )
            with closing(heartbeats(lambda: source)) as pulses:
                for text in pulses:
                    if text is None:
                        yield KEEPALIVE
                    elif isinstance(text, tuple):
                        yield frame(*text)
                    else:
                        yield frame("delta", {"text": text})
            yield frame("done", {})
        except ToolDeniedError:
            yield frame(
                "error", {"message": "Tool access denied.", "code": "tool_denied"}
            )
        except RuntimeReplyError as error:
            yield frame(
                "error",
                {
                    "message": (
                        "Too many requests. Please try again later."
                        if str(error) == "rate_limited"
                        else {
                            "input_blocked": "This message was blocked by the content safety policy. Try rephrasing it.",
                            "output_blocked": "The answer was blocked by the content safety policy. Try a narrower question.",
                            "safety_unavailable": "The safety service is unavailable. Please try again shortly.",
                            "configuration_unavailable": "The assistant configuration is unavailable. Please try again shortly.",
                            "memory_unavailable": "Conversation memory is unavailable. Please try again shortly.",
                            "conversation_unavailable": "This conversation is unavailable. Start a new conversation.",
                        }.get(str(error), "Response interrupted. Please try again.")
                    ),
                    "code": str(error),
                },
            )
        except Exception:  # noqa: BLE001 - sanitize errors after streaming begins
            yield frame("error", {"message": "Response interrupted. Please try again."})

    return (
        200,
        {**headers, "Content-Type": "text/event-stream; charset=utf-8"},
        events(),
    )


def context(headers):
    deadline = int(headers.get("Lambda-Runtime-Deadline-Ms", "0"))
    return SimpleNamespace(
        aws_request_id=headers["Lambda-Runtime-Aws-Request-Id"],
        invoked_function_arn=headers.get("Lambda-Runtime-Invoked-Function-Arn", ""),
        function_name=os.environ.get("AWS_LAMBDA_FUNCTION_NAME", ""),
        function_version=os.environ.get("AWS_LAMBDA_FUNCTION_VERSION", ""),
        memory_limit_in_mb=os.environ.get("AWS_LAMBDA_FUNCTION_MEMORY_SIZE", ""),
        log_group_name=os.environ.get("AWS_LAMBDA_LOG_GROUP_NAME", ""),
        log_stream_name=os.environ.get("AWS_LAMBDA_LOG_STREAM_NAME", ""),
        get_remaining_time_in_millis=lambda: max(0, deadline - int(time.time() * 1000)),
    )


def invoke(api, event, headers):
    ctx = context(headers)
    trace = headers.get("Lambda-Runtime-Trace-Id")
    if trace:
        os.environ["_X_AMZN_TRACE_ID"] = trace
    else:
        os.environ.pop("_X_AMZN_TRACE_ID", None)
    path = f"/2018-06-01/runtime/invocation/{ctx.aws_request_id}/response"
    conn = http.client.HTTPConnection(api)
    chunks = None
    try:
        if (
            event.get("httpMethod") == "POST"
            and event.get("path") == "/api/v1/chat/messages/stream"
        ):
            status, response_headers, chunks = stream_response(event)
            metadata = (
                json.dumps({"statusCode": status, "headers": response_headers}).encode()
                + b"\0" * 8
            )
            conn.request(
                "POST",
                path,
                body=itertools.chain([metadata], chunks),
                headers={
                    "Lambda-Runtime-Function-Response-Mode": "streaming",
                    "Transfer-Encoding": "chunked",
                    "Content-Type": "application/vnd.awslambda.http-integration-response",
                },
                encode_chunked=True,
            )
        else:
            result = lambda_handler(event, ctx)
            conn.request(
                "POST",
                path,
                json.dumps(result).encode(),
                {"Content-Type": "application/json"},
            )
        result = conn.getresponse()
        result.read()
        if result.status >= 300:
            raise RuntimeError("Runtime API rejected response")
    finally:
        if chunks is not None and hasattr(chunks, "close"):
            chunks.close()
        conn.close()


def main():
    api = os.environ["AWS_LAMBDA_RUNTIME_API"]
    while True:
        conn = http.client.HTTPConnection(api, timeout=None)
        conn.request("GET", "/2018-06-01/runtime/invocation/next")
        result = conn.getresponse()
        event = json.loads(result.read())
        headers = result.headers
        conn.close()
        invoke(api, event, headers)


if __name__ == "__main__":
    main()
