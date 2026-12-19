#!/usr/bin/env bash
# E5: TraceQL の構造演算子で原因を絞る。リポジトリ直下から実行する:
#   bash experiments/e05-structural/run.sh
# 127.0.0.1 の Tempo に届く環境（docker と 127.0.0.1 に届く環境）で実行すること。
# 必要なもの: python3（標準ライブラリだけ）、Tempo（smoke/tempo.sh が通る状態）
#   backend の確認だけ後から行う: bash experiments/e05-structural/run.sh verify-backend
set -euo pipefail
cd "$(dirname "$0")/../.."
exec python3 -I experiments/e05-structural/e05.py "${1:-run}"
