"""Isolated Python execution behind the tool Gateway.

Purpose:
    Run one bounded analysis program in the deployment's network-isolated
    AgentCore Code Interpreter after Gateway policy authorizes the caller.

Responsibilities:
    - Start the configured interpreter only, never the public default interpreter.
    - Bound code size, session lifetime and returned output.
    - Stop the session after every call, including failed ones.
"""

import logging
import os
from uuid import uuid4

import boto3
from botocore.config import Config

LOGGER = logging.getLogger(__name__)
MAX_CODE_CHARACTERS = 8000
MAX_OUTPUT_CHARACTERS = 8000
SESSION_SECONDS = 60


def client():
    return boto3.client(
        "bedrock-agentcore",
        region_name=os.environ["AWS_REGION"],
        config=Config(
            connect_timeout=3,
            read_timeout=30,
            retries={"total_max_attempts": 1},
        ),
    )


def run(code):
    """Run code in a fresh session and return stdout, stderr and the exit code."""
    if not isinstance(code, str) or not code.strip() or len(code) > MAX_CODE_CHARACTERS:
        raise ValueError
    interpreter = os.environ["CODE_INTERPRETER_ID"]
    service = client()
    session = service.start_code_interpreter_session(
        codeInterpreterIdentifier=interpreter,
        name=f"analysis-{uuid4().hex[:12]}",
        sessionTimeoutSeconds=SESSION_SECONDS,
    )["sessionId"]
    try:
        response = service.invoke_code_interpreter(
            codeInterpreterIdentifier=interpreter,
            sessionId=session,
            name="executeCode",
            arguments={"language": "python", "code": code},
        )
        results = [event["result"] for event in response["stream"]]
        if len(results) != 1:
            raise ValueError
        content = results[0]["structuredContent"]
        output = {
            "stdout": content.get("stdout", ""),
            "stderr": content.get("stderr", ""),
            "exit_code": content["exitCode"],
        }
        if (
            not all(isinstance(output[k], str) for k in ("stdout", "stderr"))
            or type(output["exit_code"]) is not int
        ):
            raise ValueError
        # Truncation is reported so the model cannot mistake partial output for complete.
        for key in ("stdout", "stderr"):
            if len(output[key]) > MAX_OUTPUT_CHARACTERS:
                output[key] = output[key][:MAX_OUTPUT_CHARACTERS]
                output[f"{key}_truncated"] = True
        return output
    finally:
        try:
            service.stop_code_interpreter_session(
                codeInterpreterIdentifier=interpreter, sessionId=session
            )
        except Exception as error:  # noqa: BLE001 - the session timeout still bounds an unstopped sandbox
            LOGGER.warning("Code session stop failed: %s", type(error).__name__)
