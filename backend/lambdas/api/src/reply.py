"""Safety-checked AgentCore replies.

Purpose:
    Connect authenticated chat requests to the deployed Strands Runtime.

Responsibilities:
    - Invoke only the deployment-selected Runtime endpoint using the caller's Cognito bearer token.
    - Isolate requests in fresh sessions and validate bounded JSON replies.
    - Withhold all text on failed responses and close response streams.
"""

import http.client
import json
import os
from contextlib import closing
from urllib.parse import quote_plus, urlencode
from uuid import uuid4

from http_helpers import valid_text


class ToolDeniedError(ValueError):
    pass


class RuntimeReplyError(ValueError):
    pass


def reply(message, token, conversation_id=None):
    conn = http.client.HTTPSConnection(os.environ["AGENTCORE_RUNTIME_HOST"], timeout=3)
    try:
        conn.connect()
        conn.sock.settimeout(100)
        path = (
            "/runtimes/"
            + quote_plus(os.environ["AGENTCORE_RUNTIME_ARN"])
            + "/invocations?"
            + urlencode({"qualifier": os.environ["AGENTCORE_RUNTIME_ENDPOINT"]})
        )
        conn.request(
            "POST",
            path,
            body=json.dumps(
                {
                    "prompt": message,
                    **(
                        {"conversation_id": conversation_id}
                        if conversation_id is not None
                        else {}
                    ),
                }
            ).encode(),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
                "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": str(uuid4()),
            },
        )
        with closing(conn.getresponse()) as stream:
            media_type = stream.getheader("Content-Type", "").partition(";")[0].strip()
            if stream.status == 403 and media_type == "application/json":
                body = stream.read(1025)
                if len(body) <= 1024:
                    try:
                        denial = json.loads(body)
                    except ValueError:
                        pass
                    else:
                        if denial == {"error": "tool_denied"}:
                            raise ToolDeniedError("Tool access denied")
            if stream.status != 200 or media_type != "application/json":
                raise ValueError("Runtime response failed")
            # JSON may escape each UTF-8 character; cap the envelope before decoding.
            body = stream.read(1300001)
            if len(body) > 1300000:
                raise ValueError("Runtime response too large")
            value = json.loads(body)
            if isinstance(value, dict) and set(value) == {"error"}:
                code = value["error"]
                if code == "tool_denied":
                    raise ToolDeniedError("Tool access denied")
                if code in (
                    "configuration_unavailable",
                    "input_blocked",
                    "output_blocked",
                    "safety_unavailable",
                    "conversation_unavailable",
                    "memory_unavailable",
                    "generation_unavailable",
                ):
                    raise RuntimeReplyError(code)
            if (
                not isinstance(value, dict)
                or set(value) != {"reply"}
                or not valid_text(value["reply"], 200 * 1024)
            ):
                raise ValueError("Invalid Runtime response")
            yield value["reply"]
    finally:
        conn.close()
