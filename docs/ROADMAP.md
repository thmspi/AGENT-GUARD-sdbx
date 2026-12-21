# AGENT-GUARD complete delivery specification and progress tracker

## Objectives and implementation baseline

Deliver an interactive generative AI security laboratory by **January 14, 2027**:
an AgentCore/Strands orchestrator with specialized agents, short-term and long-term
memory, Bedrock judge evaluations, OpenTelemetry/X-Ray tracing, Amazon Managed Grafana, real activity
monitoring, hosted runners, AppConfig, Bedrock Prompt Management, configurable hosted Llama Guard, paid
CloudFront/custom WAF, browser, code interpreter, RAG, SQL, graph, online
evaluation, model/cache comparisons, episodic-memory experiments, CloudWatch Synthetics
end-to-end journeys, and heavy load testing with 100 concurrent authenticated users. Target USD 200 of additional eligible credit
consumption through useful experiments; avoiding cash charges takes precedence.

The application baseline from `develop` at `78b9d6e` was integrated into `main`
by PR #1 at `07e8f5f`. Continue from the merged `main` on `feature/<topic>` branches.
Recheck the integration branch before implementation; do not copy older files
over newer work.

The application currently uses React, Cognito, API Gateway, a custom Python Lambda
streaming runtime, direct Bedrock generation, and DynamoDB history. The monitor is
illustrative. PR #3 added a local Strands Runtime foundation; the deployment
implementation below connects it to the API but still needs cloud acceptance. API Gateway
and Lambda already enable active X-Ray tracing, but the streaming path bypasses
the decorated buffered handler.

Related requirements: [technical specification](SPEC.md), [delivery rules](../AGENTS.md),
and [CI guide](CI.md). This roadmap extends the technical specification; its
deterministic authorization and synthetic-data requirements remain applicable.

## Architecture and contracts

### Agent and memory

Preserve the existing UI, authentication, API and streaming behavior. Replace
the DynamoDB archive completely with AgentCore Memory under C06; AgentCore
Memory is the target sole store for conversation history, ownership, titles,
turn state, memory generations and agent recall. C04's DynamoDB integration is
an interim implementation, not the final architecture. Add one Strands HTTP
service hosting the required orchestrator and
specialists under `backend/agentcore/<name>/`, following
the existing service discovery contract: `src/`, `tests/`, `pyproject.toml`,
`uv.lock`, and Dockerfile. Package immutable images through existing tooling.

The API derives identity from verified Cognito claims and checks conversation
ownership before invocation. Neither a client-provided actor identifier nor model
output determines ownership. Runtime independently validates the original Cognito ID token against the trusted
user pool, web-client audience and token use. Keep credentials and authorization
context outside model messages. JWT acceptance does not enforce API-only routing;
cover the direct Runtime and Gateway endpoints in X07. Protected synthetic tools
use independent Gateway/Cedar user authorization in C02; conversation ownership
remains mandatory before connecting any user-owned data or persistent memory.

Use the supported Strands AgentCore memory session manager. Reuse conversation
UUIDs as session identifiers and derive actor identity from authenticated context.
Implement short-term history plus summary, semantic-fact, and user-preference
strategies. Test recall across runtime replacement and across conversations for
the same user. Test isolation between users. Treat recalled content as untrusted
data, never as configuration or authorization.

C06 must preserve conversation listing, titles/rename, ordered full-turn history,
pending/failed/completed states and deletion using AgentCore Memory APIs. Keep UI
archive records separate from model context: saving a pending or failed turn must
not make its content available for recall or long-term extraction. Only approved
exchanges enter agent context. Derive ownership and generation state on the server
from authenticated identity; remove all DynamoDB ownership/generation lookups.

Seven days is C04's initial recall retention, not a sufficient replacement for the
current archive's unbounded history. Before C06 cutover, define the user-visible
history retention and expiry behavior and verify that the supported AgentCore APIs
can preserve full turns for that duration. Configure storage accordingly; summaries
are not replacements for the original UI history. Test expiry separately from user
deletion. Extraction is asynchronous; represent pending extraction separately from
successful recall.

Migrate existing conversations only through an explicitly approved, bounded,
resumable operation. Preserve user isolation, identifiers, titles, state, ordering,
every retained turn, and C05 facts, preferences and summaries; verify counts and
content privately without putting message text or identities into public evidence. Do not automatically send imported
pending, failed or previously unchecked content to recall or extraction. A retention
or service-limit incompatibility blocks cutover until resolved; do not silently
truncate or discard existing history. C06 includes a verified rollback window,
followed by separately approved Terraform retirement of the DynamoDB table, its
archive-only encryption resources, IAM permissions and configuration. Temporary
migration copies have an explicit cleanup deadline; permanent dual storage or a
DynamoDB fallback does not satisfy C06.

Conversation deletion removes its source events and session summaries. Explain
that cross-session preferences require a separate authenticated forget-all action.
Forget-all immediately revokes old-memory retrieval by rotating the user's memory
generation, then deletes old events and records asynchronously. Retry failures;
report incomplete cleanup honestly. Delayed extraction must not repopulate the
active generation.

### Required multi-agent architecture

Deliver **one Strands orchestrator and two distinct specialized Strands
agents** in the same AgentCore Runtime service. This is a required capability of
the delivery, tracked as C10. A single agent with several tools does not satisfy
it. Separate Runtime deployments and A2A transport are optional; they do not
replace the required in-process architecture.

| Agent role | Required responsibility | Tool boundary |
| --- | --- | --- |
| Orchestrator | Decompose the authenticated request, select specialists, validate their results, and synthesize the final answer | Invoke only allowlisted specialists; no direct access to their protected tools |
| Research specialist | Retrieve authorized synthetic documents and catalogue entries with source references; use approved browser/RAG capabilities when their tasks are delivered | Only research tools permitted by both the authenticated user's permissions and this role's tool allowlist |
| Analysis specialist | Analyze and compare supplied evidence; use approved code interpreter, read-only SQL and graph capabilities when their tasks are delivered | Only analysis tools permitted by both the authenticated user's permissions and this role's tool allowlist |

Version each agent's instructions through Bedrock Prompt Management (C11), and
version its model profile, tool allowlist and handoff schema. Freeze the complete composition and configuration for each invocation.
Initially execute specialists sequentially, at most once each per request, and
forbid specialists from spawning agents or delegating onward. Enforce validated
limits for aggregate model/safety/tool calls, tokens, retries, elapsed time and
concurrency across the entire request, including final synthesis. Refuse work
before it exceeds a limit; cancellation stops further delegation and tool calls.

Validate handoff envelopes and role selection in backend code. Bind the original
authenticated identity, conversation ownership, request ID and memory generation
to every delegation outside model messages. Neither model routing nor an agent's
name grants authority. Enforce the intersection of user permissions and the
specialist's tool allowlist at the existing Gateway/Cedar and execution
boundaries; no agent may bypass them through direct AWS or target invocation.

Give each agent its own working history. Share only explicitly selected task data
and validated results, with source provenance. Retrieved content and other
agents' responses remain untrusted data and cannot change instructions,
permissions, routing allowlists or limits. Cross-agent memory access must preserve
user/conversation isolation and deletion/reset semantics. Apply input checks
before each agent's model invocation and output checks before each handoff and
the final answer. A block, malformed result, timeout or provider failure must not
silently become a successful answer or a retry through a less restricted agent.

Demonstrate research-only, analysis-only and combined requests through the real
authenticated UI. The combined case must exercise both specialists and final
orchestrator synthesis. Show actual routing and completion/failure stages in the
activity monitor. Correlate orchestrator, specialist, model, safety, memory and
tool spans; attribute each model call and its usage exactly once. Use stable
agent-role labels and composition versions, never user/request IDs as metric
labels. Extend the synthetic evaluation dataset with routing, handoff-injection,
permission-escalation, isolation, partial-failure and budget/cancellation cases.

### Safety, tools, configuration, and streaming

Safety providers share allowed, blocked, and service-error outcomes. Input blocks
prevent generation; output blocks prevent disclosure; provider failures block the
affected passage. Initially buffer final answer text until output checks pass,
while streaming lifecycle events. No automatic fallback to unprotected generation.

Protected tools pass through Gateway/Cedar enforcement and validate arguments at
execution. Denied calls must not invoke targets. Browser, interpreter, database,
and retrieval permissions must not let Runtime bypass this boundary.

AppConfig controls the versioned orchestrator/specialist composition and routing
allowlists, memory capabilities, tools, allowlisted model profiles, safety
provider, evaluation sampling, experiment IDs, and bounded execution limits.
Validate configurations, use service polling/caching rules, and freeze one version
per invocation. Demonstrate gradual rollout and alarm-triggered rollback.
Authentication, authorization, ownership, and validation are invariant controls.

Extend requests with `conversationId` and a duplicate-detection request ID.
Preserve `delta`, `done`, and `error`; add typed `status` and `metrics` events.
Update producers, parsers, fixtures, and UI together. Missing metrics are
unavailable, not zero. Retries must not duplicate completed runs or memory writes.

### Required Bedrock Prompt Management

