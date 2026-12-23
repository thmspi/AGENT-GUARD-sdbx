"""Workflows tests.

Purpose:
    Verify CI and deployment workflow contracts.

Responsibilities:
    - Check CI routing, required gates, and separate mutation reporting.
    - Verify deployment tooling, caches, approvals, and artifact contracts.
"""

import re
import sys
from collections import Counter
from pathlib import Path

import pytest


# Verify backend job checks discovered services and shared scripts.
def test_backend_job_checks_discovered_services_and_shared_scripts():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/ci.yml").read_text()
    block = re.search(r"(?ms)^  backend:\n(.*?)(?=^  \w+:\n|\Z)", workflow)
    assert block is not None
    steps = block.group(1)
    assert steps.index('test "$(node --version)" = v22.23.5') < steps.index(
        "pytest ../../../scripts/tests"
    )
    assert "python3 scripts/services.py check" in steps


# Verify Runtime Dockerfile policies are enforced by the required infrastructure scan.
def test_runtime_dockerfiles_are_security_scanned():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/ci.yml").read_text()
    block = re.search(r"(?ms)^  infra_scan:\n(.*?)(?=^  \w+:\n|\Z)", workflow)
    assert block is not None
    assert "backend/agentcore:/agentcore:ro" in block.group(1)
    assert "-d /agentcore --framework dockerfile --quiet" in block.group(1)


# Verify mutation report is separate from required gate.
def test_mutation_report_is_separate_from_required_gate():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/ci.yml").read_text()
    mutation = re.search(r"(?ms)^  mutation:\n(.*?)(?=^  \w+:\n|\Z)", workflow)
    gate = re.search(r"(?ms)^  gate:\n(.*?)(?=^  \w+:\n|\Z)", workflow)
    assert mutation is not None and gate is not None
    assert "fromJSON(needs.route.outputs.changes).backend" in mutation.group(1)
    assert "python3 scripts/services.py mutation" in mutation.group(1)
    assert "mutation" not in gate.group(1)


# Verify ARM packaging and Terraform use explicitly installed pinned tools.
@pytest.mark.parametrize(
    "workflow,job,python_command",
    [
        ("ci", "infra", "bash .github/ci/build.sh"),
        ("terraform", "plan", "bash .github/ci/build.sh"),
        ("terraform", "apply", "python3 source/scripts/artifacts.py restore"),
    ],
)
def test_terraform_jobs_use_hosted_runner_tools(workflow, job, python_command):
    root = Path(__file__).resolve().parents[2]
    workflow_text = (root / ".github/workflows" / f"{workflow}.yml").read_text()
    block = re.search(rf"(?ms)^  {job}:\n(.*?)(?=^  \w+:\n|\Z)", workflow_text)
    assert block is not None
    steps = block.group(1)
    assert "runs-on: ubuntu-24.04-arm" in steps
    assert "docker run" not in steps
    assert "terraform version -json" in steps
    assert "hashicorp/setup-terraform@v3" in steps
    assert "terraform_version: '1.13.5'" in steps
    assert "terraform_wrapper: false" in steps
    assert "actions/setup-python@v5" in steps
    assert "python-version: '3.14.10'" in steps
    assert "/opt/python/" not in steps
    assert steps.index("Check runner Python") < steps.index(python_command)
    assert "TF_PLUGIN_CACHE_DIR=$GITHUB_WORKSPACE/.ci-cache/terraform-plugins" in steps
    assert "path: .ci-cache/terraform-plugins" in steps


# Verify both jobs receive the same repository bundle secret before setup.
@pytest.mark.parametrize("target", ["playground"])
def test_deployment_callers_pass_repository_encryption_secret(target):
    root = Path(__file__).resolve().parents[2] / ".github/workflows"
    caller = (root / f"deploy-{target}.yml").read_text()
    assert (
        "    secrets:\n      PLAN_BUNDLE_PASSPHRASE: ${{ secrets.PLAN_BUNDLE_PASSPHRASE }}"
        in caller
    )
    shared = (root / "terraform.yml").read_text()
    assert (
        "    secrets:\n      PLAN_BUNDLE_PASSPHRASE:\n        required: true" in shared
    )
    for job in ("plan", "apply"):
        block = re.search(rf"(?ms)^  {job}:\n(.*?)(?=^  \w+:\n|\Z)", shared)
        assert block is not None
        steps = block.group(1)
        assert steps.index("Check plan encryption secret") < steps.index(
            "actions/checkout"
        )
        assert "TF_PLAN_PASSPHRASE:?" in steps


# Verify AWS owns the plan permissions and apply keeps its separate protected role.
def test_separate_roles_preserve_read_only_planning():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/terraform.yml").read_text()
    for job in ("plan", "apply"):
        block = re.search(rf"(?ms)^  {job}:\n(.*?)(?=^  \w+:\n|\Z)", workflow)
        assert block is not None
        steps = block.group(1)
        role_var = "AWS_PLAN_ROLE_ARN" if job == "plan" else "AWS_ROLE_ARN"
        assert f"role-to-assume: ${{{{ vars.{role_var} }}}}" in steps
        assert ("environment: playground" in steps) == (job == "apply")
        assert "managed-session-policies:" not in steps
        assert "inline-session-policy:" not in steps


