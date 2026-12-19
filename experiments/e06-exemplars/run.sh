#!/usr/bin/env bash
# E6: exemplar（メトリクスからトレースへ）。リポジトリ直下から bash experiments/e06-exemplars/run.sh
# 環境変数: E06_RATE（既定 20）、E06_DURATION（既定 180s）。実行のたびに RUN_ID を変える。
set -euo pipefail
cd "$(dirname "$0")/../.."
for u in http://127.0.0.1:19009/ready http://127.0.0.1:13200/ready http://127.0.0.1:18080/healthz; do
  curl -fsS "$u" >/dev/null || { echo "起動していません: $u" >&2; exit 2; }
done
export RUN_ID="e06-$(date -u +%H%M%S)"
export RATE="${E06_RATE:-20}" DURATION="${E06_DURATION:-180s}"
exec python3 experiments/e06-exemplars/measure.py
