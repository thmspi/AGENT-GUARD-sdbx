# GenAI monitoring

The chat Runtime emits OpenTelemetry records (see the
[Runtime guide](../backend/agentcore/chat/README.md#genai-observability)). One Amazon
Managed Grafana workspace in Ireland (`eu-west-1`) reads them from CloudWatch Logs in
Paris and shows the dashboard **Agent Guard GenAI monitoring**.

## Turn it on

The workspace is off until an administrator is named, so merging this change creates
nothing by itself.

1. Find the administrator's IAM Identity Center user ID:
   `aws identitystore list-users --identity-store-id <store> --region <identity-center-region>`.
2. Set the repository variable `GRAFANA_ADMIN_USER_ID` to that ID (a CI write that needs
   explicit approval). Leave it empty to keep Grafana off.
3. Review the runner plan, then approve the apply. The apply creates the workspace, a
   read-only data-source role, a service account and a one-hour token, then publishes the
   data sources and the dashboard with `scripts/publish_grafana.py`. Publication runs only
   on a GitHub Actions runner and is repeated whenever the dashboard changes.
4. Sign in at the workspace URL (Terraform output `aws_grafana_workspace.monitoring`
   `endpoint`) with IAM Identity Center.

The planning role's `ReadOnlyAccess` does not cover the service account and token
reads. Grant it `grafana:ListWorkspaceServiceAccounts` and
`grafana:ListWorkspaceServiceAccountTokens` on the workspace, in AWS with explicit
approval, before the second plan. The apply role needs Grafana, IAM and Identity
Center write access; `AdministratorAccess` covers it.

## What the dashboard shows

| Signal | Panel |
| --- | --- |
| Session cost, tokens | Estimated cost, Cost and tokens, Sessions: cost and duration |
| Answer delay | Answer delay (ms), p50 and p95 of successful requests |
| Session duration | Sessions: cost and duration (first to last request) |
| Tool calls, count, delay, timeouts | Tool calls by outcome, Tool delay (ms), Tool calls per request |
| Request timeouts | Request timeouts |
| Guardrail and pre/post processing triggers | Guardrail checks by phase and stage, Guardrail blocks and failures |
| Security alerts | Security alerts, with links to the prompt and the trace |

Pre-processing is an INPUT guardrail check (prompt, recalled memory, tool results);
post-processing is an OUTPUT check (reply, specialist handoffs).

Selecting an alert row offers **Show prompt and flagged content**, which fills the
*Alert ID* variable and fills the last panel from the restricted alert log group, and
**Open trace**, which opens the trace in X-Ray. The alert ID also works in CloudWatch
Logs Insights on the alert log group.

## Access and privacy

- Grafana's role can read the Runtime log groups, the alert log group, `aws/spans`,
  CloudWatch metrics and X-Ray. It cannot write.
- Alert content includes user prompts. Grafana viewers can see the alert-content panel,
  so add viewers only if they may read prompts.
- The CloudWatch data source reads Paris from Ireland. IAM Identity Center is in a
  different Region from the workspace, which AWS allows with a cross-Region warning.

## Not verified yet

The Logs Insights field names assume CloudWatch stores the OTLP log records with
`body`, `attributes.*` and `traceId` fields. Confirm this with the first records after
deployment. The X-Ray trace link assumes the X-Ray data source UID `agent-guard-xray`.
CloudWatch Transaction Search must be enabled for spans.
