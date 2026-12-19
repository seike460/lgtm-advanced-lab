#!/usr/bin/env bash
# E3: classic / native / TraceQL metrics の比較。リポジトリ直下から実行する。
#   bash experiments/e03-span-metrics/run.sh
# 環境変数: E03_SECONDS（送信秒数、既定 240）、E03_PER_SEC（毎秒の本数、既定 300）
set -euo pipefail
cd "$(dirname "$0")/../.."
TEMPO_URL="${TEMPO_URL:-http://127.0.0.1:13200}"
MIMIR_URL="${MIMIR_URL:-http://127.0.0.1:19009}"
curl -fsS "${TEMPO_URL}/ready" >/dev/null || { echo "Tempo が ready ではない" >&2; exit 1; }
curl -fsS "${MIMIR_URL}/ready" >/dev/null || { echo "Mimir が ready ではない" >&2; exit 1; }
# テナントの上書き（config/tempo/overrides.yaml）が読み込まれていること
grep -q '"e03-native"' config/tempo/overrides.yaml || { echo "overrides.yaml に e03 のテナントが無い" >&2; exit 1; }
mkdir -p results
cd experiments/e03-span-metrics
export PYTHONDONTWRITEBYTECODE=1
exec python3 run.py
