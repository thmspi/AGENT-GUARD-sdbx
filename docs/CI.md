# CI and deployment

## Workflows

| Workflow | Trigger | Purpose |
| --- | --- | --- |
| Pull request CI (`ci.yml`) | PR opened, updated, reopened, or edited, into any branch | Run checks for changed components and report `CI gate`. |
| Deploy dev (`deploy-dev.yml`) | Push to any branch, including `main`; optional manual run | Plan dev, then wait for manual approval in the same run. |
| Deploy prod (`deploy-prod.yml`) | Push to `main`; optional manual run on `main` | Plan prod, then wait for manual approval in the same run. |
| Terraform deployment (`terraform.yml`) | Called by either deployment workflow | Shared build, saved plan, and protected apply jobs. |

There is no required branch naming or promotion sequence. Fork PRs remain rejected by the routing job under the existing same-repository policy. PR jobs use read-only repository permissions and never request an OIDC token or deployment secrets. Edits to a PR's title, description, or target branch trigger CI. No test or lint suite runs on push: deployment builds and Terraform plans are separate from PR validation.

Changes select whole component suites rather than individual tests: the frontend, every backend service, or infrastructure. Each Python service must meet the 85% coverage requirement across its full application source. Frontend and backend changes also run deployment packaging and infrastructure checks. Documentation-only changes skip component suites. Renames and deletions select both affected components. Backend checks scan every service and any service image; frontend dependency and image changes select its Trivy scan. CI files select workflow lint and helper self-checks. Gitleaks scans the PR commit range, including secrets removed in later commits.

`CI gate` always evaluates every applicable job. Failure, cancellation, or an unexpected skip fails the gate; unrelated skipped suites are accepted. Require this single check in branch rules instead of requiring the conditional component jobs.

## Component contracts and local checks

General checks use standard GitHub-hosted `ubuntu-24.04` runners. Terraform deployment jobs and PR infrastructure packaging use `ubuntu-24.04-arm` so Lambda artifacts are built natively for ARM64. Setup actions install Python 3.14.10, Node 22.23.5, uv 0.8.17 and Terraform 1.13.5 explicitly; version checks remain in place. Terraform's command wrapper is disabled so saved plans and output retain their native behavior. Existing architecture-specific dependency, provider and build caches remain separate. Existing Docker-based security checks run on the general runners. Terraform jobs assume their environment's AWS role through GitHub OIDC after the existing environment gates.

The previous runner pools have not been retired. Hosted-runner acceptance remains pending: execute all required suites, verify the ARM artifact on its target, and compare queue and execution timing separately using the protocol below. Any runner retirement requires explicit infrastructure approval.

| Directory | Required layout | Local checks |
| --- | --- | --- |
| `frontend/` | Node 22, `package.json`, `package-lock.json`, and npm scripts for `lint`, `format:check`, and `typecheck`. Include Vitest in the lockfile. | `npm ci`, `npm run lint`, `npm run format:check`, `npm exec --no -- vitest run`, `npm run typecheck` |
| `backend/` | Services under `backend/lambdas/<name>/` and `backend/agentcore/<name>/`; see the service conventions below. | `python3 scripts/services.py check` |
| `infra/` | Terraform 1.13.5 root, TFLint 0.66.0, committed `.terraform.lock.hcl`, S3 backend with locking configured, and `environments/dev.tfvars` and `environments/prod.tfvars` with non-secret values. | `terraform fmt -check -recursive`, `tflint`, `terraform init -backend=false -input=false -lockfile=readonly`, `terraform validate`. From the repo root, run `docker run --rm -v "$PWD/infra:/infra:ro" bridgecrew/checkov:3.2.524 -d /infra --framework terraform --config-file /infra/.checkov.yaml --quiet`. |

`infra/.checkov.yaml` temporarily skips the controls identified in PR #6 for later review. These exclusions apply to the listed checks across all Terraform resources, including future resources; remove each exclusion after reviewing and resolving the control.

