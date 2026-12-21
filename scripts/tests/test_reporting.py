"""Reporting tests.

Purpose:
    Verify CI reporting, failure propagation, and deployment safeguards.

Responsibilities:
    - Verify CI diagnostics, test summaries, and exit status propagation.
    - Check deployment cleanup, secret redaction, and failure handling.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import build
import services

ROOT = Path(__file__).resolve().parents[2]


def bash(body, tmp_path, summary=True):
    env = dict(os.environ)
    if not summary:
        env.pop("GITHUB_STEP_SUMMARY", None)
    return subprocess.run(
        [
            "bash",
            "-c",
            'set -euo pipefail; source "$1";\n' + body,
            "fixture",
            str(ROOT / ".github/ci/report.sh"),
        ],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
    )


# Verify bash diagnostics and cleanup stay in logs.
@pytest.mark.parametrize("code", [0, 7, 42])
def test_bash_diagnostics_and_cleanup_stay_in_logs(tmp_path, code):
    result = bash(
        f"""trap 'saved=$?; touch cleaned; exit "$saved"' EXIT
ci_run fixture 'Run fixture locally' bash -c 'echo original-out; echo original-err >&2; exit {code}'
touch reached
""",
        tmp_path,
    )
    assert result.returncode == code
    assert result.stdout == "original-out\n"
    assert "original-err" in result.stderr
    assert result.stderr.count("::group::") == result.stderr.count("::endgroup::") == 1
    assert ("::error::" in result.stderr) == bool(code)
    assert f"exit {code}" in result.stderr
    assert (tmp_path / "cleaned").exists()
    assert (tmp_path / "reached").exists() == (code == 0)
    assert not (tmp_path / "summary.md").exists()


# Verify pipeline and compound failures stop at original error.
def test_pipeline_and_compound_failures_stop_at_original_error(tmp_path):
    for body, code in [("(exit 7)", 7), ("(exit 42) | cat", 42)]:
        result = bash(
            f"compound() {{ {body}; touch swallowed; }}\nci_run compound 'Run compound' compound",
            tmp_path,
        )
        assert result.returncode == code
        assert not (tmp_path / "swallowed").exists()


# Verify reporting does not corrupt machine stdout.
def test_reporting_does_not_corrupt_machine_stdout(tmp_path):
    result = bash(
        'json=$(ci_run json fixture printf \'{"ok":true}\'); printf "%s" "$json"',
        tmp_path,
    )
    assert result.returncode == 0
    assert result.stdout == '{"ok":true}'


# Verify bash operations ignore summary configuration.
@pytest.mark.parametrize("code", [0, 42])
def test_bash_operations_ignore_summary_configuration(tmp_path, monkeypatch, code):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "missing/summary"))
    result = bash(f"ci_run fixture context bash -c 'exit {code}'", tmp_path)
    assert result.returncode == code
    assert "::warning::" not in result.stderr
    result = bash(
        f"ci_run fixture context bash -c 'exit {code}'", tmp_path, summary=False
    )
    assert result.returncode == code
    assert "::warning::" not in result.stderr


# Verify annotation escaping does not create summary.
def test_annotation_escaping_does_not_create_summary(tmp_path):
    result = bash("ci_run $'name|<tag>%\\n::error::injected' context true", tmp_path)
    assert result.returncode == 0
    assert "::group::name|<tag>%25%0A::error::injected" in result.stderr
    assert not (tmp_path / "summary.md").exists()


# Verify python original output and failure code.
@pytest.mark.parametrize("capture", [False, True])
def test_python_original_output_and_failure_code(tmp_path, capfd, capture):
    with pytest.raises(subprocess.CalledProcessError) as caught:
        services.run(
            sys.executable,
            "-c",
            "import sys; print('original-out'); print('original-err', file=sys.stderr); sys.exit(42)",
            capture_output=capture,
        )
    assert caught.value.returncode == 42
    output = capfd.readouterr()
    assert output.out.count("original-out\n") == 1
    assert output.err.count("original-err\n") == 1
    assert "exit 42" in output.err
    assert output.err.count("::group::") == output.err.count("::endgroup::") == 1
    assert not (tmp_path / "summary.md").exists()


# Verify python capture preserves data and stderr.
def test_python_capture_preserves_data_and_stderr(tmp_path, capfd):
    result = services.run(
        sys.executable,
        "-c",
        "import sys; print('data'); print('diagnostic', file=sys.stderr)",
        capture_output=True,
    )
    assert result.stdout == "data\n"
    output = capfd.readouterr()
    assert output.out == "data\n"
    assert output.err.count("diagnostic\n") == 1
    assert not (tmp_path / "summary.md").exists()


# Verify python CLI preserves subprocess status.
@pytest.mark.parametrize("code,expected", [(7, 7), (42, 42), (-15, 143)])
def test_python_cli_preserves_subprocess_status(code, expected):
    def fail():
        raise subprocess.CalledProcessError(code, ["fixture"])

    with pytest.raises(SystemExit) as caught:
        services.cli(fail)
    assert caught.value.code == expected


# Verify python operations ignore summary configuration.
@pytest.mark.parametrize("code", [0, 7])
def test_python_operations_ignore_summary_configuration(
    tmp_path, monkeypatch, capfd, code
):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "missing/summary"))
    if code:
        with pytest.raises(subprocess.CalledProcessError) as caught:
            services.run(sys.executable, "-c", f"raise SystemExit({code})")
        assert caught.value.returncode == code
    else:
        assert services.run(sys.executable, "-c", "pass").returncode == 0
    assert "::warning::" not in capfd.readouterr().err


# Verify npm pack failure uses shared diagnostics.
def test_npm_pack_failure_uses_shared_diagnostics(tmp_path, monkeypatch, capfd):
    service = services.Service(tmp_path / "service", "lambdas", "npm", False)

    def run(*command, **kwargs):
        if command[:2] == ("npm", "pack"):
            assert kwargs["capture_output"] is True
            return services.run(
                sys.executable,
                "-c",
                "import sys; print('pack diagnostics', file=sys.stderr); sys.exit(42)",
                capture_output=True,
            )

    monkeypatch.setattr(build, "run", run)
    with pytest.raises(subprocess.CalledProcessError) as caught:
        build.npm_package(service, tmp_path / "stage", tmp_path)
    assert caught.value.returncode == 42
    assert "pack diagnostics\n" in capfd.readouterr().err


def terraform_step(name):
    workflow = (ROOT / ".github/workflows/terraform.yml").read_text()
    block = re.search(rf"(?ms)^      - name: {name}\n(.*?)(?=^      - |\Z)", workflow)
    return textwrap.dedent(block.group(1).split("        run: |\n", 1)[1])


# Verify apply failure preserves status and removes plaintext.
@pytest.mark.parametrize("stage,code", [("init", 7), ("apply", 42)])
def test_apply_failure_preserves_status_and_removes_plaintext(
    tmp_path, monkeypatch, stage, code
):
    (tmp_path / ".github/ci").mkdir(parents=True)
    shutil.copy2(ROOT / ".github/ci/report.sh", tmp_path / ".github/ci/report.sh")
    (tmp_path / "approved.tfplan").write_text("approved plan")
    tool = tmp_path / "terraform"
    tool.write_text(
        f"#!/usr/bin/env bash\nif [[ $1 == {stage} ]]; then echo original-terraform-error >&2; exit {code}; fi\n"
    )
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    for key, value in {
        "GITHUB_WORKSPACE": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path),
        "BUCKET": "fixture",
        "TARGET": "dev",
        "AWS_REGION": "fixture",
    }.items():
        monkeypatch.setenv(key, value)
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            terraform_step("Apply approved Terraform plan"),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == code
    assert "original-terraform-error" in result.stderr
    assert f"exit {code}" in result.stderr
    assert not (tmp_path / "approved.tfplan").exists()


# Verify plan failure cleans plaintext and retains published summary.
@pytest.mark.parametrize(
    "stage,code", [("init", 7), ("plan", 42), ("show", 7), ("pack", 42)]
)
@pytest.mark.parametrize("repair", [False, True])
def test_plan_failure_cleans_plaintext_and_retains_published_summary(
    tmp_path, monkeypatch, stage, code, repair
):
    (tmp_path / ".github/ci").mkdir(parents=True)
    shutil.copy2(ROOT / ".github/ci/report.sh", tmp_path / ".github/ci/report.sh")
    (tmp_path / "run").mkdir()
    for name, script in {
        "terraform": f'if [[ $1 == plan ]]; then printf "plan-argument: %s\\n" "$@"; fi\nif [[ $1 == {stage} ]]; then echo original-plan-error >&2; exit {code}; fi\nif [[ $1 == plan ]]; then touch "${{@: -1}}"; fi\nif [[ $1 == show ]]; then echo raw-plan-json-fixture; fi',
        "tf-summarize": 'cat >/dev/null; echo "Reviewed plan table"',
        "python": f"echo bundle-error >&2; exit {code}",
    }.items():
        tool = tmp_path / name
        tool.write_text("#!/usr/bin/env bash\n" + script + "\n")
        tool.chmod(0o755)
    # The mock plan writes its output to the same -out= path as Terraform.

    tool = tmp_path / "terraform"
    tool.write_text(
        tool.read_text().replace(
            'touch "${@: -1}"', 'output=${@: -1}; touch "${output#-out=}"'
        )
    )
    for key, value in {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path / "run"),
        "TMPDIR": str(tmp_path),
        "BUCKET": "fixture",
        "TARGET": "dev",
        "AWS_REGION": "fixture",
        "SHA": "fixture",
        "REPAIR_E2E_KEY": "true" if repair else "false",
    }.items():
        monkeypatch.setenv(key, value)
    result = subprocess.run(
        ["bash", "-euo", "pipefail", "-c", terraform_step("Create Terraform plan")],
        check=False,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert result.returncode == code
    assert not list(tmp_path.glob("tmp.*"))
    assert "raw-plan-json-fixture" not in result.stdout + result.stderr
    assert ("plan-argument: -target=aws_kms_key.e2e" in result.stdout) == (
        repair and stage != "init"
    )
    report_file = tmp_path / "summary.md"
    report = report_file.read_text() if report_file.exists() else ""
    assert ("Reviewed plan table" in report) == (stage == "pack")
    assert "Operation | Status" not in report
    assert "Exit code" not in report


# Verify gate explains mismatched jobs.
@pytest.mark.parametrize(
    "change", ["failure", "cancelled", "skipped", "missing", "extra"]
)
def test_gate_explains_mismatched_jobs(tmp_path, change):
    changes = {
        name: False
        for name in ("frontend", "backend", "infra", "workflow", "frontend_scan")
    }
    needs = {name: {"result": "skipped"} for name in (*changes, "infra_scan")}
    needs.update(
        route={"result": "success", "outputs": {"changes": json.dumps(changes)}},
        secrets={"result": "success"},
    )
    if change == "missing":
        del needs["secrets"]
    elif change == "extra":
        needs["extra"] = {"result": "success"}
    else:
        needs["secrets"]["result"] = change
    result = subprocess.run(
        ["bash", str(ROOT / ".github/ci/checks.sh"), "gate"],
        input=json.dumps(needs),
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert f"actual {change if change != 'extra' else 'success'}" in result.stderr
    assert "::error::CI gate:" in result.stderr
    assert not (tmp_path / "summary.md").exists()


# Verify python interruption is not reported as success.
def test_python_interruption_is_not_reported_as_success(tmp_path, capfd):
    with (
        pytest.raises(KeyboardInterrupt),
        services.operation("interrupted", "Retry locally"),
    ):
        raise KeyboardInterrupt
    assert "exit 130" in capfd.readouterr().err
    assert not (tmp_path / "summary.md").exists()


# Verify gate reports unavailable routing.
@pytest.mark.parametrize(
    "route",
    [{"result": "failure"}, {"result": "cancelled"}, {"result": "success"}, None],
)
def test_gate_reports_unavailable_routing(tmp_path, route):
    needs = {"secrets": {"result": "success"}}
    if route:
        needs["route"] = route
    result = subprocess.run(
        ["bash", str(ROOT / ".github/ci/checks.sh"), "gate"],
        input=json.dumps(needs),
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert (
        f"route: expected success, actual {route['result'] if route else 'missing'}"
        in result.stderr
    )
    assert "unknown (routing unavailable)" in result.stderr
    assert not (tmp_path / "summary.md").exists()


# Verify deployment HTTP failure retains code without logging token.
def test_deployment_http_failure_retains_code_without_logging_token(
    tmp_path, monkeypatch
):
    tool = tmp_path / "curl"
    tool.write_text("#!/usr/bin/env bash\necho original-http-error >&2\nexit 22\n")
    tool.chmod(0o755)
    for key, value in {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GH_TOKEN": "fixture-private-marker",
        "GITHUB_API_URL": "https://example.invalid",
        "GITHUB_REPOSITORY": "fixture/repo",
    }.items():
        monkeypatch.setenv(key, value)
    result = subprocess.run(
        ["bash", str(ROOT / ".github/ci/deployment.sh"), "protection", "playground"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 22
    assert "original-http-error" in result.stderr
    assert "exit 22" in result.stderr
    assert "fixture-private-marker" not in result.stderr + result.stdout
    assert not (tmp_path / "summary.md").exists()


# Verify scan stages keep diagnostics and stop on failure.
@pytest.mark.parametrize(
    "stage,code", [("fs", 7), ("build", 42), ("save", 7), ("image", 42)]
)
def test_scan_stages_keep_diagnostics_and_stop_on_failure(
    tmp_path, monkeypatch, stage, code
):
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend/Dockerfile").touch()
    tool = tmp_path / "docker"
    tool.write_text(f"""#!/usr/bin/env bash
