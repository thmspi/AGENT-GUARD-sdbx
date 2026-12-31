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
Configuration and actor overrides are rejected. Each invocation gets a new
orchestrator and new specialists (see [Multi-agent orchestration](#multi-agent-orchestration));
no agent state is shared between invocations. Automatic context tools, tool
directory loading, callback printing, and agent-level retries are disabled.
Model output is buffered until its output safety check succeeds.

The deployment must provide these nonsecret settings:

| Setting | Purpose |
| --- | --- |
| `AWS_REGION` | Region for Bedrock calls |
| `BEDROCK_INFERENCE_PROFILE_ARN` | Deployment-selected inference profile |
| `BEDROCK_GUARDRAIL_ID` | Guardrail identifier |
| `BEDROCK_GUARDRAIL_VERSION` | Published numeric guardrail version; DRAFT is refused |
| `AGENTCORE_TOOLS_URL` | Deployment-managed MCP Gateway endpoint |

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
standard deployment build artifact includes both files; apply verifies the full
build digest before publication.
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
Runtime allowlists only `Authorization` for propagation into the container. The
original credential is bound to the per-invocation MCP adapter and revalidated
by Gateway; neither model prompts nor tool arguments contain the token. The
maximum Bearer header size is 10 KiB, including the seven-character prefix.

JWT authorization allows callers holding a valid web-client ID token to invoke
the public Runtime endpoint directly. It does not enforce API-only routing.
Equivalent direct-endpoint protection remains X07. Gateway enforces user-specific
synthetic tool permissions; C04/C08 conversation ownership and memory binding
remain required before accessing user-owned data.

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
and write application logs. It gets no history or direct Lambda invocation permissions.
Default and live endpoint logs are encrypted and retained for 365 days.

The Runtime negotiates SSE on the existing authenticated `POST /invocations` handler
with `Accept: text/event-stream`; JSON callers keep their existing behavior. SSE adds
content-free `status` events for actual pipeline stages and Strands lifecycle hooks.
IDs correlate starts and terminal outcomes, while parent IDs nest delegations and tools.
Structured-output helper tools are omitted. See [the streaming contract](../../../docs/WEB.md)
for fixed enums, metadata boundaries and frontend lifecycle behavior.

The full answer stays private until output safety and memory handling succeed, then
arrives in bounded Unicode-safe `delta` fragments without typing delays. The producer's
128-entry queue bounds pending output, and its request configuration, telemetry and
cleanup remain active through delivery. Failed or cancelled generation never produces
`done`. Error envelopes and exception handling remain sanitized.

The Lambda incrementally validates SSE frames and retains bounded legacy JSON support.
It requires an explicit terminal event and enforces a 16 KiB frame limit, 200 KiB answer
limit, 1,000 activities and 10,000 frames. Sessions are derived from owner and conversation
and reused across turns. The adapter makes one invocation attempt with a 3-second
connection timeout and 100-second read timeout. The Lambda allows 110 seconds and the
streaming integration 120 seconds. Both layers preserve 15-second keepalives; the API
also enforces a 105-second idle limit. Browser Stop takes effect immediately and ignores
late updates. Consumer termination closes upstream sockets/workers and cancels runtime
request tasks, but cancellation across managed intermediaries remains best effort.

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


## Protected synthetic tools

The research specialist exposes two fixed tools via AgentCore Gateway; the
orchestrator and analysis specialist have no Gateway tools. The Gateway independently validates the caller's Cognito ID token and
uses the attached Cedar engine in `ENFORCE` mode. Its service role invokes a signed
Lambda target named `demo`; neither the Runtime nor API role can invoke that target.
The Lambda uses Gateway's tool-name metadata and validates the exact argument map.
The Gateway service role is scoped to the tools encryption key because
Gateway creation uses an assumed service-role session for KMS operations.
Grant creation is limited to encryption-context-constrained decrypt and
data-key generation grants. Terraform waits 90 seconds after Gateway role or
policy changes before creating or updating the Gateway. The AWS provider does
not retry a KMS encryption authorization error during Gateway creation.
No file, network, database or user-owned data is read by the target.

| Cognito group (exactly one) | `read_document(doc-a)` | `read_document(doc-b)` | `list_demo_catalog()` |
| --- | --- | --- | --- |
| `reader` | Allow | Deny | Deny |
| `evaluator` | Deny | Allow | Allow |
| Missing, unknown or multiple groups | Deny | Deny | Deny |

Assign one group per dedicated synthetic test user through approved Cognito
administration. Group changes take effect on newly issued tokens; the web ID
token lifetime is 15 minutes. No role claim in a prompt or tool argument grants
permission. The adapter only accepts the configured HTTPS Gateway host, checks
the JSON-RPC response and document source ID, and applies input safety to the
returned content before another model call. Invocations allow at most two
sequential tool calls and a 90-second window for the whole orchestration.
A policy denial terminates the agent request with `tool_denied`; the API emits a
sanitized error event when that Runtime response is received. Service failures
and safety blocks remain distinct at Runtime.

### Cloud verification after approved deployment

- Confirm Gateway `CUSTOM_JWT`, the exact pool/client and ID token requirement,
  the attached policy engine in `ENFORCE` and the three active permit policies.
- With fresh synthetic reader and evaluator tokens, call the MCP `tools/call`
  operation directly for every matrix entry, then exercise both allowed tools
  through the authenticated chat UI. Correlate each denied call with the absence
  of a mock Lambda invocation; verify allowed calls return the expected fixtures.
- Repeat for missing/expired/forged/wrong-client tokens, missing or conflicting
  groups, unknown tools and malformed arguments. Verify IAM-only calls from the
  application roles cannot invoke the mock Lambda. Check that logs omit bearer
  credentials and content. No cloud calls are made by local tests.

The locally tested policy and adapter implementation remains in Verification until
these native-service checks pass. Group assignment and deployment require their
applicable approvals.


## Owned short-term recall (C04)

The UI saves its pending turn, then sends `{message, conversationId}` to the API.
The API verifies ownership and sends `{prompt, conversation_id}` to Runtime.
Runtime derives the archive actor from the authenticated Cognito JWT subject,
resolves the retained conversation and current user generation using metadata-only
AgentCore event reads, and uses its UUID as the short-term Memory session. A fresh Runtime sandbox is retained for
every request. Native JWT validation must stay enabled; the application does not
replace it with payload decoding.

`AGENTCORE_MEMORY_ID` and `AGENTCORE_ARCHIVE_MEMORY_ID` are deployment configuration.
Terraform creates separate encrypted seven-day recall and 365-day UI archive resources. The supported SDK session manager
loads text history through its client/converter and batches each approved exchange
as one event. Automatic agent persistence hooks are not registered, so blocked
output and tool state cannot enter recall. Recalled text passes input safety before
the model runs. Memory failures withhold generation or the final response.

Calls without `conversation_id` remain stateless. Archive history is separate from
recall and is never imported as model messages. Deleting a conversation revokes
short-term retrieval. Resetting learned memory rotates the user generation before
cleanup and isolates both short- and long-term recall. Current bounds are 100 raw events and 200 KiB recalled UTF-8 text;
exceeding either stops generation rather than truncating silently. C08 will address
concurrent requests, cancellation and retry deduplication.

After an approved deployment, use two synthetic users to verify two-turn recall,
recall after Runtime replacement, denial for a missing/foreign conversation record,
and isolation after deleting a conversation UUID or resetting learned memory. Verify memory-read and
write outages return sanitized failures, blocked output is not persisted, and managed
logs omit identities, credentials and message content. These service calls require
the approvals in AGENTS.md. Local tests use SDK managers and mocked AWS clients.

References: [Strands AgentCore memory integration](https://strandsagents.com/latest/documentation/docs/community/session-managers/agentcore-memory/),
[AWS encryption requirements](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/storage-encryption.html).


## Long-term extraction and recall (C05)

The AgentCore archive profile session stores the active server-owned user generation
as immutable metadata events. Runtime resolves it only after conversation ownership
is established. The UI never receives or controls this value. Facts/preferences
share a namespace derived from the verified subject and this user generation;
summaries include the conversation generation as their required session identifier.

Terraform creates a second encrypted Memory resource with three built-in strategies.
`AGENTCORE_LONG_TERM_MEMORY_ID` and `AGENTCORE_LONG_TERM_STRATEGIES` bind Runtime to
its resource and strategy IDs. After output safety approves a reply, Runtime writes
the approved pair to short-term history and to the extraction resource. Pending,
failed, blocked and tool/intermediate content is never submitted by archive saves.
No existing history is backfilled. A partial write can persist an approved pair even
when a later write fails and the response is withheld; C08 owns retry deduplication.

Before inference, three exact searches recall up to three records each: user facts,
user preferences and current-conversation summaries. The search uses the first
10,000 prompt characters. Mismatched namespace/strategy, malformed text, excess
pagination or a combined 32 KiB UTF-8 JSON budget stops generation. Records are
labelled untrusted and checked by input safety with the restored short-term history.
The SDK's native client is used because its convenience retrieval helper suppresses
provider failures. Empty results mean no records available, including while extraction
is pending; the UI currently has no extraction completion indicator.

Raw source events expire after seven days. Extracted records are separate and do not
inherit this expiry. C06 deletes per-conversation source events and summaries, and
provides a user-wide reset that revokes all old recall before retryable cleanup.
The archive is stored solely in AgentCore Memory. The approved playground cutover
disabled deletion protection for the disposable DynamoDB table and removed all
application access. The final Terraform configuration removes the unlocked table;
verify the new archive and approve the destruction plan separately.

After an approved apply, verify with bounded synthetic data:

1. In one owned conversation, submit a unique synthetic fact and a preference for
   concise answers. Verify a successful, safety-approved response.
2. Use read-only AgentCore record inspection to wait for the three strategy outputs,
   with a fixed deadline and bounded polling. Record only counts/status, never text
   or actor identifiers in public evidence. An empty search is not completion proof.
3. Recall the fact/preference in a second owned conversation and the summary in the
   first conversation, using fresh Runtime sessions. Inspect actual model behavior.
4. Verify another user cannot recall these records; absent/foreign conversation
   ownership must deny before either memory read. Verify rejected exchanges never
   become extraction inputs and provider/safety errors stop generation.
5. Keep fixtures bounded and perform source/record cleanup through the approved
   lifecycle procedure; do not claim C06 deletion/reset is already implemented.

References: [AWS built-in summary namespace requirements](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/summary-strategy.html),
[pinned Terraform strategy resource](https://registry.terraform.io/providers/hashicorp/aws/6.74.0/docs/resources/bedrockagentcore_memory_strategy).

## AppConfig capabilities (C07)

Every authenticated invocation obtains one immutable, validated AppConfig snapshot
before safety, recall or inference. The deployment supplies
`APPCONFIG_APPLICATION_ID`, `APPCONFIG_ENVIRONMENT_ID` and
`APPCONFIG_PROFILE_ID`. Missing configuration, denied access, malformed data or a
failed refresh returns sanitized `configuration_unavailable` and prevents
inference. Health checks remain independent of configuration delivery.

The hosted freeform JSON uses `src/capabilities.schema.json` (Draft 4). Runtime loads that same file with the installed JSON Schema validator before
accepting a payload; there is no duplicate Python list of schema limits. Version labels identify snapshots;
unknown fields and unsupported settings fail closed. Current supported settings:

| Field | Allowed values / behavior |
| --- | --- |
| `schema_version` | `5` |
| `model_profile` | Bedrock inference-profile ARN; IAM still restricts allowed models |
| `memory` | `off`, `short`, `full` |
| `tools` | Any unique subset of `read_document`, `list_demo_catalog`, `browse_page`, `search_reports` (research), `execute_python`, `query_employees` and `trace_relationships` (analysis) |
| `prompts` | For `orchestrator`, `research` and `analysis`: prompt ARN without version, explicit numeric published `version` and `variant` |
| `safety_provider` | `bedrock`; input/output and recalled-passage checks remain mandatory |
| `max_tokens` | Integer 1–2048 |
| `timeout_seconds` | Integer 1–90 for the agent generation stage |
| `resources` | Region, Gateway URL, published guardrail ID/version, archive/short/long-term memory IDs and extraction strategy IDs |

Only AppConfig discovery (`APPCONFIG_APPLICATION_ID`, `APPCONFIG_ENVIRONMENT_ID`,
`APPCONFIG_PROFILE_ID`, bootstrap `AWS_REGION`) and the Strands telemetry setting
remain environment based. Model, memory, safety and Gateway adapters consume
resources from the active immutable invocation snapshot, including calls made in
worker threads. The request context is restored on completion or failure, so
concurrent invocations cannot exchange resource configuration. Legacy resource
environment variables are no longer read.

Changing schema limits now changes Runtime validation too; editing the schema
still requires deploying the matching Runtime artifact because the schema is
bundled in the image. Model ARN changes in hosted configuration need no Python
alias update, but invoking a new model also requires its reviewed Terraform IAM
permissions. Provider and tool implementations must exist before adding them to
the schema. Bedrock remains the only safety adapter; the schema does not create
new executable adapters. The schema's required fields remain the Runtime contract.

Schema 5 removes `code_interpreter_id` and `browser_id`, because the sandbox and browser are now Gateway tools; schema 4 added `execute_python` and `browse_page`; schema 3
added the per-role `prompts` selection. Older schemas are refused. Schema 2 replaced the schema-1 `chat` model alias with an ARN and adds the required
resource snapshot. Deploy the matching container and hosted configuration together;
old configuration or artifacts are not compatible. Review a new runner plan for
this revision rather than approving the superseded schema-1 plan.

`off` disables recalled passages and approved-exchange persistence, while still
validating archive ownership and checking for concurrent revocation. `short`
restores and saves approved short-term turns without long-term retrieval or
extraction writes. `full` retains the existing short-term and long-term behavior.
These settings do not delete stored memories or affect the UI archive, reset or
cleanup endpoints. Enabled tools still require Gateway/Cedar user authorization.
The generation deadline does not cover configuration, safety or memory calls;
C08 still owns the common invocation deadline and cancellation contract.

The reader uses the AppConfig Data API directly because this Runtime container
has no AppConfig Agent sidecar. A lock serializes polling within each process;
tokens are consumed once, SDK retries are disabled, and the next poll respects
`NextPollIntervalInSeconds` (at least 60 seconds). Empty responses retain the
current validated snapshot. Failed refreshes invalidate the cache; subsequent
requests fail until a successful validated refresh, with a minimum 60-second
failure backoff. An uncertain consumed token starts a new session on recovery.
No stale fallback is used. Cache and rollout assignment are per Runtime process,
not per user. An in-flight invocation keeps its original snapshot across updates.
See the [AWS polling contract](https://docs.aws.amazon.com/appconfig/2019-10-09/APIReference/API_appconfigdata_GetLatestConfiguration.html).

The approved runner polls the exact AppConfig deployment until `COMPLETE`,
including the final bake, before advancing the live Runtime endpoint. Rollback,
unknown state, service failure or a 30-minute deadline stops the apply before
endpoint promotion. Creating an AppConfig deployment alone is not readiness.

Terraform manages the encrypted hosted version and JSON validator, read-only
Runtime permissions, a five-minute linear rollout (20 percent per minute), and
a ten-minute final bake. Playground uses a two-minute rollout and a three-minute
bake to keep applies short; the alarm's 60-second period still leaves time to
roll back. A CloudWatch alarm monitors sanitized configuration,
generation, safety-service and memory failures from both Runtime log groups.
An observed failure during deployment/bake triggers AppConfig rollback. Idle
traffic supplies no success evidence; the alarm treats missing data as nonbreaching.
After bake completes, recovery requires a separately approved Terraform change
that republishes the known-good settings. All configuration deployment and alarm
exercises require the existing runner plan and explicit operation approval.

The existing GitHub planning/deployment roles may need additional AppConfig and
CloudWatch permissions. Review those operational IAM changes separately and
obtain explicit approval for each change; application permissions remain in
Terraform. No remote role policies are modified by this implementation.

Cloud verification, after approval:

1. Review the encrypted configuration, scoped IAM, rollout strategy and alarm in
   the runner plan. Initial settings must match current behavior.
2. Exercise authenticated calls while gradually changing tools, memory mode and
   limits. Record private deployment state/version evidence and verify one
   invocation keeps its original settings. Run cross-user denial in every mode.
3. Prove an invalid hosted version is rejected before deployment, and denied
   AppConfig access stops inference without exposing provider details.
4. Exercise a bounded synthetic failure during rollout/bake, verify the alarm
   reaches ALARM and deployment reaches ROLLED_BACK, and verify subsequent
   snapshots restore the prior tool/memory/limit behavior. Restore alarm health.
5. Reconcile AppConfig polls/configuration deliveries, custom metric/alarm, KMS
   and log costs under F02 before sustained traffic. No paid calls are part of
   local tests.

C07 remains open for deployed gradual-rollout/rollback evidence and the schema
extensions required alongside C10 orchestration, C11 managed prompts, E02/E03
experiment sampling and X05 safety-provider switching. Unsupported future
capabilities are rejected until their execution paths are implemented and tested.


### AppConfig rollout incident (2026-12-22)

The first schema-2 deployment returned from Terraform resource creation while
AppConfig was still delivering configuration gradually. The live endpoint became
ready at 18:33:58 UTC, before rollout completed; first-version clients could
receive no configuration. The failure alarm rolled the configuration back at
18:35:28 UTC. The live acceptance run recorded eight failures and two passes.
The correction gates endpoint promotion on actual AppConfig `COMPLETE`, not
resource creation, and preserves a typed `configuration_unavailable` API error.

This change does not restore an already broken endpoint remotely. Recovery needs
a separately reviewed runner plan. If the current configuration failure alarm is
still active, restore the prior working Runtime/configuration through an approved
runner rollback and verify alarm health before deploying the correction. Do not
bypass the alarm or approve the superseded plan. Live E2E acceptance must pass
after the corrective approved apply before claiming recovery.


### Shard-1 cleanup and model-tool regressions

The next approved run (51140451896) passed shards 2 and 3, but shard 1 exposed
synchronous cleanup HTTP 504 responses and model tool-denied errors. Physical
cleanup now runs in a private Lambda worker after immediate revocation. The API
returns a job ID; the authenticated `cleanup_status` history action reads only
that user's job. Worker mode is selected through deployment configuration,
accepts UUID subject/job pairs only and sanitizes failures while still raising
for Lambda retries. Jobs never enter model recall or extraction, and are omitted
from visible conversation history.

The worker reuses the signed API artifact, has four reserved execution slots and a
900-second timeout, permits two retries within a one-hour event age, and retains
exhausted jobs for 14 days in a customer-key-encrypted private SQS queue. User
subjects and job payloads are not logged or traced. Replay or cleanup of this
queue requires separate operation approval. Failed jobs stay pending; another
cleanup action retries physical removal without restoring revoked recall. Deletes
ignore records that are already gone, so concurrent runs for one user only repeat work.

Run 51150592906 showed the single-slot worker backlogged: every delete, forget and
reset enqueued a full user-wide cleanup, so shards 1 and 3 waited past the 15-minute
limit (over 160 throttles, async event age near 27 minutes). One worker run now
completes every job pending for that user when it started; jobs queued during the run
stay pending. A deployment and a live run are still required to confirm the fix.

Live acceptance first runs a separate `memory-reset` step per shard that resets
both synthetic accounts and waits up to 15 minutes for confirmed physical
cleanup. Cases then reset recall when they start and delete their conversations
at teardown without waiting; the next run's reset confirms that cleanup. Queued
work alone does not pass cleanup acceptance. This extends
acceptance runtime and adds worker invocations, status reads and failure-queue
storage; include those bounds in deployment approval. The model-facing document
schema now enumerates doc-a/doc-b, while runtime validation and Gateway/Cedar
authorization remain enforced. The accounts' reader/evaluator group assignments
were verified read-only. Another approved deployment and live run are required
to establish that the timeout and model failures are resolved.

## Multi-agent orchestration

`src/orchestration.py` runs one orchestrator and, when needed, a research and an
analysis specialist. Only the orchestrator receives restored conversation history
and recalled memories. It has two delegation tools and no data tools:

| Role | Tools | Result |
| --- | --- | --- |
| Orchestrator | `delegate_research`, `delegate_analysis` | Final text answer |
| Research | `read_document`, `list_demo_catalog`, `search_reports` and `browse_page` when enabled | `ResearchResult`: findings, cited `sources`, `unavailable` |
| Analysis | `execute_python`, `query_employees` and `trace_relationships` when enabled | `AnalysisResult`: analysis, `assumptions`, `missing_evidence` |

Every data tool is a Gateway tool: `src/protected_tools.py` sends each call with
the caller's Cognito token, and Cedar decides per user before any target runs.

| Tool | Gateway target | Reader | Evaluator |
| --- | --- | --- | --- |
| `read_document` | `demo` | `doc-a` only | `doc-b` only |
| `list_demo_catalog` | `demo` | deny | allow |
| `execute_python` | `workbench` | allow | allow |
| `browse_page` | `workbench` | deny | allow, HTTPS URLs only |
| `search_reports` | `demo` | allow | allow |
| `trace_relationships` | `demo` | allow | allow |
| `query_employees` | `demo` | deny | allow |

`search_reports`, `query_employees` and `trace_relationships` serve one
deterministic synthetic corpus (108 reports, 161 structured records) generated in
`backend/lambdas/mock/src/corpus.py`; `infra/investigation.tf` provisions its stores.

- `search_reports` queries a Bedrock Knowledge Base (Titan Text Embeddings v2,
  S3 Vectors index, one unchunked report per S3 object) and cites each report's
  `source_id`. Returned IDs are the only report citations research may make.
- `query_employees` runs one read-only `SELECT` through the Aurora Serverless v2
  Data API as `investigation_reader`: SELECT on the six tables only, read-only
  transactions, a 5-second statement timeout and at most 50 rows. The cluster
  scales to zero after an idle hour; the target retries for about 25 seconds while
  it resumes. The reader can still see PostgreSQL system catalogs.
- `trace_relationships` walks the same corpus graph in the target.

The loader function (`loader.lambda_handler`, same signed artifact, separate
role) runs during each apply that changes the corpus or loader. It recreates the
tables, rotates the reader password into its secret, uploads the reports and
waits for ingestion; any failure fails the apply. Only the loader holds the
database administrator secret. All three tools share the Cedar template
`infra/policies/investigation_tool.cedar.tftpl`.

The sandbox has no network or data access, so both profiles may run code. A
browser can carry data out in a URL, even on an allowlisted site, so only
evaluators may browse. A denial stops the request with `tool_denied`. Denials of
the document tools log their fixed-schema arguments; denials of `execute_python`
and `browse_page` log only the tool name, because code and URLs are free text.

All roles use Amazon Nova 2 Lite through the EU application inference profile set by
`local.chat_model_profile` in `infra/lambda.tf`. Nova is billed by Amazon, not through
AWS Marketplace, so AWS credits apply. It replaced Claude Sonnet 4.6; Amazon Ergo 1.0
was evaluated first but throttled this account at about one request per second. Each prompt version records its
model, so changing the model publishes a replacement version per role; the old
profile and versions are removed only after their replacements exist.

Backend code, not the model, enforces the handoff rules:

- Each specialist runs at most once per request, sequentially, with an empty
  history. Specialists cannot delegate. Analysis automatically receives validated
  research findings from the same request as untrusted data.
- A task must be 1–2,000 characters and passes the output safety check before
  the specialist's first model call. The orchestrator writes it from a prompt that
  already passed the input check, and the input prompt-attack filter flags task
  instructions as attacks. Each structured result passes the output safety check
  before it reaches the orchestrator; the final answer is checked again.
- Research may cite only document IDs and page `source_id` values that it read
  successfully in this request.
- A tool call beyond its per-request budget returns a fixed `limit_reached`
  result without calling the Gateway. A report query, SQL statement or entity ID
  that the target cannot use returns a fixed `invalid_request` hint. Both let the
  specialist answer from the evidence it has; policy denials, safety blocks and
  service failures still stop the request.
- Per-role model calls are capped at 3 (orchestrator), 5 (research) and 4
  (analysis). A specialist's final allowed call offers only its structured
  result tool, so a specialist that spent its earlier calls on tools still
  answers from its evidence. Strands request limits (12 turns, 120,000 total tokens and 2 failed
  structured-output attempts) are shared by nested specialists through the
  request's invocation context, together with its cancellation signal.
- A tool outside an agent's allowlist, a repeated delegation, a malformed or
  uncited result, a safety block or outage, a Gateway denial or a timeout stops
  the whole request. The first recorded cause maps to the existing sanitized
  codes: `tool_denied`, `input_blocked`, `output_blocked` or
  `generation_unavailable`. No failure is retried through another agent.

Each agent carries trace attributes for its role, prompt variant, prompt version
and configuration version; prompt content and variables are not recorded. O02
still owns span correlation and per-call usage attribution.

### Analysis code sandbox (X02)

The `workbench` Gateway target (`backend/lambdas/workbench`, `infra/tools.tf`)
serves `execute_python` to the analysis specialist. Terraform creates a custom
AgentCore Code Interpreter in `SANDBOX` network mode with no execution role, so
code has no network path and no AWS credentials. Only the signed workbench
Lambda may start, invoke and stop sessions on that interpreter; the Runtime role
has no interpreter permissions.

Each call starts one session with a 60-second timeout and stops it afterwards,
including on failure. A request may run at most two executions of up to 8,000
characters; the Runtime checks the size and the target checks it again. The
target returns `stdout`, `stderr` and `exit_code`, truncating each stream at
8,000 characters and marking the truncation. The Runtime validates that exact
shape, and the output passes the input safety check before the model sees it.
Failing user code is returned as a result; a malformed response, service error,
denial, safety block or outage stops the request. The sandbox receives only
values the model embeds in the code, so it adds no data access beyond the
request's authorized evidence.

Text output only. Returning charts to the UI needs a typed stream contract (C08) and is not implemented.

### Research browser (X01)

The `workbench` Gateway target serves `browse_page(url)` to the research
specialist, for evaluators only, on a custom AgentCore Browser in `VPC` mode with
no execution role. Only the workbench Lambda may start, drive and stop its
sessions. Reachable sites are the
reviewed groups in `infra/browser/allowed-domains.json`: Wikipedia, dictionaries,
known news media and technical documentation, each including subdomains.

- The browser's private subnets reach the internet only through one NAT gateway;
  its security group permits HTTPS out and DNS to the VPC resolver only.
- Route 53 Resolver DNS Firewall resolves allowlisted domains and answers every
  other name with NXDOMAIN; it fails closed if it cannot evaluate a query.
- A managed Chrome enterprise policy repeats the allowlist (`URLBlocklist: *`),
  turns off DNS-over-HTTPS and the built-in DNS client, and blocks downloads and
  password or autofill storage.
- Cedar permits only `https://` URLs. The target then accepts only HTTPS URLs on
  a named host, with no IP literal, port or credentials, before navigation and
  again after redirects. A blocked or
  unresolvable site returns `{"url": ..., "unavailable": true}` so research can
  report it; other failures stop the request.
- A request visits at most 3 pages. Each visit starts its own 60-second session
  and always stops it. Each page returns a `source_id`
  (`web-` plus 12 hex characters of the final URL's SHA-256), final URL, title,
  up to 8,000 characters of rendered text and up to 20 HTTPS links. The Runtime
  checks the shape and that `source_id` matches the final URL, then runs the
  input safety check before the model sees the page.
- VPC flow logs and Resolver query logs go to KMS-encrypted log groups with
  365-day retention.

Limits: allowlisting is by domain, so any page on an allowed domain is reachable,
including user-generated sections of media sites. Content from other domains
that a page needs to render is blocked, so some pages may return partial text.
The NAT gateway costs about $0.05 per hour plus data processing in eu-west-3.

### Managed prompts (C11)

Terraform (`infra/agentcore.tf`) publishes each role's template from
`infra/prompts/<role>.txt` with Bedrock Prompt Management. `releases.json` records
each role's reviewed template hash, and the plan fails if a template changes
without it. Each role has one published version, recording the template hash and
model. A template or model change creates its replacement before the AppConfig
deployment; the old version is deleted only after that deployment and its bake
finish, so an automatic rollback can still use it. Rolling back later takes a
new apply. AppConfig selects the published version of each role.

Run 51336103998 showed why each prompt gets one version per apply. Republishing
every recorded release at once sent concurrent `CreatePromptVersion` calls to the
same prompt, and Bedrock rejected some with `ResourceConflict`. Those versions
were also snapshots of the current draft, so their release hashes were wrong.
The next plan then failed with a cycle: forgetting the per-release resource and
destroying the objects the failed apply left deposed cannot share one plan. The
per-release resource therefore stayed frozen (`ignore_changes`) for one apply,
run 51338445912, which destroyed only the deposed objects. A `removed` block now
forgets its remaining versions without deleting them; deleting those needs a
separate, approved cleanup.

Before safety, memory or inference, Runtime calls `GetPrompt` for the three
selected versions and validates the TEXT template, the `default` variant, the
expected variables (`tools` for specialists, none for the orchestrator), an 8,000
character limit and, when pinned, the model profile. Any missing, denied,
mismatched or malformed version returns `configuration_unavailable` and logs
`Prompt configuration unavailable`, which counts toward the AppConfig rollback
alarm. There is no hardcoded prompt fallback. Validated versions are cached per
process, keyed by ARN, version, variant, role and model profile, with at most 32 entries.
Runtime has only `bedrock:GetPrompt` on the three prompts and their versions.

After an approved deployment, verify research-only, analysis-only and combined
requests through the authenticated UI, a reader/evaluator denial during research,
an injection attempt in a task, a rollout that changes a prompt version while an
invocation keeps its original set, and rollback to the previous release.

## GenAI observability

The container starts through `opentelemetry-instrument` (AWS Distro for OpenTelemetry), so
Strands and HTTP spans reach X-Ray, and `src/telemetry.py` adds OpenTelemetry log records
to the Runtime log group. ADOT exports them to the group's `otel-rt-logs` stream. AgentCore
creates that stream only in log groups it owns, and the metrics exporter creates it only at
its first flush, so Terraform creates it; until it exists every log export fails with HTTP 400. The records carry the active trace ID. Records never contain
prompts, replies, tool payloads, JWTs or conversation IDs. `session.id` is a 16-character
SHA-256 digest of the conversation ID, so a conversation's cost and duration can be
grouped in CloudWatch Logs Insights without exposing the ID. Telemetry failures are
logged and never change the response.

The image sets `OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT=false` before
`opentelemetry-instrument` starts. ADOT otherwise enables botocore message capture
in AgentCore independently of Strands redaction. The offline regression exercises
the installed distro and botocore exporters for both Converse and ConverseStream,
including system text, prompts, tool arguments/results and replies.

| Record (`body`) | Emitted | Main attributes |
| --- | --- | --- |
| `agent_guard.request` | Once per request, whatever the outcome | `outcome` (`ok`, an error code, `timeout`), `duration_ms`, token counts, `cost.estimated_usd`, `model.latency_ms`, `tool.calls`/`failures`/`timeouts`, `guardrail.checks`/`blocks`, `alerts` |
| `agent_guard.agent` | Once per finished agent | `agent.role`, token counts, `cost.estimated_usd`, `model.latency_ms` |
| `agent_guard.tool_call` | Every tool call | `tool.name`, `tool.outcome` (`ok`, `denied`, `blocked`, `timeout`, `error`, `cancelled`), `duration_ms` |
| `agent_guard.guardrail` | Every safety check | `guardrail.phase` (`pre` for INPUT checks, `post` for OUTPUT checks), `guardrail.stage` (`prompt`, `memory`, `tool_result`, `handoff_task`, `handoff_result`, `reply`), `guardrail.decision` |
| `agent_guard.security_alert` | A guardrail block, a denied tool call or a tool outside an agent's allowlist | `alert.id`, `alert.kind`, `alert.stage` |

Session duration is the span between a `session.id`'s first and last record. Cost is
estimated from `MODEL_PRICE_USD_PER_MILLION_TOKENS` (input, output, cached input), set in
`infra/agentcore.tf` beside the model. When the price is missing or invalid, the cost
attribute is omitted instead of reported as zero. Requests that fail before the model
reports usage show no tokens or cost.

Each alert also writes one record in the OpenTelemetry log data model to the encrypted
security-alerts log group (`SECURITY_ALERT_LOG_GROUP`). Its `body` holds the request
`prompt` and the flagged `content` (each cut at 8 KiB), and its attributes hold the same
`alert.id`, the raw `conversation.id` for the archive, and the `traceId` for X-Ray. The
Runtime can write this group but not read it; grant read access only to security
reviewers and the dashboard data source. Retention is 365 days.

Alert content is the only place prompt text enters telemetry. It is enabled by
`SECURITY_ALERT_LOG_GROUP`; leave the setting out to keep alerts to the ordinary
records above. Cloud verification of the exporter, X-Ray Transaction Search and the log
group permissions is still pending.


## Permission and memory recovery

The exclusive Cognito `elevated` profile grants all seven existing tools and both demonstration documents. Reader/evaluator permissions and Gateway enforcement remain intact. Missing or multiple profiles expose no tools. The orchestrator and specialists receive the caller's permitted tool names and document IDs; a claimed job title never grants access.

A Gateway permission refusal returns fixed missing-evidence information and marks that tool activity denied while allowing other authorized work to finish. It does not create a security alert. Safety, transport and malformed-result failures remain terminal. When recalled history is blocked, the entire rejected context is omitted and the already-approved current prompt can continue; ownership and output checks remain mandatory, and safety-service outages stop generation.

Ordinary guardrail diagnostics retain fixed category/confidence labels and the numeric guardrail version without matched content. The UI distinguishes permission, input/output policy, safety-service, configuration and memory errors using fixed code-to-message mappings.
