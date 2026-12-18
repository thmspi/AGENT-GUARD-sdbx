#!/usr/bin/env bash
set -euo pipefail

helpers=$(cd "$(dirname "$0")" && pwd)
if [[ ${1:-} != --fixtures ]]; then
  source "$helpers/report.sh"
  log=$(mktemp)
  trap 'status=$?; rm -f "$log" || printf "::warning::Could not remove self-check log.\n" >&2; exit "$status"' EXIT
  fixtures() {
    local code=0
    bash "$helpers/self-check.sh" --fixtures > "$log" 2>&1 || code=$?
    if (( code != 0 )); then cat "$log"; fi
    return "$code"
  }
  ci_run 'Check CI helper behavior' 'From repo root: bash .github/ci/self-check.sh' fixtures
  exit
fi
scratch=$(mktemp -d)
trap 'status=$?; rm -rf "$scratch" || printf "::warning::Could not remove self-check scratch directory.\n" >&2; exit "$status"' EXIT
export GITHUB_STEP_SUMMARY="$scratch/summary"
cd "$scratch"
git init -q
git config user.name CI
git config user.email ci@example.invalid
mkdir -p frontend/docs backend/lambdas/stream docs
touch frontend/app backend/app
git add .
git commit -qm base
base=$(git rev-parse HEAD)

touch docs/readme frontend/README.md frontend/docs/guide.md backend/CHANGELOG.md
git add .
git commit -qm docs
bash "$helpers/checks.sh" changes "$base" HEAD |
  jq -e '([.[]] | any) | not' >/dev/null

git mv frontend/app backend/frontend
git commit -qm move
bash "$helpers/checks.sh" changes "$base" HEAD |
  jq -e '.frontend and .backend and .infra and (.workflow | not)' >/dev/null

mkdir -p .github/ci
touch .github/ci/deployment.sh
git add .
git commit -qm workflow
changes=$(bash "$helpers/checks.sh" changes HEAD^ HEAD)
jq -e '.workflow and .backend and (.frontend or .infra | not)' <<< "$changes" >/dev/null

needs=$(jq -cn --arg changes "$changes" '{
  route:{result:"success",outputs:{$changes}}, secrets:{result:"success"},
  frontend:{result:"skipped"},backend:{result:"success"},
  frontend_scan:{result:"skipped"},
  infra:{result:"skipped"},infra_scan:{result:"skipped"},workflow:{result:"success"}
}')
bash "$helpers/checks.sh" gate <<< "$needs"
for result in failure cancelled skipped; do
  if jq --arg result "$result" '.workflow.result = $result' <<< "$needs" |
    bash "$helpers/checks.sh" gate; then
    echo "Gate accepted workflow result: $result" >&2
    exit 1
  fi
done

touch .github/ci/report.sh
git add .
git commit -qm reporting
bash "$helpers/checks.sh" changes HEAD^ HEAD |
  jq -e 'all(.[]; .)' >/dev/null

for result in failure cancelled skipped; do
  if jq --arg result "$result" '.backend.result = $result' <<< "$needs" |
    bash "$helpers/checks.sh" gate; then
    echo "Gate accepted backend result: $result" >&2
    exit 1
  fi
done

touch .github/ci/trivy.sh
git add .
git commit -qm scanner
bash "$helpers/checks.sh" changes HEAD^ HEAD |
  jq -e '.workflow and .frontend_scan and .backend and (.frontend or .infra | not)' >/dev/null
touch backend/lambdas/api.lock
git add .
git commit -qm lock
bash "$helpers/checks.sh" changes HEAD^ HEAD |
  jq -e '.backend and .infra and (.frontend or .frontend_scan or .workflow | not)' >/dev/null
touch frontend/Dockerfile
git add .
git commit -qm image
bash "$helpers/checks.sh" changes HEAD^ HEAD |
  jq -e '.frontend_scan and .frontend and .infra and (.backend or .workflow | not)' >/dev/null

mkdir bin
export PATH="$scratch/bin:$PATH" GITHUB_REPOSITORY=owner/repo

export GITHUB_REF=refs/heads/main GH_TOKEN=fixture-token GITHUB_API_URL=https://api.github.com
cat > bin/curl <<'MOCK'
#!/usr/bin/env bash
set -eu
[[ $1 == --fail && $2 == --silent && $3 == --show-error ]]
[[ $4 == -H && $5 == 'Authorization: Bearer fixture-token' ]]
[[ $6 == -H && $7 == 'Accept: application/vnd.github+json' ]]
[[ $8 == https://api.github.com/repos/owner/repo/environments/playground ]]
[[ ${fixture_http_failure:-false} != true ]] || exit 22
printf '%s\n' "${fixture_protection:?}"
MOCK
chmod +x bin/curl
export fixture_protection='{"can_admins_bypass":false,"protection_rules":[{"type":"required_reviewers","reviewers":[{"type":"User"}]}]}'
deploy() { bash "$helpers/deployment.sh" "$@"; }
reject() {
  if deploy "$@" >/dev/null 2>&1; then
    echo "Unexpectedly accepted deployment: $*" >&2
    exit 1
  fi
}
for GITHUB_REF in refs/heads/topic/nested/example refs/heads/develop refs/heads/main; do
  deploy protection playground
done
deploy protection playground
reject protection invalid
reject protection dev
reject protection prod
fixture_protection='{"protection_rules":[]}' reject protection playground
fixture_protection='{"can_admins_bypass":false,"protection_rules":[{"type":"required_reviewers","reviewers":[]}]}' reject protection playground
fixture_protection='{"can_admins_bypass":true,"protection_rules":[{"type":"required_reviewers","reviewers":[{}]}]}' reject protection playground
fixture_protection='not-json' reject protection playground
fixture_http_failure=true reject protection playground
GH_TOKEN='' reject protection playground
reject operation destroy

# Streaming manifests select backend checks and packaging.
touch backend/lambdas/stream/package-lock.json
git add .
git commit -qm streaming
bash "$helpers/checks.sh" changes HEAD^ HEAD |
  jq -e '.backend and .infra and (.frontend or .frontend_scan | not)' >/dev/null

# Ciphertext is checked against the trusted plan-job checksum before decryption.
export TF_PLAN_PASSPHRASE=ci-fixture-only
printf 'fixture bundle' > "$scratch/plain"
deploy encrypt "$scratch/plain" "$scratch/encrypted"
deploy decrypt "$scratch/encrypted" "$scratch/restored"
cmp "$scratch/plain" "$scratch/restored"
TF_PLAN_PASSPHRASE=wrong reject decrypt "$scratch/encrypted" "$scratch/rejected"
TF_PLAN_PASSPHRASE='' reject encrypt "$scratch/plain" "$scratch/rejected"

infra_needs=$(jq '.route.outputs.changes |= (fromjson | .infra = true | tojson) | .infra.result = "success" | .infra_scan.result = "success"' <<< "$needs")
bash "$helpers/checks.sh" gate <<< "$infra_needs"
for result in failure cancelled skipped; do
  if jq --arg result "$result" '.infra_scan.result = $result' <<< "$infra_needs" | bash "$helpers/checks.sh" gate; then
    echo "Gate accepted infrastructure scan result: $result" >&2
    exit 1
  fi
done
