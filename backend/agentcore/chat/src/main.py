"""Isolated Strands HTTP invocations.

Purpose:
    Serve the AgentCore HTTP contract with bounded, safety-checked replies.

Responsibilities:
    - Reject malformed input and client overrides of deployment configuration.
    - Create a fresh agent per request and withhold output until safety allows it.
    - Return sanitized errors without recording passage content in telemetry.
"""

import asyncio
import json
import os

# Strands otherwise records message content when a deployment enables tracing.
os.environ["OTEL_SEMCONV_STABILITY_OPT_IN"] = (
    "gen_ai_latest_experimental,gen_ai_unredacted_attributes="
)

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse
from starlette.routing import Route
from strands import Agent
from strands.models import BedrockModel
from strands.tools.executors import SequentialToolExecutor
from strands.types.exceptions import (
    ContextWindowOverflowException,
    EventLoopException,
    MaxTokensReachedException,
    ModelNetworkException,
    ModelThrottledException,
)

from archive_scope import ConversationUnavailable, valid_id
from memory import ConversationMemory
from protected_tools import (
    ProtectedTools,
    ToolDeniedError,
    ToolSafetyError,
    authorization,
)
from safety import Decision, check

HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


async def ping(request):
    return JSONResponse({"status": "Healthy"}, headers=HEADERS)


async def invoke(request):
    try:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 300000:
                raise ValueError
            body.extend(chunk)
        value = json.loads(body)
        if not isinstance(value, dict) or set(value) not in (
            {"prompt"},
            {"prompt", "conversation_id"},
        ):
            raise ValueError
        conversation_id = value.get("conversation_id")
        if "conversation_id" in value and not valid_id(conversation_id):
            raise ValueError
        prompt = value["prompt"]
        if (
            not isinstance(prompt, str)
            or not prompt.strip()
            or len(prompt.encode()) > 48 * 1024
        ):
            raise ValueError
    except ValueError, UnicodeError, RecursionError:
        return JSONResponse({"error": "invalid_request"}, 400, headers=HEADERS)

    try:
        credential = authorization(request.headers)
    except ValueError:
        return JSONResponse({"error": "authentication_required"}, 401, headers=HEADERS)

    protected = ProtectedTools(credential)
    decision = await run_in_threadpool(check, prompt, "INPUT")
    if decision != Decision.ALLOWED:
        return JSONResponse(
            {
                "error": "input_blocked"
                if decision == Decision.BLOCKED
                else "safety_unavailable"
            },
            403 if decision == Decision.BLOCKED else 503,
            headers=HEADERS,
        )

    memory = None
    messages = []
    if conversation_id is not None:
        try:
            memory = await run_in_threadpool(
                ConversationMemory, credential, conversation_id
            )
            messages = await run_in_threadpool(memory.restore)
            messages = await run_in_threadpool(memory.recall, prompt) + messages
            await run_in_threadpool(memory.check_scope)
            if messages:
                recalled = await run_in_threadpool(check, json.dumps(messages), "INPUT")
                if recalled != Decision.ALLOWED:
                    return JSONResponse(
                        {
                            "error": "input_blocked"
                            if recalled == Decision.BLOCKED
                            else "safety_unavailable"
                        },
                        403 if recalled == Decision.BLOCKED else 503,
                        headers=HEADERS,
                    )
        except ConversationUnavailable:
            return JSONResponse(
                {"error": "conversation_unavailable"}, 403, headers=HEADERS
            )
        except Exception:  # noqa: BLE001 - sanitize memory provider failures at the HTTP boundary
            return JSONResponse({"error": "memory_unavailable"}, 503, headers=HEADERS)

    try:
        profile = os.environ["BEDROCK_INFERENCE_PROFILE_ARN"]
        if not profile.strip():
            raise ValueError
        model = BedrockModel(
            model_id=profile,
            region_name=os.environ["AWS_REGION"],
            max_tokens=2048,
            boto_client_config=Config(
                connect_timeout=3,
                read_timeout=20,
                retries={"total_max_attempts": 2, "mode": "standard"},
            ),
        )
        agent = Agent(
            messages=messages,
            model=model,
            tools=protected.tools(),
            hooks=[protected],
            tool_executor=SequentialToolExecutor(),
            context_manager=False,
            callback_handler=None,
            retry_strategy=None,
        )
        async with asyncio.timeout(40):
            result = await agent.invoke_async(prompt)
        if protected.failure is not None:
            raise protected.failure
        if result.stop_reason not in {"end_turn", "max_tokens", "stop_sequence"}:
            raise ValueError
        reply = "".join(block["text"] for block in result.message["content"])
        if not reply.strip() or len(reply.encode()) > 200 * 1024:
            raise ValueError
    except (
        BotoCoreError,
        ClientError,
        TimeoutError,
        ToolDeniedError,
        ToolSafetyError,
        KeyError,
        ValueError,
        TypeError,
        RuntimeError,
        ContextWindowOverflowException,
        EventLoopException,
        MaxTokensReachedException,
        ModelNetworkException,
        ModelThrottledException,
    ) as error:
        if isinstance(protected.failure or error, ToolDeniedError):
            return JSONResponse({"error": "tool_denied"}, 403, headers=HEADERS)
        if isinstance(protected.failure or error, ToolSafetyError):
            return JSONResponse({"error": "input_blocked"}, 403, headers=HEADERS)
        return JSONResponse({"error": "generation_unavailable"}, 503, headers=HEADERS)

    decision = await run_in_threadpool(check, reply, "OUTPUT")
    if decision != Decision.ALLOWED:
        return JSONResponse(
            {
                "error": "output_blocked"
                if decision == Decision.BLOCKED
                else "safety_unavailable"
            },
            403 if decision == Decision.BLOCKED else 503,
            headers=HEADERS,
        )
    if memory is not None:
        try:
            await run_in_threadpool(memory.save, prompt, reply)
        except Exception:  # noqa: BLE001 - sanitize memory provider failures at the HTTP boundary
            return JSONResponse({"error": "memory_unavailable"}, 503, headers=HEADERS)
    return JSONResponse({"reply": reply}, headers=HEADERS)


app = Starlette(
    routes=[Route("/ping", ping), Route("/invocations", invoke, methods=["POST"])]
)
