"""Artifacts tests.

Purpose:
    Verify deployment artifact construction, integrity, and safe restoration.

Responsibilities:
    - Verify deterministic packaging and exact deployment bundle restoration.
    - Reject tampering, unsafe archive members, and dependency collisions.
"""

import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build
from artifacts import pack, restore
from build import zip_tree


# Verify deployment bundles round-trip and reject altered contents.
def test_plan_roundtrip_and_tampering(tmp_path):
    source = tmp_path / "source"
    (source / "artifacts/frontend").mkdir(parents=True)
    (source / "artifacts/frontend/index.html").write_text("approved")
    plan = tmp_path / "plan"
    plan.write_bytes(b"saved plan")
    bundle = tmp_path / "bundle.tar"
    pack(source, plan, bundle)
    output = tmp_path / "output"
    restored_plan = tmp_path / "restored-plan"
    restore(bundle, output, restored_plan)
    assert restored_plan.read_bytes() == b"saved plan"
    assert (output / "artifacts/frontend/index.html").read_text() == "approved"
    bad = tmp_path / "bad.tar"
    with tarfile.open(bad, "w") as archive:
        for name, content in {
            "plan": b"tampered",
            "hashes.json": json.dumps({"plan": "wrong"}).encode(),
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(content)
            archive.addfile(member, io.BytesIO(content))
    with pytest.raises(ValueError, match="checksum"):
        restore(bad, tmp_path / "rejected", restored_plan)
    assert not (tmp_path / "rejected").exists()


# Verify artifact restoration rejects unsafe archive members.
@pytest.mark.parametrize(
    "name", ["../outside", "/outside", "artifacts/../../outside", "unknown"]
)
def test_rejects_unsafe_members(tmp_path, name):
    bundle = tmp_path / "bundle.tar"
    with tarfile.open(bundle, "w") as archive:
        archive.addfile(tarfile.TarInfo(name), io.BytesIO(b""))
    with pytest.raises(ValueError, match="Unsafe"):
        restore(bundle, tmp_path / "root", tmp_path / "plan")


# Verify zip is deterministic and excludes caches.
def test_zip_is_deterministic_and_excludes_caches(tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "main.py").write_text("pass")
    (source / "__pycache__").mkdir()
    (source / "__pycache__/main.pyc").write_bytes(b"cache")
    one, two = tmp_path / "one.zip", tmp_path / "two.zip"
    zip_tree(source, one)
    zip_tree(source, two)
    assert one.read_bytes() == two.read_bytes()
    with zipfile.ZipFile(one) as archive:
        assert archive.namelist() == ["main.py"]


# Verify prepare removes stale build inputs.
def test_prepare_removes_stale_build_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "ROOT", tmp_path)
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/stale.zip").write_bytes(b"stale")
    build.prepare()
    assert list((tmp_path / "artifacts").iterdir()) == []


# Verify python package preserves nested modules and removes scripts.
def test_python_package_preserves_nested_modules_and_removes_scripts(
    tmp_path, monkeypatch
):
    from services import Service

    service = tmp_path / "api"
    (service / "src/nested").mkdir(parents=True)
    (service / "src/main.py").write_text("def lambda_handler(event, context): pass")
    (service / "src/nested/module.py").write_text("pass")
    stage = tmp_path / "stage"
    stage.mkdir()

    def fake_run(*command, **kwargs):
        if command[1:3] == ("pip", "install"):
            (stage / "bin").mkdir()
            (stage / "bin/cli").write_text("machine path")
            (stage / "dependency.dist-info").mkdir()
            (stage / "dependency.dist-info/RECORD").write_text(
                "bin/cli,x,10\ndependency.py,,\n"
            )

    monkeypatch.setattr(build, "run", fake_run)
    build.python_package(Service(service, "lambdas", "python", False), stage, tmp_path)
    assert (stage / "nested/module.py").read_text() == "pass"
    assert not (stage / "bin").exists()
    assert (stage / "dependency.dist-info/RECORD").read_text() == "dependency.py,,\n"


