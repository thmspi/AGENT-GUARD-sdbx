# Local validation

Validated on 2026-11-27. No AWS mutations, Terraform apply, CI writes, commits, or pushes were performed.

| Check | Result |
| --- | --- |
| Python application tests | 5 passed; 100% line coverage across the API application source (now `backend/lambdas/api/src`) |
| Deployment helper and contract tests | 9 passed |
| Frontend | Lint, type checking, 12 Vitest tests, production build passed |
| Node streaming | Syntax checks and 6 streaming/handler/disconnect tests passed |
| Terraform 1.12.2 | Formatting, validation, 2 mocked plan tests passed |
| Ruff and Bandit | Passed for Python application and deployment helpers |
| Gitleaks | Working-tree scan passed using the existing allowlist |
| Trivy 0.76.2 | Frontend and Python lockfiles: zero findings; streaming has no external dependencies |
| Workflows | actionlint 1.7.7 and shell self-checks passed |
| Browser visual QA | Unavailable: browser access host could not open the local preview |
| Deployed smoke tests | Pending an approved deployment and administrator-created account |
| Checkov 3.2.524 | Required gate fails; no checks skipped or suppressed |

## Remaining Checkov findings

The full required scan reported 24 failures, 100 passes, and no skipped checks. The findings below are kept visible and blocking. Some conflict directly with the approved design (API caching, custom DNS/certificates); others require additional infrastructure or a policy decision beyond this foundation. Reconcile these requirements before merge.

| Check | Resources | Requirement and scope conflict |
| --- | --- | --- |
| `CKV2_AWS_29` | 1 | Ensure public API gateway are protected by WAF |
| `CKV2_AWS_4` | 1 | Ensure API Gateway stage have logging level defined as appropriate |
| `CKV2_AWS_42` | 1 | Ensure AWS CloudFront distribution uses custom SSL certificate |
| `CKV2_AWS_47` | 1 | Ensure AWS CloudFront attached WAFv2 WebACL is configured with AMR for Log4j Vulnerability |
| `CKV2_AWS_51` | 1 | Ensure AWS API Gateway endpoints uses client certificate authentication |
| `CKV2_AWS_62` | 1 | Ensure S3 buckets should have event notifications enabled |
| `CKV_AWS_116` | 2 | Ensure that AWS Lambda function is configured for a Dead Letter Queue(DLQ) |
| `CKV_AWS_117` | 2 | Ensure that AWS Lambda function is configured inside a VPC |
| `CKV_AWS_120` | 1 | Ensure API Gateway caching is enabled |
| `CKV_AWS_144` | 1 | Ensure that S3 bucket has cross-region replication enabled |
| `CKV_AWS_145` | 1 | Ensure that S3 buckets are encrypted with KMS by default |
| `CKV_AWS_173` | 2 | Check encryption settings for Lambda environmental variable |
| `CKV_AWS_174` | 1 | Verify CloudFront Distribution Viewer Certificate is using TLS v1.2 or higher |
| `CKV_AWS_18` | 1 | Ensure the S3 bucket has access logging enabled |
| `CKV_AWS_225` | 1 | Ensure API Gateway method setting caching is enabled |
| `CKV_AWS_272` | 2 | Ensure AWS Lambda function is configured to validate code-signing |
| `CKV_AWS_310` | 1 | Ensure CloudFront distributions should have origin failover configured |
| `CKV_AWS_374` | 1 | Ensure AWS CloudFront web distribution has geo restriction enabled |
| `CKV_AWS_68` | 1 | CloudFront Distribution should have WAF enabled |
| `CKV_AWS_86` | 1 | Ensure CloudFront distribution has Access Logging enabled |

API caches remain disabled for authenticated streaming. The generated CloudFront hostname uses its AWS certificate; custom DNS and certificates were explicitly deferred. No geo allowlist, replica region, failover origin, VPC, WAF, asynchronous DLQ, code-signing pipeline, or extra log sink was added solely to satisfy a generic scan. Request execution logging stays off to avoid capturing content; sanitized access logs and active tracing are enabled. S3 and Lambda use AWS-managed encryption by default; log groups use the Terraform-managed rotating KMS key. None of these observations is a Checkov waiver.

## Design review limits

The visual system was documented inline from the implemented source using Impeccable and Emil guidance. The browser host was unavailable, so desktop/mobile rendering, visual contrast, responsive overflow, real keyboard focus, and reduced-motion rendering remain unverified visually. Automated interaction tests cover keyboard login, safe text rendering, session expiry, logout, and cancellation. The imported Impeccable executable was omitted as required; the context helper could not run.
