"""Terraform deployment progress checks.

Purpose:
    Verify public progress logs reveal lifecycle events while protecting raw output.

Responsibilities:
    - Exercise structured progress and untrusted provider output.
    - Preserve command failures and complete private diagnostics.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import terraform_progress


# Publish lifecycle metadata while omitting provider IDs, values and messages.
def test_safe_progress():
    resource = {
        "resource_type": "aws_lambda_function",
        "resource_name": "chat",
        "addr": 'aws_lambda_function.chat["private-key"]',
    }
    event = {
        "type": "apply_complete",
        "@message": "secret",
        "hook": {
            "resource": resource,
            "action": "update",
            "elapsed_seconds": 12,
            "id_value": "private-id",
        },
    }
    assert (
        terraform_progress.progress(event)
        == "aws_lambda_function.chat: update complete (12s)"
    )
    assert (
        terraform_progress.progress(
            {
                "type": "change_summary",
                "changes": {"operation": "apply", "add": 2, "change": 1, "remove": 0},
            }
        )
        == "Apply: 2 added, 1 changed, 0 removed"
    )
    assert (
        terraform_progress.progress(
            {
                "type": "diagnostic",
                "diagnostic": {"severity": "error", "detail": "private"},
            }
        )
        == "Terraform error; details saved in private diagnostics"
    )


# Ignore unknown events and refuse malformed metadata rather than printing raw messages.
def test_private_output():
    for event in (
        {"type": "outputs", "outputs": {"secret": "private"}},
        {"type": "log", "@message": "private"},
        {
            "type": "apply_start",
            "hook": {
                "resource": {
                    "resource_type": "aws_secret\n::error::private",
                    "resource_name": "x",
                },
                "action": "create",
            },
        },
        [],
        None,
    ):
        assert terraform_progress.progress(event) is None


# Keep Terraform's exit status and full private output without echoing provider content.
@pytest.mark.parametrize("code", [0, 7])
def test_command_failure(tmp_path, code):
    terraform = tmp_path / "terraform"
    event = {
        "type": "refresh_start",
        "hook": {
            "resource": {
                "resource_type": "aws_lambda_function",
                "resource_name": "chat",
            }
        },
    }
    terraform.write_text(
        "#!/bin/sh\ntest \"$2\" = -json || exit 99\nprintf '%s\\n' '"
        + json.dumps(event)
        + f"' 'private-provider-output'\nexit {code}\n"
    )
    terraform.chmod(0o700)
    log = tmp_path / "diagnostics"
    env = {**os.environ, "PATH": str(tmp_path) + os.pathsep + os.environ["PATH"]}
    result = subprocess.run(
        [
            sys.executable,
            str(Path(terraform_progress.__file__)),
            str(log),
            "plan",
            "-input=false",
        ],
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == code
    assert "aws_lambda_function.chat: refresh started" in result.stdout
    assert "private-provider-output" not in result.stdout + result.stderr
    assert "private-provider-output" in log.read_text()
