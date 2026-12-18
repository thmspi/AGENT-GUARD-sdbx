#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
source .github/ci/report.sh

ci_run 'Prepare build artifacts' 'From repo root: python3 scripts/build.py --prepare' python3 scripts/build.py --prepare
ci_run 'Install frontend build dependencies' 'From repo root: npm --prefix frontend ci --prefer-offline --no-audit' npm --prefix frontend ci --prefer-offline --no-audit
ci_run 'Build frontend' 'From repo root: npm --prefix frontend run build' npm --prefix frontend run build
python3 scripts/build.py
