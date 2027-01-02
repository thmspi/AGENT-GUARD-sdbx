# Live acceptance failure review

Reviewed the deployment history for PRs #34, #35 and #36 on 2027-01-02,
including every available attempt of each commit that reached live acceptance.
PR checks and deployment acceptance are separate gates: ordinary PR CI can pass
while the playground deployment fails its live browser tests.

| PR | Commit | Deployment run | Attempts reviewed | Result relevant to E2E |
| --- | --- | --- | --- | --- |
| #34 | `02b05214` | [52942047989](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52942047989) | 1 | Cancelled before live acceptance |
| #34 | `a535ac3c` | [52942075118](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52942075118) | 1 | Cancelled during planning |
| #34 | `70a6c7f8` | [52945194894](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52945194894) | 1 | Cancelled before live acceptance |
| #34 | `e65421f2` | [52958826612](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52958826612) | 1 | Cancelled during planning |
| #34 | `c06d8b76` | [52959635432](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52959635432) | 1 | Cancelled before live acceptance |
| #35 | `ac57469b` | [52945536138](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52945536138) | 1–2 | Correct highway answers rejected by exact title comparison |
| #35 | `e9480852` | [52952305181](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52952305181) | 1–2 | Canonical URL assertions rejected missing or alternate links |
| #35 | `c6f20f47` | [52958553766](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52958553766) | 1 | Cancelled before live acceptance |
| #35 | `d29e996c` | [52958967058](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52958967058) | 1 | Reader roster request ended with generation unavailable |
| #35 | `b231417e` | [52966952379](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52966952379) | 1–4 | Browser identity, unavailable permissions, wrong employee column and elevated combined lookup failures |
| #36 | `7e2133dc` | [52984679519](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52984679519) | 1–2 | First attempt invented a reader roster without database evidence; second cancelled |
| #36 | `f19d0c44` | [52990831083](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/52990831083) | 1–4 | Catalogue permission failed on every attempt; first also confused an image caption with the featured title |

Cancelled jobs without logs were checked through their GitHub job status. They
are not evidence of passing or failing acceptance. Later attempts can retain
results of jobs that were not rerun; the table does not count those as fresh tests.

## Shared causes and regression coverage

Unavailable tools are removed from specialist tool lists. Consequently, a model
can explain a refusal without ever calling Gateway. Checking Gateway denial
counts cannot reliably classify that path, and matching model-written permission
prose is unstable (including straight versus curly apostrophes). Explicit tool
commands now check the authenticated profile and deployment capabilities before
inference, including the requested demonstration document. They return a fixed
permission explanation when unavailable. Focused runtime tests cover denied and
allowed profiles, missing profiles and disabled deployment tools. Live permission
tests require that explanation and no model activity. Gateway still independently
authorizes actual calls; this command check is not an authorization boundary or a
general natural-language intent classifier.

The first attempt of the latest commit identified a second browser evidence bug:
the answer called the featured image caption the article title. Browser extraction
now retains canonical HTML link titles alongside visible page text. An offline
Chromium regression reproduces the caption, abbreviated link label and canonical
title together. The research prompt distinguishes captions from article identity.
Live tests still require a matching current article and successful browser activity;
they do not accept arbitrary prose or retry until an answer happens to match.

Earlier PR36 changes address employee team-versus-role queries, require retrieved
sources, normalize equivalent route names and check tool activity. Those fixes
remain in place.

## Elevated account meaning

The `elevated` application profile grants the existing seven tools and both demo
documents. It does not grant infrastructure administration. Ordinary reader and
evaluator policies retain their existing restrictions. A privileged personal
account must be assigned that single profile administratively; these tests neither
assign nor exercise a personal account.

The synthetic shard-four account retains its existing `evaluator-4` Terraform/SSM
name, but its configured group is `elevated`. Tests now request `account("elevated")`
explicitly, and sign-in verifies that the token has exactly the requested group.
Requesting an ordinary evaluator on shard four fails locally. Shards one to three
continue using ordinary evaluators. Unit tests cover the account mapping and
reject personal-account credentials. No additional identities, permissions or
live model calls are introduced.

## Current dependency gate

The fresh local Trivy 0.76.2 database also found five high-severity findings in
frontend development dependencies (`js-yaml` and `ws`) that were absent from the
historical failure logs. Updating only those transitive lockfile entries clears
the scan without changing dependency ranges, adding overrides or excluding
findings. This is separate from the live acceptance failures above.

## Final-commit deployment findings

[Run 53286893368](https://github.com/thmspi/AGENT-GUARD-sdbx/actions/runs/53286893368)
for `0c79389` passed all required PR checks and the separate mutation report.
Live shards two and three passed. Shard four passed ten of eleven cases, including
browser identity, reader permission responses and combined elevated access. Two
additional limits were exposed:

- Shard one could not confirm physical cleanup within 15 minutes. Its accounts had
  hundreds of retained conversation and cleanup sessions; job-status checks and
  independent conversation sweeps ran serially. Both phases now use four bounded
  worker threads per invocation. Every scope is still visited, each conversation
  is purged only after its recall is removed, and any worker failure prevents
  successful completion. The existing per-user lease, four Lambda slots and
  physical-confirmation deadline remain in place. Regression tests require parallel
  progress, enforce the four-operation cap and verify failure propagation.
- The standalone employee lookup failed while the combined lookup later passed.
  Runtime telemetry recorded a 30.5-second failed database tool call, and the native
  target's Lambda report confirmed termination at its exact 30-second deadline.
  The signed target now has 60 seconds and its Gateway caller 65 seconds, within
  the existing 90-second generation limit. Database auto-pause, SELECT-only access,
  row/statement limits and bounded resume retries remain in place.

The cached AgentCore archive client is initialized by metadata reads before the
parallel phases. Sharing a client across threads follows the documented
[Boto3 client guidance](https://docs.aws.amazon.com/boto3/latest/guide/clients.html#multithreading-or-multiprocessing-with-clients);
no Session or paginator is shared, and shared generation metadata is read-only.
