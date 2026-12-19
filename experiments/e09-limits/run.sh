#!/usr/bin/env bash
# E9: テナントの上限。リポジトリ直下から `bash experiments/e09-limits/run.sh` で実行する。
# 127.0.0.1 の各ポートと docker に届く必要がある（docker と 127.0.0.1 に届く環境で実行する）。
set -euo pipefail
cd "$(dirname "$0")/../.."
export LAB_ROOT="$PWD"
export RUN_ID="${RUN_ID:-$(date +%H%M%S)}"
exec python3 experiments/e09-limits/e09.py
