"""Shared script test fixtures.

Purpose:
    Isolate execution summaries for shared script tests.

Responsibilities:
    - Provide automatic isolation for CI summary output.
    - Keep shared script tests independent of the surrounding environment.
"""

import pytest


@pytest.fixture(autouse=True)
def isolate_execution_summaries(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