# Verify python package rejects dependency collision.
def test_python_package_rejects_dependency_collision(tmp_path, monkeypatch):
    from services import Service

    service = tmp_path / "api"
    (service / "src").mkdir(parents=True)
    (service / "src/main.py").write_text("def lambda_handler(event, context): pass")
    stage = tmp_path / "stage"
    stage.mkdir()
    (stage / "main.py").write_text("dependency")
    monkeypatch.setattr(build, "run", lambda *args, **kwargs: None)
    with pytest.raises(ValueError, match="conflicts"):
        build.python_package(
            Service(service, "lambdas", "python", False), stage, tmp_path
        )


# Verify node packaging rejects missing runtime modules.
def test_node_packaging_rejects_missing_runtime_modules(tmp_path):
    source = tmp_path / "source"
    stage = tmp_path / "stage"
    (source / "lib").mkdir(parents=True)
    (stage / "lib").mkdir(parents=True)
    (source / "lib/required.mjs").write_text("export const value = 1")
    (source / "lib/required.test.mjs").write_text("")
    with pytest.raises(ValueError, match="required.mjs"):
        build.validate_npm_files(source, stage)
    (stage / "lib/required.mjs").write_text("export const value = 1")
    build.validate_npm_files(source, stage)


# Verify node package contains importable nested modules.
def test_node_package_contains_importable_nested_modules(tmp_path, monkeypatch):
    from services import Service

    monkeypatch.setenv("NPM_CONFIG_CACHE", str(tmp_path / "npm-cache"))
    source = tmp_path / "service"
    (source / "lib").mkdir(parents=True)
    manifest = {
        "name": "fixture",
        "version": "1.0.0",
        "type": "module",
        "files": ["handler.mjs", "lib"],
        "scripts": {"build": "node --check handler.mjs"},
    }
    (source / "package.json").write_text(json.dumps(manifest))
    (source / "package-lock.json").write_text(
        json.dumps(
            {
                "name": "fixture",
                "version": "1.0.0",
                "lockfileVersion": 3,
                "requires": True,
                "packages": {"": {"name": "fixture", "version": "1.0.0"}},
            }
        )
    )
    (source / "handler.mjs").write_text(
        'import {value} from "./lib/helper.mjs"; export const handler = () => value;'
    )
    (source / "lib/helper.mjs").write_text("export const value = 42;")
    stage = tmp_path / "stage"
    stage.mkdir()
    build.npm_package(Service(source, "lambdas", "npm", False), stage, tmp_path)
    subprocess.run(
        [
            "node",
            "--input-type=module",
            "-e",
            "const m = await import(process.argv[1]); if (m.handler() !== 42) process.exit(1)",
            (stage / "handler.mjs").as_uri(),
        ],
        check=True,
    )


# Verify build discovers multiple Lambdas.
def test_build_discovers_multiple_lambdas(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "run", lambda *args, **kwargs: None)
    (tmp_path / "backend/agentcore").mkdir(parents=True)
    for name in ("first", "mock"):
        service = tmp_path / "backend/lambdas" / name
        (service / "src/nested").mkdir(parents=True)
        (service / "tests").mkdir()
        (service / "src/main.py").write_text("def lambda_handler(event, context): pass")
        (service / "src/nested/module.py").write_text("value = 1")
        (service / "pyproject.toml").write_text("")
        (service / "uv.lock").write_text("")
    (tmp_path / "frontend/dist").mkdir(parents=True)
    (tmp_path / "frontend/dist/index.html").write_text("app")
    (tmp_path / "infra/openapi").mkdir(parents=True)
    (tmp_path / "infra/openapi/openapi.json.tftpl").write_text("{}")
    build.prepare()
    build.main()
    for name in ("first", "mock"):
        with zipfile.ZipFile(tmp_path / "artifacts" / f"{name}.zip") as archive:
            assert archive.namelist() == ["main.py", "nested/module.py"]


