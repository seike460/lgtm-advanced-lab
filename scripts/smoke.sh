#!/usr/bin/env bash
# smoke/*.sh を順に実行する。1 つでも失敗したら終了コード 1（残りも流す）。
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1

fail=0
for f in smoke/*.sh; do
  echo "=== $f"
  bash "$f" || { echo "失敗: $f"; fail=1; }
done
[ "$fail" -eq 0 ] && echo "smoke: 全部合格" || echo "smoke: 失敗あり"
exit "$fail"
