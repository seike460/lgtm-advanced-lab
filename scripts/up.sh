#!/usr/bin/env bash
# 7 つの断片を順に起動し、全部が ready になるまで待つ。上限は WAIT_SEC（既定 180 秒）。
# 順番: mimir, loki, tempo（受け側）→ pyroscope → alloy（受け側へ送る）→ grafana（データソースが先に揃う）→ apps（alloy へ送る）
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck source=scripts/lib.sh
. scripts/lib.sh

docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
echo "ネットワーク $NET を用意しました"

for p in $PARTS; do
  echo "起動: $p"
  if [ "$p" = apps ]; then dc "$p" up -d --build; else dc "$p" up -d; fi
done

echo "ready を待ちます（上限 ${WAIT_SEC:-180} 秒）"
wait_ready "mimir loki tempo pyroscope alloy grafana apps" "${WAIT_SEC:-180}" || exit 1
settle
echo "全部の部品が ready です"
