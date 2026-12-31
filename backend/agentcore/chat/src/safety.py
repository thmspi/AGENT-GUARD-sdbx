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
        if result["action"] == "GUARDRAIL_INTERVENED":
            telemetry.emit(
                "agent_guard.guardrail_assessment",
                {
                    "guardrail.version": version,
                    "guardrail.stage": telemetry.stage_name.get(),
                    "guardrail.source": source,
                    "guardrail.reasons": blocked_reasons(result),
                },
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


def blocked_reasons(result):
    """Keep only fixed policy labels; provider matches and user text stay out of ordinary logs."""
    reasons = set()
    assessments = result.get("assessments")
    for assessment in assessments if isinstance(assessments, list) else []:
        if not isinstance(assessment, dict):
            continue
        content = assessment.get("contentPolicy", {})
        filters = content.get("filters", []) if isinstance(content, dict) else []
        for item in filters if isinstance(filters, list) else []:
            if not isinstance(item, dict) or item.get("action") != "BLOCKED":
                continue
            category, confidence = item.get("type"), item.get("confidence")
            if category in {
                "HATE",
                "INSULTS",
                "SEXUAL",
                "VIOLENCE",
                "MISCONDUCT",
                "PROMPT_ATTACK",
            } and confidence in {"NONE", "LOW", "MEDIUM", "HIGH"}:
                reasons.add(f"{category}:{confidence}")
        for policy in ("sensitiveInformationPolicy", "topicPolicy", "wordPolicy"):
            detail = assessment.get(policy)
            if isinstance(detail, dict) and any(
                isinstance(item, dict) and item.get("action") == "BLOCKED"
                for matches in detail.values()
                if isinstance(matches, list)
                for item in matches
            ):
                reasons.add(policy)
    return sorted(reasons)
