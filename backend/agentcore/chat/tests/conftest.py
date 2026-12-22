"""Offline Runtime configuration fixtures.

Purpose:
    Keep application tests independent of live AppConfig deployments.

Responsibilities:
    - Supply the currently deployed capability baseline to HTTP tests.
    - Leave the configuration reader available for isolated protocol tests.
"""

from unittest.mock import Mock

import pytest

import main
from capabilities import Capabilities


# Supply an immutable baseline without contacting AWS in application tests.
@pytest.fixture(autouse=True)
def configured_capabilities(monkeypatch):
    snapshot = Mock(
        return_value=Capabilities(
            "baseline", "chat", "full", ("read_document", "list_demo_catalog"), 2048, 40
        )
    )
    monkeypatch.setattr(main.configuration, "snapshot", snapshot)
    return snapshot
