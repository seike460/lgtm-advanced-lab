#!/usr/bin/env bash
# この検証の 7 つのプロジェクトだけを、コンテナとボリュームごと消す。prune 系は使わない。
set -euo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck source=scripts/lib.sh
. scripts/lib.sh

# E1 の専用プロジェクトが残っていれば消す（プロジェクト名 lgtm-lab-e01）
docker compose -p lgtm-lab-e01 -f experiments/e01-loki-labels/compose.yaml --project-directory . down -v >/dev/null 2>&1 || true
for p in $PARTS; do
  echo "削除: $p"
  dc "$p" --profile "*" down -v
done
docker network rm "$NET" >/dev/null 2>&1 && echo "ネットワーク $NET を消しました" || echo "ネットワーク $NET は残しました（無いか、使用中）"