operation=$1
if [[ $1 == run ]]; then
  case " $* " in *" fs "*) operation=fs ;; *) operation=image ;; esac
fi
echo "$operation" >> called
if [[ $operation == {stage} ]]; then echo original-scan-error >&2; exit {code}; fi
""")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    result = subprocess.run(
        ["bash", str(ROOT / ".github/ci/trivy.sh"), "frontend"],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == code
    assert "original-scan-error" in result.stderr
    assert f"exit {code}" in result.stderr
    stages = ["fs", "build", "save", "image"]
    assert (tmp_path / "called").read_text().splitlines() == stages[
        : stages.index(stage) + 1
    ]


# Verify bundle checksum read failure keeps native status.
def test_bundle_checksum_read_failure_keeps_native_status(tmp_path, monkeypatch):
    (tmp_path / ".github/ci").mkdir(parents=True)
    shutil.copy2(ROOT / ".github/ci/report.sh", tmp_path / ".github/ci/report.sh")
    tool = tmp_path / "sha256sum"
    tool.write_text("""#!/usr/bin/env bash
if (( $# == 0 )); then cat >/dev/null; echo fixture-backend; else echo original-checksum-error >&2; exit 42; fi
""")
    tool.chmod(0o755)
    for key, value in {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "GITHUB_WORKSPACE": str(tmp_path),
        "RUNNER_TEMP": str(tmp_path),
        "BUCKET": "fixture",
        "REGION": "fixture",
        "TARGET": "dev",
        "EXPECTED_BACKEND": "fixture-backend",
        "CHECKSUM": "fixture-checksum",
    }.items():
        monkeypatch.setenv(key, value)
    result = subprocess.run(
        [
            "bash",
            "-euo",
            "pipefail",
            "-c",
            terraform_step("Verify approved bundle and backend"),
        ],
        check=False,
        capture_output=True,
        text=True,
        cwd=tmp_path,
    )
    assert result.returncode == 42
    assert "original-checksum-error" in result.stderr
    assert "Read encrypted bundle checksum failed (exit 42)" in result.stderr
    assert "::group::Verify encrypted bundle checksum" not in result.stderr


# Verify test result summary preserves command status.
@pytest.mark.parametrize("code", [0, 42])
@pytest.mark.parametrize("writable", [True, False])
def test_test_result_summary_preserves_command_status(
    tmp_path, monkeypatch, code, writable
):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    if not writable:
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "missing/summary"))
    case = "<testcase><failure/></testcase>" if code else "<testcase/>"
    document = f"<testsuite>{case}</testsuite>"
    result = bash(
        f"""ci_test 'Suite tests' context bash -c 'printf "%s" "$1" > "$3"; echo original-out; echo original-err >&2; exit "$2"' fixture '{document}' {code}""",
        tmp_path,
    )
    assert result.returncode == code
    assert result.stdout == "original-out\n"
    assert "original-err" in result.stderr
    assert not list(tmp_path.glob("tmp.*"))
    if writable:
        assert (
            tmp_path / "summary.md"
        ).read_text() == f"### Suite tests\n\n1 {'failed' if code else 'passed'}\n\n"
    else:
        assert "::warning::Could not append" in result.stderr


# Verify native JUnit summary counts nested suites.
def test_native_junit_summary_counts_nested_suites(tmp_path):
    report = tmp_path / "tests.xml"
    report.write_text("""<testsuites><testsuite>
      <testcase/><testcase><failure/></testcase>
      <testsuite><testcase><error/></testcase><testcase><skipped/></testcase><testcase/></testsuite>
    </testsuite></testsuites>""")
    services.test_summary("Backend tests", report)
    assert (
        (tmp_path / "summary.md").read_text()
        == "### Backend tests\n\n2 passed · 1 failed · 1 errored · 1 skipped\n\n"
    )


# Verify missing invalid or DTD report only warns in logs.
@pytest.mark.parametrize(
    "document",
    [
        None,
        "invalid xml",
        '<!DOCTYPE testsuite [<!ENTITY x "unexpected">]><testsuite>&x;</testsuite>',
    ],
)
def test_missing_invalid_or_dtd_report_only_warns_in_logs(tmp_path, capfd, document):
    report = tmp_path / "tests.xml"
    if document is not None:
        report.write_text(document)
    services.test_summary("Tests", report)
    assert "::warning::Could not read test results" in capfd.readouterr().err
    assert not (tmp_path / "summary.md").exists()


# Verify empty test report is clear.
def test_empty_test_report_is_clear(tmp_path):
    report = tmp_path / "tests.xml"
    report.write_text("<testsuites/>")
    services.test_summary("Tests", report)
    assert (
        tmp_path / "summary.md"
    ).read_text() == "### Tests\n\nNo tests executed.\n\n"


# Verify backend pytest summary is written after failure.
def test_backend_pytest_summary_is_written_after_failure(tmp_path, monkeypatch):
    service = services.Service(tmp_path / "api", "lambdas", "python", False)

    def run(*command, **kwargs):
        if "pytest" in command:
            report = Path(command[command.index("--junitxml") + 1])
            report.write_text("<testsuite><testcase><failure/></testcase></testsuite>")
            raise subprocess.CalledProcessError(42, command)

    monkeypatch.setattr(services, "run", run)
    with pytest.raises(subprocess.CalledProcessError) as caught:
        services.validate(service)
    assert caught.value.returncode == 42
    assert (tmp_path / "summary.md").read_text() == "### api tests\n\n1 failed\n\n"
