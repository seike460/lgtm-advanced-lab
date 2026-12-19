#!/usr/bin/env bash
# E12: 4 構成（V0〜V3）を測り、results/e12.json を書く。Grafana Cloud（読み取り込み）が前提。
#  段階 1: コールド 16 回 / ウォーム 100 回 / 最後の呼び出し 3 回（4 構成を並列）
#  段階 2 (B): 最初の 1 回がいつ届くか（V3 は各 10 回、V2 は各 5 回）
#  段階 3 (C1): 手元から 1 回ずつ呼ぶ待ち時間 40 周
#  最後に (A) trace_id ごとに Tempo を引く、(C2) CloudWatch メトリクスを取る
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_backend
if [ "$BACKEND" != grafana-cloud ] || [ "$CAN_READ" != 1 ]; then
  echo "measure.sh は Grafana Cloud の送信先と読み取りの情報が必要です（README を参照）" >&2; exit 2
fi

N_COLD="${N_COLD:-16}"; N_WARM="${N_WARM:-100}"; N_LAST="${N_LAST:-3}"
N_B_V3="${N_B_V3:-10}"; N_B_V2="${N_B_V2:-5}"; N_C1="${N_C1:-40}"
# 生データ（trace_id と数字だけ。秘密情報は入らない）は .raw/ に残す。再集計は report.py に OUT=.raw/... を渡す
OUT="$EXP_DIR/.raw/$(date -u +%Y%m%dT%H%M%SZ)"; mkdir -p "$OUT"; chmod 700 "$OUT"
T_START=$(date +%s)

now_ms() { python3 -c 'import time;print(int(time.time()*1000))'; }

TEMPO_UID=$(curl -sS -m 20 -H "Authorization: Bearer $GC_GRAFANA_TOKEN" "$GC_GRAFANA_URL/api/datasources" \
  | jq -r '[.[]|select(.type=="tempo")][0].uid')

# trace_id のトレースの、本文にあるスパンの数（v2 API は、トレースが無くても 200 と空の本文を返すため、スパンを数える）
trace_spans() {
  curl -sS -m 20 -H "Authorization: Bearer $GC_GRAFANA_TOKEN" \
    "$GC_GRAFANA_URL/api/datasources/proxy/uid/$TEMPO_UID/api/v2/traces/$1" 2>/dev/null \
    | jq '[..|objects|select(has("spanId"))]|length' 2>/dev/null || echo 0
}

# 関数を 1 回呼び、REPORT 行から「Init Duration Duration Billed MaxMem trace_id」を出す
invoke_report() {
  local fn="$1" i line tid
  for i in 1 2; do
    line=$(aws_ lambda invoke --function-name "$fn" --log-type Tail --payload '{}' \
      --cli-binary-format raw-in-base64-out "${OUT:?}/$fn.resp" --query LogResult --output text \
      | base64 -d | grep '^REPORT' || true)
    [ -n "$line" ] && break
  done
  [ -n "$line" ] || { echo "REPORT 行が取れません: $fn" >&2; return 1; }
  tid=$(jq -r '.trace_id // "-"' "${OUT:?}/$fn.resp" 2>/dev/null || echo -)
  echo "$(awk -F'\t' '{for(i=1;i<=NF;i++){n=split($i,a,": "); k[a[1]]=a[2]}
    printf "%s %s %s %s", (("Init Duration" in k)?k["Init Duration"]+0:"-"), k["Duration"]+0, k["Billed Duration"]+0, k["Max Memory Used"]+0}' <<<"$line") $tid"
}

# 環境変数を書き換えて更新完了を待つ（実行環境が作り直され、次の呼び出しがコールドスタートになる）
force_cold() {
  local fn="$1" cur cfg="${OUT:?}/$1.cfg.json"
  cur=$(aws_ lambda get-function-configuration --function-name "$fn" --query 'Environment.Variables' --output json)
  jq -n --arg fn "$fn" --argjson v "${cur:-null}" --arg n "$(now_ms)" \
    '{FunctionName:$fn,Environment:{Variables:(($v // {}) + {COLD_NONCE:$n})}}' > "$cfg"
  aws_ lambda update-function-configuration --cli-input-json "file://$cfg" >/dev/null
  : > "$cfg"
  aws_ lambda wait function-updated-v2 --function-name "$fn"
}

