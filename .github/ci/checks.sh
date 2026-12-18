#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/report.sh"

changes() (
  local base=$1 head=$2 path file
  local frontend=false backend=false infra=false workflow=false frontend_scan=false
  file=$(mktemp)
  trap 'status=$?; rm -f "$file" || printf "::warning::Could not remove changed-path scratch file.\n" >&2; exit "$status"' EXIT
  git diff --name-only --no-renames -z "$base...$head" > "$file"
  while IFS= read -r -d '' path; do
    case "$path" in
      .github/ci/report.sh) frontend=true; frontend_scan=true; backend=true; infra=true; workflow=true ;;
      .github/ci/build.sh) backend=true; infra=true; workflow=true ;;
      .github/ci/trivy.sh) frontend_scan=true; backend=true; workflow=true ;;
      .github/workflows/terraform.yml) backend=true; infra=true; workflow=true ;;
      .github/workflows/*|.github/ci/*|.github/actionlint.yaml) backend=true; workflow=true ;;
      frontend/docs/*.md|backend/docs/*.md|infra/docs/*.md) ;;
      frontend/README.md|frontend/CHANGELOG.md|backend/README.md|backend/CHANGELOG.md|infra/README.md|infra/CHANGELOG.md) ;;
      frontend/*) frontend=true; infra=true ;;
      backend/*) backend=true; infra=true ;;
      scripts/*) backend=true; infra=true; workflow=true ;;
      infra/*) infra=true ;;
    esac
    case "$path" in
      frontend/package.json|frontend/package-lock.json|frontend/Dockerfile|frontend/.dockerignore) frontend_scan=true ;;
      frontend/*) [[ ! -f frontend/Dockerfile ]] || frontend_scan=true ;;
    esac
  done < "$file"
  jq -cn --argjson frontend "$frontend" --argjson backend "$backend" \
    --argjson frontend_scan "$frontend_scan" --argjson infra "$infra" --argjson workflow "$workflow" \
    '{$frontend, $backend, $frontend_scan, $infra, $workflow}'
)

gate() {
  local rows job expected actual failed=0
  rows=$(jq -r '
    . as $jobs
    | ($jobs.route.outputs.changes // "null" | fromjson) as $changes
    | (if $changes == null then
        {route:true, secrets:true, frontend:null, backend:null, infra:null,
         workflow:null, frontend_scan:null, infra_scan:null}
      else $changes + {route:true, secrets:true, infra_scan:$changes.infra} end) as $expected
    | (($jobs + $expected) | keys[]) as $job
    | [$job, (if $expected | has($job) then
        if $expected[$job] == null then "unknown (routing unavailable)"
        elif $expected[$job] then "success" else "skipped" end
      else "absent" end), ($jobs[$job].result // "missing")] | @tsv
  ')
  while IFS=$'\t' read -r job expected actual; do
    printf '%s: expected %s, actual %s\n' "$(ci_escape "$job")" "$expected" "$(ci_escape "$actual")" >&2
    if [[ "$expected" == absent || "$expected" != "$actual" ]]; then
      printf '::error::CI gate: %s expected %s, actual %s. Inspect that job in this run.\n' \
        "$(ci_escape "$job")" "$(ci_escape "$expected")" "$(ci_escape "$actual")" >&2
      failed=1
    fi
  done <<< "$rows"
  return "$failed"
}

case "$1" in
  changes) ci_run 'Detect changed components' 'bash .github/ci/checks.sh changes <base-sha> <head-sha>' changes "$2" "$3" ;;
  gate) ci_run 'Evaluate CI gate' 'Inspect expected and actual job results in this run.' gate ;;
  *) exit 2 ;;
esac
