#!/usr/bin/env bash
# E8: SLO の複数ウィンドウ・バーンレートアラート。リポジトリ直下から bash experiments/e08-slo-burn/run.sh
# 予定表は E08_SCHEDULE で短くできる（例: normal:60:0.0005,outage:120:0.02,recovery:90:0.0005）
set -euo pipefail
cd "$(dirname "$0")/../.."
D=experiments/e08-slo-burn
export RUN_ID="r$(date +%s)"
export E08_SCHEDULE=${E08_SCHEDULE:-normal:300:0.0005,outage:480:0.02,recovery:360:0.0005}
M=${MIMIR_URL:-http://127.0.0.1:19009}
DC=(docker compose -p lgtm-lab-e08 -f "$D/compose.yaml" --project-directory .)
cleanup() { "${DC[@]}" down -v >/dev/null 2>&1 || true; }
trap cleanup EXIT

curl -sf "$M/ready" >/dev/null || { echo "mimir が起動していません"; exit 1; }
mkdir -p "$D/.gen"
sed "s/__RUN_ID__/$RUN_ID/g" "$D/prometheus.yml" > "$D/.gen/prometheus.yml"
sed "s/__RUN_ID__/$RUN_ID/g" "$D/rules.yaml" > "$D/.gen/rules.yaml"

H=(-H "X-Scope-OrgID: e08-slo")
# alertmanager の設定（テナント e08-slo）
curl -sf "${H[@]}" -X POST --data-binary @"$D/alertmanager.yaml" "$M/api/v1/alerts" >/dev/null
# ruler にルールを載せる（前回のものは消す）
curl -s "${H[@]}" -X DELETE "$M/prometheus/config/v1/rules/e08" >/dev/null || true
curl -sf "${H[@]}" -X POST -H 'Content-Type: application/yaml' --data-binary @"$D/.gen/rules.yaml" \
  "$M/prometheus/config/v1/rules/e08" >/dev/null

"${DC[@]}" up -d prom generator >/dev/null
for _ in $(seq 30); do curl -sf http://127.0.0.1:13808/schedule >/dev/null && break; sleep 1; done

python3 "$D/measure.py"
