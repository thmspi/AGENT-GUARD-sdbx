"""API request routing.

Purpose:
    Route authenticated API requests and expose the Lambda handler.

Responsibilities:
    - Register health, identity, and chat history routes.
    - Return sanitized responses for authorization and application failures.
"""

import os

from aws_lambda_powertools import Logger, Tracer
from aws_lambda_powertools.event_handler import APIGatewayRestResolver
from aws_lambda_powertools.utilities.typing import LambdaContext

import cleanup_jobs
import history
from http_helpers import history_request, response
from services import UnauthorizedError, identity

logger = Logger(service="agent-guard-api")
tracer = Tracer(service="agent-guard-api")
app = APIGatewayRestResolver()


@app.get("/api/v1/healthz")
def health():
    return response(200, {"status": "ok"})


@app.get("/api/v1/me")
def me():
    try:
        return response(200, identity(app.current_event.raw_event))
    except UnauthorizedError:
        return response(401, {"error": "Authentication required"})


@app.get("/api/v1/chat/history")
@app.post("/api/v1/chat/history")
def chat_history():
    event = app.current_event.raw_event
    try:
        user = identity(event)["id"]
    except UnauthorizedError:
        return response(401, {"error": "Authentication required"})
    try:
        if event["httpMethod"] == "GET":
            return response(200, history.read_history(user))
        request = history_request(event)
        if request is None:
            return response(400, {"error": "Invalid history request"})
        if request["action"] == "cleanup_status":
            return response(200, {"state": cleanup_jobs.status(user, request["jobId"])})
        job = history.write_history(user, request)
        return response(
            200,
            {
                "ok": True,
                **(
                    {"cleanupPending": True, "jobId": job}
                    if request["action"] in {"delete", "forget", "cleanup"}
                    else {}
                ),
            },
        )
    except Exception:  # noqa: BLE001 - sanitize history errors at the API boundary
        return response(500, {"error": "History unavailable"})


@logger.inject_lambda_context(
    correlation_id_path="requestContext.requestId", clear_state=True
)
@tracer.capture_lambda_handler(capture_response=False, capture_error=False)
def lambda_handler(event: dict, context: LambdaContext):
    # The worker is private and selected by deployment configuration, never request input.
    if os.environ.get("CLEANUP_WORKER") == "true":
        try:
            return cleanup_jobs.run(event)
        except Exception:  # noqa: BLE001 - retry the job without exposing provider details
            raise RuntimeError("Memory cleanup failed") from None
    try:
        return app.resolve(event, context)
    except Exception as error:  # noqa: BLE001 - sanitize all failures at the API boundary
        logger.error("request_failed", error_type=type(error).__name__)
        return {
            "statusCode": 500,
            "headers": {
                "Content-Type": "application/json",
                "Cache-Control": "no-store",
            },
            "body": '{"error":"Request failed"}',
        }
