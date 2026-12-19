#!/usr/bin/env bash
# Grafana の疎通確認。health、各データソースの health API、プラグイン（Drilldown アプリ）を確かめる。
# 終了コード 0 が合格。必要なもの: curl, jq
set -euo pipefail

GRAFANA="${GRAFANA_URL:-http://127.0.0.1:13000}"
fail=0
ng() { echo "NG: $*"; fail=1; }
ok() { echo "OK: $*"; }

# 1. Grafana 本体
ver=$(curl -fsS "$GRAFANA/api/health" | jq -r 'select(.database=="ok") | .version') || ver=""
[ -n "$ver" ] && ok "grafana health (version $ver)" || ng "grafana health"

# 2. データソース（uid 固定）。health API は 200 かつ status=OK を期待する
# Mimir/Loki/Tempo/Pyroscope が起動していなければ、その行だけ NG になる
for uid in mimir-team-a mimir-federated mimir-lab-meta loki-team-a tempo-team-a pyroscope-team-a; do
  res=$(curl -sS --max-time 30 "$GRAFANA/api/datasources/uid/$uid/health" || true)
  status=$(echo "$res" | jq -r '.status // "none"' 2>/dev/null || echo none)
  if [ "$status" = "OK" ]; then
    ok "datasource $uid: $(echo "$res" | jq -r '.message' | head -c 80)"
  else
    ng "datasource $uid: $(echo "$res" | head -c 200)"
  fi
done

# 3. Drilldown アプリ（Logs / Traces / Metrics / Profiles）
plugins=$(curl -fsS "$GRAFANA/api/plugins")
for id in grafana-lokiexplore-app grafana-exploretraces-app grafana-metricsdrilldown-app grafana-pyroscope-app; do
  v=$(echo "$plugins" | jq -r --arg id "$id" '.[] | select(.id==$id and .enabled==true) | .info.version')
  [ -n "$v" ] && ok "plugin $id $v" || ng "plugin $id が無い、または無効"
done

# 4. SQL expressions（feature toggle sqlExpressions）。式クエリを実際に 1 回流して確かめる
q=$(jq -n '{queries:[{refId:"A",datasource:{type:"__expr__",uid:"__expr__"},type:"sql",expression:"SELECT 1 AS one"}],from:"now-5m",to:"now"}')
n=$(curl -sS -X POST "$GRAFANA/api/ds/query" -H 'Content-Type: application/json' -d "$q" | jq -r '.results.A.frames[0].data.values[0][0] // "none"')
[ "$n" = "1" ] && ok "SQL expressions" || ng "SQL expressions (結果: $n)"

exit "$fail"
