"""Deployment artifact construction.

Purpose:
    Build immutable deployment inputs from the checked-out commit.

Responsibilities:
    - Build frontend, OpenAPI, Lambda, and AgentCore deployment artifacts.
    - Key the build cache on artifact sources only, so test-only changes reuse it.
    - Package locked dependencies and the custom Python runtime.
"""

import ast
import hashlib
import json
import re
import shutil
import subprocess  # nosec B404
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path
from urllib.request import urlopen

from services import cli, discover, operation, run

ROOT = Path(__file__).resolve().parents[1]
# Committed paths that deployment artifacts are built from.
BUILD_INPUTS = (
    "frontend",
    "backend",
    "infra/openapi",
    "scripts/build.py",
    "scripts/services.py",
    ".github/ci/build.sh",
    ".github/ci/report.sh",
    ".github/workflows/terraform.yml",
)
# Tests and local tooling inside the inputs never reach an artifact.
TEST_ONLY = re.compile(
    r"backend/[^/]+/[^/]+/tests/"
    r"|frontend/(e2e|local-preview)/"
    r"|frontend/playwright(\.live)?\.config\.ts$"
    r"|frontend/src/.*\.test\.tsx?$"
)


def zip_tree(source: Path, target: Path):
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Symlink in Lambda package: {path}")
            if (
                path.is_file()
                and "__pycache__" not in path.parts
                and path.suffix != ".pyc"
            ):
                info = zipfile.ZipInfo(
                    path.relative_to(source).as_posix(), (2026, 1, 1, 0, 0, 0)
                )
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = (
                    0o755 if path.name in {"bootstrap", "python3.14"} else 0o644
                ) << 16
                archive.writestr(info, path.read_bytes())


def python_package(service, stage, temporary):
    requirements = temporary / "requirements.txt"
    run(
        "uv",
        "export",
        "--project",
        str(service.path),
        "--locked",
        "--no-dev",
        "--no-emit-project",
        "--format",
        "requirements-txt",
        "--output-file",
        str(requirements),
    )
    run(
        "uv",
        "pip",
        "install",
        "--python-version",
        "3.14",
        "--python-platform",
        "aarch64-manylinux2014",
        "--only-binary",
        ":all:",
        "--target",
        str(stage),
        "--requirements",
        str(requirements),
    )
    shutil.rmtree(stage / "bin", ignore_errors=True)
    for record in stage.glob("*.dist-info/RECORD"):
        lines = record.read_text().splitlines(keepends=True)
        record.write_text(
            "".join(line for line in lines if not line.startswith("bin/"))
        )
    source = service.path / "src"
    handler = source / "main.py"
    if not handler.is_file():
        raise ValueError(f"Lambda handler main.py is missing: {service.path}")
    if not any(
        isinstance(node, ast.FunctionDef) and node.name == "lambda_handler"
        for node in ast.parse(handler.read_text()).body
    ):
        raise ValueError(f"Lambda handler lambda_handler is missing: {handler}")
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Symlink in Lambda source: {path}")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
            target = stage / path.relative_to(source)
            if target.exists():
                raise ValueError(f"Lambda source conflicts with dependency: {target}")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


PYTHON_RUNTIME_URL = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/20261026/"
    "cpython-3.14.10%2B20261026-aarch64-unknown-linux-gnu-install_only_stripped.tar.gz"
)
PYTHON_RUNTIME_SHA256 = (
    "90f48337bc3dd4ae6eda81e001e4c981236d403b6b5a07778bbdf94ee423dc00"
)


def add_custom_runtime(stage, temporary):
    archive_path = temporary / "python-runtime.tar.gz"
    with (
        urlopen(PYTHON_RUNTIME_URL, timeout=60) as response,  # nosec B310
        archive_path.open("wb") as output,
    ):
        shutil.copyfileobj(response, output)
    with archive_path.open("rb") as downloaded:
        if (
            hashlib.file_digest(downloaded, "sha256").hexdigest()
            != PYTHON_RUNTIME_SHA256
        ):
            raise ValueError("Python runtime archive checksum mismatch")
    extracted = temporary / "python-runtime"
    extracted.mkdir()
    with tarfile.open(archive_path) as archive:
        members = (
            member
            for member in archive
            if member.name == "python/bin/python3.14"
            or member.name.startswith("python/lib/")
        )
        archive.extractall(extracted, members=members, filter="data")
    source = extracted / "python"
    destination = stage / "python-runtime"
    (destination / "bin").mkdir(parents=True)
    shutil.copy2(source / "bin/python3.14", destination / "bin/python3.14")
    shutil.copytree(
        source / "lib",
        destination / "lib",
        symlinks=False,
        ignore=shutil.ignore_patterns(
            "test", "tests", "site-packages", "__pycache__", "config-*", "*.pyc"
        ),
    )


def validate_npm_files(source, stage):
    for path in source.rglob("*"):
        relative = path.relative_to(source)
        if any(
            part in {"node_modules", "tests", "test", "__tests__", ".git"}
            for part in relative.parts
        ):
            continue
        if (
            path.is_file()
            and path.suffix in {".js", ".mjs", ".cjs"}
            and not re.search(r"\.(?:test|spec)\.(?:js|mjs|cjs)$", path.name)
            and not (stage / relative).is_file()
        ):
            raise ValueError(f"JavaScript source missing from npm package: {relative}")


