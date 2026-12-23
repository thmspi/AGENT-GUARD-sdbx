"""Offline Runtime configuration fixtures.

Purpose:
    Keep application tests independent of live AppConfig deployments.

Responsibilities:
    - Supply the currently deployed capability baseline to HTTP tests.
    - Supply resolved synthetic role prompts without Bedrock Prompt Management.
    - Leave the configuration reader available for isolated protocol tests.
"""

from types import MappingProxyType
from unittest.mock import Mock

import pytest

import main
from capabilities import Capabilities, active_configuration
from prompts import ROLES, ResolvedPrompt


# Provide synthetic resources for direct adapter tests and HTTP snapshots.
@pytest.fixture
def runtime_resources():
    return {
        "region": "eu-west-3",
        "guardrail_id": "synthetic-guardrail",
        "guardrail_version": "1",
        "tools_url": "https://demo-gateway.gateway.bedrock-agentcore.eu-west-3.amazonaws.com/mcp",
        "memory_id": "memory-id",
        "code_interpreter_id": "analysis_sandbox-abcdefghij",
        "browser_id": "research_browser-abcdefghij",
        "archive_memory_id": "archive",
        "long_term_memory_id": "long-term",
        "long_term_strategies": {
            kind: kind + "-id" for kind in ("facts", "preferences", "summaries")
        },
    }


# Supply an immutable baseline without contacting AWS in application tests.
@pytest.fixture(autouse=True)
def configured_capabilities(monkeypatch, runtime_resources):
    snapshot = Mock(
        return_value=Capabilities(
            "baseline",
            "arn:aws:bedrock:eu-west-3:000000000000:application-inference-profile/configured-profile",
            "full",
            ("read_document", "list_demo_catalog"),
            MappingProxyType(
                {
                    role: MappingProxyType(
                        {
                            "arn": f"arn:aws:bedrock:eu-west-3:000000000000:prompt/PROMPT{index:04d}",
                            "version": "1",
                            "variant": "default",
                        }
                    )
                    for index, role in enumerate(ROLES)
                }
            ),
            2048,
            40,
            MappingProxyType(runtime_resources),
        )
    )
    monkeypatch.setattr(main.configuration, "snapshot", snapshot)
    token = active_configuration.set(snapshot.return_value)
    yield snapshot
    active_configuration.reset(token)


# Resolve every role to a fixed synthetic published prompt without AWS access.
@pytest.fixture(autouse=True)
def resolved_prompts(monkeypatch):
    prompts = MappingProxyType(
        {
            role: ResolvedPrompt(
                role,
                "default",
                "1",
                f"Synthetic {role} prompt"
                + (" with tools {{tools}}" if role != "orchestrator" else ""),
            )
            for role in ROLES
        }
    )
    resolve = Mock(return_value=prompts)
    monkeypatch.setattr(main, "resolve", resolve)
    return resolve
