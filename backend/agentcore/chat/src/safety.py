"""Bedrock passage safety checks.

Purpose:
    Apply the deployment's guardrail before generation and before disclosure.

Responsibilities:
    - Distinguish allowed, blocked, and unavailable safety checks.
    - Fail closed for missing configuration, malformed verdicts, and outages.
"""

import re
import time
from enum import Enum

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

import telemetry
from capabilities import resource


class Decision(Enum):
    ALLOWED = "allowed"
    BLOCKED = "blocked"
    SERVICE_ERROR = "service_error"


def evaluate(text, source):
    try:
        identifier = resource("guardrail_id")
        version = resource("guardrail_version")
        if (
            not identifier.strip()
            or not re.fullmatch(r"[1-9][0-9]{0,7}", version)
            or source not in {"INPUT", "OUTPUT"}
        ):
            raise ValueError
        client = boto3.client(
            "bedrock-runtime",
            region_name=resource("region"),
            config=Config(
                connect_timeout=3,
                read_timeout=10,
                retries={"total_max_attempts": 2, "mode": "standard"},
            ),
        )
        result = client.apply_guardrail(
            guardrailIdentifier=identifier,
            guardrailVersion=version,
            source=source,
            content=[{"text": {"text": text}}],
        )
        return {
            "NONE": Decision.ALLOWED,
            "GUARDRAIL_INTERVENED": Decision.BLOCKED,
        }.get(result["action"], Decision.SERVICE_ERROR)
    except BotoCoreError, ClientError, KeyError, ValueError, TypeError:
        return Decision.SERVICE_ERROR


def check(text, source):
    started = time.monotonic()
    decision = evaluate(text, source)
    telemetry.guardrail(source, decision, text, time.monotonic() - started)
    return decision
