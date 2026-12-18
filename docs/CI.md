# CI and playground deployment

## Branches and deployment

Use `main` as the integration branch and create short-lived `feature/<topic>` branches from it. Open PRs into `main` and require `CI gate` before merge. The existing migration PR branch may remain until it is merged; no historical branches are deleted automatically.

There is one GitHub environment: `playground`. The `Deploy playground` workflow runs on a push to any branch or by manual dispatch on a selected branch. Plan and apply both use this environment, including its required reviewer and disabled administrator bypass. Review and approve the plan job to start read-only planning; review the resulting plan before separately approving apply. Deployment does not require promotion through develop/dev/prod.

The shared workflow accepts only the `playground` target. Terraform uses `infra/environments/playground.tfvars`, resource prefix `agent-guard-playground`, and state key `playground/terraform.tfstate`. Existing dev/prod state keys and resources remain untouched. Legacy dev/prod Terraform fixtures are retained for regression checks; they are not deployment targets.

Configure `AWS_ROLE_ARN`, `AWS_REGION` and `TF_STATE_BUCKET` as playground environment variables. Store `TF_PLAN_PASSPHRASE` as its environment secret. The role trust must match the repository's exact immutable `playground` environment subject and audience `sts.amazonaws.com`. Secrets and private backend details must never enter source files.

## Checks and runners

PR CI runs for `main`, selects component suites by changed paths, always scans secrets and evaluates the required `CI gate`. Fork PRs remain refused under the existing same-repository policy. PR jobs cannot request deployment OIDC credentials or secrets. Mutation reporting is separate from required gates.

General checks use `ubuntu-24.04`; Terraform and native ARM packaging use `ubuntu-24.04-arm`. Setup actions pin Node 22.23.5, Python 3.14.10, uv 0.8.17 and Terraform 1.13.5. Architecture-specific caches, checksum verification, encrypted plan bundles, immutable build artifacts and one-day artifact retention remain in place. Apply restores the exact approved plan and artifacts and is serialized for playground; it never rebuilds. Stale/expired plans require a fresh plan and review. Prior custom runner infrastructure has not been retired.

## Backend service convention

Each Python service under `backend/lambdas/<name>` or `backend/agentcore/<name>` has `src/`, `tests/`, `pyproject.toml` and `uv.lock`; AgentCore services also have a Dockerfile. Python application coverage must reach 85% across its entire source. Node services have package manifests, lint/test/build scripts and explicit packaged files. Service discovery and packaging remain managed by `scripts/services.py` and `scripts/build.py`.

## Local validation

Run applicable checks before pushing:

- Shared tooling: `backend/lambdas/api/.venv/bin/python -m pytest scripts/tests`, Ruff lint/format and Bandit for scripts.
- Workflows: `bash .github/ci/self-check.sh`, Actionlint 1.7.7 and Gitleaks 8.24.3.
- Backend: `python3 scripts/services.py check`, including full-source pytest coverage, Ruff, Bandit and Trivy; Docker is required for scans. Mutation tests are optional outside required gates.
- Frontend: `npm ci`, lint, format check, Vitest, typecheck and build from frontend.
- Infrastructure: build artifacts with `bash .github/ci/build.sh`; Terraform fmt, backend-disabled init, validate, mocked tests, TFLint and Checkov. Never run infrastructure/state mutations locally.

Hosted suite equivalence, ARM execution on the target and timing comparisons remain required before runner migration acceptance. Compare at least three comparable cold/warm runs where available, separate queue time and approval waits from execution, record cache outcomes, and investigate a repeatable median increase exceeding both 5% and 5 seconds. Local mocks do not prove cloud acceptance.