# Verify deployment build cache keys on every artifact source and allows a forced build.
def test_deployment_build_cache_has_complete_inputs_and_force_override():
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "scripts"))
    import build

    workflow = (root / ".github/workflows/terraform.yml").read_text()
    assert set(build.BUILD_INPUTS) == {
        "frontend",
        "backend",
        "infra/openapi",
        "scripts/build.py",
        "scripts/services.py",
        ".github/ci/build.sh",
        ".github/ci/report.sh",
        ".github/workflows/terraform.yml",
    }
    block = re.search(r"(?ms)^  plan:\n(.*?)(?=^  \w+:\n|\Z)", workflow).group(1)
    key = block.index("digest=$(python3 scripts/build.py --inputs-digest)")
    assert block.index("test \"$(python3 --version)\" = 'Python 3.14.10'") < key
    assert "ALWAYS_BUILD: ${{ vars.ALWAYS_BUILD }}" in workflow
    assert "if: env.ALWAYS_BUILD != 'true'" in workflow
    assert "if: steps.build_cache.outputs.cache-hit != 'true'" in workflow
    assert "actions/cache/restore@v4" in workflow
    assert "actions/cache/save@v4" in workflow


# Verify observability preserves jobs and action overhead.
@pytest.mark.parametrize(
    "workflow,jobs,actions",
    [
        (
            "ci",
            {
                "route",
                "secrets",
                "frontend",
                "backend",
                "mutation",
                "frontend_scan",
                "infra",
                "infra_scan",
                "workflow",
                "gate",
            },
            {
                "actions/checkout@v4": 10,
                "actions/cache@v4": 6,
                "actions/upload-artifact@v4": 1,
                "terraform-linters/setup-tflint@v6": 1,
                "actions/setup-node@v4": 3,
                "actions/setup-python@v5": 3,
                "astral-sh/setup-uv@v6": 3,
                "hashicorp/setup-terraform@v3": 1,
                "docker/setup-buildx-action@v3": 1,
            },
        ),
        (
            "terraform",
            {"plan", "apply", "acceptance"},
            {
                "actions/checkout@v4": 5,
                "actions/cache@v4": 5,
                "actions/cache/restore@v4": 1,
                "actions/cache/save@v4": 1,
                "aws-actions/configure-aws-credentials@v4": 3,
                "actions/upload-artifact@v4": 2,
                "actions/download-artifact@v4": 1,
                "actions/setup-node@v4": 2,
                "actions/setup-python@v5": 2,
                "astral-sh/setup-uv@v6": 1,
                "hashicorp/setup-terraform@v3": 2,
                "docker/setup-buildx-action@v3": 1,
            },
        ),
    ],
)
def test_observability_preserves_jobs_and_action_overhead(workflow, jobs, actions):
    root = Path(__file__).resolve().parents[2]
    text = (root / ".github/workflows" / f"{workflow}.yml").read_text()
    assert (
        set(re.findall(r"^  (\w+):\n", text.split("jobs:\n", 1)[1], re.MULTILINE))
        == jobs
    )
    assert Counter(re.findall(r"uses: (\S+)", text)) == actions
    assert (
        "cancel-in-progress: false" in text
        if workflow == "terraform"
        else "cancel-in-progress: true" in text
    )


# Verify observability preserves cache install and deployment guards.
def test_observability_preserves_cache_install_and_deployment_guards():
    root = Path(__file__).resolve().parents[2]
    ci = (root / ".github/workflows/ci.yml").read_text()
    deployment = (root / ".github/workflows/terraform.yml").read_text()
    for text in (ci, deployment):
        assert "npm-${{ runner.os }}-${{ runner.arch }}-" in text
        assert "terraform-v1-${{ runner.os }}-${{ runner.arch }}-" in text
        assert "uv-0.8.17-${{ runner.os }}-${{ runner.arch }}-py314-" in text
    assert (
        "needs: [route, secrets, frontend, backend, frontend_scan, infra, infra_scan, workflow]"
        in ci
    )
    assert deployment.count("environment: playground") == 1
    assert "needs: plan" in deployment
    assert "retention-days: 1" in deployment
    assert "-input=false -lock=false" in deployment
    assert "-lock-timeout=60s" in deployment
    assert "sha256sum" in deployment


# Verify PR jobs cannot request deployment credentials and use hosted runners.
def test_hosted_pr_jobs_preserve_credential_boundary():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/ci.yml").read_text()
    assert "id-token: write" not in workflow
    assert "secrets." not in workflow
    assert "configure-aws-credentials" not in workflow
    assert "pull_request_target" not in workflow
    assert 'test "$HEAD_REPO" = "$GITHUB_REPOSITORY"' in workflow
    jobs = workflow.split("jobs:\n", 1)[1]
    for job, steps in re.findall(r"(?ms)^  (\w+):\n(.*?)(?=^  \w+:\n|\Z)", jobs):
        runner = "ubuntu-24.04-arm" if job in {"backend", "infra"} else "ubuntu-24.04"
        assert f"runs-on: {runner}\n" in steps
        assert "persist-credentials: false" in steps


