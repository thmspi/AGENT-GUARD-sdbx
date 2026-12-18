# Chat Runtime

This Strands service implements AgentCore's HTTP contract: `GET /ping` and
`POST /invocations` on port 8080. It is packaged for Linux ARM64. The existing
authenticated API continues to use its current Bedrock path; this service is
not yet provisioned or connected to the UI.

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

C01 remains in progress: Terraform-managed ECR/Runtime provisioning, approved
image publication, API identity/ownership enforcement, and the authenticated UI
round trip are still required. Do not deploy this container behind a public
unauthenticated endpoint. Rollout requires reviewing the runner-generated plan
and approving its protected apply. Preserve the previous image digest and API
configuration for rollback. There are no new AWS resources to clean up from this
code change.

This is the single-agent foundation. The required orchestrator, research
specialist and analysis specialist remain pending under C10 in the
[delivery roadmap](../../../docs/ROADMAP.md#required-multi-agent-architecture).

References: [AWS HTTP contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/getting-started-custom.html)
and [Strands quickstart](https://strandsagents.com/latest/documentation/docs/user-guide/quickstart/python/).
