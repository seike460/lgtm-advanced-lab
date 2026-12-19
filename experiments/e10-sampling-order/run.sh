#!/usr/bin/env bash
# E10: tail sampling と span metrics の順序。リポジトリ直下から bash experiments/e10-sampling-order/run.sh
set -euo pipefail
cd "$(dirname "$0")/../.."
for u in http://127.0.0.1:19009/ready http://127.0.0.1:13200/ready; do
  curl -fsS "$u" >/dev/null || { echo "起動していません: $u" >&2; exit 2; }
done
# Alloy の E10 受信口が開いているか（空の JSON は 200 を返す）
curl -fsS -o /dev/null -X POST -H 'content-type: application/json' -d '{}' http://127.0.0.1:34328/v1/traces \
  || { echo "Alloy の 4328 に届きません。config/alloy/50-e10-sampling-order.alloy を確認して Alloy を再起動してください" >&2; exit 2; }
RPS="${E10_RPS:-200}" SECONDS_SEND="${E10_SECONDS:-240}" SEED="${E10_SEED:-20261220}" \
  exec python3 experiments/e10-sampling-order/measure.py
