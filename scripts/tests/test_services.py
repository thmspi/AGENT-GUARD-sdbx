"""Services tests.

Purpose:
    Verify backend service discovery, validation, and command execution.

Responsibilities:
    - Check service discovery and packaging requirements.
    - Verify validation failures and mutation reporting behavior.
"""

import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import services


def roots(tmp_path):
    for name in ("lambdas", "agentcore"):
        (tmp_path / "backend" / name).mkdir(parents=True)


def npm_service(path):
    path.mkdir()
    (path / "package.json").write_text(
        json.dumps(
            {
                "scripts": {"lint": "lint", "test": "test", "build": "build"},
                "files": ["handler.mjs"],
            }
        )
    )
    (path / "package-lock.json").write_text("{}")
    (path / "handler.mjs").write_text("export const handler = () => {};\n")


def python_service(path):
    (path / "src/nested").mkdir(parents=True)
    (path / "tests").mkdir()
    (path / "pyproject.toml").write_text("[project]\nname = 'fixture'\n")
    (path / "uv.lock").write_text("")
    (path / "src/main.py").write_text(
        "def lambda_handler(event, context): return None\n"
    )


# Verify discover multiple services and nested source.
def test_discover_multiple_services_and_nested_source(tmp_path):
    roots(tmp_path)
    python_service(tmp_path / "backend/lambdas/first")
    python_service(tmp_path / "backend/lambdas/second")
    npm_service(tmp_path / "backend/lambdas/stream")
    runtime = tmp_path / "backend/agentcore/runtime"
    runtime.mkdir()
    (runtime / "Dockerfile").write_text("FROM scratch\n")
    found = services.discover(tmp_path)
    assert [(s.path.name, s.language, s.container) for s in found] == [
        ("first", "python", False),
        ("second", "python", False),
        ("stream", "npm", False),
        ("runtime", None, True),
    ]


# Verify discovery rejects invalid service.
@pytest.mark.parametrize(
    "kind", ["unsupported", "npm-lock", "python-lock", "agentcore"]
)
def test_discovery_rejects_invalid_service(tmp_path, kind):
    roots(tmp_path)
    path = (
        tmp_path
        / "backend"
        / ("agentcore" if kind == "agentcore" else "lambdas")
        / "invalid"
    )
    path.mkdir()
    if kind == "npm-lock":
        (path / "package.json").write_text("{}")
    if kind == "python-lock":
        (path / "pyproject.toml").write_text("")
    with pytest.raises(ValueError):
        services.discover(tmp_path)


# Verify discovery tracks additions and deletions.
def test_discovery_tracks_additions_and_deletions(tmp_path):
    roots(tmp_path)
    path = tmp_path / "backend/lambdas/new"
    assert services.discover(tmp_path) == []
    npm_service(path)
    assert len(services.discover(tmp_path)) == 1
    import shutil

    shutil.rmtree(path)
    assert services.discover(tmp_path) == []


# Verify python source cannot bypass coverage in container.
def test_python_source_cannot_bypass_coverage_in_container(tmp_path):
    roots(tmp_path)
    runtime = tmp_path / "backend/agentcore/runtime"
    runtime.mkdir()
    (runtime / "Dockerfile").write_text("FROM scratch\n")
    (runtime / "main.py").write_text("print('runtime')\n")
    with pytest.raises(ValueError, match="Python source requires"):
        services.discover(tmp_path)


# Verify failure stops checks and propagates.
def test_failure_stops_checks_and_propagates(tmp_path, monkeypatch):
    root = tmp_path / "service"
    calls = []

    def fail(*command, **kwargs):
        calls.append(command)
        if command[:3] == ("npm", "run", "test"):
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(services, "run", fail)
    with pytest.raises(subprocess.CalledProcessError):
        services.validate(services.Service(root, "lambdas", "npm", False))
    assert not any(command[:3] == ("npm", "run", "build") for command in calls)