Both environments define a CloudFront WAF and a Free pricing-plan subscription. The WAF uses the AWS Common Rule Set, Known Bad Inputs, and a 2,000-request per IP, five-minute rate limit. Metrics and request sampling are disabled. The public API Gateway endpoint remains directly accessible and is not protected by the CloudFront WAF. The default CloudFront hostname cannot enforce a TLS 1.2 minimum; a custom domain and certificate are needed to resolve that check.

Before approving either apply, confirm eligibility, rule-group compatibility, account subscription slots, existing usage, and all potential charges against AWS's [pricing-plan requirements](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/flat-rate-pricing-plan.html). The distribution uses all edge locations for Free-plan compatibility; until a subscription is active, pay-as-you-go rates apply to traffic in every served location. The account had one active Free plan at the last read, but that can change; dev and prod each need their own slot. Terraform creates and associates the WAF before creating the subscription, so WAF pay-as-you-go charges can occur temporarily, or persist if subscription creation fails. If enrollment fails, do not assume Terraform rolls back the ACL; review and resolve it through an approved runner operation. Free-plan traffic allowances are not hard limits, and other AWS services can still incur charges.

After an approved deployment, confirm each subscription is active and covers the intended distribution and ACL. Test sign-in, normal API and streaming requests, and benign requests matching managed-rule patterns; managed rules can block legitimate content. Check costs and CloudFront usage afterward. CloudFront and WAF request logging are not included in the Free plan's feature table; remaining CloudFront checks for access logs, georestrictions and custom TLS remain deferred rather than changing application behavior or adding costs solely for a scan.

Checkov's existing `CKV2_AWS_47` exclusion remains: version 3.2.524 also requires the Anonymous IP managed group, even though Known Bad Inputs includes the Log4j rules. Adding that group would block additional users and has not been validated against the Free plan. The WAF resource skips `CKV2_AWS_31` because request logging is not included in the Free plan.

Run component commands in their directory. From the repo root, use `RUNNER_TEMP="${TMPDIR:-/tmp}" bash .github/ci/trivy.sh frontend` for the frontend. `python3 scripts/services.py check` scans each backend service; a service Dockerfile uses its service directory as the build context. For CI changes, run `actionlint` 1.7.7 and `bash .github/ci/self-check.sh`. Gitleaks scans every PR, including secrets removed in later commits. To reproduce it locally on the PR merge commit, use the CI command with the same base and merge SHAs.

When updating Terraform providers, run `terraform -chdir=infra providers lock -platform=linux_arm64 -platform=darwin_arm64` and include the lock file changes. This records package hashes for the Linux ARM64 CI runners and Apple Silicon development machines so `init -lockfile=readonly` and subsequent commands can verify the installed providers.

## Backend service convention

Place each Lambda in `backend/lambdas/<name>/` and each AgentCore runtime in `backend/agentcore/<name>/`. Names use lowercase letters, digits and single hyphens. Every immediate directory is a service: an unsupported or incomplete manifest fails CI. Source directories inside a service are not treated as additional services. The frontend remains one package under `frontend/`.

Python services require `pyproject.toml`, `uv.lock`, `src/` and `tests/`, with Bandit, Ruff, pytest, pytest-cov and mutmut in the dev dependencies. The full `src/` must meet 85% line coverage. Python Lambda handlers use `src/main.py` and `main.lambda_handler`. npm services require `package.json`, `package-lock.json`, and `lint`, `test` and `build` scripts. npm Lambda packages also require an explicit `files` list that includes the handler and all runtime modules; the handler is `handler.handler` in `handler.mjs` or `handler.js`. JavaScript files outside test and dependency directories must be present in the npm package; include non-JavaScript runtime assets in `files` as well. CI installs locked dependencies and scans each service with Trivy. AgentCore services require a Dockerfile and are built for Linux ARM64 and image-scanned; recognized Python or npm manifests also receive their language checks.

`bash .github/ci/build.sh` emits `artifacts/<lambda-name>.zip`, including the build-only `mock.zip`. Terraform explicitly selects `api.zip`; creating a service does not deploy it. Add the necessary Terraform mapping and review a runner plan before approving a deployment. AgentCore image deployment requires separate infrastructure and image-publishing work.

