"""Synthetic Gateway tool target.

Purpose:
    Return a fixed synthetic corpus after Gateway authorizes a tool invocation.

Responsibilities:
    - Dispatch only trusted Gateway tool names from Lambda client context.
    - Validate exact argument shapes before accessing fixture data.
"""

import os

DOCUMENTS = {
    "doc-a": "Synthetic document A: the solar demonstration generated 12 kWh.",
    "doc-b": "Synthetic document B: the wind demonstration generated 18 kWh.",
}
CATALOGUE = ["Solar demonstration", "Wind demonstration"]


def lambda_handler(event, context):
    metadata = getattr(getattr(context, "client_context", None), "custom", None)
    if not isinstance(metadata, dict) or not isinstance(event, dict):
        raise TypeError("Invalid tool request")
    name = metadata.get("bedrockAgentCoreToolName")
    target = os.environ["TOOL_TARGET_NAME"]
    if name == f"{target}___read_document" and set(event) == {"document_id"}:
        document_id = event["document_id"]
        if isinstance(document_id, str) and document_id in DOCUMENTS:
            return {"document_id": document_id, "content": DOCUMENTS[document_id]}
    if name == f"{target}___list_demo_catalog" and not event:
        return {"titles": CATALOGUE}
    raise ValueError("Invalid tool request")