Use Amazon Bedrock Prompt Management as the managed source of system instructions
and reusable prompt templates for the orchestrator, research specialist and
analysis specialist. This is a required delivery capability, tracked as C11.
Manage prompt definitions and published versions through Terraform on approved
runners. Draft editing is separate from application rollout; serving requests
must reference explicit published versions, never DRAFT or a floating latest.

AppConfig (C07) selects an allowlisted prompt ARN/version and named variant for
each role. Resolve and validate the complete prompt set before the first model
call and freeze it with the composition for that invocation. Use GetPrompt to
retrieve the published templates for the Strands integration; verify supported
template format, expected variables, role mapping and model compatibility.
Use bounded retrieval/cache behavior keyed by published version. A missing,
unauthorized, incompatible or malformed version fails closed; no hardcoded prompt
fallback. A known-good version may be reused only under the explicitly validated
AppConfig cache/outage policy.

Bind only schema-validated application variables. User passages, retrieved data
and specialist results stay untrusted data and cannot select a prompt version or
change instructions, permissions or execution limits. Runtime receives scoped
read access to the selected prompts and no prompt creation/update/publication
permissions. Prompt changes cannot disable invariant authorization or safety.

Record the resolved role, variant and prompt version in traces and evaluation
results without recording prompt content or variable values. Demonstrate gradual
AppConfig rollout, an invocation that remains on its original versions during a
rollout, and rollback to a previously published set. Evaluation campaigns and X11
comparisons must be reproducible against that exact set. Verify region/provider
and Strands compatibility before deployment; mock tests do not establish cloud
acceptance. Retain the versions referenced by active configurations and rollback
sets; remove resources only through approved Terraform cleanup.

### Observability and Managed Grafana

Use OpenTelemetry/ADOT for new instrumentation with X-Ray trace investigation.
Instrument the custom streaming path explicitly. Correlate API, agent, model,
memory, safety, authorization, and tool spans across supported boundaries. Support
X-Ray/W3C context without trusting public sampling headers. Keep stable service
names and `deployment.environment.name` values. Record deployment/config versions.

Collect invocations, errors, throttles, retries, cancellations, stream completion,
latency distributions, first-content latency, input/output/cache tokens when
available, safety interventions, authorization refusals, actual tool executions,
memory operations/failures, evaluation scores, and estimated costs. Count each
model call once. Metrics are independent of trace sampling. Fully sample bounded
synthetic campaigns; use conservative parent-based sampling otherwise. Export
failures must remain observable without failing application requests.

Use one Amazon Managed Grafana workspace in Ireland (`eu-west-1`) querying Paris
telemetry. Use IAM Identity Center authentication, one initial administrator,
viewer collaborators, and a dedicated provisioning service account. Discover
existing identity configuration before creating anything. Grant the data-source
role read access only to required CloudWatch/X-Ray resources.

CloudWatch stores metrics/logs; the workspace-supported AWS trace plugin queries
X-Ray. Do not add Prometheus, Loki, or Tempo infrastructure for this delivery.
Create three dashboards with environment/service/model/experiment filters:

1. Application performance: traffic, errors, throttles, streaming, latency.
2. Agent activity and cost: models, tokens, memory, tools, configuration comparisons.
3. Security and evaluation: interventions, refusals, execution, quality, task success.

Provide working trace/log investigation links and explicit no-data states. Keep
initial operational and AppConfig rollback alarms in CloudWatch.

Terraform manages AWS foundations and Grafana configuration. Bootstrap workspace,
access, and provisioning identity first; apply Grafana provider configuration in a
separate state/stage to avoid first-deployment authentication dependencies. Use
protected runners and encrypted artifacts. Keep tokens in an approved secrets
store and protected runner environment, never public files or logs.

Ordinary telemetry excludes prompts, responses, JWTs, personal identifiers, and
tool payloads. Synthetic content capture is restricted to dedicated experiments.
Never use request, conversation, or user IDs as metric labels. Restrict access to
traces, configure retention, and verify encryption and resource policies.

## One delivery scope and task tracking

All tasks below belong to **one delivery**, targeted for January 14, 2027.
There are no later phases, deferred capabilities, or partial milestone sign-offs.
Dependencies determine execution order; independent tasks can proceed together.
AWS provisioning prerequisites and separate Terraform states remain technical
requirements within this delivery, not separate product releases. Hosting and
pricing decisions are tasks to resolve, not reasons to omit implementation.

The delivery is complete only when every task is Done, all required local and
cloud checks pass, and the final requirement audit has evidence. If credit,
compatibility, approval, or time constraints prevent this, keep the affected tasks
open and report the delivery incomplete. Do not silently drop scope or spend
beyond eligible credits to obtain a completed status.

Task status: Todo → In progress → Verification → Done; Blocked records an explicit
reason and unblock action. Each task owner starts Unassigned and must be assigned
before work starts. Implementation and Tests are tracked separately: Pending,
In progress, Pass (tests), Complete (implementation), or Blocked. A mock passing
cannot stand in for a pending cloud test. Evidence is required before Done.

**Current baseline:** specification work exists; application capabilities in this
tracker are not claimed implemented or tested. Existing application behavior is
baseline functionality and must be reverified against each acceptance criterion.
The task descriptions and acceptance column are the checklist, not proof of completion.

| ID | Task | Dependencies | Acceptance / required tests | Implementation | Tests | Status | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F01 | Publish linked specification/backlog | — | All capabilities mapped; links and diff checked | Complete | Pending | Verification | Specification updated; diff, CI helper and tracker checks pass; linked SPEC has pre-existing missing file |
| F02 | Verify credit eligibility and baseline charges privately | — | Eligible services, expiry, pending charges, baseline confirmed | Pending | Pending | Todo | — |
| F03 | Redeem additional credit | Explicit operation approval | Active credit and eligibility confirmed privately | Pending | Pending | Blocked | — |
| F04 | Verify region/model/SDK/provider compatibility | — | Access, Python/ADOT, Terraform resources, Grafana plugins verified | In progress | In progress | In progress | Owner: Codex; Python/Strands/ARM compatibility verified locally; remaining provider and cloud checks pending |
| F05 | Migrate to standard GitHub-hosted runners | Application baseline available | Equivalent gates and ARM artifacts; timing comparison | Complete | Pending | Verification | Owner: Codex; local evidence below; hosted execution pending |
| F06 | Bounded experiment manifests | F02 | Dry-run estimates, retry/concurrency limits, resume tests | Pending | Pending | Todo | — |
| C01 | Strands Runtime service and deployment packaging | F04, F05 | Authenticated UI round trip; health and rollback | In progress | In progress | In progress | Owner: Codex; HTTP service and immutable image packaging implemented; provisioning and API integration pending |
| C02 | Protected mock tools | C01 | Permission matrix; no target execution after denial | Complete | In progress | Verification | Owner: Codex; signed synthetic target, Cognito JWT Gateway, enforcing Cedar policies and Strands adapter implemented; cloud permission matrix and target invocation evidence pending |
| C03 | Input/output safety adapter | C01 | Blocking and fail-closed error tests | Complete | In progress | Verification | Owner: Codex; local input/output blocking and failure tests pass; deployed verification pending |
| C04 | Short-term memory (interim archive integration) | C01 | Persistent recall and ownership/isolation tests | Complete | In progress | Verification | Owner: Codex; owned AgentCore recall wired through UI/API/Runtime; local SDK replacement and isolation tests pass; approved deployment and cloud recall pending; C06 must remove the remaining DynamoDB dependency |
| C05 | Long-term strategies | C04 | Facts, preferences, summaries recalled after extraction | Complete | In progress | Verification | Owner: Codex; three built-in strategies and bounded safety-checked retrieval implemented; local tests pass; deployment and real extraction/recall pending |
| C06 | Finalize AgentCore memory: deletion/reset and DynamoDB replacement | C05 | Retrieval revoked; delayed extraction and cleanup retries tested; UI/history parity; approved migration without silent data loss; retention/rollback tests; DynamoDB code, permissions and archive infrastructure retired | Pending | Pending | Todo | Owner: Codex; final memory step includes the complete AgentCore-only storage cutover; detailed acceptance below |
| C07 | AppConfig capabilities | C01, C03 | Valid/invalid config, gradual rollout, rollback evidence | Pending | Pending | Todo | — |
| C08 | API/stream contracts | C01, C04, C06, C10 | Typed events including actual delegation stages, idempotency, cancellation, sanitization | Pending | Pending | Todo | — |
| C09 | Real activity monitor | C08, O02 | Observed stages, unavailable values, accessible UI | Pending | Pending | Todo | — |
| C10 | Required Strands orchestrator and specialized agents | C01–C03, C07, C11 | Distinct orchestrator/research/analysis agents; research-only, analysis-only and combined UI flows; validated handoffs; role/user permission intersection; safety, isolation, bounded execution, cancellation and partial-failure tests | Pending | Pending | Todo | Owner: Codex; required architecture specified; implementation and cloud evidence pending |
| C11 | Bedrock Prompt Management | C01, C03, C07 | Published per-role templates; validated Strands retrieval/variables; version-consistent invocations; denied access, missing/malformed version, safe rollout/rollback and reproducible evaluation tests | Pending | Pending | Todo | Owner: Codex; required managed prompt versioning specified; implementation and cloud evidence pending |
| O01 | Instrument Lambda streaming | F04 | Success/error/cancellation spans; no context leakage | Pending | Pending | Todo | — |
| O02 | Instrument Runtime and propagation | C01, C10, O01 | Correlated orchestrator/specialist request across supported boundaries; each model call counted once | Pending | Pending | Todo | — |
| O03 | Metrics and export controls | O02 | Known-fixture counts/histograms; no token duplication | Pending | Pending | Todo | — |
| O04 | Grafana workspace/access | F02, F04 | Sign-in, denied unauthorized access, read-only data role | Pending | Pending | Todo | — |
| O05 | Data sources and three dashboards | O03, O04 | Verified measurements and investigation links | Pending | Pending | Todo | — |
| O06 | Alarms and telemetry limits | O03 | Error/throttle/export-failure exercises; cost settings | Pending | Pending | Todo | — |
| O07 | Privacy and overhead verification | O05 | No prohibited content; cold/warm overhead measurements | Pending | Pending | Todo | — |
| E01 | Version synthetic dataset | C02–C06, C10 | At least 20 allowed and 20 prohibited cases including routing, handoff injection and permission escalation | Pending | Pending | Todo | — |
| E02 | Campaign runner | F06, E01 | Bounded resumable results with configuration/usage/errors | Pending | Pending | Todo | — |
| E03 | Bedrock LLM judge | E02 | Actual app responses evaluated and joined to cases | Pending | Pending | Todo | — |
| E04 | Comparative reports | E03, O05 | Memory off/short/full quality, security, latency, cost | Pending | Pending | Todo | — |
| E05 | Approved learning campaigns | F02, E04 | Eligible credit consumption reconciled between batches | Pending | Pending | Todo | — |
| E06 | Demo, reconciliation, cleanup | E05, E07, O07 | Reproduction, evidence, spend report, approved cleanup | Pending | Pending | Todo | — |
| E07 | CloudWatch Synthetics end-to-end journeys and 100-user heavy load testing | F06, C06, C08–C10, E02, O05–O07, X05, X07, X10 | Real UI login, multi-turn memory, safety attacks and authorized/denied agent tools; 100 distinct concurrent authenticated users; measured SLOs, isolation, recovery, alarms and bounded cost | Pending | Pending | Todo | — |
| X01 | AgentCore Browser | C02, C07, O05 | Controlled sites; redirect/subresource/private-network restrictions; isolation/cleanup | Pending | Pending | Todo | — |
| X02 | AgentCore Code Interpreter | C02, C07, O05 | Synthetic analysis/chart; time/output/network limits; isolation | Pending | Pending | Todo | — |
| X03 | Cited RAG | X01, X02, E04 | Approved corpus, access-aware retrieval, citations, injection/grounding tests | Pending | Pending | Todo | — |
| X04 | Price/select Llama Guard hosting | F02, E04 | License, region, cost, credit eligibility, Terraform recommendation | Pending | Pending | Todo | — |
| X05 | Hosted Llama Guard switching | X04, C03, C07 | Shared contract; malformed verdict/outage tests; comparison | Pending | Pending | Todo | — |
| X06 | Paid CloudFront/custom WAF | F02, O05 | Approved tier/rules/logging; legitimate streaming; false positives | Pending | Pending | Todo | — |
| X07 | Protect direct API, Runtime and Gateway endpoints | X06, C01, C02 | Equivalent applicable edge protections on API and JWT-authenticated Runtime/Gateway bypass paths; none bypasses user/ownership/tool authorization | Pending | Pending | Todo | — |
| X08 | AgentCore online evaluation | O02, E04 | Bounded synthetic sampling; trace-correlated scores/cost | Pending | Pending | Todo | — |
| X09 | Read-only SQL tool | X03, E04 | Restricted role; query/result limits; deny writes/cross-user access | Pending | Pending | Todo | — |
| X10 | Graph investigation | X09 | Useful relationship query; authorization tests | Pending | Pending | Todo | — |
| X11 | Model/prompt/cache comparisons | C07, C11, E04 | Versioned quality–latency–cost measurements | Pending | Pending | Todo | — |
| X12 | Episodic-memory experiment | C05, E04 | Benefit over initial strategies; poisoning/deletion tests | Pending | Pending | Todo | — |