Run `python3 scripts/services.py mutation` to reproduce the backend mutation report. It prints the diff and reason for each ignored equivalent API mutation. An exception applies only when the survivor's ID and exact changed lines match the reviewed entry in `scripts/services.py`. Unreviewed survivors and untested mutants still fail the report.

## Caching

For reporting overhead and workflow comparison criteria, see [Observability and performance validation](#observability-and-performance-validation).

npm and uv download caches use stable workspace paths, keyed by runner architecture and lockfile. npm still performs a clean, lockfile-based install; uv installs the locked dependencies for each job. Trivy remains the required dependency vulnerability scan.

Deployment builds compile the frontend and package every Lambda service into a separate deterministic ZIP. Python dependencies target Linux ARM64 and Node packages use `npm pack` plus locked production dependencies. The frontend and backend source changes trigger deployment packaging in PR CI.

The plan job reuses deployment artifacts when the exact Git trees for the frontend, backend sources, lockfiles, OpenAPI template, packaging scripts, and deployment workflow match a previous build on a cache-accessible branch. A cache miss rebuilds everything. Set the GitHub Actions environment variable `ALWAYS_BUILD` to `true` in `dev-plan` or `prod-plan` to bypass both restoration and saving and force a fresh build. Cached artifacts are accessible to eligible workflow runs, so they must not contain secrets; the saved Terraform plan and state are never cached. The normal encrypted plan bundle still contains the exact artifacts used for that plan.

Terraform caches only provider packages, keyed by runner OS, architecture, and `.terraform.lock.hcl`; init still verifies the committed lockfile. The cache uses a stable relative workspace path so ephemeral runner directory names do not change its cache version. Plans, state, credentials, and `.terraform` backend metadata are not cached. Node and provider caches are separate for ARM64 and x64. Docker images already persist in the usual runner's host Docker daemon.

The tf-summarize archive also uses a stable relative cache path. Its checksum is verified after every restore or download.

GitHub caches are branch-scoped. The first run for a key is cold, and feature branches can reuse default-branch caches once that branch has populated them. Cache hits reduce downloads but do not skip installs, integrity checks, or tests.

## Observability and performance validation

Grouped Bash operations remain in their existing jobs and run blocks. `.github/ci/report.sh` adds native log groups, success/failure, whole-second durations, native exit codes and safe reproduction context in the logs. Python packaging and service commands use the existing shared subprocess helper with monotonic timings; captured stdout and stderr are replayed once while returned stdout remains available for parsing. Ordinary command output streams directly. Reporting metadata uses stderr, so changed-path JSON on stdout remains machine-readable. The CI gate lists each job's expected and actual result in its log.

Source the helper and call `ci_run 'Operation name' 'Safe reproduction instructions' command arguments` directly under `set -euo pipefail`. For a pipeline, put it in a named shell function and pass that function to `ci_run`. Do not call the wrapper from `if`, `!`, `&&` or `||`: Bash disables strict failure handling in those contexts. Wrap leaf operations only, since GitHub log groups do not nest. Commands that change the parent shell's environment must stay in the parent shell. Avoid putting credentials in names, instructions or arguments printed by Python; deployment instructions never expand secrets or authorization headers. Raw Terraform plan JSON stays in the summarizer pipeline.

Job summaries contain the Terraform plan and concise test results only. Pytest, Vitest and Terraform test results come from their native JUnit reports, including failure paths; the mutation report lists unexpected results and reviewed equivalent survivors. Setup, build, lint, scan and gate status information stays in the logs, with no operation/status/exit-code tables. JUnit reports are temporary local files, read with the Python standard library and removed after reporting; no extra actions, jobs, dependencies or artifact transfers are needed. An unavailable summary file produces a warning without replacing the command status. Local runs need no `GITHUB_STEP_SUMMARY`. Cleanup preserves the original exit status; cleanup failures warn. Forced termination cannot guarantee a final report or cleanup. CI helper tests isolate expected negative-test diagnostics and summaries, so a successful self-check does not emit fixture error annotations into the real run.

No jobs, checkouts, third-party actions, dependency installations, artifact transfers or runtime network requests were added for observability. Runner selection, pinned tools, command order, job dependencies, parallelization, installation flags and cache paths/conditions are retained. The deployment build digest now includes the reporting helper, so changing it intentionally produces a new build key once. Provider and dependency cache keys remain unchanged. Mutation reporting continues across services and remains outside the required gate.

### Baseline evidence

These successful runs from December 5, 2026 are reference points, not controlled before/after samples:

| Run | Representative timings | Cache evidence |
| --- | --- | --- |
| [PR CI 47551086687](https://github.com/AGENT-GUARD2/AGENT-GUARD2/actions/runs/47551086687), commit `77a5a44` | 495s elapsed; infra job 419s, including 12s setup, 160s packaging and 134s grouped Terraform checks | Classify individual cache outcomes from logs before comparing |
| [Deploy dev 47551068038](https://github.com/AGENT-GUARD2/AGENT-GUARD2/actions/runs/47551068038), commit `77a5a44` | Plan job 538s: setup 14s, build 163s, plan step 180s, artifact upload 28s. Plan logs: initialization 22s, planning 111s, summarization 39s, bundle creation 2s, encryption 5s | npm, uv, provider and tf-summarize hits; deployment-build miss |
| [Deploy dev 47552502827](https://github.com/AGENT-GUARD2/AGENT-GUARD2/actions/runs/47552502827), commit `c7359a5` | Plan job 542s; build 160s. Apply job 184s. The long interval between jobs includes an approval wait | Build ran; do not infer other cache outcomes from timings |

Before removing the operation summary tables on December 6, 2026, a local macOS ARM64 Bash 3.2.57 benchmark compared 100 direct no-ops against 100 `ci_run` calls, with summary writes enabled and logs directed to `/dev/null`. Across seven samples per variant, median times were 0.0031s and 0.2333s: about **2.30 ms added per operation**, or 0.230s per 100 operations. This is historical helper overhead on that machine, not a measurement of the current helper or Linux runner, command execution or GitHub log-ingestion performance. The current `ci_run` no longer writes summaries. Benchmark it with Bash strict mode, a 100-iteration loop and a monotonic timer around each fresh Bash process; the wrapped loop sources the helper once and runs `ci_run fixture context :` on each iteration.

### Acceptance comparison

Post-change GitHub measurements are pending authorized workflow executions. Do not treat the local benchmark or historical timing variation as proof of end-to-end equivalence.

- Compare the same selected suites, runner pool/architecture, dependency inputs and deployment build inputs, allowing only the observability changes. Separate dependency/provider cold and warm caches from deployment-build hits, misses and forced builds. Do not invalidate production caches to obtain a sample.
- Target at least three successful comparable samples per revision and cache condition. Use existing history and naturally occurring authorized runs first; report unavailable conditions and run-to-run spread rather than claiming statistical certainty.
- Obtain step/job timestamps and cache outcomes with read-only `gh run view <id> --json jobs,createdAt,updatedAt,headSha` and `gh run view <id> --log`. Record runner setup/action download and initialization, checkout, dependency installation, actual commands, cache transfers, artifact upload/download, total elapsed time, and summed active runner time as a cost proxy. Where setup sub-phases are unavailable, label them combined or unknown.
- Compare median active workflow time along its dependency path, excluding queue delays and human approval waits; report those delays separately. Include command-level timings and any unexplained slowdowns. Do not sum parallel jobs to represent elapsed time.
- A repeatable median increase exceeding **both 5% and 5 seconds** blocks acceptance pending explicit approval. Document smaller differences too. No additional benchmarking jobs or telemetry dependencies are required. Dispatches, reruns, pushes, deployment approvals and AWS changes still require their existing explicit authorizations.

## Review and apply in the same run

1. Push a branch. Open its **Deploy dev** run; `main` also starts a separate **Deploy prod** run.
2. Read the plan summary and Terraform plan output for the exact commit and environment.
3. Choose **Review deployments**, select the intended environment, and approve it. The waiting apply job resumes in that run. No run ID or second dispatch is needed.

Each apply restores the exact saved plan and build outputs. It verifies the bundle checksum and backend identity before decrypting and restoring files; it never rebuilds. Plan and apply use the same commit. Terraform rejects a plan whose state has become stale. Apply jobs serialize per environment and never cancel an apply already running. Approval does not reserve the environment: competing branch plans may become stale after another apply.

Lambda packages are uploaded to a private versioned S3 bucket and signed by AWS Signer during apply; Lambda enforces the configured signing profile. The deployment role needs S3, Signer, Lambda code-signing and KMS grant permissions. Review these permissions and the first plan before approval. Old signed packages are retained, and unsigned noncurrent package versions expire after 90 days. Build packaging removes installed command-line scripts and their RECORD entries because their machine-specific interpreter paths are not needed by Lambda.

The frontend's second private S3 bucket remains populated, but CloudFront uses only the primary bucket; automatic origin failover is unavailable on the Free plan. Both behaviors use AWS's managed security-headers policy. It does not add the former Content-Security-Policy or Permissions-Policy headers, and its frame, referrer and HSTS settings differ from the previous custom policy. The previous custom policy remains Terraform-managed so CloudFront can detach it before it is deleted; remove it only in a later change after both environments have applied and their distributions have finished deploying. Checkov's `CKV_AWS_310` is globally skipped because origin failover is not included in the Free plan.

Plan artifacts expire after one day. If expired or stale, rerun all jobs (or start a new deployment run), review the new plan, and approve again. Do not rerun only apply to refresh a plan. The optional manual run is for creating a fresh plan, not for approving one. Old cross-run plans are no longer supported. The optional destroy operation has been removed from the normal deployment workflow.

Saved plans can contain sensitive state. Public Actions artifacts therefore contain an encrypted `bundle.enc`, not the plaintext plan. OpenSSL AES-256-CBC with PBKDF2 encrypts the archive; the checksum passed directly from the plan job is verified before decryption. The existing archive validation also checks every restored file. The dev/prod callers explicitly pass the encryption secret to the shared workflow, whose environment selects the value. Both jobs verify it is present before setup or downloads. Keep the encryption secret unchanged while an approval is pending. The plan JSON is piped to `tf-summarize -md` (pinned to 0.3.20), matching the former GitLab summary tool. Its Markdown table appears in the job summary and step log before bundle packaging, so it remains visible if a later step fails. The Linux ARM64 archive is cached and SHA-256 verified on every use, then extracted into the writable runner directory without root access. Raw plan JSON is not uploaded. Terraform logs must continue to respect sensitive values.

## GitHub settings required before rollout

These settings require explicit approval before making remote changes. The repository is now public, so native deployment reviewers and branch rules are available. See [GitHub environment protection](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments).

| Environment | Allowed branches | Required reviewer | Administrator bypass |
| --- | --- | --- | --- |
| `dev-plan` | All branches | None | Not applicable |
| `dev` | All branches | Any one listed collaborator | Disabled |
| `prod-plan` | Only the branch `main` | None | Not applicable |
| `prod` | Only the branch `main` | Any one listed collaborator | Disabled |

Both apply environments list all six current repository collaborators as eligible reviewers. Any one may approve, and self-approval is allowed. Update both reviewer lists when collaborators change; GitHub accepts at most six users or teams, so use a repository-access team if the group grows. Approval is still an explicit manual action. The plan job refuses to proceed unless the apply environment has at least one required reviewer and administrator bypass is disabled. Production is also checked in both the caller and shared workflow. Enforce the `main` restriction in both production environment policies so branch edits cannot bypass it.

Set `AWS_ROLE_ARN`, `AWS_REGION`, and `TF_STATE_BUCKET` in each environment. All four environments use the same externally managed runner role. Planning requests AWS `ReadOnlyAccess` plus KMS decrypt through Lambda in the configured account and region, so Terraform can read encrypted function environment variables; apply uses the role's deployment permissions after manual approval. Plan/apply for each target share the backend bucket, region, and state key (`dev/terraform.tfstate` or `prod/terraform.tfstate`). Configure a strong random `TF_PLAN_PASSPHRASE` environment secret with the same value in `dev-plan` and `dev`, and a separate value shared by `prod-plan` and `prod`.

Create an active branch ruleset for `main` and `develop`: require pull requests and the GitHub Actions `CI gate` check, require branches to be up to date, block force pushes and deletion, and use no bypass actors. No extra PR reviewer count is required by this design. Add any other integration branch to the ruleset before relying on merge protection there. Introduce the workflow through a reviewed PR and verify the check name before enforcing it.

## Local validation

Run `bash .github/ci/self-check.sh`, Actionlint 1.7.7, and `backend/lambdas/api/.venv/bin/python -m pytest scripts/tests` after CI changes. The self-check covers changed-path routing, failure propagation, production branch restrictions, missing approval gates, administrator bypass, encryption round trips, and wrong or missing keys. Run the component commands above when those components change. No CI dispatch, commit, push, or apply is implied by local validation.

Observability validation on December 6, 2026 passed the Bash self-checks and syntax checks, 82 shared-script tests, Ruff lint/format checks, Bandit, Actionlint 1.7.7, Gitleaks 8.24.3, the complete deployment packaging build, and `python3 scripts/services.py check` including both Trivy scans. API coverage was 99.57% and mock coverage was 100%, above the unchanged 85% gate. The mutation report passed with 866 API mutations killed and three reviewed equivalent survivors, plus eight mock mutations killed; mutmut reused cached results and warned about changed dependency files, so this validates reporting without claiming a fresh full mutation campaign. Terraform failure/cleanup paths were exercised using mocked commands, with no AWS or infrastructure changes. No repository-wide Markdown checker is configured; documentation received whitespace and local-anchor checks.

## Shared runner role

Dev and prod reuse the existing `agent-guard-dev-deploy` role, retaining its name to avoid recreating it. Its OIDC trust lists this repository's four exact immutable environment subjects: `dev-plan`, `dev`, `prod-plan`, and `prod`, with audience `sts.amazonaws.com`. The GitHub environments all reference that role and the same region and state bucket. State keys remain separate, and the production environments allow only `main`.

Runner roles and their policies are managed outside Terraform through explicitly authorized AWS CLI operations. Terraform manages only the application service roles. The shared runner role retains its existing `AdministratorAccess` attachment and legacy dev policies. Planning uses the managed `ReadOnlyAccess` session policy and an inline session policy allowing KMS decryption through Lambda and reading pricing-plan subscriptions in the configured account. Apply keeps its existing required-reviewer gate. The former `agent-guard-dev-plan` role is no longer referenced by these workflows and has not been deleted.

The plan session restriction is requested by the workflow, not enforced by the role's trust policy. Anyone able to alter a trusted workflow can omit it and obtain the role's deployment permissions. A shared role also provides no IAM isolation between dev and prod. Restrict workflow editing to trusted maintainers; changing that isolation would require a different role design.

The failed November 28 plan reported the existing frontend bucket as deleted and cascaded that into replacements of its settings and objects. It also failed on `cognito-idp:GetUserPoolMfaConfig` and `lambda:ListVersionsByFunction`. A subsequent read-only refresh with working permissions found the bucket and planned no replacements or destroys. `HeadBucket` requires [`s3:ListBucket`](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadBucket.html), which was absent from the original frontend metadata policy. Do not rename or reimport the bucket to address this symptom. Its suffix comes from Terraform's `bucket_prefix` and is part of its persistent identity; asset filename hashes come from the frontend build. Keep those identities and review a fresh successful plan. Deployment remains human-gated, with no additional replacement-blocking check.

API Gateway account logging remains a shared regional setting managed by the dev root. Application service roles retain their Terraform-managed inline policies and existing names.
