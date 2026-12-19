#!/usr/bin/env bash
# E4: TraceQL metrics の精度・表現力・応答時間。リポジトリ直下から実行する。
#   bash experiments/e04-traceql-metrics/run.sh
# 環境変数: E04_SECONDS（送信秒数、既定 240）、E04_PER_SEC（毎秒の本数、既定 300）
set -euo pipefail
cd "$(dirname "$0")/../.."
TEMPO_URL="${TEMPO_URL:-http://127.0.0.1:13200}"
MIMIR_URL="${MIMIR_URL:-http://127.0.0.1:19009}"
curl -fsS "${TEMPO_URL}/ready" >/dev/null || { echo "Tempo が ready ではない" >&2; exit 1; }
curl -fsS "${MIMIR_URL}/ready" >/dev/null || { echo "Mimir が ready ではない" >&2; exit 1; }
# テナントの上書き（config/tempo/overrides.yaml）が読み込まれていること
grep -q '"e04-dims"' config/tempo/overrides.yaml || { echo "overrides.yaml に e04 のテナントが無い" >&2; exit 1; }
mkdir -p results
cd experiments/e04-traceql-metrics
export PYTHONDONTWRITEBYTECODE=1
exec python3 run.py