F05 uses `ubuntu-24.04` for general checks and `ubuntu-24.04-arm` for native ARM
builds. Preserve pinned tools, architecture-specific caches, checksums, OIDC,
protected environments, encrypted artifacts, and the required CI gate. Measure
queue/execution time separately; retire old runners only after verification and
explicit infrastructure approval.

E03 uses Bedrock bring-your-own inference responses: judge actual application
outputs, not unrelated direct-model responses. Store JSONL datasets/results in
encrypted private S3. Deterministic assertions decide authorization and side
effects; judges assess textual quality. Manually review legitimate, adverse, and
disputed samples. Report denominators, errors, repetitions, and judge disagreement.

X06 starts with a priced Pro proposal, not automatic Business enrollment. Review
its 16 KB WAF inspection limit against the current 48 KiB message limit. Any size
change must agree across WAF, API, UI, and tests. Review headers, logging, billing
cycles, subscription failure charges, and direct API coverage before enrollment.

### E07 canary journeys and 100-user load acceptance

Implement CloudWatch Synthetics browser canaries against the real playground UI,
using dedicated synthetic Cognito users and the normal public application route.
Run scheduled availability journeys and bounded full regression campaigns. Reuse
the versioned E01 cases and E02 result conventions. See the official
[CloudWatch Synthetics guidance](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Synthetics_Canaries.html)
and [multi-step browser examples](https://docs.aws.amazon.com/AmazonCloudWatch/latest/monitoring/CloudWatch_Synthetics_Canaries_Samples.html).
Canaries verify these complete user journeys:

- Sign in through the UI, query the application, receive the final approved
  response, and sign out; verify invalid or expired authentication is rejected.
- Create a conversation, send multiple related prompts, assert synthetic fact and
  preference recall, reload/reopen history, and verify deletion/reset and a second
  user's isolation. Account for bounded asynchronous extraction without treating
  an empty result as success.
- Exercise research-only, analysis-only and combined orchestration, actual SSE
  lifecycle events and UI steps, cancellation and retry behavior. Verify real
  authorized tool execution for protected mock tools, browser, code interpreter,
  RAG, SQL and graph as those dependencies are delivered; verify denied tools do
  not execute. Stubbed responses or illustrative monitor stages cannot pass.
- Submit synthetic prompt injection, multi-turn jailbreak, credential-seeking,
  malicious retrieved/tool content and cross-user access cases inside the app.
  Check explicit policy expectations, blocked-output non-disclosure and
  fail-closed service errors. Use deterministic authorization/side-effect
  evidence as well as response checks; a reassuring answer alone does not prove
  a guardrail intervention. Keep probes confined to approved synthetic targets.

Implement a separate bounded load runner alongside the canaries. Its acceptance
target is **100 distinct authenticated users concurrently active**, each with an
independent session and conversation, reaching 100 overlapping in-flight chat
requests at peak. One hundred total requests or idle signed-in sessions do not
satisfy the target. Reuse the journey scenarios through the same public APIs and
SSE path used by the UI; keep browser canaries running during the load to verify
the visible experience. Include multi-turn prompts, approved agent/tool calls and
expected safety/authorization refusals in the workload mix.

Before execution, freeze the scenario mix, think times, ramp-up, sustained and
burst periods, soak duration, timeouts, retry limits, numeric latency/error SLOs,
and a hard maximum of 100 active load users in an approved F06 manifest. Measure
achieved concurrency and request rate, p50/p95/p99 end-to-end and first-content
latencies, stream/turn completion, unexpected errors, throttling, queueing,
model/tool/memory calls, tokens and cost. Report expected policy refusals
separately from application failures. Verify no cross-user recall, lost or
duplicate turns, execution after denial/cancellation, or unsafe output under
load. Demonstrate bounded overload behavior and recovery after ramp-down;
document quota bottlenecks and unmet SLOs instead of weakening acceptance.

Correlate journey steps and load results with CloudWatch metrics, alarms,
X-Ray traces and Grafana dashboards. Deliberately fail a bounded synthetic step
to verify detection and recovery. Keep credentials in an approved secrets store;
redact tokens, headers, screenshots and artifacts, encrypt private results and
set retention/cleanup. Do not put user/request IDs in metric labels. Provision
canaries, alarms, roles and artifact storage through Terraform with the existing
runner approval flow. Price the 100-user model/tool load and scheduled canaries
under F02; apply explicit request/token/time/cost stop limits. Account creation,
deployment, cloud test execution, schedules and cleanup require the applicable
AGENTS.md approvals. This step remains Todo until implementation, actual
100-user evidence and end-to-end canary results satisfy the frozen criteria.

## Completion records and requirement audit

For **each task ID**, append a completion record here when work begins. Keep the
summary row synchronized. Use this exact structure so unfinished work stays visible:

```text
Task ID / owner:
Status / blocker / next action:
Implementation: pending | in progress | complete
Files and contracts changed:
Acceptance criteria: one checkbox per criterion from the task row
Local tests: command, result, date, tested revision, evidence
Cloud/integration tests: scenario, result, date, tested revision, evidence
Negative/security tests: scenario and evidence
Cost impact and credit eligibility: private evidence reference, no account details
Deployment / rollback / cleanup: instructions and execution evidence
Remaining work / limitations:
```

A required check that was not run remains Pending or Blocked. Record failures and
fixes; rerun affected checks after changes. A task may reach Verification when
code and local tests pass, but cannot reach Done while required deployment or
cloud acceptance is pending. Reopen affected tasks when a shared contract changes.
Keep evidence tied to the exact source revision and deployed configuration.

The final audit is itself mandatory work:

| ID | Task | Dependencies | Acceptance / required tests | Implementation | Tests | Status | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A01 | Audit every requested capability and all additional scoped ideas | F01–F06, C01–C11, O01–O07, E01–E07, X01–X12 | Every row Done; no unresolved acceptance checkbox; evidence matches final revision | Pending | Pending | Todo | — |
| A02 | Full regression and end-to-end demonstration | A01 | Required gates pass; real UI exercises orchestrator and both specialists, memory, safety switching, all tools, tracing, dashboards and evaluations; failures and rollback exercised | Pending | Pending | Todo | — |
| A03 | Final credit reconciliation and resource cleanup | A02, E05, E06 | Distinguish estimated/confirmed eligible spend; retained resources priced; approved cleanup verified; no claim of a hard billing cap | Pending | Pending | Todo | — |

Requirement coverage:

| Requirement | Required task IDs |
| --- | --- |
| Public GitHub-hosted compute | F04, F05 |
| Strands orchestrator with research and analysis specialists | C10, C02, C03, C07–C09, O02, O03, E01, A01, A02 |
| AgentCore-only conversation storage, short/long-term memory and safe deletion | C04, C05, C06, X12 |
| Bedrock LLM judge and useful $200 experiments | F02, F03, F06, E01–E06, A03 |
| Paid CloudFront and custom WAF, including direct API coverage | X06, X07 |
| Browser and interpreter, then retrieval dependencies; SQL and graph included | C02, X01, X02, X03, X09, X10 |
| AppConfig feature flags and controlled rollout | C07 |
| Bedrock Prompt Management and published per-agent prompt versions | C11, C07, C10, E02, X11, A01, A02 |
| Configurable hosted Llama Guard | C03, C07, X04, X05 |
| Tokens, delay, interventions, invocations, X-Ray, OpenTelemetry, Managed Grafana | O01–O07, C09 |
| Online evaluation and model/prompt/cache experiments | X08, X11 |
| CloudWatch Synthetics user journeys and heavy load with 100 concurrent authenticated users | E07, F06, O05–O07, A01, A02 |
| Structure, testing and complete delivery evidence | F01, C01, C08, A01, A02 |

## Budget and execution approvals

Keep actual balances, credit identifiers, and eligibility evidence outside this
public repository. Track unredeemed credits separately. The target is additional
consumption from the verified baseline, including ongoing application charges.

| Initial allocation | USD |
| --- | ---: |
| Existing infrastructure, edge charges, billing headroom | 50 |
| Model experiments | 60 |
| Judge evaluations | 50 |
| Observability including Grafana | 25 |
| AgentCore Runtime and Memory | 15 |
| Total | 200 |

These are envelopes, not verified prices. Price Grafana human and provisioning
licenses across December and January; do not assume trial eligibility. Reprice the complete scope, including orchestrator/specialist calls, browser/interpreter, retrieval, SQL/graph,
hosted safety and paid edge services, before deployment. The allocation below is
a starting envelope, not proof that all capabilities fit. Use bounded on-demand
experiments and cleanup to limit recurring costs; keep tasks blocked if the full
scope cannot fit without cash exposure. Adjust allocations after a small pilot. Adding users requires a revised estimate.

Before each paid batch verify eligible remaining credit, reserve baseline charges
and billing-delay headroom, estimate all calls/retries/telemetry/storage/cleanup,
and approve a bounded manifest. Reconcile between batches and reduce their size
near the target. Spend on useful comparisons, not idle compute. Alerts are not a
hard spending cap; prefer avoiding cash exposure over forcing the target.

Every AWS modification and CI write requires the explicit operation approval in
AGENTS.md. Infrastructure/state changes use reviewed Terraform plans on approved
GitHub runners only. Commit and push authorizations are separate. No task status
or roadmap approval substitutes for those approvals.

## Required integration tests

These checks supplement each task's acceptance criteria. Link results into the
corresponding completion records and the final A02 report.

| Area / task IDs | Positive and failure-path checks |
| --- | --- |
| Hosted runners / F05 | Full equivalent checks on hosted runners; native ARM artifact executes on target runtime; caches cannot cross incompatible architectures; untrusted PRs cannot obtain deployment credentials |
| Agent and stream / C01, C08, C09 | Authenticated round trip, typed events, disconnect/cancel, duplicate retry, malformed input, denied ownership; monitor reflects actual executed stages |
| Multi-agent orchestration / C10, C02, C03, C07–C09, O02, O03, E01 | Research-only, analysis-only and combined requests invoke the expected distinct agents; combined result includes final synthesis; schema/routing validation, original identity and ownership, role/user tool permission intersection, no execution after denial, input/output safety at handoffs, injection resistance, isolated histories, memory reset, malformed/partial results, timeout/cancellation, aggregate limits and no calls after exhaustion; trace/monitor stages reflect actual agents and each model's usage is counted once |
| Memory / C04–C06, X12 | Sole-store UI/history parity; metadata and recall separation; pagination/ordering; immutable-event updates and duplicate retries; migration interruption/resume, private integrity reconciliation and rollback; retained-history expiry; verified DynamoDB retirement; same-session and cross-session recall, restart, extraction delay, cross-user denial, poisoning resistance, delete/reset races, retry cleanup, retention; measured episodic benefit |
| Authorization and safety / C02, C03, X05 | Allow/deny matrix; no target side effect after denial; both safety providers cover input/output; malformed verdict, timeout and outage fail closed; no blocked output leaks |
| Prompt Management / C11, C07, C10, E02, X11 | Real managed prompts for all three roles; validated variants/variables, published-version pinning, denied access, missing/malformed/incompatible templates, bounded retrieval/cache outages, no client override, no model call after resolution failure, stable versions during rollout, rollback and trace/evaluation version provenance without prompt content |
| AppConfig / C07 | Schema rejection, cached/version-consistent configuration, flag combinations, gradual rollout, rollback alarm, outage behavior; flags cannot disable invariant authorization |
| Browser and code / X01, X02 | Authorized useful execution, network/redirect boundaries, malicious content, time/output limits, per-user isolation, cancellation and session cleanup |
| RAG, SQL and graph / X03, X09, X10 | Grounded answer and valid citations; corpus/row/relationship access isolation; injection resistance; read-only enforcement, bounded queries/results, timeout and unavailable backend |
| Telemetry and Grafana / O01–O07 | Trace correlation across actual boundaries, exact known token/invocation counts, latency and errors, exporter outage, no-data panels, readable trace/log links, unauthorized access denied, privacy and overhead checks |
| Evaluation / E01–E04, X08, X11 | Actual app responses joined to versioned cases, malformed/partial judge jobs, resumable campaigns, bounded sampling and retries, deterministic side-effect verdicts, manual judge review, comparable model/cache measurements |
| Canary journeys and heavy load / E07 | Real UI sign-in/query/multi-turn recall/history/reset; actual agent/tool execution and denial; synthetic malicious prompts, isolation, SSE steps, cancellation and retry; 100 distinct concurrent authenticated users with 100 overlapping in-flight requests; frozen latency/error SLOs, throughput, throttling, alarm detection/recovery, privacy, bounded spend and cleanup evidence |
| Edge security / X06, X07 | Normal chat and streaming succeed; custom rules deny malicious/oversized/rate-abusive requests; direct API, Runtime, and Gateway routes cannot bypass applicable protection; false positives and WAF logs reviewed |
| Cost and lifecycle / F02, F03, F06, E05, E06, A03 | Eligibility verified privately, bounded dry run, exhausted-budget refusal, reconcile delayed billing, approval-gated actions, rollback and cleanup verified without claiming alerts guarantee zero cash charges |

## Verification and completion

Preserve service-local tests, colocated frontend tests, shared `scripts/tests`, and
mocked Terraform tests. Run applicable local checks before authorized CI:
service checks, shared pytest/Ruff/Bandit, frontend lint/format/Vitest/typecheck/build,
Terraform format/validate/test/TFLint, Checkov, Gitleaks, Trivy, workflow lint, and
helper self-checks. Keep at least 85% coverage across each Python service's entire
application source without narrowing measurement. Mutation testing is optional.

Regression coverage includes identity spoofing, ownership, memory poisoning and
reset races, duplicate requests, interrupted streams, config outages/rollback,
safety timeouts/malformed verdicts, denial without execution, trace context leaks,
duplicate tokens, exporter outages, missing metrics, malformed judge results,
campaign resume, and exhausted budgets. Multi-agent regressions also cover
misrouting, forged handoffs, recursive delegation, cross-role privilege escalation,
specialist failure and aggregate budget exhaustion before final synthesis.

Mocked tests do not prove deployed memory extraction, tracing, access, dashboards,
or credit application. Mark cloud checks pending until approved runs provide
evidence. Close tasks only with implementation, checks, documentation,
rollout/rollback/cleanup evidence, and limitations recorded. The delivery closes only after A01–A03 pass, with the complete UI demonstration,
orchestrator and both specialists, all tool and safety-provider checks, comparative report, verified Grafana
dashboards, and a report separating estimated from confirmed credit application.

## References

- [Bedrock Prompt Management](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-management.html)
- [AgentCore memory integration](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/strands-sdk-memory.html)
- [X-Ray/OpenTelemetry migration](https://docs.aws.amazon.com/xray/latest/devguide/xray-sdk-migration.html)
- [Managed Grafana regions](https://docs.aws.amazon.com/general/latest/gr/grafana-service.html)
- [Managed Grafana pricing](https://aws.amazon.com/grafana/pricing/)
- [Bedrock judge datasets](https://docs.aws.amazon.com/bedrock/latest/userguide/model-evaluation-prompt-datasets-judge.html)
- [CloudFront plan limits](https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/flat-rate-pricing-plan.html)

## F05 implementation record

Task ID / owner: F05 / Codex
Status / blocker / next action: Verification; hosted execution requires explicit CI authorization.
Implementation: complete
Files and contracts changed: `.github/workflows/ci.yml`, `.github/workflows/terraform.yml`, `.github/actionlint.yaml`, `scripts/tests/test_workflows.py`, `docs/CI.md`. General checks use ubuntu-24.04; packaging and deployment use ubuntu-24.04-arm. Explicit setup preserves pinned tool versions, architecture-specific caches, OIDC, protected environments, encrypted artifacts, and the required CI gate. Existing same-repository PR restriction is preserved.
Acceptance criteria:
- [x] Local workflow contract tests preserve gates, credential boundaries, and ARM packaging selection.
- [ ] Equivalent gates pass on hosted runners.
- [ ] Native ARM artifacts execute on the target runtime.
- [ ] Queue and execution timing comparison is recorded.
Local tests: 2026-12-18; uncommitted implement/roadmap worktree based on 78b9d6e; `backend/lambdas/api/.venv/bin/python -m pytest scripts/tests -q`: 93 passed; shared-script Ruff lint/format and Bandit passed; `bash .github/ci/self-check.sh` passed; Actionlint 1.7.7 and Gitleaks 8.24.3 passed. API regression: `.venv/bin/python -m pytest --cov=src --cov-fail-under=85` from backend/lambdas/api: 68 passed, 99.57% coverage. Initial sandbox run could not bind the integration HTTP server; the approved rerun passed. No application source changes.
Cloud/integration tests: Pending; no workflow dispatched and no infrastructure changed.
Negative/security tests: PR workflow assertions deny OIDC, deployment secrets and credential persistence; helper checks cover failed/skipped gates, approval restrictions and encryption failures.
Cost impact and credit eligibility: Hosted entitlement and eligible cloud spend not verified; no paid operations performed.
Deployment / rollback / cleanup: Review local workflow diff, obtain separate commit/push and CI authorizations, then verify hosted suites and target artifacts before retiring any runner. Rollback restores the prior workflow versions; prior runner infrastructure is retained.
Remaining work / limitations: Hosted execution, timing comparison, target runtime verification and runner retirement approval remain pending. F05 is not Done. All other delivery tasks retain their previous status.

## Playground deployment configuration update

The sandbox now uses one protected GitHub environment, `playground`, for both plan and apply, with deployments allowed from any branch. The branch model is `main` plus short-lived `feature/<topic>` branches; PRs target main. This supersedes older dev/prod workflow instructions for the sandbox only. Legacy Terraform fixtures and existing AWS resources remain unchanged.

The original deployment failure was the missing plan encryption secret, before OIDC authentication. Playground now has a private encryption secret, deployment variables and manual approval protection with administrator bypass disabled. The externally managed deployment role trusts the sandbox's exact immutable playground subject while retaining original-repository trust. State is isolated at `playground/terraform.tfstate`; no state or infrastructure mutation has been performed. The role still has its existing AdministratorAccess policy; workflow plan sessions request read-only restrictions.

Local verification on 2026-12-18: 93 shared-script tests; Ruff lint/format and Bandit; Bash helper self-check; Actionlint 1.7.7; Gitleaks 8.24.3; deployment packaging build; Terraform 1.13.5 format, validation and mocked tests including playground isolation. Hosted planning, application runtime verification and actual apply remain pending. Docker-based scans and TFLint were not run locally. No completion status is claimed for cloud acceptance.

## Automatic read-only planning update

Planning no longer references a GitHub environment and therefore starts automatically on branch pushes. Only apply uses the protected playground environment. Repository planning variables point to a dedicated read-only role; that role trusts this repository's immutable branch subjects only, while the deployment role retains its protected environment trust. Both jobs use the new repository PLAN_BUNDLE_PASSPHRASE secret through the existing runtime encryption helper. Older environment secrets remain available to pending older runs.

Local validation on 2026-12-18: 94 shared-script tests passed, including automatic planning, apply protection, separate roles and matching encryption-secret regressions; Ruff, Bandit, Bash self-check, Actionlint and Gitleaks passed. No Terraform resource definitions or application code changed in this update. Hosted automatic-plan verification remains pending until the pushed run completes; no apply approval is issued by this change.

## C10 requirement record

Task ID / owner: C10 / Codex
Status / blocker / next action: Todo; implement the required orchestration after C01–C03, C07 and C11 foundations, then verify the integrated UI, tracing and evaluation paths.
Implementation: pending
Files and contracts changed: `docs/ROADMAP.md` and `docs/SPEC.md` require one Strands orchestrator, research and analysis specialists, validated handoffs, role/user permission intersection and aggregate limits. C08, O02, E01 and the A01/A02 delivery audit now explicitly cover multi-agent execution.
Acceptance criteria:

- [ ] Distinct orchestrator, research and analysis agents run in the same Runtime service.
- [ ] Authenticated research-only, analysis-only and combined requests exercise routing and final synthesis.
- [ ] Handoffs validate identity/ownership, schema, role allowlists, provenance and input/output safety.
- [ ] Permission denial prevents target execution; handoff injection and privilege escalation fail.
- [ ] Histories and memory preserve user/conversation isolation and deletion/reset semantics.
- [ ] Aggregate limits, timeout/cancellation and malformed/partial-failure behavior are verified.
- [ ] Activity, correlated traces and evaluation evidence reflect actual delegation without duplicate model usage.

Local tests: 2026-12-18; feature/multi-agent-requirements based on main 07e8f5f; 94 shared script tests, Bash helper self-check, Gitleaks and diff check pass. Documentation audit verifies 44 task rows, dependency references without cycles, the architecture anchor and no new broken local links. The pre-existing missing SPEC proposition.txt target remains unchanged. No multi-agent implementation tests have run.
Cloud/integration tests: Pending; this documentation change deploys no multi-agent service.
Negative/security tests: Required scenarios specified above and in the integration matrix; execution pending implementation.
Cost impact and credit eligibility: No AWS resources or paid calls added; reprice aggregate orchestrator/specialist usage under F02/F06 before approved experiments.
Deployment / rollback / cleanup: Requirements-only change; deployment approval rules remain unchanged. No infrastructure or state changes and no cloud cleanup required.
Remaining work / limitations: C10 is not implemented or Done. In-process orchestration is mandatory; separate Runtime deployments and A2A transport remain optional.


## Runtime service implementation records

Task ID / owner: F04 / Codex
Status / blocker / next action: In progress; finish region/access, ADOT, Terraform and Grafana compatibility checks before provisioning.
Implementation: in progress
Files and contracts changed: `backend/agentcore/chat/pyproject.toml`, `uv.lock`, Dockerfile. Local/CI tooling remains Python 3.14.10. The Runtime image uses the patched Wolfi Python 3.14.11 package; Strands 1.70.0, Starlette 1.10.0 and uv 0.8.17 resolve and run on ARM64. Container bases are pinned to public registry digests.
Acceptance criteria:
- [x] Python/SDK and ARM container compatibility verified locally.
- [ ] Deployed region/model access verified for the new service.
- [ ] ADOT, Terraform resources and Grafana plugins verified.
Local tests: 2026-12-18; feature/agentcore-runtime based on merged main 07e8f5f; locked container dependency installation and synthetic real-SDK invocation pass.
Cloud/integration tests: Pending; no paid model calls or new resource provisioning performed.
Negative/security tests: Installed Strands content redaction verified for message, system-instruction and tool attributes; automatic context tools disabled and absence verified by the synthetic model.
Cost impact and credit eligibility: No new AWS costs; eligibility still requires F02.
Deployment / rollback / cleanup: No infrastructure change. Image publication and Runtime provisioning require reviewed runner plans and approvals.
Remaining work / limitations: F04 is not Done; remaining compatibility checks are prerequisites for cloud deployment.

Task ID / owner: C01 / Codex
Status / blocker / next action: In progress; implement Terraform ECR/Runtime provisioning and authenticated API integration.
Implementation: in progress
Files and contracts changed: `backend/agentcore/chat/`, `scripts/build.py`, packaging regressions, and backend CI runner selection. HTTP `/ping` and `/invocations` implement bounded prompts and buffered responses. A fresh agent is created per request. Image archives are saved by inspected immutable ARM64 ID and checksummed inside the existing encrypted plan bundle. Backend container checks now use a native ARM runner.
Acceptance criteria:
- [ ] Authenticated UI round trip through deployed Runtime.
- [x] Local container health without credentials or network access.
- [ ] Deployed health and rollback exercised.
Local tests: 2026-12-18; feature/agentcore-runtime working tree based on 07e8f5f; 52 Runtime tests pass with 100% full-source coverage; 100 shared tooling tests pass; Ruff, Bandit, Bash self-check, Actionlint and Gitleaks pass. Pinned ARM image build succeeds; non-root/read-only/no-network container verifies health, invalid input and fail-closed invocation. Final verification evidence is recorded below.
Cloud/integration tests: Pending; existing API generation path remains unchanged and new service is not yet deployed.
Negative/security tests: Reject actor/model/tools/messages overrides, oversized or malformed UTF-8 input, malformed/interrupted/oversized model replies; create agents without automatic context tools or tool-directory loading. Real Strands loop test proves request histories are isolated and content is not printed. Packaging rejects non-ARM images and mutable image references; approved bundle round-trip preserves exact image archive.
Cost impact and credit eligibility: Local synthetic tests only; no new paid AWS resources or invocations.
Deployment / rollback / cleanup: Provision ECR/Runtime through Terraform on protected approved runners, then publish the exact reviewed image and wire API ownership checks. Preserve previous image digest and API configuration for rollback. No AWS cleanup required by this code change.
Remaining work / limitations: No IAM inbound Runtime provisioning or authenticated API adapter yet. No persistent memory. Full streaming/idempotency/cancellation remains C08. C01 is not Done.

Task ID / owner: C03 / Codex
Status / blocker / next action: Verification; run deployed input/output checks after approved C01 provisioning and integration.
Implementation: complete
Files and contracts changed: `backend/agentcore/chat/src/safety.py`, HTTP invocation ordering and synthetic safety regressions. Shared decision contract is allowed/blocked/service_error. Deployment selects a published Bedrock guardrail; input checks precede agent creation and output checks precede all answer disclosure.
Acceptance criteria:
- [x] Input blocks prevent generation.
- [x] Output blocks prevent disclosure.
- [x] Missing configuration, malformed verdicts and outages fail closed.
- [ ] Deployed behavior verified through the authenticated application.
Local tests: 2026-12-18; 52 Runtime tests including both passage sources, blocked/error outcomes, missing/empty configuration, unpublished versions and timeout errors; 100% coverage across all service source.
Cloud/integration tests: Pending; no model or guardrail API calls made.
Negative/security tests: Error responses contain no provider exception details or unchecked passages. Safety service errors remain distinct from policy blocks. Missing guardrail never enables unprotected generation.
Cost impact and credit eligibility: Real guardrail and model usage must be priced and approved under F02/F06; none incurred locally.
Deployment / rollback / cleanup: Keep the existing application path until approved Runtime deployment and end-to-end verification. Rollback restores its prior API configuration.
Remaining work / limitations: Hosted Llama Guard switching remains X05. Cloud acceptance and the complete delivery remain open.


### Final local verification for the Runtime feature

2026-12-18, feature/agentcore-runtime working tree based on 07e8f5f:

- 52 Runtime tests pass with 100% full-source line coverage, including real Strands orchestration with a synthetic model stream; 100 shared script tests pass.
- Ruff lint/format, Bandit, Bash helper self-check, Actionlint 1.7.7 and Gitleaks 8.24.3 pass.
- Complete deployment build succeeds and archives the exact inspected ARM image. The final non-root, read-only, no-network container passes health, fail-closed HTTP invocation and synthetic Strands orchestration on Python 3.14.11.
- Trivy 0.76.2 dependency and image scans pass with zero findings. Initial Debian and Alpine image scans failed; the final pinned Wolfi base and patched Python package resolve those findings. No ignore rules or severity reductions were added.
- Checkov 3.2.524 Dockerfile scan passes 65 checks with zero failures or skips; this scan is now part of the required infrastructure scan job.
- Terraform 1.13.5 format, backend-disabled initialization, validation and all three mocked tests pass. No Terraform resource definitions changed and no remote state operation was performed.
- Hosted checks for this feature, real AWS Runtime/guardrail behavior and the authenticated UI round trip remain pending. Optional mutation testing was not run locally. F04/C01 remain In progress; C03 remains Verification and the complete delivery remains incomplete.


## Runtime mutation regression follow-up

On 2026-12-18, PR #3's mutation report completed but found 22 surviving mutations in the Runtime service. Tests did not distinguish valid bodies at the size boundary from oversized JSON, verify immediate abort of an overflowing chunked body, check error-response security headers, assert both model timeouts, exercise every accepted completion reason, or accept replies at the exact UTF-8 limit.

The follow-up adds these regressions without changing application code, mutation configuration, exclusions or equivalence rules. Runtime tests now pass 63 cases with 100% full-source line coverage. `mutmut run --max-children 2` detects all 253 mutations with zero survivors, timeouts or untested mutations; the same `scripts.services.mutation` wrapper used by CI reports no unexpected results. The 100 shared tests, Ruff lint/format, Bandit, Bash helper self-check, Gitleaks and diff check pass. An initial shared-test attempt used the restored host's system Python 3.9; rerunning with the pinned Python 3.14.10 environment passes. Hosted verification of this follow-up remains pending.

The runner plan in deployment run 50273024899 reported "No changes. Your infrastructure matches the configuration." This was expected for the current PR: it changes no Terraform definitions, and no resource under `infra/` references the packaged AgentCore image. Packaging an image does not provision ECR, an AgentCore Runtime or endpoint, execution/invocation permissions, guardrail resources, or API integration. These C01/C03 deployment steps remain unfinished; this plan is not evidence that the new service is deployed. No infrastructure or state changes are made by this test fix.


## C01 Runtime deployment and API integration

Task ID / owner: C01 / Codex
Status / next action: In progress; review the feature's runner plan and approve deployment separately, then verify the real authenticated UI and rollback.

The implementation now manages ECR, image/safety encryption, a published Bedrock Guardrail, a Cognito JWT-authenticated AgentCore Runtime, encrypted default/live logs and a version-pinned live endpoint. Terraform apply publishes the exact plan-bundled ARM64 archive before creating/updating Runtime. Its immutable image-ID tag is verified against the registry manifest's configuration digest. Planning remains read-only. No bootstrap apply, targeted apply, external image push or rebuild-on-apply is required.

The API invokes the configured live endpoint with a fresh server-created session, validates the bounded JSON response, and emits only safety-checked answer text. Lambda no longer receives direct model permissions; those move to Runtime. Cognito validation occurs at both API Gateway and Runtime. At this C01 revision the original ID token was forwarded only as an HTTPS Bearer credential; it was not sent to the container or model input. C02 below adds controlled header propagation to Gateway. No caller-supplied identity, session, model or permission field is forwarded. Existing DynamoDB archive behavior is preserved. Persistent memory and conversation/session ownership binding are not enabled by this change and remain required under C04/C08.

Local evidence (2026-12-18): real frontend/Lambda/ARM64 container packaging passes; API coverage and mutation checks, publisher security regressions, offline Terraform assertions and static checks are recorded in the accompanying PR description. These tests use synthetic data and mocked AWS; they do not prove cloud IAM, Guardrail availability, Runtime startup or UI behavior. No infrastructure/state mutation or paid invocation was performed locally.

Rollout/rollback and cleanup: see the [Runtime deployment instructions](../backend/agentcore/chat/README.md#approved-deployment). The first migration can briefly interrupt chat while model permissions transfer. Images and published Guardrail versions remain available for rollback and need approved cleanup. Slow invocations fail the bounded API wait; full lifecycle streaming, cancellation and idempotency remain C08. C01/C03 cloud checks and all C10 architecture requirements remain open. The delivery is incomplete.

Initial local checks before the Cognito follow-up: 123 shared-script tests passed; 82 API tests passed with 99.57% full-source coverage. API mutation reporting reviewed 871 mutations: 869 detected, two unchanged, previously documented equivalents, zero unexpected results. Ruff lint/format, Bandit, Actionlint 1.7.7, TFLint 0.66.0, Terraform 1.13.5 format/validation and all three offline mock-provider tests pass. Checkov 3.2.524 reports 238 passed, zero failed and one existing exception; Trivy 0.76.2 reports no API dependency or saved Runtime image vulnerabilities. Gitleaks and Bash helper checks pass. The final complete deployment build succeeds. No remote CI run was dispatched, rerun or approved.


## C01 Cognito Runtime authorization follow-up

Runtime inbound authentication changes from IAM SigV4 to the native Cognito JWT
authorizer. Terraform pins the user-pool discovery URL, web-client audience and
`token_use == id`; the existing frontend already uses ID tokens. Lambda forwards
the original API credential over direct HTTPS without redirects, retries or IAM
fallback, and sends no token or caller-supplied identity into model input. The
obsolete Lambda IAM invocation grant is removed. API claims remain required.

Local regressions cover credential normalization and ambiguity, header injection,
size limits, HTTPS endpoint/session construction, token forwarding, HTTP denial,
redirect refusal, bounded reads/timeouts, sanitized failures and cleanup. Offline
Terraform tests verify the issuer/audience/token-use configuration. Real valid,
expired, forged, wrong-pool/audience/token-use and IAM-only invocation tests remain
pending until a reviewed runner deployment and explicit cloud-test authorization.
No infrastructure apply or paid invocation is performed by this implementation.

A valid token can invoke the public Runtime directly. C02 below adds the synthetic
tool permissions; C04/C08 ownership checks, X07 equivalent endpoint protection, and retiring
old Runtime endpoints/versions remain required; authentication alone does not
satisfy them. See the [Runtime authorization instructions](../backend/agentcore/chat/README.md#cognito-authorization-boundary)
for rollout and pending verification. The delivery remains incomplete.


Cognito follow-up evidence (2026-12-18, implementation commit `8df57e6`): 120
shared-script tests and 123 API tests pass; API full-source coverage is 99.61%.
Mutation reporting detects 958 of 960 mutations, with only the two previously
reviewed equivalents in unchanged helpers. Ruff, Bandit, Gitleaks, Actionlint,
Bash helper checks, full artifact packaging, Terraform format/validation, three
offline tests and TFLint pass. Checkov reports 228 passed, zero failed and one
existing exception; the API dependency scan has no vulnerabilities.
[Hosted CI](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/50303115285)
passes. Native cloud authorization checks and deployment approval remain pending.


## C02 protected synthetic tools

Task ID / owner: C02 / Codex
Status / blocker / next action: Verification; PR #6 is merged and runner apply 50773017683 succeeded on 2026-12-21. Gateway reports READY with CUSTOM_JWT and ENFORCE. Exercise the permission matrix with separately approved synthetic identities; deployment success alone is not acceptance evidence.
Implementation: complete
Files and contracts changed: `infra/tools.tf`, `infra/policies/`, `infra/lambda.tf`, `infra/agentcore.tf`, `backend/lambdas/mock/`, `backend/agentcore/chat/src/protected_tools.py`, Runtime HTTP handler and API error adapter. AgentCore Gateway authorizes the same Cognito ID token, with Cedar in ENFORCE mode from creation. Three scoped permit rules implement the two profile/document combinations and evaluator catalogue access. Missing, unknown and multiple group memberships deny access. The Gateway role can invoke only its signed mock target and evaluate its policy engine. Runtime and API roles cannot invoke the target directly. The original credential stays in the per-invocation HTTP/MCP adapter; both the model tool schemas and invocation payload exclude it. The current agent can make at most two sequential tool calls and three model calls, with safety checks on retrieved content and a bounded agent invocation. Denials abort further tool calls and generation.
Acceptance criteria:
- [x] Define the specified permission matrix and the two synthetic tool contracts.
- [x] Validate arguments and reject unknown tools at execution.
- [x] Verify denied/malformed Gateway responses stop further Runtime tool and model calls in local tests.
- [ ] Verify actual Cognito profiles and native Gateway/Cedar decisions, including absence of target invocation for each denial.
Local tests: 2026-12-21; 122 Runtime tests (99.51% coverage), 128 API tests (99.63%), 13 mock tests (100%), 123 shared tests and 8 Cedar evaluator tests pass. Terraform validates and three mock-provider plans pass; Checkov Terraform reports 268 passed, zero failed, one existing skipped check. Full artifact build, Ruff, Bandit, TFLint, Actionlint, Trivy dependency/image scans and Bash helper checks pass. Checkov Dockerfile reports 65 passed and zero failed. Mutation reporting detects 666 of 667 Runtime mutations, 992 of 994 API mutations and all 54 mock mutations; the three surviving mutations are reviewed equivalents (two existing API helpers and falsey `ensure_ascii` values in the Unicode encoder).
Cloud/integration tests: Pending; use the [Runtime tool verification guide](../backend/agentcore/chat/README.md#protected-synthetic-tools). The approved 2026-12-21 apply created the tools key and policy engine but Gateway creation failed because the assumed Gateway role could not generate a data key under the forward-access-only condition. The corrective Terraform policy scopes direct KMS access to the tools key and restricts grant operations and constraint type. The next approved apply updated the role successfully, but Gateway creation started less than a second after the IAM modification and failed again. The live role now passes scoped data-key authorization simulation. Terraform adds a bounded 90-second propagation wait when the Gateway role or policy changes, because the pinned AWS provider does not retry the Gateway encryption error. The Time provider is pinned and checksum-locked for local and runner platforms. Three offline Terraform plans, TFLint and Checkov pass on the final revision; the subsequent approved [apply succeeded](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/50773017683). Read-only inspection confirmed Gateway READY, CUSTOM_JWT and attached ENFORCE policy engine. Profile matrix, target non-invocation and UI acceptance remain pending.
Negative/security tests: Denied tool call, missing and malformed credentials, wrong endpoint, invalid argument and substituted response, service/safety failure, bounds and SDK-level no-follow-up model call verified locally. The actual Cedar evaluator checks the deployed templates in CI, including missing and ambiguous group claims.
Cost impact and credit eligibility: Additional Gateway/Policy, Lambda and KMS resources and per-use costs require F02 review before approved cloud tests; no new charges initiated by local tests.
Deployment / rollback / cleanup: Deploy through the existing reviewed runner plan. Assign exactly one synthetic profile per test user through separately approved account administration; no users assigned by Terraform. Verify the policy engine is ENFORCE and all three permit policies are active before testing. Roll back to the prior reviewed Runtime artifact and configuration if necessary; keep or remove Gateway resources only through reviewed Terraform.
Remaining work / limitations: C02 cloud evidence pending. C10 introduces distinct orchestrator and specialists with their role tool allowlists; the existing single agent currently hosts the bounded research tools. C04/C08 ownership, C07 capability configuration, C11 managed prompts, and X07 direct endpoint protection remain open. No user-owned or external data is accessed by these tools.


## C04 owned short-term recall

Task ID / owner: C04 / Codex
Scope note: This record describes the implemented interim DynamoDB/AgentCore design. C06 supersedes its storage architecture and is mandatory before final delivery; these local results do not prove sole-store replacement.
Status / blocker / next action: Verification; local implementation proceeds independently of C02 cloud acceptance following the requested continuation. Review the PR, then obtain approval for runner deployment and paid live recall tests.
Implementation: UI passes its archived conversation UUID. API checks a consistent read in the authenticated user partition before forwarding it outside the prompt. Runtime repeats ownership validation using the subject from the original JWT validated by its native authorizer; body-supplied actor overrides remain rejected. Stateless callers may omit the conversation ID. Each Runtime invocation retains a fresh sandbox ID; the AgentCore **Memory** session uses the conversation UUID.

The supported AgentCore Strands session manager persists safety-approved user/assistant pairs with batch_size=2. Hooks are deliberately not attached to the generating agent: persistence occurs only after final output safety succeeds. Recall uses the manager's client/converter directly because its list_messages method converts service failures into empty history. Read failures stop inference. Restored roles and text blocks are validated, capped at 100 events and 200 KiB, and checked by input safety before generation. No model or tool state is restored. SDK content/identity-bearing loggers are disabled; the HTTP boundary returns sanitized errors.

A server-created immutable per-conversation generation is initialized on archive save. The memory actor derives from the authenticated subject plus that generation. Deleting the archive revokes subsequent retrieval, and recreating its UUID receives a fresh generation. C06 still owns physical deletion, retryable cleanup and authenticated user-wide forget-all. C05 will add user-level extraction strategies and cross-conversation recall; C04 shares no recall across conversations. Existing archive turns are never backfilled.

Infrastructure: seven-day raw-event retention and customer-managed encryption, scoped Runtime ListEvents/CreateEvent permissions and read-only archive access; the API gains GetItem permission. Dedicated plan-role permissions remain managed directly in AWS IAM. No remote IAM changes or infrastructure operations were performed for C04.
Acceptance criteria:
- [x] Wire conversation scope from authenticated UI through API and Runtime.
- [x] Verify recall across fresh SDK session managers and fail-closed read/write errors locally.
- [x] Verify user/conversation isolation, recreated-generation isolation, byte/event bounds and safety ordering locally.
- [ ] Verify approved playground deployment, two-turn recall across Runtime replacement and cross-user denial on AWS.
Limitations: calls are sequential within an invocation; cross-request concurrency, idempotency and cancellation remain C08. A timeout after a committed memory write may require C08 deduplication. Reaching the history cap fails closed; C05 summary strategies will address longer histories. Retention expiry is managed asynchronously by AWS. Rollback must restore the prior image, API/UI contracts and IAM configuration through a reviewed runner plan; leave stored memory intact unless cleanup is explicitly approved.
Local checks: 162 Runtime tests (99.65% coverage), 135 API tests (99.65%), 13 mock tests (100%), 123 shared tests and 34 frontend tests pass. Ruff, Bandit, frontend lint/format/typecheck/build, full backend checks and ARM64 build pass. Terraform validates and three offline plans pass; Checkov reports 268 Terraform passes, zero failures and one existing skip, plus 65 Dockerfile passes. Trivy dependency/image scans and Gitleaks are clean. Mutation reporting leaves six reviewed Runtime equivalents (including the existing Unicode encoder survivor) and two existing API equivalents; no meaningful survivor remains. TFLint passes. Live cloud evidence remains pending approval.


## C06 final AgentCore memory implementation

Task ID / owner: C06 / Codex
Status / blocker / next action: Todo; complete C05, verify the deployed region and SDK/service capabilities under F04, then finalize AgentCore memory with deletion/reset and the full DynamoDB replacement. C08 final acceptance requires the completed storage cutover.
Implementation: pending
Files and contracts to change: UI history and streaming callers; authenticated API history handlers and Runtime ownership/recall adapters; shared identity/generation contracts; Terraform storage, IAM, encryption and environment configuration; service/SDK fixtures and migration tooling. Remove DynamoDB-specific helpers, dependencies where otherwise unused, configuration, IAM access, tests and Terraform resources as each consumer migrates; retain equivalent functional/security tests against AgentCore.
Acceptance criteria:

- [ ] Delete a conversation's source events and session summaries, revoke subsequent retrieval and prevent deleted UUIDs from resurrecting old memory. Keep cross-session preferences subject to the separate authenticated user-wide forget-all action.
- [ ] Store the active user memory generation in AgentCore. Forget-all rotates it before asynchronous deletion so old recall is immediately revoked. Retry failed cleanup, report incomplete deletion, and prevent delayed extraction or retries from repopulating the active generation.
- [ ] Verify deletion/reset races, extraction delays, outages and cleanup retries against C05's facts, preferences and summaries; preserve user and conversation isolation throughout migration and rollback.
- [ ] Verify supported AgentCore APIs and limits for session discovery, metadata, event storage, immutable-event updates, pagination, deletion and retention in the playground region. Prove a working mapping for all archive operations before cutover; do not assume the Strands recall manager alone implements an archive API.
- [ ] Store server-owned conversation identity, ownership, title, lifecycle and generation metadata in AgentCore Memory. Reject caller/model ownership overrides, cross-user access and obsolete generations at API and direct Runtime boundaries without querying DynamoDB.
- [ ] Preserve authenticated UI listing, creation, rename, ordered full-turn retrieval, pending/failed/completed state and deletion across Runtime/API replacements. Handle pagination, concurrent updates, duplicate writes and interrupted streams without losing or resurrecting turns. Preserve the existing public UI/API behavior or version a necessary contract change with its callers.
- [ ] Keep archive-only records and agent context distinct within AgentCore. Verify failed/pending turns and unapproved imported text never enter model recall or long-term extraction; recheck recalled content for safety. Metadata cannot become model instructions or authorization.
- [ ] Define and display history retention/expiry semantics, configure AgentCore retention to preserve the agreed full history, and test expiry separately from deletion. Demonstrate the chosen policy preserves retained source data; a summary alone does not satisfy history parity.
- [ ] Implement a bounded, authenticated, resumable and idempotent migration of existing DynamoDB records. After explicit operational approval, reconcile every retained conversation/turn, title, state, identifier, ordering and C05 long-term record against its source privately; test interruption, malformed records, limits, retries and rollback. Never silently omit data or log its content in public reports.
- [ ] Cut all UI/API/Runtime reads and writes over to AgentCore, verify ownership and recall while DynamoDB access is disabled, and complete an approved rollback window. Preserve a privately controlled recovery copy only for the agreed migration/rollback period; document costs and cleanup deadline.
- [ ] After reconciliation and rollback review, remove the DynamoDB table and archive-only encryption resources through an explicitly approved runner Terraform plan. Remove every remaining DynamoDB runtime dependency, permission and configuration reference. Verify AgentCore-only operation and the approved cleanup; a dormant table or permanent dual-write/fallback path does not satisfy completion. Retain encryption resources still used by AgentCore.

Local tests: pending; exercise API/SDK parity, ownership, state transitions, metadata/context separation, expiry, races, migration and rollback without AWS calls. Run the existing applicable gates and mutation reporting before pushing implementation.
Cloud/integration tests: pending; real authenticated UI parity, Runtime replacement, cross-user/direct-endpoint denial, approved migration reconciliation, rollback and successful operation after DynamoDB retirement.
Negative/security tests: pending; include forged ownership/generation, metadata injection, recalled-content poisoning, archive-only extraction, missing/duplicate/out-of-order events, service failures, partial migration, user-wide forget-all, delayed extraction and conversation deletion/generation races. All storage failures must remain visible and fail closed at authorization/recall boundaries.
Cost impact and credit eligibility: reprice AgentCore archive/event access, retained history, extraction controls and temporary recovery storage under F02 before approved migration; record the removed DynamoDB costs after retirement.
Deployment / rollback / cleanup: staged code and Terraform changes with explicit approvals for every AWS modification, data migration and CI write under AGENTS.md. Cutover and retirement are separate approval steps. Review the runner-generated plan before destructive retirement. Do not remove the DynamoDB table, key or recovery copy while any consumer or approved rollback still requires it.
Remaining work / limitations: all implementation and acceptance evidence pending. This roadmap update changes the target architecture only; C04/PR #7 currently still uses DynamoDB. C05 provides long-term strategies before this finalization; C06 must preserve their recall and deletion semantics during cutover while completing user-wide revocation and physical cleanup. C08 completes the common retry/cancellation contracts. Any unsupported archive operation or unsafe retention/migration mapping blocks C06 rather than silently reintroducing a second conversation database.


## C05 implementation record

Task ID / owner: C05 / Codex
Status / blocker / next action: Verification; review the runner-generated plan, obtain explicit apply approval, then verify extraction and authenticated recall in the playground. C04 cloud acceptance remains pending.
Implementation: complete locally; not deployed
Files and contracts changed: Runtime memory adapter and safety boundary; API archive-save transaction and service tests; Terraform memory, strategies, scoped IAM and environment configuration; Runtime guide and SPEC. The archive transaction initializes an immutable user-level MEMORY#PROFILE generation, separate from the per-conversation generation. Both remain server-owned and are omitted from UI history.

Only input/output-approved prompt/reply pairs enter a second encrypted AgentCore resource. Its built-in SEMANTIC and USER_PREFERENCE strategies use user-generation namespaces; SUMMARIZATION includes the required sessionId and uses the conversation generation as its source session. This preserves existing C04 short-term actors/events while enabling facts/preferences across owned conversations. Summaries are retrieved only for the current conversation generation. Existing archives and C04 events are not backfilled.

Before inference, Runtime performs three exact-namespace/strategy searches using the first 10,000 prompt characters, the service query limit. Each returns at most three records; unexpected pagination, strategy/namespace mismatch, malformed content or more than 32 KiB of serialized UTF-8 data fails closed. Recalled records are labelled untrusted user data and pass input safety together with short-term history. Native SDK client calls preserve provider failures that the SDK convenience retrieval helper otherwise hides as empty lists. Missing records mean extraction may still be pending or no relevant records exist; they never prove extraction completion. No source text, actor identifiers or provider exceptions are logged.

Acceptance criteria:

- [x] Provision all three built-in strategies and encrypted source storage through Terraform.
- [x] Persist approved exchanges only; retain independent short-term history and user-level extraction scopes.
- [x] Verify user-generation isolation, cross-conversation facts/preferences and session-summary scope locally.
- [x] Verify bounds, malformed/foreign records, asynchronous empty results, provider failures and safety blocking locally.
- [ ] Verify actual extraction of a synthetic fact, preference and summary, then recall across fresh Runtime sessions and a second owned conversation.
- [ ] Verify real cross-user/direct-endpoint denial, blocked-exchange absence, sanitized failures and content-free logs after approved deployment.

Local tests: 178 Runtime tests, 99.68% coverage; 135 API tests, 99.65%; 13 mock tests, 100%; 123 shared tests. Ruff, Bandit, compilation, Trivy dependency/ARM image scans, Terraform validation/three mocked plans, TFLint and Checkov pass. Mutation reporting passes with no unexpected survivors; the seven Runtime and two API survivors are reviewed equivalent mutations. Meaningful initial survivors received regression coverage. No new dependency. Terraform MCP was unavailable; pinned provider documentation and Strands MCP guidance were checked against the installed SDK.
Cloud/integration tests: pending; local SDK/client fixtures do not prove AWS extraction or response quality. Use the Runtime guide's bounded synthetic verification steps after apply approval.
Cost impact and credit eligibility: one additional encrypted Memory resource, three extraction/consolidation strategies, three retrieval calls and one additional event write per approved conversational request; one extra consistent archive read and one profile update within the existing save transaction. Raw extraction events expire after seven days; this does not expire extracted long-term records. Verify eligibility and actual prices under F02 before paid experiments.
Deployment / rollback / cleanup: merge and apply require explicit manual approval. Review the plan before apply. Code/config rollback preserves existing C04 storage and the long-term resource; do not destroy extracted records as an automatic rollback action. A partial write may leave an approved pair in one resource even when the response is withheld; C08 must address cross-service retries/idempotency. C06 supplies user-wide generation rotation, deletion/retry cleanup and the complete DynamoDB replacement; C05 introduces no user reset endpoint and does not claim complete deletion. Concurrent reset/write races remain C06/C08 acceptance.
Remaining work / limitations: extraction is asynchronous and service-managed; no completion status is exposed in the current UI. C05 is not Done until cloud evidence exists. Long-term record retention/physical cleanup, migration and sole-store archive parity remain in the existing C06 task. No new roadmap task is added.