# Verify packaging normalizes image/archive timestamps and preserves the inspected ARM image in its plan bundle.
def test_container_package_round_trip(tmp_path, monkeypatch):
    from services import Service

    output = tmp_path / "source/artifacts"
    output.mkdir(parents=True)
    service = Service(tmp_path / "backend/agentcore/chat", "agentcore", "python", True)
    image_id = "sha256:" + "a" * 64
    calls = []

    def run(*command, **kwargs):
        calls.append(command)
        if command[:3] == ("docker", "image", "inspect"):
            return SimpleNamespace(
                stdout=json.dumps(
                    [{"Id": image_id, "Os": "linux", "Architecture": "arm64"}]
                )
            )
        if command[:3] == ("docker", "buildx", "build"):
            (output / "agentcore/chat/image.tar").write_bytes(
                b"exact reviewed container archive"
            )

    monkeypatch.setattr(build, "run", run)
    build.container_package(service, output)
    assert calls == [
        (
            "docker",
            "buildx",
            "build",
            "--platform",
            "linux/arm64",
            "--build-arg",
            "SOURCE_DATE_EPOCH=0",
            "--output",
            f"type=docker,dest={output / 'agentcore/chat/image.tar'},rewrite-timestamp=true",
            "-t",
            "agent-guard-build-chat",
            str(service.path),
        ),
        ("docker", "load", "--input", str(output / "agentcore/chat/image.tar")),
        ("docker", "image", "inspect", "agent-guard-build-chat"),
    ]
    manifest = json.loads((output / "agentcore/chat/image.json").read_text())
    assert manifest == {
        "image_id": image_id,
        "platform": "linux/arm64",
        "archive_sha256": hashlib.sha256(
            b"exact reviewed container archive"
        ).hexdigest(),
    }
    plan = tmp_path / "plan"
    plan.write_bytes(b"approved plan")
    bundle = tmp_path / "bundle"
    pack(output.parent, plan, bundle)
    restore(bundle, tmp_path / "restored", tmp_path / "restored-plan")
    assert (
        tmp_path / "restored/artifacts/agentcore/chat/image.tar"
    ).read_bytes() == b"exact reviewed container archive"
    assert (
        json.loads(
            (tmp_path / "restored/artifacts/agentcore/chat/image.json").read_text()
        )
        == manifest
    )


# Verify an incompatible platform or mutable image reference is rejected before archival.
@pytest.mark.parametrize(
    "field,value",
    [("Architecture", "amd64"), ("Os", "windows"), ("Id", "mutable:latest")],
)
def test_container_package_rejects_invalid_image(tmp_path, monkeypatch, field, value):
    from services import Service

    metadata = {
        "Id": "sha256:" + "a" * 64,
        "Os": "linux",
        "Architecture": "arm64",
        field: value,
    }
    calls = []

    def run(*command, **kwargs):
        calls.append(command)
        return SimpleNamespace(stdout=json.dumps([metadata]))

    monkeypatch.setattr(build, "run", run)
    with pytest.raises(ValueError, match="Invalid AgentCore image"):
        build.container_package(
            Service(tmp_path / "chat", "agentcore", "python", True),
            tmp_path / "artifacts",
        )
    assert not list((tmp_path / "artifacts").rglob("image.json"))


# Verify discovered AgentCore services enter deployment packaging rather than being silently skipped.
def test_build_discovers_agentcore(tmp_path, monkeypatch):
    from services import Service

    monkeypatch.setattr(build, "ROOT", tmp_path)
    service = Service(tmp_path / "backend/agentcore/chat", "agentcore", "python", True)
    monkeypatch.setattr(build, "discover", lambda _: [service])
    packaged = []
    monkeypatch.setattr(build, "container_package", lambda *args: packaged.append(args))
    (tmp_path / "frontend/dist").mkdir(parents=True)
    (tmp_path / "frontend/dist/index.html").write_text("app")
    (tmp_path / "infra/openapi").mkdir(parents=True)
    (tmp_path / "infra/openapi/openapi.json.tftpl").write_text("{}")
    build.prepare()
    build.main()
    assert packaged == [(service, tmp_path / "artifacts")]


