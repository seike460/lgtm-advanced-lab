#!/usr/bin/env bash
# デモアプリ（order-api / inventory / postgres）を起動し、20 件/秒で 30 秒の負荷をかけて、
# Tempo・Loki・Mimir・Pyroscope（テナント team-a）にデータが届いているかを確かめる。
# 1 つでも失敗したら終了コード 1。Grafana と LGTM 本体が先に動いている前提。
# 必要なもの: docker, curl, jq
set -uo pipefail
cd "$(dirname "$0")/.."

LOKI="${LOKI_URL:-http://127.0.0.1:13100}"
TEMPO="${TEMPO_URL:-http://127.0.0.1:13200}"
MIMIR="${MIMIR_URL:-http://127.0.0.1:19009}"
PYRO="${PYROSCOPE_URL:-http://127.0.0.1:14040}"
TENANT=team-a
WAIT="${WAIT_SEC:-90}"
RUN_ID="smoke$(date +%s)"
COMPOSE=(docker compose -p lgtm-lab-apps -f compose/apps.yaml --project-directory .)
fail=0

ok() { echo "OK: $*"; }
ng() { echo "NG: $*"; fail=1; }
retry() { local i; for ((i = 0; i < WAIT; i += 3)); do "$@" && return 0; sleep 3; done; return 1; }
H=(-H "X-Scope-OrgID: $TENANT")

"${COMPOSE[@]}" up -d --build || { echo "起動に失敗しました"; exit 1; }
for ((i = 0; i < 60; i++)); do curl -fsS -o /dev/null http://127.0.0.1:18080/healthz && break; sleep 2; done

mkdir -p load/out
RUN_ID="$RUN_ID" RATE=20 DURATION=30s "${COMPOSE[@]}" --profile load run --rm load || { echo "負荷の実行に失敗しました"; exit 1; }
LOG="load/out/$RUN_ID.jsonl"
now=$(date +%s)
start=$((now - 600))

# 6. 正解ファイルに 3 種類の不具合がある
faults=$(jq -r 'select(.fault != "") | .fault' "$LOG" | sort -u | tr '\n' ' ')
for f in n_plus_one slow_inventory inventory_error; do
  [[ " $faults" == *" $f "* ]] && ok "正解ファイルに $f がある" || ng "正解ファイルに $f が無い"
done

slow_tid=$(jq -r 'select(.fault == "slow_inventory") | .trace_id' "$LOG" | head -1)
# バッチ送信の遅れを待つため、送信を確認してから先に進む
check_trace() { # $1=trace_id
  curl -fsS "$TEMPO/api/v2/traces/$1" "${H[@]}" |
    jq -e '[.trace.resourceSpans[] | .resource.attributes[] | select(.key == "service.name") | .value.stringValue] | (index("order-api") != null and index("inventory") != null)' >/dev/null
}
check_exists() { # $1=trace_id（GET のトレースは inventory を通らないので、存在だけを見る）
  curl -fsS "$TEMPO/api/v2/traces/$1" "${H[@]}" | jq -e '(.trace.resourceSpans // []) | length > 0' >/dev/null
}
check_children() { # inventory と DB の子スパンがつながっている
  curl -fsS "$TEMPO/api/v2/traces/$slow_tid" "${H[@]}" | jq -e '
    [.trace.resourceSpans[].scopeSpans[].spans[]] as $s
    | ($s | map(select(.name == "POST /reserve")) | length > 0)
    and ($s | map(select(any(.attributes[]?; .key == "db.system" and .value.stringValue == "postgresql"))) | length > 0)
    and ($s | map(select(.name == "POST /reserve") | .parentSpanId) as $p
         | $s | map(select(.spanId == $p[0] and .name == "POST")) | length == 1)' >/dev/null
}
# 1. Tempo
retry check_trace "$slow_tid" && retry check_children &&
  ok "Tempo に order-api のトレースがあり、inventory と DB の子スパンがつながっている" ||
  ng "Tempo のトレースが揃わない（trace_id=${slow_tid}）"

# 2. Loki
check_loki() {
  local tid; tid=$(jq -r 'select(.fault == "n_plus_one") | .trace_id' "$LOG" | head -1)
  curl -fsS -G "$LOKI/loki/api/v1/query_range" "${H[@]}" \
    --data-urlencode "query={service_name=\"order-api\"} | trace_id=\"$tid\"" \
    --data-urlencode "start=$((start))000000000" --data-urlencode "end=$((now + 600))000000000" |
    jq -e '.data.result | length > 0' >/dev/null
}
retry check_loki && ok "Loki に、正解ファイルの trace_id を持つログがある" || ng "Loki に正解の trace_id のログが無い"

