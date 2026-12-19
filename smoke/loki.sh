#!/usr/bin/env bash
# Loki の動作確認。終了コード 0 が合格。curl と jq だけで書く。
# Mimir が動いていなければ、remote write の確認だけ「未実行」として飛ばす（MIMIR_REQUIRED=1 で必須にできる）。
set -euo pipefail

LOKI=${LOKI:-http://127.0.0.1:13100}
MIMIR=${MIMIR:-http://127.0.0.1:19009}
RUN=$(date +%s)
NOW_NS=$(( $(date +%s) * 1000000000 ))
fail() { echo "NG: $*" >&2; exit 1; }
ok() { echo "OK: $*"; }

# 1. 起動確認
curl -fsS "$LOKI/ready" | grep -q ready || fail "loki が ready でない"
ok "ready"

# 2. JSON push（テナント team-a）
curl -fsS -o /dev/null -H "X-Scope-OrgID: team-a" -H 'Content-Type: application/json' \
  "$LOKI/loki/api/v1/push" -d "{\"streams\":[{\"stream\":{\"service_name\":\"smoke-json\",\"run\":\"$RUN\"},\"values\":[[\"$NOW_NS\",\"hello json $RUN\"]]}]}"
ok "JSON push"

# 3. OTLP(JSON) push。request.id をリソース属性として N 種類送る
otlp_body() { # $1=属性値の個数
  jq -n --arg now "$NOW_NS" --arg run "$RUN" --argjson n "$1" '{resourceLogs:[range($n) as $i | {
    resource:{attributes:[
      {key:"service.name",value:{stringValue:("smoke-otlp-"+$run)}},
      {key:"request.id",value:{stringValue:("req-"+$run+"-"+($i|tostring))}}]},
    scopeLogs:[{logRecords:[{timeUnixNano:$now,severityText:"INFO",body:{stringValue:("otlp line "+($i|tostring))},
      attributes:[{key:"http.route",value:{stringValue:"/orders"}}]}]}]}]}'
}
for t in e01-label e01-sm; do
  otlp_body 20 | curl -fsS -o /dev/null -H "X-Scope-OrgID: $t" -H 'Content-Type: application/json' \
    "$LOKI/otlp/v1/logs" -d @-
done
ok "OTLP push (e01-label, e01-sm)"
sleep 2

# 4. structured metadata が返ること（http.route は既定で structured metadata）
R=$(curl -fsS -G -H "X-Scope-OrgID: e01-sm" -H 'X-Loki-Response-Encoding-Flags: categorize-labels' \
  "$LOKI/loki/api/v1/query_range" --data-urlencode "query={service_name=\"smoke-otlp-$RUN\"}" --data-urlencode 'limit=5')
echo "$R" | jq -e '[.data.result[].values[][2].structuredMetadata // empty | select(has("http_route"))] | length > 0' >/dev/null \
  || fail "structured metadata が返らない: $R"
ok "structured metadata が返る"

# 5. ストリーム数の違い。label 側は request_id がラベルになり 20、sm 側は 1
START=$(( NOW_NS - 600*1000000000 )); END=$(( NOW_NS + 600*1000000000 ))
# index/stats はフラッシュ前のデータを数えない（0 が返る）。series API でストリーム数を数える
streams() { curl -fsS -G -H "X-Scope-OrgID: $1" "$LOKI/loki/api/v1/series" \
  --data-urlencode "match[]={service_name=\"smoke-otlp-$RUN\"}" --data-urlencode "start=$START" --data-urlencode "end=$END" | jq '.data | length'; }
SL=$(streams e01-label); SS=$(streams e01-sm)
echo "streams: e01-label=$SL e01-sm=$SS"
[ "$SL" -ge 20 ] && [ "$SS" -eq 1 ] || fail "ストリーム数が想定と違う"
ok "ストリーム数が違う (label=$SL, sm=$SS)"

# 6. 問い合わせの統計（実行時間と走査バイト数）
curl -fsS -G -H "X-Scope-OrgID: e01-sm" "$LOKI/loki/api/v1/query_range" \
  --data-urlencode "query={service_name=\"smoke-otlp-$RUN\"} |= \"otlp\"" --data-urlencode "start=$START" --data-urlencode "end=$END" \
  | jq -e '.data.stats.summary | (.execTime != null) and (.totalBytesProcessed != null)' >/dev/null \
  || fail "stats に実行時間・走査バイト数がない"
ok "stats に execTime と totalBytesProcessed がある"

