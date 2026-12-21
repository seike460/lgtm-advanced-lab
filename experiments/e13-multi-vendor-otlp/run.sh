#!/usr/bin/env bash
# E13 delivery: 3 つの設定（a・b・c）で負荷をかけ、Datadog と Grafana Cloud に届いた数を数える。
# リポジトリ直下から bash experiments/e13-multi-vendor-otlp/run.sh [a] [b] [c]
# 数え直しだけ（コンテナを起動しない）: bash experiments/e13-multi-vendor-otlp/run.sh recollect
# recollect は a・b・c と一緒には渡せません（混ぜるとエラー）。
set -euo pipefail
cd "$(dirname "$0")/../.."
# shellcheck disable=SC1091
source scripts/lib.sh
# shellcheck disable=SC1091
source experiments/e13-multi-vendor-otlp/lib.sh

RATE="${E13_RATE:-20}"; LOAD_SECS="${E13_LOAD_SECONDS:-120}"; SETTLE="${E13_SETTLE:-120}"
RECHECK="${E13_RECHECK:-300}"
OUT="$E13_TMP/delivery"
MEASURE="python3 experiments/e13-multi-vendor-otlp/measure.py"

RECOLLECT_ONLY=0
for arg in "$@"; do
  if [ "$arg" = recollect ]; then
    [ "$#" -eq 1 ] || { echo "recollect は a・b・c と一緒には渡せません" >&2; exit 1; }
    RECOLLECT_ONLY=1
  fi
done

# 設定の名前 -> "config env temporality"
spec() {
  case "$1" in
    a) echo "no-convert e13-a cumulative" ;;
    b) echo "datadog-delta e13-b cumulative" ;;
    c) echo "no-convert e13-c delta" ;;
    *) echo "不明な設定です: $1（a b c のどれか）" >&2; return 1 ;;
  esac
}

# 接続情報の確認（値は表示しない）
missing=0
e13_load_grafana || { echo "Grafana Cloud の OTLP の接続情報が足りません（GC_OTLP_ENDPOINT / GC_OTLP_INSTANCE_ID / GC_OTLP_TOKEN のどれか）" >&2; missing=1; }
e13_load_datadog || { echo "Datadog の接続情報が足りません（DD_SITE / DD_API_KEY のどちらか、またはファイルが無い）" >&2; missing=1; }
[ "$missing" = 0 ] || exit 1
[ "${E13_GC_READ:-0}" = 1 ] || echo "Grafana Cloud の読み取り用の値が無いため、Grafana Cloud の読み取りを飛ばします" >&2
[ "${E13_DD_READ:-0}" = 1 ] || echo "Datadog の Application key が無いため、Datadog の読み取りを飛ばします" >&2

if [ "$RECOLLECT_ONLY" = 1 ]; then
  # docker に触らない。trap も張らない
  found=0
  for v in a b c; do [ -f "$OUT/$v.json" ] && found=1; done
  if [ "$found" = 0 ]; then
    echo "数え直す対象がありません（$OUT に a.json b.json c.json が 1 つもありません）。先に bash experiments/e13-multi-vendor-otlp/run.sh を流してください" >&2
    exit 1
  fi
  $MEASURE recollect --dir "$OUT"
  $MEASURE summarize --dir "$OUT"
  exit 0
fi

# ここから先はコンテナを起動する。成功でも失敗でも Ctrl-C でも、最後に e13_down を走らせる。
# 片づけ済みなら 2 回目は何もしない。e13_down が失敗しても元の終了コードを保つ
DOWN_DONE=0
down_once() {
  [ "$DOWN_DONE" = 1 ] && return 0
  if e13_down; then DOWN_DONE=1; else echo "e13_down が失敗しました（コンテナが残っているかもしれません）" >&2; return 1; fi
}
cleanup() {
  local rc=$?
  trap - EXIT INT TERM
  down_once || true
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

VARIANTS=("$@")
[ "${#VARIANTS[@]}" -gt 0 ] || VARIANTS=(a b c)
for v in "${VARIANTS[@]}"; do spec "$v" >/dev/null || exit 1; done

mkdir -p "$OUT/raw"
for v in "${VARIANTS[@]}"; do
  read -r config env temporality <<<"$(spec "$v")"
  echo "== $v: config=$config env=$env temporality=$temporality =="
  e13_up "$config" "$env" "$temporality"
  start=$(date +%s)
  e13_run_load "e13-$v-$start" "$RATE" "${LOAD_SECS}s"
  echo "負荷が終わりました。反映を ${SETTLE} 秒待ちます"
  sleep "$SETTLE"
  end=$(date +%s)
  e13_scrape_collector "$OUT/$v-collector.prom"
  dc e13 logs --no-color otelcol > "$OUT/$v-collector.log" 2>&1 || true
  $MEASURE collect --variant "$v" --env "$env" --from "$start" --to "$end" --out "$OUT" \
    --load-record "$E13_TMP/load-out/e13-$v-$start.jsonl"
done

# 待っている間に実物へ送り続けないよう、先に片づける
down_once || true

# 反映が遅れた分を見るため、待ってから読み直す（E13_RECHECK=0 なら待たず、読み直さない）
if [ "$RECHECK" -gt 0 ]; then
  echo "読み直しまで ${RECHECK} 秒待ちます"
  sleep "$RECHECK"
  $MEASURE recollect --dir "$OUT"
fi
$MEASURE summarize --dir "$OUT"
