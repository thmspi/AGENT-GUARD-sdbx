"""Offline Runtime configuration fixtures.

Purpose:
    Keep application tests independent of live AppConfig deployments.

Responsibilities:
    - Supply the currently deployed capability baseline to HTTP tests.
    - Leave the configuration reader available for isolated protocol tests.
"""

from types import MappingProxyType
from unittest.mock import Mock

import pytest

import main
from capabilities import Capabilities, active_configuration


# Provide synthetic resources for direct adapter tests and HTTP snapshots.
@pytest.fixture
def runtime_resources():
    return {
        "region": "eu-west-3",
        "guardrail_id": "synthetic-guardrail",
        "guardrail_version": "1",
        "tools_url": "https://demo-gateway.gateway.bedrock-agentcore.eu-west-3.amazonaws.com/mcp",
        "memory_id": "memory-id",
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
            2048,
            40,
            MappingProxyType(runtime_resources),
        )
    )
    monkeypatch.setattr(main.configuration, "snapshot", snapshot)
    token = active_configuration.set(snapshot.return_value)
    yield snapshot
    active_configuration.reset(token)
