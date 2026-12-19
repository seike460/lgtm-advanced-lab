#!/usr/bin/env bash
# 実験を 1 本ずつ直列で流す。引数なしは E1〜E10 の全部。例: bash scripts/experiments.sh e03 e04
# 順番は E1〜E8、E10、最後に E9。
# E9 の B は系列が残っていない Mimir でしか測れない。このため E9 の直前に Mimir だけを作り直す
# （E09_KEEP_MIMIR=1 で省ける）。
# 失敗しても止めず、残りも流す。1 本でも失敗したら終了コード 1。
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
# shellcheck source=scripts/lib.sh
. scripts/lib.sh

ALL="e01 e02 e03 e04 e05 e06 e07 e08 e10 e09"
if [ "$#" -gt 0 ]; then
  ids=""
  # 指定された分も、決まった順番に並べ直す
  for a in $ALL; do for x in "$@"; do [ "$x" = "$a" ] && ids="$ids $a"; done; done
  for x in "$@"; do case " $ALL " in *" $x "*) ;; *) echo "未知の実験: $x" >&2; exit 2;; esac; done
else
  ids=$ALL
fi

mkdir -p tmp/logs results
SUMMARY=$(mktemp)
trap 'rm -f "$SUMMARY"' EXIT
fail=0

for id in $ids; do
  if [ "$id" = e09 ] && [ "${E09_KEEP_MIMIR:-0}" != 1 ]; then
    echo "E9 の B は系列が残っていない Mimir でしか測れないため、Mimir を作り直します"
    dc mimir down -v >/dev/null 2>&1 || true
    dc mimir up -d >/dev/null 2>&1 || { echo "Mimir の再作成に失敗しました"; fail=1; }
    wait_ready mimir 180 || fail=1
    settle
  fi
  dir=""; for d in experiments/"$id"-*; do [ -d "$d" ] && dir=$d && break; done
  if [ -z "$dir" ]; then echo "見つかりません: $id" >&2; fail=1; continue; fi
  echo "開始: $id"
  start=$(date +%s)
  bash "$dir/run.sh" >"tmp/logs/$id.log" 2>&1
  rc=$?
  sec=$(( $(date +%s) - start ))
  echo "終了: $id 終了コード=$rc ${sec}秒（ログ: tmp/logs/$id.log）"
  [ "$rc" -ne 0 ] && fail=1
  num=${id#e}
  res=$(jq -r '"\([.checks[] | select(.pass)] | length)/\(.checks | length)"' "results/e$num.json" 2>/dev/null || echo "-")
  printf '%s\t%s\t%s\t%s\n' "$id" "$rc" "$sec" "$res" >>"$SUMMARY"
done

echo
echo "実験  終了コード  秒数  checks(合格/全数)"
sort "$SUMMARY" | awk -F'\t' '{printf "%-5s %-9s %-6s %s\n", $1, $2, $3, $4}'
exit "$fail"
