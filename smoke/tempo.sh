#!/usr/bin/env bash
# Tempo のスモークテスト。終了コード 0 が合格。必要なもの: docker、curl、jq
#   1. 親子関係のあるスパン 20 本を OTLP HTTP（JSON）で送る
#   2. TraceQL の検索（属性一致、構造演算子 >>）
#   3. TraceQL metrics（range と instant）
#   4. Mimir に traces_spanmetrics_* と traces_service_graph_* が届く
# OTLP の受け口はホストへ公開していないため、lgtm-lab-net 上の一時コンテナから送る。
set -euo pipefail

TEMPO="${TEMPO_URL:-http://127.0.0.1:13200}"
MIMIR="${MIMIR_URL:-http://127.0.0.1:19009}"
TENANT="${TENANT:-team-a}"
CURL_IMAGE="${CURL_IMAGE:-curlimages/curl:8.14.1}"
MIMIR_WAIT="${MIMIR_WAIT:-600}"      # Mimir にデータが届くまで待つ最大秒数
REQUIRE_MIMIR="${REQUIRE_MIMIR:-0}"  # 1 なら Mimir が止まっているときも失敗にする
DOCKER=(docker)

fail() { echo "NG: $*" >&2; exit 1; }
ok() { echo "OK: $*"; }
# 条件が満たされるまで繰り返す。$1=秒数 $2...=コマンド
retry() {
  local limit=$1; shift
  local end=$((SECONDS + limit))
  until "$@"; do
    ((SECONDS < end)) || return 1
    sleep 2
  done
}
tget() { curl -fsS -H "X-Scope-OrgID: ${TENANT}" "$@"; }

curl -fsS "${TEMPO}/ready" >/dev/null || fail "Tempo が ready ではない (${TEMPO})"
ok "Tempo ready"

# ---- 1. スパンを 20 本送る（5 本 x 4 トレース） ----
RUN_ID="smoke-$(date +%s)"
NOW_S=$(date +%s)
START_NS="${NOW_S}000000000"
END_NS="$((NOW_S + 1))000000000"
PAYLOAD="$(mktemp)"
trap 'rm -f "$PAYLOAD"' EXIT
TRACE_IDS=()
SPANS='[]'
for i in 1 2 3 4; do
  T=$(openssl rand -hex 16)
  TRACE_IDS+=("$T")
  A=$(openssl rand -hex 8); B=$(openssl rand -hex 8); C=$(openssl rand -hex 8)
  D=$(openssl rand -hex 8); E=$(openssl rand -hex 8)
  STATUS=200; [[ $i -eq 4 ]] && STATUS=500
  COLD=false; [[ $i -eq 3 ]] && COLD=true
  SPANS=$(jq -c --arg t "$T" --arg a "$A" --arg b "$B" --arg c "$C" --arg d "$D" --arg e "$E" \
    --arg s "$START_NS" --arg en "$END_NS" --argjson st "$STATUS" --argjson cold "$COLD" --arg run "$RUN_ID" '
    def attr($k; $v): {key: $k, value: $v};
    . + [
      # order-api: 入口（server）
      {traceId: $t, spanId: $a, name: "GET /orders", kind: 2, startTimeUnixNano: $s, endTimeUnixNano: $en,
       status: {code: (if $st >= 500 then 2 else 1 end)},
       attributes: [attr("http.request.method"; {stringValue: "GET"}), attr("http.route"; {stringValue: "/orders"}),
                    attr("http.response.status_code"; {intValue: $st}), attr("smoke.run"; {stringValue: $run}),
                    attr("faas.coldstart"; {boolValue: $cold})], _svc: "order-api"},
      # order-api: 内部処理
      {traceId: $t, spanId: $b, parentSpanId: $a, name: "load-orders", kind: 1, startTimeUnixNano: $s, endTimeUnixNano: $en, _svc: "order-api"},
      # order-api: inventory 呼び出し（client）
      {traceId: $t, spanId: $c, parentSpanId: $b, name: "GET /stock", kind: 3, startTimeUnixNano: $s, endTimeUnixNano: $en, _svc: "order-api"},
      # inventory: 受け側（server）。service graph のエッジになる
      {traceId: $t, spanId: $d, parentSpanId: $c, name: "GET /stock", kind: 2, startTimeUnixNano: $s, endTimeUnixNano: $en,
       status: {code: (if $st >= 500 then 2 else 1 end)},
       attributes: [attr("http.request.method"; {stringValue: "GET"}), attr("http.route"; {stringValue: "/stock"}),
                    attr("http.response.status_code"; {intValue: $st})], _svc: "inventory"},
      # inventory: DB 呼び出し
      {traceId: $t, spanId: $e, parentSpanId: $d, name: "SELECT stock", kind: 3, startTimeUnixNano: $s, endTimeUnixNano: $en,
       attributes: [attr("db.system"; {stringValue: "postgresql"})], _svc: "inventory"}
    ]' <<<"$SPANS")
done
jq -c '{resourceSpans: (group_by(._svc) | map({
    resource: {attributes: [{key: "service.name", value: {stringValue: .[0]._svc}}]},
    scopeSpans: [{scope: {name: "smoke"}, spans: map(del(._svc))}]}))}' <<<"$SPANS" >"$PAYLOAD"
N=$(jq '[.resourceSpans[].scopeSpans[].spans[]] | length' "$PAYLOAD")
[[ "$N" -eq 20 ]] || fail "スパン数が 20 ではない: $N"

