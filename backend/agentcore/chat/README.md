# Chat Runtime

This Strands service implements AgentCore's HTTP contract: `GET /ping` and
`POST /invocations` on port 8080. It is packaged for Linux ARM64. Terraform provisions its ECR repository, Cognito JWT-authenticated Runtime,
published Guardrail and version-pinned `live` endpoint. The authenticated API
forwards the original user credential over HTTPS and sends only the prompt in
the invocation body.
Deployment and the real UI round trip still require cloud verification.

An invocation accepts only `{"prompt":"Synthetic question"}` and returns
`{"reply":"Checked answer"}`. Prompts have the API's 48 KiB UTF-8 limit, request
bodies are limited to 300,000 bytes, and replies are limited to 200 KiB.
Configuration and actor overrides are rejected. Each invocation gets a new agent;
no conversation history is shared or persisted. Automatic context tools, tool
directory loading, callback printing, and agent-level retries are disabled.
Model output is buffered until its output safety check succeeds.

The deployment must provide these nonsecret settings:

| Setting | Purpose |
| --- | --- |
| `AWS_REGION` | Region for Bedrock calls |
| `BEDROCK_INFERENCE_PROFILE_ARN` | Deployment-selected inference profile |
| `BEDROCK_GUARDRAIL_ID` | Guardrail identifier |
| `BEDROCK_GUARDRAIL_VERSION` | Published numeric guardrail version; DRAFT is refused |

Missing configuration, safety outages, and malformed verdicts fail closed. Input
blocks prevent model creation; output blocks prevent disclosure. Responses
distinguish blocks (403) from service errors (503). Neither includes the passage
or provider exception details. Health checks make no AWS calls.

The model has a 2,048 output-token ceiling, bounded SDK retries and timeouts.
Strands content redaction is enforced before its tracer is constructed. Request
access logging is disabled in the container. Full tracing/export and privacy
verification remain tracked under O02–O07.

## Local checks

From this directory:

```bash
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked bandit -r src
uv run --locked pytest --cov=src --cov-fail-under=85
uv run --locked uvicorn main:app --app-dir src --host 127.0.0.1 --port 8080 --no-access-log
```

Tests use synthetic passages, mock safety responses, and a synthetic model stream
through the real Strands orchestration loop. They do not invoke paid services.
Do not expose the local server publicly: inbound authentication belongs to
AgentCore and the authenticated API, and is not implemented by this HTTP app.
Local invocation with real AWS credentials can incur charges and requires the
applicable experiment approval.

## Packaging and rollout

The ordinary `bash .github/ci/build.sh` packages the container under
`artifacts/agentcore/chat/`. `image.tar` is saved by its inspected immutable image
ID, and `image.json` records that ID, the platform, and the archive SHA-256.
Packaging refuses incompatible platforms and mutable image references. The
existing encrypted plan bundle includes both files and verifies them on restore.
Apply must use that saved image; it must not rebuild it.

The Dockerfile pins Wolfi and uv images by digest and the patched Python 3.14.11
package by version. It installs only locked production dependencies in a non-root
runtime. Local and CI tools retain Python 3.14.10; both use the same Python 3.14 ABI. `.dockerignore` excludes local
credentials, environments, tests and build outputs. Backend checks build and scan
the image on a native ARM runner.

## Cognito authorization boundary

The existing frontend sends a Cognito ID token. API Gateway validates it before
Lambda receives the request. Lambda requires authenticated claims and forwards
the unambiguous original token as an HTTPS Bearer credential to AgentCore; raw
and Bearer-prefixed API headers are accepted. Missing, duplicate, inconsistent,
malformed or oversized credentials are refused before invocation.

AgentCore's native JWT authorizer checks the user-pool issuer/signature/expiry,
the web-client audience and `token_use == id` before entering this HTTP app.
The ID token uses `aud`, so the authorizer uses `allowed_audience`; an access
token with `client_id` is not accepted. The OAuth call uses direct HTTPS because
AgentCore's AWS SDK invocation path uses SigV4. There is no IAM fallback,
automatic retry or redirect following. Every response and connection is closed.
The token is not forwarded into the container, prompt, logs or error responses.

