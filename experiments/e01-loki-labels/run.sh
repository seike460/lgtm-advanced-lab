#!/usr/bin/env bash
# E1: 入れ替わる値をラベルに置くか、structured metadata に置くか。
# リポジトリ直下から: bash experiments/e01-loki-labels/run.sh
# docker と 127.0.0.1 への通信が要る（docker と 127.0.0.1 に届く環境で実行する）。
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/../.." && pwd)
cd "$ROOT"
DIR=experiments/e01-loki-labels
WORK="$ROOT/tmp/e01-work"
export WORK_DIR="$WORK"
DC=(docker compose -p lgtm-lab-e01 -f "$DIR/compose.yaml" --project-directory .)

cleanup() { "${DC[@]}" down -v >/dev/null 2>&1 || true; rm -rf "$WORK"; }
trap cleanup EXIT

rm -rf "$WORK"; mkdir -p "$WORK" results
cp "$DIR"/config/*.yaml "$WORK"/
"${DC[@]}" down -v >/dev/null 2>&1 || true
"${DC[@]}" up -d

RUN_ID=$(date -u +%Y%m%dT%H%M%SZ) \
  CONTAINER_A=lgtm-lab-e01-loki-a-1 CONTAINER_B=lgtm-lab-e01-loki-b-1 \
  URL_A=http://127.0.0.1:13101 URL_B=http://127.0.0.1:13102 \
  WORK="$WORK" OUT="$ROOT/results/e01.json" \
  python3 "$DIR/lab.py"
