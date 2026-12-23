"""Isolated Python execution for the analysis specialist.

Purpose:
    Run bounded analysis code in the deployment's network-isolated AgentCore Code
    Interpreter, with one short-lived session per request.

Responsibilities:
    - Start the configured interpreter only, never the public default interpreter.
    - Bound code size, executions, session lifetime and returned output.
    - Safety-check output before the model sees it and always stop the session.
"""

import json
import logging
from uuid import uuid4

import boto3
from botocore.config import Config
from starlette.concurrency import run_in_threadpool
from strands import tool

from capabilities import resource
from protected_tools import ToolSafetyError
from safety import Decision, check

LOGGER = logging.getLogger(__name__)
MAX_CODE_CHARACTERS = 8000
MAX_OUTPUT_CHARACTERS = 8000
MAX_EXECUTIONS = 2
SESSION_SECONDS = 60


def client():
    return boto3.client(
        "bedrock-agentcore",
        region_name=resource("region"),
        config=Config(
            connect_timeout=3,
            read_timeout=30,
            retries={"total_max_attempts": 1},
        ),
    )


class CodeSandbox:
    """One request's interpreter session; outputs are untrusted model input."""

    def __init__(self):
        self.client = None
        self.session = None
        self.executions = 0
        self.failure = None

    def run(self, code):
        if self.failure is not None:
            raise self.failure
        try:
            if (
                not isinstance(code, str)
                or not code.strip()
                or len(code) > MAX_CODE_CHARACTERS
                or self.executions >= MAX_EXECUTIONS
            ):
                raise ValueError
            self.executions += 1
            interpreter = resource("code_interpreter_id")
            if self.session is None:
                self.client = client()
                self.session = self.client.start_code_interpreter_session(
                    codeInterpreterIdentifier=interpreter,
                    name=f"analysis-{uuid4().hex[:12]}",
                    sessionTimeoutSeconds=SESSION_SECONDS,
                )["sessionId"]
            response = self.client.invoke_code_interpreter(
                codeInterpreterIdentifier=interpreter,
                sessionId=self.session,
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
            text = json.dumps(output, ensure_ascii=False)
            decision = check(text, "INPUT")
            if decision == Decision.BLOCKED:
                raise ToolSafetyError
            if decision != Decision.ALLOWED:
                raise ValueError
            return text
        except ToolSafetyError:
            self.failure = ToolSafetyError()
        except Exception as error:  # noqa: BLE001 - sandbox failures must stop the request
            LOGGER.warning("Code execution failed: %s", type(error).__name__)
            self.failure = ValueError()
        raise self.failure

    def close(self):
        if self.session is None:
            return
        session, self.session = self.session, None
        try:
            self.client.stop_code_interpreter_session(
                codeInterpreterIdentifier=resource("code_interpreter_id"),
                sessionId=session,
            )
        except Exception as error:  # noqa: BLE001 - the session timeout still bounds an unstopped sandbox
            LOGGER.warning("Code session stop failed: %s", type(error).__name__)

    def tools(self):
        @tool
        async def execute_python(code: str) -> str:
            """Run self-contained Python in a network-isolated sandbox and return stdout, stderr and the exit code. Embed every input value in the code."""
            return await run_in_threadpool(self.run, code)

        return [execute_python]
