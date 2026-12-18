#!/usr/bin/env bash

ci_escape() {
  local value=$1
  value=${value//'%'/'%25'}
  value=${value//$'\r'/'%0D'}
  value=${value//$'\n'/'%0A'}
  printf '%s' "$value"
}

ci_summary() {
  [[ -n ${GITHUB_STEP_SUMMARY:-} ]] || return 0
  if ! { printf '%s\n' "$1" >> "$GITHUB_STEP_SUMMARY"; } 2>/dev/null; then
    printf '::warning::Could not append CI execution summary. See the operation log.\n' >&2 || :
  fi
}

ci_finish() {
  local code=$1 elapsed=$((SECONDS - ci_started)) status=success
  (( code == 0 )) || status=failure
  printf '%s: %s (exit %s, %ss)\n::endgroup::\n' "$(ci_escape "$ci_name")" "$status" "$code" "$elapsed" >&2 || :
  if (( code != 0 )); then
    printf '::error::%s failed (exit %s). %s\n' "$(ci_escape "$ci_name")" "$code" "$(ci_escape "$ci_reproduce")" >&2 || :
  fi
  exit "$code"
}

# Call directly under set -e, never in an if/!/&&/|| condition: Bash disables errexit there.
ci_run() (
  set -euo pipefail
  ci_name=$1 ci_reproduce=$2 ci_started=$SECONDS
  shift 2
  trap 'ci_finish "$?"' EXIT
  printf '::group::%s\nReproduce/context: %s\n' "$(ci_escape "$ci_name")" "$(ci_escape "$ci_reproduce")" >&2 || :
  "$@"
)

# The command's final option must accept the path of its native JUnit report.
ci_test() (
  set -euo pipefail
  ci_test_name=$1 ci_test_reproduce=$2
  shift 2
  ci_test_publisher="${BASH_SOURCE[0]%/*}/../../scripts/services.py"
  ci_test_report=$(mktemp)
  trap 'ci_test_code=$?; python3 "$ci_test_publisher" test-summary "$ci_test_name" "$ci_test_report" || printf "::warning::Could not publish test results. See the test log.\n" >&2; rm -f "$ci_test_report" || printf "::warning::Could not remove test report.\n" >&2; exit "$ci_test_code"' EXIT
  ci_run "$ci_test_name" "$ci_test_reproduce" "$@" "$ci_test_report"
)