def runtime_archive():
    content = io.BytesIO()
    with tarfile.open(fileobj=content, mode="w:gz") as archive:
        for name, data in {
            "python/bin/python3.14": b"interpreter",
            "python/lib/python3.14/os.py": b"standard library",
            "python/lib/python3.14/site-packages/pip.py": b"excluded",
            "python/share/terminfo/irrelevant": b"excluded",
        }.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return content.getvalue()


# Verify custom runtime download is verified and excludes packages.
def test_custom_runtime_download_is_verified_and_excludes_packages(
    tmp_path, monkeypatch
):
    import hashlib

    content = runtime_archive()
    monkeypatch.setattr(build, "urlopen", lambda *_args, **_kwargs: io.BytesIO(content))
    monkeypatch.setattr(
        build, "PYTHON_RUNTIME_SHA256", hashlib.sha256(content).hexdigest()
    )
    stage = tmp_path / "stage"
    stage.mkdir()
    build.add_custom_runtime(stage, tmp_path)
    assert (stage / "python-runtime/bin/python3.14").read_bytes() == b"interpreter"
    assert (
        stage / "python-runtime/lib/python3.14/os.py"
    ).read_bytes() == b"standard library"
    assert not (stage / "python-runtime/lib/python3.14/site-packages").exists()
    assert not (tmp_path / "python-runtime/python/share").exists()


# Verify custom runtime rejects checksum mismatch.
def test_custom_runtime_rejects_checksum_mismatch(tmp_path, monkeypatch):
    monkeypatch.setattr(
        build, "urlopen", lambda *_args, **_kwargs: io.BytesIO(b"tampered")
    )
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(ValueError, match="checksum mismatch"):
        build.add_custom_runtime(stage, tmp_path)
    assert not (stage / "python-runtime").exists()


# Verify test-only paths leave the deployment build cache key unchanged.
@pytest.mark.parametrize(
    "path",
    [
        "backend/agentcore/chat/tests/test_main.py",
        "backend/lambdas/workbench/tests/fixtures/page.json",
        "frontend/e2e/tools.live.ts",
        "frontend/local-preview/vite.config.ts",
        "frontend/playwright.config.ts",
        "frontend/playwright.live.config.ts",
        "frontend/src/App.test.tsx",
        "frontend/src/stream.test.ts",
    ],
)
def test_build_inputs_digest_ignores_test_only_paths(path):
    base = "100644 blob aaaa\tbackend/lambdas/api/src/main.py"
    test_only = f"100644 blob bbbb\t{path}"
    assert build.build_inputs_digest(base) == build.build_inputs_digest(
        f"{base}\n{test_only}"
    )


# Verify every artifact source still changes the deployment build cache key.
@pytest.mark.parametrize(
    "path",
    [
        "backend/agentcore/chat/src/orchestration.py",
        "backend/agentcore/chat/Dockerfile",
        "backend/lambdas/api/uv.lock",
        "backend/lambdas/api/pyproject.toml",
        "frontend/src/App.tsx",
        "frontend/src/contest.ts",
        "frontend/vite.config.ts",
        "frontend/package-lock.json",
        "infra/openapi/openapi.json.tftpl",
        "scripts/build.py",
    ],
)
def test_build_inputs_digest_tracks_artifact_sources(path):
    base = "100644 blob aaaa\tfrontend/index.html"
    before = build.build_inputs_digest(f"{base}\n100644 blob bbbb\t{path}")
    after = build.build_inputs_digest(f"{base}\n100644 blob cccc\t{path}")
    assert before != after


# Verify the digest covers the committed build inputs of this repository.
def test_build_inputs_digest_reads_committed_inputs(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["build.py", "--inputs-digest"])
    build.entrypoint()
    digest = capsys.readouterr().out.strip()
    listing = subprocess.run(
        ["git", "ls-tree", "-r", "HEAD", "--", *build.BUILD_INPUTS],
        cwd=build.ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "\tfrontend/e2e/" in listing
    assert digest == build.build_inputs_digest(listing)
    assert re.fullmatch(r"[0-9a-f]{64}", digest)