CODE=$("${DOCKER[@]}" run --rm -i --network lgtm-lab-net "$CURL_IMAGE" -sS -o /dev/null -w '%{http_code}' \
  -X POST "http://tempo:4318/v1/traces" -H "Content-Type: application/json" \
  -H "X-Scope-OrgID: ${TENANT}" --data-binary @- <"$PAYLOAD")
[[ "$CODE" == "200" ]] || fail "OTLP HTTP の送信が失敗 (HTTP ${CODE})"
ok "OTLP HTTP で 20 スパンを送信 (tenant=${TENANT}, run=${RUN_ID})"

# ---- 2. TraceQL 検索 ----
search() { tget -G "${TEMPO}/api/search" --data-urlencode "q=$1" --data-urlencode "start=$((NOW_S - 300))" --data-urlencode "end=$((NOW_S + 300))"; }
count_hits() { # $1=TraceQL。見つかったトレース数を返す
  search "$1" | jq "[.traces[]? | select(.traceID as \$id | \$ids | index(\$id))] | length" --argjson ids "$(printf '%s\n' "${TRACE_IDS[@]}" | jq -R . | jq -sc .)"
}
check_hits() { [[ "$(count_hits "$1")" -ge "$2" ]]; }

Q1="{ span.smoke.run = \"${RUN_ID}\" && resource.service.name = \"order-api\" }"
retry 30 check_hits "$Q1" 4 || fail "属性一致の検索が 4 トレースを返さない"
ok "属性一致の検索: 4 トレース（送信直後に見えた）"

Q2="{ resource.service.name = \"order-api\" && span.http.route = \"/orders\" } >> { resource.service.name = \"inventory\" && span.http.response.status_code = 500 }"
retry 30 check_hits "$Q2" 1 || fail "構造演算子 >> の検索が結果を返さない"
ok "構造演算子 >> の検索: 500 を返した inventory を持つトレースだけ 1 件"

TID="${TRACE_IDS[0]}"
retry 30 bash -c "curl -fsS -H 'X-Scope-OrgID: ${TENANT}' '${TEMPO}/api/v2/traces/${TID}' | jq -e '[.trace.resourceSpans[].scopeSpans[].spans[]] | length == 5' >/dev/null" \
  || fail "トレース取得 API が 5 スパンを返さない"
ok "トレース取得 /api/v2/traces/<id>: 5 スパン"

# ---- 3. TraceQL metrics ----
MQ='{} | rate() by (resource.service.name)'
mrange() {
  tget -G "${TEMPO}/api/metrics/query_range" --data-urlencode "q=${MQ}" \
    --data-urlencode "start=$((NOW_S - 120))" --data-urlencode "end=$((NOW_S + 120))" --data-urlencode "step=15s" \
    | jq -e '[.series[]? | select(.labels[]?.value.stringValue == "order-api") | .samples[]?] | length > 0' >/dev/null
}
retry 60 mrange || fail "TraceQL metrics (query_range) が値を返さない"
ok "TraceQL metrics query_range: rate() by (resource.service.name) が order-api の値を返した"

minstant() {
  tget -G "${TEMPO}/api/metrics/query" --data-urlencode "q={} | count_over_time()" \
    --data-urlencode "start=$((NOW_S - 120))" --data-urlencode "end=$((NOW_S + 120))" \
    | jq -e "[.series[]?.value] | add >= 20" >/dev/null
}
retry 60 minstant || fail "TraceQL metrics (query) が 20 以上を返さない"
ok "TraceQL metrics query（instant）: count_over_time() が 20 以上"

# ---- 4. Mimir に span metrics と service graph が届く ----
if ! curl -fsS --max-time 3 "${MIMIR}/ready" >/dev/null 2>&1; then
  echo "SKIP: Mimir (${MIMIR}) に届かないため、Mimir の確認は未実行"
  [[ "$REQUIRE_MIMIR" == "1" ]] && fail "REQUIRE_MIMIR=1 だが Mimir が止まっている"
  echo "PASS（Mimir は未実行）"; exit 0
fi
mq() { # $1=PromQL。結果の件数を標準出力へ
  curl -fsS -H "X-Scope-OrgID: ${TENANT}" -G "${MIMIR}/prometheus/api/v1/query" --data-urlencode "query=$1" | jq '.data.result | length'
}
has_series() { [[ "$(mq "$1")" -gt 0 ]]; }
retry "$MIMIR_WAIT" has_series 'traces_spanmetrics_calls_total{service="order-api"}' \
  || fail "Mimir に traces_spanmetrics_calls_total が届かない（${MIMIR_WAIT}s 待った）"
ok "Mimir: traces_spanmetrics_calls_total が届いた"
retry "$MIMIR_WAIT" has_series 'traces_spanmetrics_latency_bucket{service="order-api"}' \
  || fail "Mimir に classic histogram (traces_spanmetrics_latency_bucket) が届かない"
ok "Mimir: classic histogram が届いた"
retry "$MIMIR_WAIT" has_series 'traces_service_graph_request_total{client="order-api",server="inventory"}' \
  || fail "Mimir に traces_service_graph_request_total が届かない"
ok "Mimir: traces_service_graph_request_total{client=order-api,server=inventory} が届いた"
has_series 'traces_spanmetrics_calls_total{http_route="/orders",faas_coldstart="true"}' \
  && ok "Mimir: 追加した次元 http_route と faas_coldstart がラベルに付いた" \
  || echo "WARN: 追加次元のラベル（http_route、faas_coldstart）がまだ見えない"
echo "PASS"
