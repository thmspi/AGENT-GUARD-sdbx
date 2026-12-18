#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/report.sh"

# Refuse automatic apply when the environment approval rule is missing.
case "${1:-}" in
  protection)
    case "$2" in
      playground) ;;
      *) exit 2 ;;
    esac
    response=$(ci_run 'Read deployment protection' 'Inspect the apply environment protection settings; requires a GitHub token.' curl --fail --silent --show-error \
      -H "Authorization: Bearer ${GH_TOKEN:?}" \
      -H 'Accept: application/vnd.github+json' \
      "${GITHUB_API_URL:?}/repos/${GITHUB_REPOSITORY:?}/environments/$2")
    ci_run 'Validate deployment protection' 'Configure required reviewers and disable administrator bypass on the apply environment.' \
      jq -e 'any(.protection_rules[]?;
        .type == "required_reviewers" and (.reviewers | length > 0))
        and .can_admins_bypass == false' <<< "$response" >/dev/null
    ;;
  encrypt|decrypt)
    : "${TF_PLAN_PASSPHRASE:?Set the same plan encryption secret on plan and apply environments.}"
    flag=-e
    if [[ "$1" == decrypt ]]; then flag=-d; fi
    ci_run "Plan bundle $1" 'Use the approved workflow and matching environment encryption secret; never print the secret or plaintext bundle.' \
      openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt "$flag" \
      -pass env:TF_PLAN_PASSPHRASE -in "$2" -out "$3"
    ;;
  *) exit 2 ;;
esac
