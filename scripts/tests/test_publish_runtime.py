"""Approved image publication tests.

Purpose:
    Verify image publication cannot bypass approval or substitute deployment artifacts.

Responsibilities:
    - Reject local execution, archive tampering and incompatible images before push.
    - Check immutable publication, credential isolation and retry verification.
"""

import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_runtime

IMAGE = "sha256:" + "a" * 64
TAG = "sha256-" + "a" * 64
REPOSITORY = "000000000000.dkr.ecr.eu-west-3.amazonaws.com/agent-guard-playground-chat"
PRESENT = {"images": [{"imageManifest": json.dumps({"config": {"digest": IMAGE}})}]}
MISSING = {"images": [], "failures": [{"failureCode": "ImageNotFound"}]}


@pytest.fixture
def runner(tmp_path, monkeypatch):
    monkeypatch.setattr(
        publish_runtime, "__file__", str(tmp_path / "scripts/publish_runtime.py")
    )
    archive = tmp_path / "artifacts/agentcore/chat/image.tar"
    archive.parent.mkdir(parents=True)
    archive.write_bytes(b"reviewed image archive")
    for key, value in {
        "GITHUB_ACTIONS": "true",
        "RUNTIME_REPOSITORY": REPOSITORY,
        "RUNTIME_IMAGE_ID": IMAGE,
        "RUNTIME_ARCHIVE_SHA256": hashlib.sha256(archive.read_bytes()).hexdigest(),
    }.items():
        monkeypatch.setenv(key, value)
    calls = []
    remote = [MISSING, PRESENT]
    image = {"Id": IMAGE, "Os": "linux", "Architecture": "arm64"}

    def run(*args, **kwargs):
        calls.append((args, kwargs))
        if args[:3] == ("docker", "image", "inspect"):
            return json.dumps([image])
        if args[:3] == ("aws", "ecr", "batch-get-image"):
            return json.dumps(remote.pop(0))
        if args[:3] == ("aws", "ecr", "get-login-password"):
            return "synthetic-token\n"
        return ""

    monkeypatch.setattr(publish_runtime, "run", run)
    return archive, calls, remote, image


# Verify publication uses the reviewed image ID and keeps login credentials outside argv.
def test_publish_reviewed_image(runner):
    archive, calls, _, _ = runner
    publish_runtime.publish()
    commands = [args for args, _ in calls]
    assert commands[:2] == [
        ("docker", "load", "--input", str(archive)),
        ("docker", "image", "inspect", IMAGE),
    ]
    assert ("docker", "tag", IMAGE, f"{REPOSITORY}:{TAG}") in commands
    assert ("docker", "push", f"{REPOSITORY}:{TAG}") in commands
    login = [
        (args, kwargs) for args, kwargs in calls if args[:2] == ("docker", "login")
    ]
    assert len(login) == 1
    args, kwargs = login[0]
    assert args == (
        "docker",
        "login",
        "--username",
        "AWS",
        "--password-stdin",
        REPOSITORY.split("/")[0],
    )
    assert kwargs["input"] == "synthetic-token"
    assert "DOCKER_CONFIG" in kwargs["env"]
    assert not Path(kwargs["env"]["DOCKER_CONFIG"]).exists()
    assert sum(args[:3] == ("aws", "ecr", "batch-get-image") for args in commands) == 2
    assert not any("build" in args for args in commands)


# Verify retries reuse only a tag whose remote configuration matches the reviewed image.
def test_existing_image_is_verified_without_push(runner):
    _, calls, remote, _ = runner
    remote[:] = [PRESENT]
    publish_runtime.publish()
    assert len(calls) == 3
    assert not any(
        args[:2] in [("docker", "push"), ("docker", "login")] for args, _ in calls
    )


# Verify Docker's manifest-based image identity is checked against the exact published bytes.
def test_manifest_image_identity(runner, monkeypatch):
    _, calls, remote, image = runner
    manifest = PRESENT["images"][0]["imageManifest"]
    digest = "sha256:" + hashlib.sha256(manifest.encode()).hexdigest()
    monkeypatch.setenv("RUNTIME_IMAGE_ID", digest)
    image["Id"] = digest
    remote[:] = [PRESENT]
    publish_runtime.publish()
    assert len(calls) == 3

    remote[:] = [{"images": [{"imageManifest": manifest + " "}]}]
    with pytest.raises(ValueError, match="does not match"):
        publish_runtime.publish()


# Verify local execution is refused before any command.
@pytest.mark.parametrize("value", ["false", "", "TRUE"])
def test_local_publication_is_refused(runner, monkeypatch, value):
    monkeypatch.setenv("GITHUB_ACTIONS", value)
    with pytest.raises(ValueError, match="GitHub Actions runner"):
        publish_runtime.publish()
    assert runner[1] == []


# Verify malformed plan inputs cannot become command or repository overrides.
@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("RUNTIME_IMAGE_ID", "latest"),
        ("RUNTIME_ARCHIVE_SHA256", "bad"),
        ("RUNTIME_REPOSITORY", "example.com/other"),
        ("RUNTIME_REPOSITORY", REPOSITORY + ";echo test"),
    ],
)
def test_invalid_plan_inputs_are_refused(runner, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    with pytest.raises(ValueError):
        publish_runtime.publish()
    assert runner[1] == []


# Verify tampering is detected before Docker or AWS is called.
def test_archive_tampering_is_refused(runner):
    archive, calls, _, _ = runner
    archive.write_bytes(b"substituted archive")
    with pytest.raises(ValueError, match="checksum mismatch"):
        publish_runtime.publish()
    assert calls == []


# Verify an incompatible loaded image never reaches ECR.
@pytest.mark.parametrize(
    ("field", "value"),
    [("Id", "sha256:" + "b" * 64), ("Architecture", "amd64"), ("Os", "windows")],
)
def test_image_identity_and_platform_are_verified(runner, field, value):
    _, calls, _, image = runner
    image[field] = value
    with pytest.raises(ValueError, match="Linux ARM64"):
        publish_runtime.publish()
    assert len(calls) == 2


# Verify ECR errors and immutable-tag substitution never become a successful deployment.
@pytest.mark.parametrize(
    "remote_value",
    [
        {"images": [], "failures": []},
        {"images": [], "failures": [{"failureCode": "AccessDenied"}]},
        {
            "images": [
                {
                    "imageManifest": json.dumps(
                        {"config": {"digest": "sha256:" + "b" * 64}}
                    )
                }
            ]
        },
        {"images": PRESENT["images"] * 2},
    ],
)
def test_remote_image_failures_are_refused(runner, remote_value):
    _, calls, remote, _ = runner
    remote[:] = [remote_value]
    with pytest.raises(ValueError):
        publish_runtime.publish()
    assert not any(args[:2] == ("docker", "push") for args, _ in calls)


# Verify subprocess execution passes argv without a shell and captures credentials privately.
def test_command_wrapper(monkeypatch):
    command = Mock(return_value=Mock(stdout="result"))
    monkeypatch.setattr(publish_runtime.subprocess, "run", command)
    assert publish_runtime.run("docker", "login", input="synthetic") == "result"
    command.assert_called_once_with(
        ("docker", "login"),
        check=True,
        capture_output=True,
        text=True,
        input="synthetic",
    )
