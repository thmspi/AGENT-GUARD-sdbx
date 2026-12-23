#!/usr/bin/env bash
# Source from a live acceptance step: load this shard's synthetic account credentials,
# mask both passwords and drop the AWS session before any browser starts.

source "$GITHUB_WORKSPACE/source/.github/ci/report.sh"
export E2E_READER_CREDENTIALS E2E_EVALUATOR_CREDENTIALS
E2E_READER_CREDENTIALS=$(aws ssm get-parameter --name "/agent-guard-playground/e2e/reader$E2E_SUFFIX" --with-decryption --query Parameter.Value --output text)
E2E_EVALUATOR_CREDENTIALS=$(aws ssm get-parameter --name "/agent-guard-playground/e2e/evaluator$E2E_SUFFIX" --with-decryption --query Parameter.Value --output text)
printf '::add-mask::%s\n' "$(ci_escape "$(jq -er .password <<< "$E2E_READER_CREDENTIALS")")"
printf '::add-mask::%s\n' "$(ci_escape "$(jq -er .password <<< "$E2E_EVALUATOR_CREDENTIALS")")"
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN ACTIONS_ID_TOKEN_REQUEST_TOKEN ACTIONS_ID_TOKEN_REQUEST_URL