# 段階 1
run_variant() {
  local v="$1" fn="lgtm-lab-e12-$1" i r tid t0 w n=0
  : > "$OUT/$v.cold.tsv"; : > "$OUT/$v.warm.tsv"; : > "$OUT/$v.vis.txt"; : > "$OUT/$v.calls.tsv"
  force_cold "$fn"; sleep 20
  for i in $(seq 1 "$N_COLD"); do
    force_cold "$fn"; r=$(invoke_report "$fn"); n=$((n+1))
    echo "$r" >> "$OUT/$v.cold.tsv"; echo "cold $i ${r##* }" >> "$OUT/$v.calls.tsv"
    echo "[$v] cold $i: $r" >&2
  done
  for i in $(seq 1 "$N_WARM"); do
    r=$(invoke_report "$fn"); n=$((n+1))
    echo "$r" >> "$OUT/$v.warm.tsv"; echo "warm $i ${r##* }" >> "$OUT/$v.calls.tsv"
  done
  # 最後の呼び出し（20 秒あけて 1 回だけ呼び、見えるまでの秒数を測る）
  for i in $(seq 1 "$N_LAST"); do
    sleep 20
    r=$(invoke_report "$fn"); n=$((n+1)); tid=${r##* }
    echo "last $i $tid" >> "$OUT/$v.calls.tsv"
    if [ "$tid" != "-" ]; then
      t0=$(date +%s); w=-1
      while [ $(( $(date +%s) - t0 )) -lt 90 ]; do
        if [ "$(trace_spans "$tid")" -gt 0 ]; then w=$(( $(date +%s) - t0 )); break; fi
        sleep 2
      done
      echo "$w" >> "$OUT/$v.vis.txt"
      echo "[$v] last $i visible_after: ${w}s" >&2
    fi
  done
  echo "$n" > "$OUT/$v.inv"
}

# 段階 2: 最初の 1 回はいつ届くか
run_b() {
  local v="$1" n="$2" fn="lgtm-lab-e12-$1" i r t1 t2 s s2 arr1 a1 a2 arr t
  : > "$OUT/$v.b1.tsv"; : > "$OUT/$v.b2.tsv"
  for i in $(seq 1 "$n"); do   # B1: 1 回呼ぶ → 60 秒待つ → 2 回目を呼ぶ → 30 秒見る
    force_cold "$fn"; r=$(invoke_report "$fn"); t1=${r##* }; s=$(date +%s); arr1=-1
    while [ $(( $(date +%s) - s )) -lt 60 ]; do
      if [ "$(trace_spans "$t1")" -gt 0 ]; then arr1=$(( $(date +%s) - s )); break; fi
      sleep 2
    done
    r=$(invoke_report "$fn"); t2=${r##* }; s2=$(date +%s); a1=-1; a2=-1
    if [ "$arr1" -ge 0 ]; then a1=0; fi
    while [ $(( $(date +%s) - s2 )) -lt 30 ]; do
      if [ "$a1" -lt 0 ] && [ "$(trace_spans "$t1")" -gt 0 ]; then a1=$(( $(date +%s) - s2 )); fi
      if [ "$a2" -lt 0 ] && [ "$(trace_spans "$t2")" -gt 0 ]; then a2=$(( $(date +%s) - s2 )); fi
      if [ "$a1" -ge 0 ] && [ "$a2" -ge 0 ]; then break; fi
      sleep 2
    done
    echo "$arr1 $a1 $a2" >> "$OUT/$v.b1.tsv"; echo "[$v] B1 $i: $arr1 $a1 $a2" >&2
  done
  for i in $(seq 1 "$n"); do   # B2: 1 回呼ぶ → すぐ環境を捨てる → 90 秒見る
    force_cold "$fn"; r=$(invoke_report "$fn"); t=${r##* }
    force_cold "$fn"; s=$(date +%s); arr=-1
    while [ $(( $(date +%s) - s )) -lt 90 ]; do
      if [ "$(trace_spans "$t")" -gt 0 ]; then arr=$(( $(date +%s) - s )); break; fi
      sleep 2
    done
    echo "$arr" >> "$OUT/$v.b2.tsv"; echo "[$v] B2 $i: $arr" >&2
  done
}

# 段階 3: 手元から 1 回ずつ呼ぶ待ち時間（CLI の起動時間は全構成に同じだけ乗る）
run_c1() {
  local lap v s e
  : > "$OUT/c1.tsv"
  for lap in $(seq 1 "$N_C1"); do
    for v in $VARIANTS; do
      s=$(now_ms)
      aws_ lambda invoke --function-name "lgtm-lab-e12-$v" --payload '{}' --cli-binary-format raw-in-base64-out "$OUT/c1.resp" >/dev/null
      e=$(now_ms)
      echo "$lap $v $(( e - s ))" >> "$OUT/c1.tsv"
    done
  done
}

# C2: CloudWatch メトリクスの p50 と件数（window: 開始 終了 の epoch 秒）
cw_p50() {
  local fn="$1" metric="$2" s="$3" e="$4" s0 p
  s0=$(( s / 60 * 60 )); p=$(( ( (e - s0) / 60 + 1 ) * 60 ))
  aws_ cloudwatch get-metric-statistics --namespace AWS/Lambda --metric-name "$metric" \
    --dimensions "Name=FunctionName,Value=$fn" \
    --start-time "$(date -u -r "$s0" +%Y-%m-%dT%H:%M:%SZ)" --end-time "$(date -u -r $((s0 + p)) +%Y-%m-%dT%H:%M:%SZ)" \
    --period "$p" --statistics SampleCount --extended-statistics p50 --output json \
    | jq -c '(.Datapoints|sort_by(-.SampleCount)|.[0]) as $d | if $d==null then null else {n:$d.SampleCount,p50:$d.ExtendedStatistics.p50} end'
}

T1S=$(date +%s)
for v in $VARIANTS; do run_variant "$v" & done
wait
T1E=$(date +%s)

run_b v3 "$N_B_V3" & run_b v2 "$N_B_V2" & wait

C1S=$(date +%s); run_c1; C1E=$(date +%s)

# 古い実行環境の送信を待ってから、trace_id ごとに Tempo を引く
sleep 60
for v in v1 v2 v3; do
  ( : > "$OUT/$v.a.tsv"
    while read -r stage idx tid; do
      echo "$stage $tid $(trace_spans "$tid")" >> "$OUT/$v.a.tsv"
    done < "$OUT/$v.calls.tsv" ) &
done
wait
NEG=$(trace_spans "$(openssl rand -hex 16)")
echo "$NEG" > "$OUT/negctl.txt"

# C2: 反映まで数分かかるので、件数がそろうまで待つ（最大 4 回）
for t in 1 2 3 4; do
  sleep 90
  ok=1
  for v in $VARIANTS; do
    n=$(cw_p50 "lgtm-lab-e12-$v" Duration "$T1S" "$T1E" | jq -r '.n // 0')
    [ "${n%.*}" -ge "$(cat "$OUT/$v.inv")" ] || ok=0
  done
  [ "$ok" = 1 ] && break
done
: > "$OUT/c2.jsonl"
for w in p1 c1; do
  if [ "$w" = p1 ]; then ws=$T1S; we=$T1E; else ws=$C1S; we=$C1E; fi
  for v in $VARIANTS; do
    jq -cn --arg w "$w" --arg v "$v" \
      --argjson d "$(cw_p50 "lgtm-lab-e12-$v" Duration "$ws" "$we")" \
      --argjson p "$(cw_p50 "lgtm-lab-e12-$v" PostRuntimeExtensionsDuration "$ws" "$we")" \
      '{window:$w,variant:$v,duration:$d,post_runtime_ext:$p}' >> "$OUT/c2.jsonl"
  done
done

DURATION=$(( $(date +%s) - T_START ))
BACKEND="$BACKEND" RUN_ID="$(cat "$EXP_DIR/.run_id" 2>/dev/null || echo unknown)" DURATION="$DURATION" \
  N_COLD="$N_COLD" N_WARM="$N_WARM" N_LAST="$N_LAST" N_B_V3="$N_B_V3" N_B_V2="$N_B_V2" N_C1="$N_C1" \
  OUT="$OUT" ROOT="$ROOT" python3 "$EXP_DIR/report.py"
