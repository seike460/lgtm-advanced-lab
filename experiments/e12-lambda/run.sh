#!/usr/bin/env bash
# E12: デプロイ → 測定 → 削除。失敗しても削除する。KEEP=1 で残す。
# リポジトリ直下から: bash experiments/e12-lambda/run.sh
set -euo pipefail
D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

cleanup() {
  if [ "${KEEP:-0}" = 1 ]; then
    echo "KEEP=1: スタック lgtm-lab-e12 を残します。終わったら teardown.sh を実行してください" >&2
  else
    bash "$D/teardown.sh"
  fi
}
trap cleanup EXIT

bash "$D/deploy.sh"
bash "$D/measure.sh"
