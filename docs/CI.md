# CI and playground deployment

## Branches and deployment

Use `main` as the integration branch and create short-lived `feature/<topic>` branches from it. Open PRs into `main` and require `CI gate` before merge. The existing migration PR branch may remain until it is merged; no historical branches are deleted automatically.

There is one GitHub environment: `playground`. The `Deploy playground` workflow runs on a push to any branch or by manual dispatch on a selected branch. Planning runs automatically without an environment and uses a separate read-only IAM role. Only apply uses playground, its required reviewer and disabled administrator bypass. Review the completed plan before approving apply and the automatic bounded post-apply E2E suite. Deployment does not require promotion through develop/dev/prod. The user authorizes agents to approve an existing deployment gate after reviewing the complete saved plan for coherence under [the standing runner plan authorization](../AGENTS.md#standing-runner-plan-authorization). This includes that exact runner apply and the documented bounded acceptance and synthetic-data cleanup; it does not authorize unrelated CI writes, direct AWS changes or merging. The protected environment remains required, and a resource-count summary alone is insufficient for approval.

The shared workflow accepts only the `playground` target. Terraform uses `infra/environments/playground.tfvars`, resource prefix `agent-guard-playground`, and state key `playground/terraform.tfstate`. Existing dev/prod state keys and resources remain untouched. Legacy dev/prod Terraform fixtures are retained for regression checks; they are not deployment targets.

Configure `AWS_PLAN_ROLE_ARN`, `AWS_REGION` and `TF_STATE_BUCKET` as repository variables for planning. Keep `AWS_ROLE_ARN`, `AWS_REGION` and `TF_STATE_BUCKET` as playground environment variables for apply. Store `PLAN_BUNDLE_PASSPHRASE` as a repository secret passed explicitly to both jobs; the runtime encryption helper still receives it through `TF_PLAN_PASSPHRASE`. The planning role trusts only this immutable repository identity with `ref:refs/heads/*`; the apply role retains its exact protected `playground` subject. Both require audience `sts.amazonaws.com`. The dedicated AWS planning role is the authoritative read-only permission boundary, including the scoped reads needed to refresh encrypted resources. Maintain its permissions in AWS; the workflow only selects the role through OIDC and does not duplicate its policies. Review the role's permissions when adding encrypted services or replacing their keys. The old environment encryption secret is retained for previously generated bundles and does not override the new secret name. Secrets and private backend details must never enter source files.

Terraform plan and apply output can contain origin-header secrets. Public logs show the original `tf-summarize` Markdown table of resource addresses and actions, plus changed output names, without attribute or output values; they are not enough to approve a deployment. The plan job renders the exact saved plan used for the deployment bundle and encrypts the full review as `review.enc` in the same one-day artifact. Before approving, obtain the bundle passphrase through the authorized secret custodian, download the artifact from that run, and compare the file checksum with the value in the plan summary. Decrypt and review only on a private, trusted machine; the decrypted review may contain secrets. For example, using a private empty directory:

```bash
gh run download RUN_ID --name terraform-playground-ATTEMPT --dir .
sha256sum review.enc
read -rs -p 'Plan bundle passphrase: ' TF_PLAN_PASSPHRASE; echo
export TF_PLAN_PASSPHRASE
umask 077
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 -pass env:TF_PLAN_PASSPHRASE -in review.enc -out review.txt
unset TF_PLAN_PASSPHRASE
less review.txt
rm -f review.txt
```

Terraform failures publish encrypted diagnostics as a separate one-day artifact when available; decrypt those with the same procedure and protect the plaintext in the same way. A missing diagnostic artifact means the workflow could not capture or encrypt the output. Generate a fresh plan after correcting the failure.

## Checks and runners

PR CI runs for `main`, selects component suites by changed paths, always scans secrets and evaluates the required `CI gate`. Fork PRs remain refused under the existing same-repository policy. PR jobs cannot request deployment OIDC credentials or secrets. Mutation reporting is separate from required gates.

General checks use `ubuntu-24.04`; backend container checks, Terraform and native ARM packaging use `ubuntu-24.04-arm`. Setup actions pin Node 22.23.5, Python 3.14.10, uv 0.8.17 and Terraform 1.13.5. Architecture-specific caches, checksum verification, a deployment build cache keyed by `scripts/build.py --inputs-digest` over artifact sources only (backend `tests/`, `frontend/e2e/`, `frontend/local-preview/`, Playwright configs and `*.test.ts(x)` files are excluded, so test-only changes reuse the cached build), encrypted plan bundles, immutable build artifacts and one-day artifact retention remain in place. Apply restores the exact approved plan and artifacts and is serialized for playground. After a successful apply, the separate `acceptance` job depends explicitly on `apply` and runs in a four-runner matrix under the shared deployment workflow concurrency group. It verifies the applied state object ETag before sending any live traffic, so a newer deployment cannot receive acceptance credit for an older apply. Each shard uses the read-only planning role with a scoped OIDC session to retrieve its own two Terraform-generated synthetic account credentials from encrypted SSM parameters and clears AWS credentials before launching the browser. Stale/expired plans require a fresh plan and review. Prior custom runner infrastructure has not been retired.

## Backend service convention

Each Python service under `backend/lambdas/<name>` or `backend/agentcore/<name>` has `src/`, `tests/`, `pyproject.toml` and `uv.lock`; AgentCore services also have a Dockerfile. Python application coverage must reach 85% across its entire source. Node services have package manifests, lint/test/build scripts and explicit packaged files. Service discovery and packaging remain managed by `scripts/services.py` and `scripts/build.py`. AgentCore images are packaged as inspected ARM64 image archives with an image-ID/checksum manifest inside the encrypted plan bundle. The required infrastructure scan also runs Checkov Dockerfile policies over AgentCore services. See the [Runtime service guide](../backend/agentcore/chat/README.md) for its HTTP contract and remaining deployment prerequisites.

## Repeatable Runtime images

The CI build and planning jobs initialize Buildx with the standard Docker action.
Local builds need a Buildx `docker-container` builder or the containerd image store
for Docker archive export. Runtime packaging uses BuildKit's `SOURCE_DATE_EPOCH=0` and
`rewrite-timestamp=true` Docker archive export. It inspects the image loaded from
that exact archive, then records its image ID and archive checksum as before.
Publication verifies the approved configuration or manifest digest against ECR,
covering both Docker image-store formats.
The Docker context excludes local Python bytecode, and the OS installation removes
its machine-specific linker auxiliary cache. The locked runtime account has a
constant password-age day in `/etc/shadow` because `adduser` otherwise writes the
current UTC day into the image. Identical source and resolved
dependencies therefore retain the same deployment identity across fresh checkouts;
branch-scoped GitHub caches remain a build optimization.

The regression scenario is two `--no-cache` ARM builds of identical source in
separate directories, with different checkout timestamps and stale local bytecode.
Both image IDs and archive SHA-256 checksums must match. Changing source must
change the image identity. Native timestamp normalization is described in the
[Docker reproducible-build guide](https://docs.docker.com/build/building/reproducible-builds/).
OS repository/dependency updates remain real image changes; this does not freeze
unpinned transitive OS packages.

The first approved deployment of this fix replaces the previously non-normalized
image once. Repeating the same inputs should then leave the image publication
helper, Runtime and endpoint unchanged. Existing image/archive verification,
immutable tags, encrypted plan bundles and manual apply protection remain in place.
No Terraform change suppression or new artifact storage is introduced.

## Local validation

Run applicable checks before pushing:

- Shared tooling: `backend/lambdas/api/.venv/bin/python -m pytest scripts/tests`, Ruff lint/format and Bandit for scripts.
- Workflows: `bash .github/ci/self-check.sh`, Actionlint 1.7.7 and Gitleaks 8.24.3.
- Backend: `python3 scripts/services.py check`, including full-source pytest coverage, Ruff, Bandit and Trivy; Docker is required for scans. Mutation tests are optional outside required gates.
- Frontend: `npm ci`, lint, format check, Vitest, typecheck and build from frontend. Install Chromium with `npx playwright install chromium --only-shell` and run `npm run test:browser`. CI retains the Playwright HTML report, screenshots and failure traces for seven days. The local browser suite uses synthetic Cognito/API responses and exercises the normal frontend entry point.
- Infrastructure: build artifacts with `bash .github/ci/build.sh`; Terraform fmt, backend-disabled init, validate, mocked tests, TFLint and Checkov. Never run infrastructure/state mutations locally.

Hosted suite equivalence, ARM execution on the target and timing comparisons remain required before runner migration acceptance. Compare at least three comparable cold/warm runs where available, separate queue time and approval waits from execution, record cache outcomes, and investigate a repeatable median increase exceeding both 5% and 5 seconds. Local mocks do not prove cloud acceptance.


The infrastructure job also evaluates the actual Cedar policy templates using the pinned development-only Cedar WASM evaluator. Run `npm ci --prefix infra/tests/cedar --ignore-scripts --no-audit` followed by `npm --prefix infra/tests/cedar test` from the repository root. Terraform mock tests bind the deployed statements to those templates. Native Gateway enforcement and target invocation evidence still require approved cloud verification.

## Browser acceptance coverage

The PR suite builds and serves the production frontend locally. It uses synthetic Cognito and HTTP responses to exercise sign-in, reset, logout, session expiry, owned-conversation request contracts, ordered streaming/archive history, failed tool and safety responses, stopped requests, message size limits, storage outages, rename, delete, retention notice, memory reset/cleanup and mobile panels. The monitor is explicitly labelled simulated. The backend integration, SDK and Cedar suites cover application and authorization logic independently.

The approved playground deployment runs `npm run test:e2e` after apply using isolated dedicated `reader` and `evaluator` users across four parallel runners. Shards 1 to 3 split `e2e/playground.live.ts`; shard 4 runs `e2e/tools.live.ts` alone. Each runner first runs the `memory-reset` project, which revokes both accounts' recall and waits up to 15 minutes for the cleanup worker to confirm physical removal, then the `acceptance` project. Cases delete their conversations at teardown without waiting for the worker; the next run's reset confirms that cleanup. The test profiles are limited to playground and use generated passwords in KMS-encrypted SecureString parameters `/agent-guard-playground/e2e/reader` and `/agent-guard-playground/e2e/evaluator` for the first shard, and corresponding `-2`, `-3` and `-4` parameters for the other shards. The deployment role must have access to create these resources and read/decrypt the test parameters; the existing read-only planning role has an operational inline policy maintained directly in AWS granting `kms:Decrypt` on the dedicated E2E key only via regional SSM and only for the eight synthetic parameters, including the `-4` pair for the tool shard. The Terraform key policy uses the same account IAM delegation as the other project KMS keys. Maintain the operational policy directly in AWS with explicit manual approval if the test key is replaced. Passwords are sensitive Terraform state and must remain in the encrypted backend. The live suite uses bounded prompts, checks both tool permission profiles, guardrail interruption, owned short-term recall, cross-user denial, history restoration, rename and deletion, confirmed memory reset and cleanup, and cross-conversation long-term fact/preference recall. The tool shard checks that sandboxed Python runs without network access, that the browser reads an allowlisted Wikipedia page but not a non-allowlisted site, and that research findings reach the analysis sandbox. Three more cases name no tool and check that the orchestrator routes a document question, a current fact and a hash by intent. Each case asks for a value the model can only produce by running the tool. It deletes the synthetic conversations it created and resets only the dedicated accounts. Live traces and videos are disabled, and only explicit synthetic screenshots are uploaded.

Live recall can fail while service-managed extraction is pending. The suite waits 45 seconds between at most three cross-conversation probes. Native extraction-record inspection for each strategy, target invocation absence, runtime replacement/rollback, output-safety provider outage and asynchronous seven-day cleanup still require the bounded AWS acceptance procedures in the Runtime guide. Keep these roadmap criteria open until native evidence is collected.