JWT authorization allows callers holding a valid web-client ID token to invoke
the public Runtime endpoint directly. It does not enforce API-only routing.
Equivalent direct-endpoint protection remains X07; user-specific permissions and
conversation ownership remain C02/C04/C08 requirements before tools or memory.
Do not treat successful JWT validation as those business authorization checks.

After an approved deployment, verify a valid ID token succeeds and missing,
expired, bad-signature, wrong-pool, wrong-audience and wrong-token-use credentials
are rejected before any model invocation. Verify denial for an IAM-only request
and an old endpoint/version without the new authorizer; retire such paths before
claiming the boundary is protected. These native-service checks remain pending;
local tests assert the authorizer configuration and fail-closed adapter behavior.

## Approved deployment

Terraform publishes the saved archive during protected apply through
`scripts/publish_runtime.py`; plan never pushes an image. Publication refuses a
local invocation, checks the plan-bound archive SHA-256, loads the saved image,
and verifies its immutable image ID and Linux ARM64 architecture. ECR tags are
immutable and derived from that image ID. A retry verifies that the registry
manifest's configuration digest matches the reviewed image before reusing a tag.
The script isolates the short-lived Docker login configuration and removes it.
It never rebuilds or falls back to `latest`.

Terraform creates the repository before publication and the Runtime after it.
The `live` endpoint pins the resulting Runtime version. The API no longer needs
IAM Runtime invocation permission; its former model permissions move to Runtime.
Runtime can pull its own image, use the configured model profile and Guardrail,
and write application logs. It gets no history or protected-tool permissions.
Default and live endpoint logs are encrypted and retained for 365 days.

The API preserves `delta`/`done`/`error`. An answer arrives as one checked delta;
403/503, malformed JSON, unexpected fields and oversized responses produce a
sanitized stream error with no unchecked text. Sessions are server-generated and
fresh for every request. The HTTPS adapter makes one invocation attempt with a
3-second connection timeout and a 50-second read timeout; Lambda/CloudFront allow 60 seconds and the streaming integration
65 seconds. Slow or cold invocations can fail this bound. Persistent conversation
memory, request deduplication and cancellation remain C04/C08 work.

Review the runner plan for ECR, KMS, Guardrail, Runtime, endpoint, logs, IAM and API
changes before approving its playground apply. The model-policy transfer can
briefly interrupt chat during rollout. Verify an authenticated synthetic question,
an input block, a safety-service failure and Runtime JWT rejection cases, then record
the actual endpoint version and image identity. No cloud apply or paid invocation
has been performed as part of local implementation checks.

For later Runtime updates, rollback plans retain this infrastructure and use the
previous verified image/API artifacts. For the first migration, prepare a reviewed
Terraform rollback that restores the prior Lambda and model policy while retaining
ECR, keys and safety resources until cleanup is approved. That older direct-Bedrock
path predates these safety checks. ECR deletion deliberately refuses a nonempty
repository. Cleanup of images and retained safety versions requires a separately
reviewed Terraform cleanup on the approved runner.

C01 remains in progress until deployed health, authenticated UI behavior and
rollback have evidence. Conversation ownership and memory binding must be added
before enabling persistent Runtime sessions. Do not expose the HTTP app directly.

This is the single-agent foundation. The required orchestrator, research
specialist and analysis specialist remain pending under C10 in the
[delivery roadmap](../../../docs/ROADMAP.md#required-multi-agent-architecture).

References: [AWS HTTP contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/getting-started-custom.html)
and [Strands quickstart](https://strandsagents.com/latest/documentation/docs/user-guide/quickstart/python/).

Authentication reference: [AgentCore inbound authorization](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-oauth.html).
