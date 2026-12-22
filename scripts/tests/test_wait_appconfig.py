"""AppConfig rollout gate regressions.

Purpose:
    Ensure configuration failures cannot advance the live Runtime endpoint.

Responsibilities:
    - Require rollout and bake completion, not just deployment creation.
    - Reject rollback and bound polling failures without real AWS calls.
"""

import json
import subprocess
from unittest.mock import Mock

import pytest

import wait_appconfig


# Require all rollout and bake stages to finish before the gate succeeds.
def test_waits_until_complete(monkeypatch):
    run = Mock(
        side_effect=[
            Mock(stdout=json.dumps(state))
            for state in ["VALIDATING", "DEPLOYING", "BAKING", "COMPLETE"]
        ]
    )
    sleep = Mock()
    monkeypatch.setattr(wait_appconfig.subprocess, "run", run)
    monkeypatch.setattr(wait_appconfig.time, "sleep", sleep)
    wait_appconfig.wait("app", "env", "3")
    assert run.call_count == 4
    assert sleep.call_args_list == [((15,),)] * 3
    assert run.call_args.args[0] == [
        "aws",
        "appconfig",
        "get-deployment",
        "--application-id",
        "app",
        "--environment-id",
        "env",
        "--deployment-number",
        "3",
        "--query",
        "State",
        "--output",
        "json",
    ]
    assert run.call_args.kwargs == {
        "capture_output": True,
        "text": True,
        "timeout": 30,
        "check": True,
    }


# Rollback and unknown states must never permit endpoint promotion.
@pytest.mark.parametrize(
    "state", ["ROLLING_BACK", "ROLLED_BACK", "REVERTED", "UNKNOWN", None]
)
def test_failed_deployment(monkeypatch, state):
    monkeypatch.setattr(
        wait_appconfig.subprocess,
        "run",
        Mock(return_value=Mock(stdout=json.dumps(state))),
    )
    with pytest.raises(RuntimeError):
        wait_appconfig.wait("app", "env", "3")


# Bound polling even if the deployment remains in progress indefinitely.
def test_timeout(monkeypatch):
    monkeypatch.setattr(
        wait_appconfig.time, "monotonic", Mock(side_effect=[0, 0, 1800])
    )
    monkeypatch.setattr(wait_appconfig.time, "sleep", Mock())
    monkeypatch.setattr(
        wait_appconfig.subprocess, "run", Mock(return_value=Mock(stdout='"BAKING"'))
    )
    with pytest.raises(TimeoutError):
        wait_appconfig.wait("app", "env", "3")


# Service errors must stop promotion rather than appear as successful configuration readiness.
def test_service_error(monkeypatch):
    monkeypatch.setattr(
        wait_appconfig.subprocess,
        "run",
        Mock(side_effect=subprocess.CalledProcessError(1, "aws")),
    )
    with pytest.raises(subprocess.CalledProcessError):
        wait_appconfig.wait("app", "env", "3")