# Verify all branch deployments use the single isolated playground target.
def test_single_playground_deployment():
    root = Path(__file__).resolve().parents[2]
    workflows = root / ".github/workflows"
    callers = sorted(p.name for p in workflows.glob("deploy-*.yml"))
    assert callers == ["deploy-playground.yml"]
    caller = (workflows / callers[0]).read_text()
    assert "branches: ['**']" in caller
    assert "workflow_dispatch:" in caller
    assert "target: playground" in caller
    shared = (workflows / "terraform.yml").read_text()
    assert "inputs.target == 'playground'" in shared
    assert "-plan', inputs.target" not in shared
    assert "key=$TARGET/terraform.tfstate" in shared
    assert (
        'environment = "playground"'
        in (root / "infra/environments/playground.tfvars").read_text()
    )


# Verify plan cannot be gated by an environment or shadowed by its old secret.
def test_automatic_plan_keeps_apply_review_and_bundle_identity():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/terraform.yml").read_text()
    plan, apply = workflow.split("  apply:\n", 1)
    plan = plan.split("  plan:\n", 1)[1]
    assert "environment:" not in plan
    assert "environment: playground" in apply
    assert "needs: plan" in apply
    assert "Require manual deployment protection" in plan
    for steps in (plan, apply):
        assert "TF_PLAN_PASSPHRASE: ${{ secrets.PLAN_BUNDLE_PASSPHRASE }}" in steps
        assert "secrets.TF_PLAN_PASSPHRASE" not in steps
    assert "terraform plan -input=false -lock=false" in plan
    assert "terraform apply" not in plan


# Verify image publication is enabled only while applying the protected, restored plan.
def test_runtime_publication_requires_protected_apply():
    root = Path(__file__).resolve().parents[2]
    workflow = (root / ".github/workflows/terraform.yml").read_text()
    _, apply = workflow.split("\n  apply:\n", 1)
    assert "environment: playground" in apply
    assert apply.index("Restore approved deployment") < apply.index(
        "Apply approved Terraform plan"
    )
    step = apply[apply.index("      - name: Apply approved Terraform plan") :]
    assert (
        'terraform apply -input=false -lock-timeout=60s "$RUNNER_TEMP/approved.tfplan"'
        in step
    )
    assert "publish_runtime.py" not in workflow


# Verify jobs that package Runtime images initialize an archive-capable Buildx builder first.
@pytest.mark.parametrize("workflow,job", [("ci", "infra"), ("terraform", "plan")])
def test_runtime_packaging_initializes_buildx(workflow, job):
    root = Path(__file__).resolve().parents[2]
    content = (root / ".github/workflows" / f"{workflow}.yml").read_text()
    steps = re.search(rf"(?ms)^  {job}:\n(.*?)(?=^  \w+:\n|\Z)", content).group(1)
    assert steps.index("docker/setup-buildx-action@v3") < steps.index(
        "bash .github/ci/build.sh"
    )


# Verify browser regression and cloud acceptance execute in their corresponding gates.
def test_browser_e2e_gates_and_evidence():
    root = Path(__file__).resolve().parents[2] / ".github/workflows"
    ci = (root / "ci.yml").read_text()
    frontend = ci.split("  frontend:\n", 1)[1].split("  backend:\n", 1)[0]
    assert "npm run test:browser" in frontend
    assert "frontend/playwright-report/" in frontend
    assert "frontend/test-results/" in frontend
    deployment = (root / "terraform.yml").read_text()
    apply, acceptance = deployment.split("  acceptance:\n", 1)
    assert "terraform apply -input=false" in apply
    assert "npm run test:e2e" not in apply
    assert "needs: apply" in acceptance
    assert "needs.apply.result == 'success'" in acceptance
    assert "environment: playground" not in acceptance
    assert "role-to-assume: ${{ vars.AWS_PLAN_ROLE_ARN }}" in acceptance
    assert "cancel-in-progress: false" in deployment.split("jobs:", 1)[0]
    assert "fail-fast: false" in acceptance
    assert all(f"- shard: {shard}" in acceptance for shard in range(1, 5))
    assert '--shard="$E2E_SHARD/3" e2e/playground.live.ts' in acceptance
    assert "suite=(e2e/tools.live.ts)" in acceptance
    assert '--project=acceptance "${suite[@]}"' in acceptance
    assert acceptance.index("--project=memory-reset") < acceptance.index(
        "--project=acceptance"
    )
    assert "playground-browser-evidence-${{ matrix.shard }}" in acceptance
    assert acceptance.index(
        "Verify the playground still matches this apply"
    ) < acceptance.index("npm run test:e2e")
    assert acceptance.count(".github/ci/live-credentials.sh") == 2
    credentials = (root.parent / "ci/live-credentials.sh").read_text()
    assert "--with-decryption" in credentials
    assert (
        "unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN" in credentials
    )
    assert "live-test-results/**/*.png" in acceptance
