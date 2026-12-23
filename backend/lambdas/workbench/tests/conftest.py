"""Offline workbench target fixtures.

Purpose:
    Keep sandbox and browser tests independent of AWS and a real browser.

Responsibilities:
    - Supply the deployment environment the target reads.
"""

import pytest


# Supply the Terraform-provided identifiers without touching a deployment.
@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setenv("AWS_REGION", "eu-west-3")
    monkeypatch.setenv("TOOL_TARGET_NAME", "workbench")
    monkeypatch.setenv("CODE_INTERPRETER_ID", "analysis_sandbox-abcdefghij")
    monkeypatch.setenv("BROWSER_ID", "research_browser-abcdefghij")