# 7. テナントをまたぐ問い合わせ
curl -fsS -o /dev/null -H "X-Scope-OrgID: team-a" -H 'Content-Type: application/json' "$LOKI/loki/api/v1/push" \
  -d "{\"streams\":[{\"stream\":{\"service_name\":\"smoke-x\"},\"values\":[[\"$NOW_NS\",\"x team-a $RUN\"]]}]}"
curl -fsS -o /dev/null -H "X-Scope-OrgID: team-b" -H 'Content-Type: application/json' "$LOKI/loki/api/v1/push" \
  -d "{\"streams\":[{\"stream\":{\"service_name\":\"smoke-x\"},\"values\":[[\"$NOW_NS\",\"x team-b $RUN\"]]}]}"
sleep 1
N=$(curl -fsS -G -H "X-Scope-OrgID: team-a|team-b" "$LOKI/loki/api/v1/query_range" \
  --data-urlencode "query={service_name=\"smoke-x\"} |= \"$RUN\"" --data-urlencode "start=$START" --data-urlencode "end=$END" \
  | jq '[.data.result[].stream.__tenant_id__] | unique | length')
[ "$N" -eq 2 ] || fail "テナントをまたぐ問い合わせで 2 テナント分が返らない (N=$N)"
ok "テナントをまたぐ問い合わせ"

# 8. volume API と pattern API
curl -fsS -G -H "X-Scope-OrgID: e01-sm" "$LOKI/loki/api/v1/index/volume" \
  --data-urlencode 'query={service_name=~".+"}' --data-urlencode "start=$START" --data-urlencode "end=$END" \
  | jq -e '.data.result | length > 0' >/dev/null || fail "volume API が空"
ok "volume API"
curl -fsS -G -H "X-Scope-OrgID: e01-sm" "$LOKI/loki/api/v1/patterns" \
  --data-urlencode "query={service_name=\"smoke-otlp-$RUN\"}" --data-urlencode "start=$START" --data-urlencode "end=$END" \
  | jq -e '.status == "success"' >/dev/null || fail "patterns API が失敗"
ok "patterns API が応答"

# 9. ruler API でルールが見える
curl -fsS -H "X-Scope-OrgID: team-a" "$LOKI/loki/api/v1/rules" | grep -q 'lab:log_lines:rate1m' \
  || fail "ruler API にルールがない"
ok "ruler API にルールがある"

# 10. 上限超過の拒否。e09-noisy は 1,000 ストリームまで
jq -n --arg now "$NOW_NS" '{streams:[range(1100) as $i | {stream:{service_name:"noisy",id:($i|tostring)},values:[[$now,"x"]]}]}' > "${TMPDIR:-/tmp}/loki-noisy.json"
CODE=$(curl -sS -o "${TMPDIR:-/tmp}/loki-noisy.out" -w '%{http_code}' -H "X-Scope-OrgID: e09-noisy" -H 'Content-Type: application/json' \
  "$LOKI/loki/api/v1/push" --data-binary @"${TMPDIR:-/tmp}/loki-noisy.json")
echo "noisy push: HTTP $CODE: $(head -c 200 "${TMPDIR:-/tmp}/loki-noisy.out")"
[ "$CODE" = "429" ] || fail "上限超過が拒否されない (HTTP $CODE)"
ok "ストリーム上限超過は 429 で拒否"

# 11. recording rule の系列が Mimir に届く
if curl -fsS "$MIMIR/ready" >/dev/null 2>&1; then
  for _ in $(seq 1 24); do
    curl -fsS -o /dev/null -H "X-Scope-OrgID: team-a" -H 'Content-Type: application/json' "$LOKI/loki/api/v1/push" \
      -d "{\"streams\":[{\"stream\":{\"service_name\":\"smoke-json\"},\"values\":[[\"$(( $(date +%s) * 1000000000 ))\",\"keep $RUN\"]]}]}"
    V=$(curl -fsS -G -H "X-Scope-OrgID: team-a" "$MIMIR/prometheus/api/v1/query" \
      --data-urlencode 'query=lab:log_lines:rate1m' | jq '.data.result | length')
    [ "$V" -gt 0 ] && { ok "Mimir に lab:log_lines:rate1m が届いた"; exit 0; }
    sleep 5
  done
  fail "Mimir に recording rule の系列が届かない"
else
  [ "${MIMIR_REQUIRED:-0}" = 1 ] && fail "Mimir に届かない"
  echo "未実行: Mimir ($MIMIR) が動いていないため remote write の確認を飛ばした"
fi
