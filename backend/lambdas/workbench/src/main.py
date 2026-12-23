"""Governed sandbox and browser Gateway target.

Purpose:
    Run the code sandbox and allowlisted browser only for tool calls that
    AgentCore Gateway has authenticated and authorized with Cedar policy.

Responsibilities:
    - Dispatch only trusted Gateway tool names from Lambda client context.
    - Validate exact argument shapes before starting any session.
    - Fail without exposing provider details; Gateway reports the error to the Runtime.
"""

import logging
import os

import browser
import sandbox

LOGGER = logging.getLogger(__name__)
TOOLS = {"execute_python": ("code", sandbox.run), "browse_page": ("url", browser.visit)}


def lambda_handler(event, context):
    metadata = getattr(getattr(context, "client_context", None), "custom", None)
    if not isinstance(metadata, dict) or not isinstance(event, dict):
        raise TypeError("Invalid tool request")
    name = metadata.get("bedrockAgentCoreToolName")
    prefix = f"{os.environ['TOOL_TARGET_NAME']}___"
    if not isinstance(name, str) or not name.startswith(prefix):
        raise ValueError("Invalid tool request")
    tool = name.removeprefix(prefix)
    argument, handler = TOOLS.get(tool, (None, None))
    if handler is None or set(event) != {argument}:
        raise ValueError("Invalid tool request")
    try:
        return handler(event[argument])
    except Exception as error:  # noqa: BLE001 - provider details must not reach the Gateway result
        LOGGER.warning("Tool %s failed: %s", tool, type(error).__name__)
        raise RuntimeError("Tool execution failed") from None
