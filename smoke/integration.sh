#!/usr/bin/env bash
# Alloy に OTLP（HTTP, JSON）でログ・トレース・メトリクスを 1 件ずつ送り、
# Loki・Tempo・Mimir のテナント team-a で読み戻す。終了コード 0 が合格。
# 必要なもの: curl, jq, openssl（trace id の生成）
set -euo pipefail

ALLOY="${ALLOY_URL:-http://127.0.0.1:34318}"
LOKI="${LOKI_URL:-http://127.0.0.1:13100}"
TEMPO="${TEMPO_URL:-http://127.0.0.1:13200}"
MIMIR="${MIMIR_URL:-http://127.0.0.1:19009}"
TENANT="${TENANT:-team-a}"
WAIT="${WAIT_SEC:-60}"

run_id="r$(date +%s)$RANDOM"
trace_id=$(openssl rand -hex 16)
span_id=$(openssl rand -hex 8)
now_ns=$(($(date +%s) * 1000000000))
end_ns=$((now_ns + 50000000))
res='{"attributes":[{"key":"service.name","value":{"stringValue":"smoke-integration"}}]}'
fail=0

post() { # $1=path $2=body
  curl -fsS -o /dev/null -w "POST $1 -> %{http_code}\n" -X POST "$ALLOY$1" -H 'Content-Type: application/json' -d "$2"
}
# 一定時間、コマンドが成功するまで繰り返す
retry() { local i; for ((i = 0; i < WAIT; i += 3)); do "$@" && return 0; sleep 3; done; return 1; }

post /v1/logs "$(jq -n --argjson r "$res" --arg t "$trace_id" --arg s "$span_id" --arg id "$run_id" --arg ts "$now_ns" '
  {resourceLogs:[{resource:$r,scopeLogs:[{logRecords:[{timeUnixNano:$ts,severityText:"INFO",
   body:{stringValue:("smoke log " + $id)},traceId:$t,spanId:$s,
   attributes:[{key:"run_id",value:{stringValue:$id}}]}]}]}]}')"

post /v1/traces "$(jq -n --argjson r "$res" --arg t "$trace_id" --arg s "$span_id" --arg id "$run_id" --arg a "$now_ns" --arg b "$end_ns" '
  {resourceSpans:[{resource:$r,scopeSpans:[{scope:{name:"smoke"},spans:[{traceId:$t,spanId:$s,name:"smoke-span",kind:1,
   startTimeUnixNano:$a,endTimeUnixNano:$b,
   attributes:[{key:"run_id",value:{stringValue:$id}}]}]}]}]}')"

post /v1/metrics "$(jq -n --argjson r "$res" --arg id "$run_id" --arg ts "$now_ns" '
  {resourceMetrics:[{resource:$r,scopeMetrics:[{metrics:[{name:"smoke_integration_gauge",
   gauge:{dataPoints:[{timeUnixNano:$ts,asDouble:42,
   attributes:[{key:"run_id",value:{stringValue:$id}}]}]}}]}]}]}')"

check_loki() {
  curl -fsS -G "$LOKI/loki/api/v1/query_range" -H "X-Scope-OrgID: $TENANT" \
    --data-urlencode 'query={service_name="smoke-integration"} |= "'"$run_id"'"' \
    --data-urlencode "start=$((now_ns - 300000000000))" --data-urlencode "end=$((now_ns + 300000000000))" |
    jq -e '.data.result | length > 0' >/dev/null
}
check_tempo() {
  curl -fsS "$TEMPO/api/v2/traces/$trace_id" -H "X-Scope-OrgID: $TENANT" |
    jq -e '(.trace.resourceSpans // .batches // []) | length > 0' >/dev/null
}
check_mimir() {
  curl -fsS -G "$MIMIR/prometheus/api/v1/query" -H "X-Scope-OrgID: $TENANT" \
    --data-urlencode "query=smoke_integration_gauge{run_id=\"$run_id\"}" |
    jq -e '.data.result | length > 0' >/dev/null
}

for name in loki tempo mimir; do
  if retry "check_$name"; then echo "OK: $name でテナント $TENANT のデータを読み戻せた"; else echo "NG: $name で読み戻せない"; fail=1; fi
done
exit "$fail"