# Verify temporary names ending in underscores remain valid Docker tags for build and scan.
@pytest.mark.parametrize("temporary_name", ["tmpzby21ly_", "tmp_abcd123"])
def test_agentcore_build_and_scan(tmp_path, monkeypatch, temporary_name):
    calls = []
    temporary = tmp_path / temporary_name
    monkeypatch.setattr(
        services.tempfile, "TemporaryDirectory", lambda: nullcontext(str(temporary))
    )
    monkeypatch.setattr(services, "run", lambda *args, **kwargs: calls.append(args))
    services.validate(services.Service(tmp_path, "agentcore", "python", True))
    assert any(
        command[:4] == ("docker", "build", "--platform", "linux/arm64")
        for command in calls
    )
    image = f"agent-guard-ci:{temporary_name}"
    assert (
        "docker",
        "build",
        "--platform",
        "linux/arm64",
        "-t",
        image,
        str(tmp_path),
    ) in calls
    assert ("docker", "save", image, "-o", f"{temporary}/image.tar") in calls
    assert any("--include-dev-deps" in command for command in calls)
    assert any("/scan/image.tar" in command for command in calls)
    assert any("--cov-fail-under=85" in command for command in calls)


# Verify mutation ignores only reviewed survivors.
@pytest.mark.parametrize(
    ("mutant", "status", "new_value", "service_path", "ignored"),
    [
        ("http_helpers.x_history_request__mutmut_118", "survived", "None", "api", True),
        (
            "http_helpers.x_history_request__mutmut_118",
            "survived",
            "True",
            "api",
            False,
        ),
        (
            "http_helpers.x_history_request__mutmut_118",
            "no tests",
            "None",
            "api",
            False,
        ),
        (
            "http_helpers.x_history_request__mutmut_117",
            "survived",
            "None",
            "api",
            False,
        ),
        (
            "http_helpers.x_history_request__mutmut_118",
            "survived",
            "None",
            "mock",
            False,
        ),
    ],
)
def test_mutation_ignores_only_reviewed_survivors(
    tmp_path, monkeypatch, capsys, mutant, status, new_value, service_path, ignored
):
    path = services.ROOT / "backend/lambdas" / service_path
    service = services.Service(path, "lambdas", "python", False)
    diff = (
        f"# {mutant}: {status}\n--- src/http_helpers.py\n+++ src/http_helpers.py\n"
        '@@ -1 +1 @@\n-        or not valid_text(t.get("reply"), 200 * 1024, False)\n'
        f'+        or not valid_text(t.get("reply"), 200 * 1024, {new_value})\n'
    )

    def run(*command, **kwargs):
        if command[-1] == "results":
            return SimpleNamespace(stdout=f"    {mutant}: {status}\n")
        if command[-2] == "show":
            assert command[-1] == mutant
            print(diff, end="")
            return SimpleNamespace(stdout=diff)
        return None

    monkeypatch.setattr(services, "run", run)
    if ignored:
        services.mutation(service)
    else:
        with pytest.raises(RuntimeError, match="Mutation survivors"):
            services.mutation(service)
    output = capsys.readouterr().out
    assert diff in output
    assert ("Ignored equivalent mutation" in output) == ignored
    report = (tmp_path / "summary.md").read_text()
    assert ("No unexpected mutation results." in report) == ignored
    assert ("1 reviewed equivalent survivors." in report) == ignored


