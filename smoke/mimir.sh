#!/usr/bin/env bash
# Mimir の煙テスト。終了コード 0 が合格（curl と jq だけで書く）
# 前提: compose/mimir.yaml が起動済みで、ホストから 127.0.0.1:19009 に届くこと
set -uo pipefail

M=${MIMIR_URL:-http://127.0.0.1:19009}
RUNTIME_FILE=${MIMIR_RUNTIME_FILE:-config/mimir/runtime.yaml}
FAIL=0
pass() { echo "PASS: $*"; }
fail() { echo "FAIL: $*"; FAIL=1; }
check() { # check "説明" 条件コマンド...
  local msg=$1; shift
  if "$@" >/dev/null 2>&1; then pass "$msg"; else fail "$msg"; fi
}
now_ns() { echo "$(date +%s)000000000"; }
q() { # q テナント クエリ -> 結果の JSON
  curl -s -H "X-Scope-OrgID: $1" "$M/prometheus/api/v1/query" --data-urlencode "query=$2"
}
qcount() { q "$1" "$2" | jq -r '.data.result[0].value[1] // "0"'; }
otlp() { # otlp テナント JSON -> HTTP ステータス（本文は $OTLP_BODY に残す）
  curl -s -o "$OTLP_BODY" -w '%{http_code}' -H "X-Scope-OrgID: $1" -H 'Content-Type: application/json' \
    --data "$2" "$M/otlp/v1/metrics"
}
retry() { # retry 回数 コマンド... 5 秒おきに再試行
  local n=$1; shift
  for _ in $(seq "$n"); do "$@" && return 0; sleep 5; done; return 1
}

# runtime.yaml は動かして書き換えるので、終了時に元へ戻す
ORIG_RUNTIME=$(cat "$RUNTIME_FILE")
OTLP_BODY=$(mktemp)
trap 'printf "%s\n" "$ORIG_RUNTIME" > "$RUNTIME_FILE"; rm -f "$OTLP_BODY"' EXIT

echo "== 0. 起動確認（Kafka なしの monolithic）"
retry 24 curl -sf "$M/ready" -o /dev/null && pass "ready" || { fail "ready"; exit 1; }
# ingest storage が無効（classic モード）であること
check "ingest storage 無効" bash -c "curl -s $M/config | grep -A1 'ingest_storage:' | grep -q 'enabled: false'"

NOW=$(now_ns)
TRACE=0af7651916cd43dd8448eb211c80319c
SPAN=b7ad6b7169203331

hist_json() { # hist_json サービス名 -> native(exponential) と classic を 1 リクエストに入れる
  cat <<JSON
{"resourceMetrics":[{"resource":{"attributes":[{"key":"service.name","value":{"stringValue":"$1"}}]},
"scopeMetrics":[{"metrics":[
{"name":"lab_latency_native","exponentialHistogram":{"aggregationTemporality":2,"dataPoints":[
 {"timeUnixNano":"$NOW","startTimeUnixNano":"$NOW","count":"10","sum":5.0,"scale":3,"zeroCount":"0",
  "positive":{"offset":0,"bucketCounts":["3","3","4"]},
  "exemplars":[{"timeUnixNano":"$NOW","asDouble":0.5,"traceId":"$TRACE","spanId":"$SPAN"}]}]}},
{"name":"lab_latency_classic","histogram":{"aggregationTemporality":2,"dataPoints":[
 {"timeUnixNano":"$NOW","startTimeUnixNano":"$NOW","count":"10","sum":5.0,
  "explicitBounds":[0.005,0.01,0.025,0.05,0.1,0.25,0.5,1,2.5,5,10],
  "bucketCounts":["0","1","1","1","1","1","2","1","1","1","0","0"],
  "exemplars":[{"timeUnixNano":"$NOW","asDouble":0.5,"traceId":"$TRACE","spanId":"$SPAN"}]}]}}
]}]}]}
JSON
}

echo "== 1. マルチテナントと runtime overrides の再読込"
check "テナントなしは拒否される" bash -c "[ \$(curl -s -o /dev/null -w '%{http_code}' $M/prometheus/api/v1/query --data-urlencode 'query=up') = 401 ]"
check "e09-noisy の上限が反映済み" bash -c "curl -s $M/runtime_config?mode=diff | grep -q 'max_global_series_per_user: 5000'"
printf '%s\n  e01-reload:\n    max_global_series_per_user: 1234\n' "$ORIG_RUNTIME" > "$RUNTIME_FILE"
check "再起動なしで追記が反映される" retry 6 bash -c "curl -s $M/runtime_config?mode=diff | grep -q 'max_global_series_per_user: 1234'"
printf '%s\n' "$ORIG_RUNTIME" > "$RUNTIME_FILE"

echo "== 2/3/4. OTLP 受け口、native histogram、exemplar"
for svc in svc-a svc-b svc-c; do
  [ "$(otlp team-a "$(hist_json $svc)")" = 200 ] && pass "OTLP 書き込み $svc" || fail "OTLP 書き込み $svc"
done
sleep 3
NATIVE=$(qcount team-a 'count({__name__="lab_latency_native"})')
CLASSIC=$(qcount team-a 'count({__name__=~"lab_latency_classic_(bucket|sum|count)"})')
echo "INFO: native histogram の系列数=${NATIVE}、classic histogram の系列数=$CLASSIC"
[ "$NATIVE" = 3 ] && pass "native histogram は 1 サービス 1 系列" || fail "native 系列数 (${NATIVE})"
[ "$CLASSIC" = 42 ] && pass "classic は 1 サービス 14 系列（bucket 12 + sum + count）" || fail "classic 系列数 (${CLASSIC})"
check "histogram_count が引ける" bash -c "[ \"\$(curl -s -H 'X-Scope-OrgID: team-a' $M/prometheus/api/v1/query --data-urlencode 'query=sum(histogram_count(lab_latency_native))' | jq -r '.data.result[0].value[1]')\" = 30 ]"
EX=$(curl -s -H 'X-Scope-OrgID: team-a' "$M/prometheus/api/v1/query_exemplars" \
  --data-urlencode 'query=lab_latency_classic_bucket' --data-urlencode "start=$(( $(date +%s) - 600 ))" --data-urlencode "end=$(( $(date +%s) + 60 ))")
[ "$(echo "$EX" | jq -r '.data[0].exemplars[0].labels.trace_id // empty')" = "$TRACE" ] && pass "exemplar から trace_id を取れる" || fail "exemplar: $(echo "$EX" | head -c 200)"

echo "== 2. remote write の受け口（Prometheus feeder 経由）"
if command -v docker >/dev/null 2>&1; then
  docker compose -p lgtm-lab-mimir -f compose/mimir.yaml --project-directory . --profile feeder up -d prom-feeder >/dev/null 2>&1
fi
check "remote write で up が届く" retry 12 bash -c "[ \"\$(curl -s -H 'X-Scope-OrgID: team-a' $M/prometheus/api/v1/query --data-urlencode 'query=count(up{job=\"prometheus\"})' | jq -r '.data.result[0].value[1] // \"0\"')\" != 0 ]"
check "remote write の生エンドポイントはテナントなしを拒否" bash -c "[ \$(curl -s -o /dev/null -w '%{http_code}' -X POST $M/api/v1/push) = 401 ]"

echo "== 5. テナントをまたぐ問い合わせ"
otlp team-b "$(hist_json svc-b1)" >/dev/null
sleep 3
CROSS=$(curl -s -H 'X-Scope-OrgID: team-a|team-b' "$M/prometheus/api/v1/query" \
  --data-urlencode 'query=count by (__tenant_id__) (lab_latency_native)')
echo "INFO: federation の結果=$(echo "$CROSS" | jq -c '[.data.result[] | {t: .metric.__tenant_id__, n: .value[1]}]')"
[ "$(echo "$CROSS" | jq '.data.result | length')" = 2 ] && pass "team-a|team-b を 1 回の問い合わせで引ける" || fail "federation"

echo "== 6. ruler と alertmanager"
# ruler API の本文は rule group 1 つ分（groups: で包まない）
RULES='name: lab-slo
interval: 10s
rules:
  - record: lab:latency_count:sum
    expr: sum(histogram_count(lab_latency_native))
  - alert: LabAlwaysFiring
    expr: vector(1)
    for: 0s
    labels:
      severity: page
    annotations:
      summary: 煙テスト用（常に発火）'
RC=$(curl -s -o /dev/null -w '%{http_code}' -H 'X-Scope-OrgID: team-a' -H 'Content-Type: application/yaml' \
  --data "$RULES" "$M/prometheus/config/v1/rules/lab")
[ "$RC" = 202 ] && pass "ルールを API で登録 (202)" || fail "ルール登録 ($RC)"
check "ルール一覧に出る" retry 6 bash -c "curl -s -H 'X-Scope-OrgID: team-a' $M/prometheus/api/v1/rules | jq -e '.data.groups[] | select(.name==\"lab-slo\")'"
check "recording rule の結果が引ける" retry 12 bash -c "[ \"\$(curl -s -H 'X-Scope-OrgID: team-a' $M/prometheus/api/v1/query --data-urlencode 'query=lab:latency_count:sum' | jq -r '.data.result | length')\" = 1 ]"
check "alert が alertmanager に届く" retry 12 bash -c "curl -s -H 'X-Scope-OrgID: team-a' $M/alertmanager/api/v2/alerts | jq -e '.[] | select(.labels.alertname==\"LabAlwaysFiring\")'"
curl -s -o /dev/null -X DELETE -H 'X-Scope-OrgID: team-a' "$M/prometheus/config/v1/rules/lab"

echo "== 7. カーディナリティ分析 API"
CARD() { curl -s -H 'X-Scope-OrgID: team-a' "$M/prometheus/api/v1/cardinality/$1"; }
check "label_names" bash -c "$(declare -f CARD); M=$M; CARD 'label_names?limit=5' | jq -e '.cardinality | length > 0'"
check "label_values" bash -c "$(declare -f CARD); M=$M; CARD 'label_values?label_names%5B%5D=__name__&limit=5' | jq -e '.labels[0].cardinality | length > 0'"
check "active_series" bash -c "$(declare -f CARD); M=$M; CARD 'active_series?selector=%7B__name__%3D~%22lab_latency.%2B%22%7D' | jq -e '.data | length > 0'"

echo "== 8. テナント上限（e09-noisy: 系列 5,000、レート 500/秒、バースト 2,000）"
gauges_json() { # gauges_json 開始番号 個数 -> 系列がすべて別になる gauge
  local points
  points=$(jq -nc --arg t "$(now_ns)" --argjson s "$1" --argjson n "$2" \
    '[range($s; $s+$n) | {timeUnixNano: $t, asDouble: 1, attributes: [{key: "id", value: {stringValue: (.|tostring)}}]}]')
  jq -nc --argjson p "$points" '{resourceMetrics:[{resource:{attributes:[{key:"service.name",value:{stringValue:"noisy"}}]},scopeMetrics:[{metrics:[{name:"noisy_gauge",gauge:{dataPoints:$p}}]}]}]}'
}
BIG=$(otlp e09-noisy "$(gauges_json 0 3000)")
[ "$BIG" = 429 ] && pass "バースト超過は 429 で拒否される" || fail "レート制限 ($BIG)"
REJECTED=0; ACCEPTED=0
for i in $(seq 0 15); do
  C=$(otlp e09-noisy "$(gauges_json $((i*400)) 400)")
  # OTLP は系列上限を超えても 200 を返し、本文の partial_success に拒否数を入れる
  R=$(jq -r '.partial_success.rejected_data_points // 0' "$OTLP_BODY" 2>/dev/null || echo 0)
  if [ "$C" = 200 ] && [ "$R" = 0 ]; then ACCEPTED=$((ACCEPTED+1)); else REJECTED=$((REJECTED+1)); LAST="HTTP $C 拒否 $R 点: $(jq -r '.partial_success.error_message // ""' "$OTLP_BODY" | cut -c1-90)"; fi
  sleep 1
done
echo "INFO: 400 系列 x 16 回（計 6,400 系列）→ 受理 ${ACCEPTED}、拒否 ${REJECTED}（最後の拒否=${LAST:-なし}）"
SER=$(qcount e09-noisy 'count({__name__="noisy_gauge"})')
echo "INFO: 保存された系列数=$SER"
[ "$REJECTED" -gt 0 ] && [ "${SER%.*}" -le 5000 ] && pass "系列上限（5,000）で書き込みが止まる" || fail "系列上限 (rejected=$REJECTED series=$SER)"
check "別テナント team-a は影響なし" bash -c "[ \"$(otlp team-a "$(hist_json svc-a)")\" = 200 ]"

echo "== 9. cost attribution（実験的）"
check "usage-metrics に tenant 別の系列数が出る" bash -c "curl -s $M/usage-metrics | grep -q 'cortex_ingester_attributed_active_series'"

echo "== 10. out-of-order の受け入れ窓（10 分）"
OOO=$(jq -nc --arg a "$(date +%s)000000000" --arg b "$(( $(date +%s) - 300 ))000000000" \
  '{resourceMetrics:[{resource:{attributes:[{key:"service.name",value:{stringValue:"ooo"}}]},scopeMetrics:[{metrics:[{name:"ooo_gauge",gauge:{dataPoints:[{timeUnixNano:$a,asDouble:1}]}}]}]}]}')
OLD=$(echo "$OOO" | jq -c --arg b "$(( $(date +%s) - 300 ))000000000" '.resourceMetrics[0].scopeMetrics[0].metrics[0].gauge.dataPoints[0].timeUnixNano=$b | .resourceMetrics[0].scopeMetrics[0].metrics[0].gauge.dataPoints[0].asDouble=2')
[ "$(otlp team-a "$OOO")" = 200 ] && [ "$(otlp team-a "$OLD")" = 200 ] && pass "5 分前のサンプルを後から書ける" || fail "out-of-order"

echo
[ "$FAIL" = 0 ] && echo "ALL PASS" || echo "SOME FAILED"
exit "$FAIL"