def npm_package(service, stage, temporary):
    run("npm", "ci", "--prefer-offline", "--no-audit", cwd=service.path)
    run("npm", "run", "build", cwd=service.path)
    # npm receives an argument vector and runs without a shell.

    result = run(
        "npm",
        "pack",
        "--json",
        "--pack-destination",
        str(temporary),
        cwd=service.path,
        capture_output=True,
    )

    package = temporary / json.loads(result.stdout)[0]["filename"]
    with tarfile.open(package, "r:gz") as archive:
        archive.extractall(temporary / "extracted", filter="data")
    shutil.copytree(temporary / "extracted/package", stage, dirs_exist_ok=True)
    validate_npm_files(service.path, stage)
    if not any((stage / f"handler.{suffix}").is_file() for suffix in ("mjs", "js")):
        raise ValueError(
            f"Lambda handler handler.mjs or handler.js missing from npm pack: {service.path}"
        )
    shutil.copy2(service.path / "package-lock.json", stage / "package-lock.json")
    run("npm", "ci", "--omit=dev", "--prefer-offline", "--no-audit", cwd=stage)
    (stage / "package-lock.json").unlink()
    shutil.rmtree(stage / "node_modules/.bin", ignore_errors=True)


def container_package(service, output):
    target = output / "agentcore" / service.path.name
    target.mkdir(parents=True)
    tag = f"agent-guard-build-{service.path.name}"
    archive = target / "image.tar"

    # Normalize image and layer timestamps so fresh checkouts retain the same identity.
    run(
        "docker",
        "buildx",
        "build",
        "--platform",
        "linux/arm64",
        "--build-arg",
        "SOURCE_DATE_EPOCH=0",
        "--output",
        f"type=docker,dest={archive},rewrite-timestamp=true",
        "-t",
        tag,
        str(service.path),
    )
    run("docker", "load", "--input", str(archive))
    result = run("docker", "image", "inspect", tag, capture_output=True)
    image = json.loads(result.stdout)[0]
    if (
        image["Os"] != "linux"
        or image["Architecture"] != "arm64"
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", image["Id"])
    ):
        raise ValueError(f"Invalid AgentCore image: {service.path}")
    with archive.open("rb") as source:
        checksum = hashlib.file_digest(source, "sha256").hexdigest()
    (target / "image.json").write_text(
        json.dumps(
            {
                "image_id": image["Id"],
                "platform": "linux/arm64",
                "archive_sha256": checksum,
            },
            sort_keys=True,
        )
        + "\n"
    )


def main():
    output = ROOT / "artifacts"
    frontend = output / "frontend"
    with operation(
        "Stage frontend artifacts", "From repo root: bash .github/ci/build.sh"
    ):
        if frontend.exists():
            shutil.rmtree(frontend)
        shutil.copytree(ROOT / "frontend/dist", frontend)
    for service in discover(ROOT):
        if service.kind == "agentcore":
            with operation(
                f"Archive AgentCore {service.path.name}",
                "From repo root: bash .github/ci/build.sh",
            ):
                container_package(service, output)
            continue
        with tempfile.TemporaryDirectory(dir=output) as temp:
            temporary = Path(temp)
            stage = temporary / "stage"
            stage.mkdir()
            (python_package if service.language == "python" else npm_package)(
                service, stage, temporary
            )
            if service.path.name == "api":
                with operation(
                    "Package verified Python runtime",
                    "From repo root: bash .github/ci/build.sh",
                ):
                    add_custom_runtime(stage, temporary)
            with operation(
                f"Archive Lambda {service.path.name}",
                "From repo root: bash .github/ci/build.sh",
            ):
                zip_tree(stage, output / f"{service.path.name}.zip")
    with operation(
        "Stage OpenAPI template", "From repo root: bash .github/ci/build.sh"
    ):
        shutil.copy2(
            ROOT / "infra/openapi/openapi.json.tftpl", output / "openapi.json.tftpl"
        )


def prepare():
    output = ROOT / "artifacts"
    if output.exists():
        shutil.rmtree(output)
    output.mkdir()


def build_inputs_digest(listing):
    """Hash `git ls-tree -r` output of the build inputs, skipping test-only paths."""
    kept = [
        line
        for line in listing.splitlines()
        if not TEST_ONLY.match(line.partition("\t")[2])
    ]
    return hashlib.sha256("\n".join(kept).encode()).hexdigest()


def entrypoint():
    if sys.argv[1:] == ["--prepare"]:
        prepare()
    elif sys.argv[1:] == ["--inputs-digest"]:
        # Fixed arguments without shell interpolation.
        listing = subprocess.run(  # nosec B603 B607
            ["git", "ls-tree", "-r", "HEAD", "--", *BUILD_INPUTS],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        print(build_inputs_digest(listing))
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit("Usage: build.py [--prepare | --inputs-digest]")


if __name__ == "__main__":
    cli(entrypoint)
