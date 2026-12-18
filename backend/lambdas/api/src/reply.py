"""Bedrock chat response streaming.

Purpose:
    Stream chat replies from the configured Bedrock inference profile.

Responsibilities:
    - Invoke the configured Bedrock profile for streamed chat replies.
    - Validate stream completion and close model response streams.
"""

import os
from functools import lru_cache

import boto3


@lru_cache
def client():
    return boto3.client("bedrock-runtime")


def reply(message):
    result = client().converse_stream(
        modelId=os.environ["BEDROCK_INFERENCE_PROFILE_ARN"],
        messages=[{"role": "user", "content": [{"text": message}]}],
        inferenceConfig={"maxTokens": 2048},
    )
    stopped = False
    stream = result["stream"]
    try:
        for event in stream:
            text = event.get("contentBlockDelta", {}).get("delta", {}).get("text")
            if text:
                yield text
            if "messageStop" in event:
                if event["messageStop"]["stopReason"] not in {
                    "end_turn",
                    "max_tokens",
                    "stop_sequence",
                }:
                    raise ValueError("Model response interrupted")
                stopped = True
            if any(key.endswith("Exception") for key in event):
                raise ValueError("Model stream failed")
        if not stopped:
            raise ValueError("Incomplete model response")
    finally:
        stream.close()
