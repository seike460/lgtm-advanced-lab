#!/usr/bin/env bash
# E2: ログからメトリクスを作る（unwrap と recording rule）。
# リポジトリ直下から: bash experiments/e02-logs-to-metrics/run.sh
# 共有の Loki（13100）と Mimir（19009）が動いていること。127.0.0.1 への通信が要る（docker と 127.0.0.1 に届く環境で実行する）。
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
mkdir -p results tmp/e02-work

curl -fsS http://127.0.0.1:13100/ready | grep -q ready || { echo "Loki が ready でない" >&2; exit 1; }
curl -fsS http://127.0.0.1:19009/ready | grep -q ready || { echo "Mimir が ready でない" >&2; exit 1; }

RUN_ID=$(date -u +%Y%m%dT%H%M%SZ) \
  LOKI=http://127.0.0.1:13100 MIMIR=http://127.0.0.1:19009 TENANT=e02-logs \
  RULE_FILE="$ROOT/config/loki/rules/e02-logs/rules.yaml" \
  WORK="$ROOT/tmp/e02-work" OUT="$ROOT/results/e02.json" \
  python3 experiments/e02-logs-to-metrics/lab.py