# 3. Mimir: ヒストグラムと exemplar
check_hist() {
  curl -fsS -G "$MIMIR/prometheus/api/v1/query" "${H[@]}" \
    --data-urlencode 'query=sum(http_server_request_duration_count{job="shop/order-api"})' | jq -e '.data.result | length > 0' >/dev/null
}
ex_tid=""
check_exemplar() {
  ex_tid=$(curl -fsS -G "$MIMIR/prometheus/api/v1/query_exemplars" "${H[@]}" \
    --data-urlencode 'query=http_server_request_duration_bucket{job="shop/order-api"}' \
    --data-urlencode "start=$start" --data-urlencode "end=$((now + 600))" |
    jq -r '[.data[].exemplars[].labels.trace_id] | first // empty')
  [[ -n "$ex_tid" ]]
}
retry check_hist && ok "Mimir に http_server_request_duration のヒストグラムがある" || ng "Mimir にヒストグラムが無い"
if retry check_exemplar; then
  ok "query_exemplars が trace_id を返した（${ex_tid}）"
  retry check_exists "$ex_tid" && ok "その exemplar の trace_id が Tempo で引ける" || ng "exemplar の trace_id が Tempo に無い"
else
  ng "query_exemplars が 0 件"
fi

# 4. spanmetrics
check_spanmetrics() {
  curl -fsS -G "$MIMIR/prometheus/api/v1/query" "${H[@]}" \
    --data-urlencode 'query=traces_spanmetrics_calls_total{service="order-api"}' | jq -e '.data.result | length > 0' >/dev/null
}
retry check_spanmetrics && ok "Mimir に traces_spanmetrics_calls_total{service=\"order-api\"} がある" || ng "spanmetrics が無い"

# 5. Pyroscope: CPU プロファイルと span profile
pq() { # $1=エンドポイント $2=本体
  curl -fsS -X POST "$PYRO/querier.v1.QuerierService/$1" "${H[@]}" -H 'Content-Type: application/json' -d "$2"
}
PT='process_cpu:cpu:nanoseconds:cpu:nanoseconds'
check_cpu() {
  pq SelectMergeStacktraces "{\"profileTypeID\":\"$PT\",\"labelSelector\":\"{service_name=\\\"inventory\\\"}\",\"start\":$((start * 1000)),\"end\":$(((now + 600) * 1000))}" |
    jq -e '(.flamegraph.total // "0" | tonumber) > 0' >/dev/null
}
slow_span=""
find_slow_span() { # 遅いトレースの inventory ルートスパン（pyroscope.profile.id を持つ）
  slow_span=$(curl -fsS "$TEMPO/api/v2/traces/$slow_tid" "${H[@]}" | jq -r '
    [.trace.resourceSpans[].scopeSpans[].spans[] | select(.name == "POST /reserve")
     | .attributes[] | select(.key == "pyroscope.profile.id") | .value.stringValue] | first // empty')
  [[ -n "$slow_span" ]]
}
check_span_profile() {
  pq SelectMergeSpanProfile "{\"profileTypeID\":\"$PT\",\"labelSelector\":\"{service_name=\\\"inventory\\\"}\",\"spanSelector\":[\"$slow_span\"],\"start\":$((start * 1000)),\"end\":$(((now + 600) * 1000))}" |
    jq -e '((.flamegraph.total // "0" | tonumber) > 0) and (.flamegraph.names | any(test("recomputeStockChecksum")))' >/dev/null
}
retry check_cpu && ok "Pyroscope に inventory の CPU プロファイルがある" || ng "Pyroscope に inventory のプロファイルが無い"
if retry find_slow_span; then
  retry check_span_profile && ok "slow_inventory のトレースの span profile が空でなく、recomputeStockChecksum を含む（span_id=${slow_span}）" ||
    ng "span profile が空（span_id=${slow_span}）"
else
  ng "slow_inventory のトレースに pyroscope.profile.id が無い"
fi

if [[ $fail -eq 0 ]]; then echo "PASS: smoke/apps.sh"; else echo "FAIL: smoke/apps.sh"; fi
exit $fail
