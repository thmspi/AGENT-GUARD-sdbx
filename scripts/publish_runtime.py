"""Approved Runtime image publication.

Purpose:
    Publish the exact reviewed container archive during protected Terraform apply.

Responsibilities:
    - Require a GitHub Actions runner before any external operation.
    - Verify the plan-bound archive checksum, immutable image ID and architecture.
    - Publish an immutable ECR tag and verify its content identity on retries.
"""

import hashlib
import json
import os
import re

# Fixed executables receive validated argument vectors without a shell.
import subprocess  # nosec B404
import tempfile
from pathlib import Path


# Command output stays private, including the short-lived ECR login credential.
def run(*args, **kwargs):
    return subprocess.run(  # nosec B603
        args, check=True, capture_output=True, text=True, **kwargs
    ).stdout


def publish():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise ValueError("Publication requires a GitHub Actions runner")
    repository = os.environ["RUNTIME_REPOSITORY"]
    image_id = os.environ["RUNTIME_IMAGE_ID"]
    checksum = os.environ["RUNTIME_ARCHIVE_SHA256"]
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image_id):
        raise ValueError("Invalid approved image ID")
    if not re.fullmatch(r"[0-9a-f]{64}", checksum):
        raise ValueError("Invalid approved archive checksum")
    if not re.fullmatch(
        r"[0-9]{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/agent-guard-(dev|prod|playground)-chat",
        repository,
    ):
        raise ValueError("Unexpected Runtime repository")
    archive = Path(__file__).resolve().parents[1] / "artifacts/agentcore/chat/image.tar"
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != checksum:
            raise ValueError("Approved image archive checksum mismatch")
    run("docker", "load", "--input", str(archive))
    image = json.loads(run("docker", "image", "inspect", image_id))[0]
    if (
        image["Id"] != image_id
        or image["Os"] != "linux"
        or image["Architecture"] != "arm64"
    ):
        raise ValueError("Approved Runtime image is not Linux ARM64")
    registry, name = repository.split("/", 1)
    tag = image_id.replace(":", "-")

    def remote_image():
        return json.loads(
            run(
                "aws",
                "ecr",
                "batch-get-image",
                "--repository-name",
                name,
                "--image-ids",
                f"imageTag={tag}",
                "--output",
                "json",
            )
        )

    existing = remote_image()
    if not existing["images"]:
        failures = existing.get("failures", [])
        if len(failures) != 1 or failures[0].get("failureCode") != "ImageNotFound":
            raise ValueError("Could not check the immutable image tag")
        with tempfile.TemporaryDirectory() as config:
            env = {**os.environ, "DOCKER_CONFIG": config}
            token = run("aws", "ecr", "get-login-password").strip()
            run(
                "docker",
                "login",
                "--username",
                "AWS",
                "--password-stdin",
                registry,
                input=token,
                env=env,
            )
            run("docker", "tag", image_id, f"{repository}:{tag}")
            run("docker", "push", f"{repository}:{tag}", env=env)
        existing = remote_image()
    images = existing["images"]

    # Docker engines identify images by either their configuration or manifest digest.
    if len(images) != 1 or image_id not in {
        json.loads(images[0]["imageManifest"])["config"]["digest"],
        "sha256:" + hashlib.sha256(images[0]["imageManifest"].encode()).hexdigest(),
    }:
        raise ValueError("Published image does not match the approved image ID")


if __name__ == "__main__":
    try:
        publish()
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise SystemExit(
            "Runtime image publication failed; no rebuild or mutable-tag fallback is permitted"
        ) from None