# Verify the Unicode encoder equivalent applies only to its exact Runtime diff.
@pytest.mark.parametrize(
    "new_value,kind,name,ignored",
    [
        ("None", "agentcore", "chat", True),
        ("True", "agentcore", "chat", False),
        ("None", "lambdas", "mock", False),
    ],
)
def test_runtime_mutation_review(tmp_path, monkeypatch, new_value, kind, name, ignored):
    service = services.Service(
        services.ROOT / "backend" / kind / name, kind, "python", kind == "agentcore"
    )
    mutant = "protected_tools.xǁProtectedToolsǁcall__mutmut_36"
    diff = f"-        passage = json.dumps(value, ensure_ascii=False)\n+        passage = json.dumps(value, ensure_ascii={new_value})\n"

    def run(*command, **kwargs):
        if command[-1] == "results":
            return SimpleNamespace(stdout=f"{mutant}: survived\n")
        if command[-2] == "show":
            return SimpleNamespace(stdout=diff)
        return None

    monkeypatch.setattr(services, "run", run)
    if ignored:
        services.mutation(service)
    else:
        with pytest.raises(RuntimeError, match="Mutation survivors"):
            services.mutation(service)
    assert (
        "1 reviewed equivalent survivors." in (tmp_path / "summary.md").read_text()
    ) == ignored


# Verify mutation report runs remaining services after failure.
def test_mutation_report_runs_remaining_services_after_failure(tmp_path, monkeypatch):
    checked = []

    def mutate(service):
        checked.append(service.path.name)
        if service.path.name == "first":
            raise RuntimeError("survivor")

    monkeypatch.setattr(services, "mutation", mutate)
    items = [
        services.Service(tmp_path / name, "lambdas", "python", False)
        for name in ("first", "second")
    ]
    with pytest.raises(SystemExit):
        services.mutation_report(items)
    assert checked == ["first", "second"]


# A reviewed diagnostic permits only its exact message mutation, never a changed exception or branch.
@pytest.mark.parametrize(
    "status,change,ignored",
    [
        ("survived", "        raise ValueError(None)", True),
        ("survived", "        raise RuntimeError(None)", False),
        ("survived", '        raise ValueError("different")', False),
        ("no tests", "        raise ValueError(None)", False),
    ],
)
def test_archive_diagnostic_equivalence(tmp_path, monkeypatch, status, change, ignored):
    service = services.Service(
        services.ROOT / "backend/lambdas/api", "lambdas", "python", False
    )
    mutant = "archive_records.x_actor__mutmut_4"
    diff = f'-        raise ValueError("Missing user identity")\n+{change}\n'

    def run(*command, **kwargs):
        if command[-1] == "results":
            return SimpleNamespace(stdout=f"{mutant}: {status}\n")
        if command[-2] == "show":
            return SimpleNamespace(stdout=diff)
        return None

    monkeypatch.setattr(services, "run", run)
    if ignored:
        services.mutation(service)
    else:
        with pytest.raises(RuntimeError, match="Mutation survivors"):
            services.mutation(service)
    assert (
        "1 reviewed equivalent survivors." in (tmp_path / "summary.md").read_text()
    ) == ignored


# Streaming equivalents are ignored only for their exact service, ID, exception and message diff.
@pytest.mark.parametrize(
    "kind,name,mutant,line",
    [
        (
            "lambdas",
            "api",
            "stream_events.x_status__mutmut_32",
            '        raise ValueError("Invalid activity")',
        ),
        (
            "agentcore",
            "chat",
            "activity.xǁTimelineǁstart__mutmut_10",
            '        raise ValueError("Invalid activity")',
        ),
    ],
)
@pytest.mark.parametrize(
    "change,ignored",
    [
        ("        raise ValueError(None)", True),
        ("        raise RuntimeError(None)", False),
        ('        raise ValueError("different")', False),
        ("    return None", False),
    ],
)
def test_stream_diagnostic_review(
    tmp_path, monkeypatch, kind, name, mutant, line, change, ignored
):
    service = services.Service(
        services.ROOT / "backend" / kind / name, kind, "python", kind == "agentcore"
    )
    diff = f"-{line}\n+{change}\n"

    def run(*command, **kwargs):
        if command[-1] == "results":
            return SimpleNamespace(stdout=f"{mutant}: survived\n")
        if command[-2] == "show":
            return SimpleNamespace(stdout=diff)
        return None

    monkeypatch.setattr(services, "run", run)
    if ignored:
        services.mutation(service)
    else:
        with pytest.raises(RuntimeError, match="Mutation survivors"):
            services.mutation(service)
