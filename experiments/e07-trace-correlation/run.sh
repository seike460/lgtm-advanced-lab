#!/usr/bin/env bash
# E7: トレースからログ、トレースからプロファイル。リポジトリ直下から bash experiments/e07-trace-correlation/run.sh
# 前提: デモアプリ（compose/apps.yaml）が動いている。実行のたびに RUN_ID を変える。
set -euo pipefail
cd "$(dirname "$0")/../.."
for u in http://127.0.0.1:13100/ready http://127.0.0.1:13200/ready http://127.0.0.1:14040/ready http://127.0.0.1:18080/healthz; do
  curl -fsS -o /dev/null "$u" || echo "警告: 届きません $u" >&2
done
export RUN_ID="${E07_RUN_ID:-e07-$(date -u +%Y%m%d%H%M%S)}"
export LOAD_RATE="${E07_RPS:-20}" LOAD_DURATION="${E07_DURATION:-180s}" SEED="${E07_SEED:-20261220}"
exec python3 experiments/e07-trace-correlation/measure.py
