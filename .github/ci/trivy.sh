#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "$0")/report.sh"

component=$1
directory=$component
scanner=aquasec/trivy:0.76.2
ci_run "Scan $component dependencies" 'From repo root: RUNNER_TEMP=${TMPDIR:-/tmp} bash .github/ci/trivy.sh <component>' \
  docker run --rm -v "$PWD/$directory:/scan:ro" "$scanner" fs \
  --scanners vuln --include-dev-deps --exit-code 1 /scan

if [[ -f "$directory/Dockerfile" ]]; then
  ci_run "Build $component scan image" "docker build -t ci-$component $directory" docker build -t "ci-$component" "$directory"
  ci_run "Export $component scan image" 'Rerun the component scan script with RUNNER_TEMP set.' docker save "ci-$component" -o "$RUNNER_TEMP/$component-image.tar"
  ci_run "Scan $component image" 'Rerun the component scan script with RUNNER_TEMP set.' docker run --rm -v "$RUNNER_TEMP:/scan:ro" "$scanner" image \
    --scanners vuln --exit-code 1 --input "/scan/$component-image.tar"
fi
