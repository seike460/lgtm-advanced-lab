#!/usr/bin/env bash
# E13 failover: 送り先の片方（sink-b）を止めたとき、もう片方（sink-a）への送信がどうなるかを数える。
# リポジトリ直下から bash experiments/e13-multi-vendor-otlp/failover.sh。3 通り × 約 5 分。
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck disable=SC1091
source scripts/lib.sh
# shellcheck disable=SC1091
source experiments/e13-multi-vendor-otlp/lib.sh

# 成功でも失敗でも Ctrl-C でも、最後に e13_down を 1 回だけ走らせる。e13_down が失敗しても元の終了コードを保つ
cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  e13_down || echo "e13_down が失敗しました（コンテナが残っているかもしれません）" >&2
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

RPS=20
LOAD_SEC=210
STOP_AT=30     # 開始から sink-b を止めるまでの秒数
DOWN_SEC=90    # sink-b を止めておく秒数
DRAIN_SEC=60   # 負荷が終わってから待つ秒数
OUT="$E13_TMP/failover"
mkdir -p "$OUT" "$E13_TMP/sink"

now() { python3 -c 'import time; print(f"{time.time():.3f}")'; }

# $1=名前 $2=キューの有効 $3=キューの大きさ
run_case() {
  local name=$1 q_enabled=$2 q_size=$3
  echo "== $name (queue enabled=$q_enabled size=$q_size)"
  export E13_QUEUE_ENABLED="$q_enabled" E13_QUEUE_SIZE="$q_size" E13_CASE="$name"
  e13_down
  rm -f "$E13_TMP/sink/a.jsonl" "$E13_TMP/sink/b.jsonl"
  dc e13 --profile failover up -d sink-a sink-b
  e13_up failover e13-failover
  dc e13 build load

  local t_load_start t_stop t_start t_load_end
  t_load_start=$(now)
  e13_run_load "failover-$name" "$RPS" "${LOAD_SEC}s" > "$OUT/$name-load.log" 2>&1 &
  local load_pid=$!
  sleep "$STOP_AT"
  dc e13 --profile failover stop sink-b
  t_stop=$(now)
  sleep "$DOWN_SEC"
  dc e13 --profile failover start sink-b
  t_start=$(now)
  wait "$load_pid"
  t_load_end=$(now)
  sleep "$DRAIN_SEC"

  e13_scrape_collector "$OUT/$name-collector-metrics.prom"
  dc e13 logs --no-color otelcol > "$OUT/$name-collector.log" 2>&1 || true
  dc e13 logs --no-color order-api > "$OUT/$name-order-api.log" 2>&1 || true
  dc e13 logs --no-color inventory > "$OUT/$name-inventory.log" 2>&1 || true
  cp "$E13_TMP/sink/a.jsonl" "$OUT/$name-sink-a.jsonl"
  cp "$E13_TMP/sink/b.jsonl" "$OUT/$name-sink-b.jsonl"
  cp "$E13_TMP/load-out/failover-$name.jsonl" "$OUT/$name-load.jsonl"
  printf '{"load_start": %s, "stop": %s, "start": %s, "load_end": %s}\n' \
    "$t_load_start" "$t_stop" "$t_start" "$t_load_end" > "$OUT/$name-times.json"
}

date -u +%Y-%m-%dT%H:%M:%SZ > "$OUT/started_at.txt"
date +%s > "$OUT/started_epoch.txt"
run_case default true 1000
run_case small true 5
run_case noqueue false 1000   # 無効なので大きさは使われない
date +%s > "$OUT/ended_epoch.txt"
python3 experiments/e13-multi-vendor-otlp/failover.py
