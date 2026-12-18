"""Safety-checked AgentCore replies.

Purpose:
    Connect authenticated chat requests to the deployed Strands Runtime.

Responsibilities:
    - Invoke only the deployment-selected Runtime endpoint using IAM credentials.
    - Isolate requests in fresh sessions and validate bounded JSON replies.
    - Withhold all text on failed responses and close response streams.
"""

import json
import os
from functools import lru_cache
from uuid import uuid4

import boto3
from botocore.config import Config

from http_helpers import valid_text


@lru_cache
def client():
    return boto3.client(
        "bedrock-agentcore",
        config=Config(
            connect_timeout=3,
            read_timeout=50,
            retries={"total_max_attempts": 1, "mode": "standard"},
        ),
    )


def reply(message):
    result = client().invoke_agent_runtime(
        agentRuntimeArn=os.environ["AGENTCORE_RUNTIME_ARN"],
        qualifier=os.environ["AGENTCORE_RUNTIME_ENDPOINT"],
        runtimeSessionId=str(uuid4()),
        contentType="application/json",
        accept="application/json",
        payload=json.dumps({"prompt": message}).encode(),
    )
    stream = result["response"]
    try:
        if (
            result["statusCode"] != 200
            or result["contentType"].partition(";")[0].strip() != "application/json"
        ):
            raise ValueError("Runtime response failed")
        # JSON may escape each UTF-8 character; cap the envelope before decoding.
        body = stream.read(1300001)
        if len(body) > 1300000:
            raise ValueError("Runtime response too large")
        value = json.loads(body)
        if (
            not isinstance(value, dict)
            or set(value) != {"reply"}
            or not valid_text(value["reply"], 200 * 1024)
        ):
            raise ValueError("Invalid Runtime response")
        yield value["reply"]
    finally:
        stream.close()
