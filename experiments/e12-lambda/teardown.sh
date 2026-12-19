#!/usr/bin/env bash
# E12: スタック lgtm-lab-e12 を削除し、残りが無いことを確かめる。
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

if aws_ cloudformation describe-stacks --stack-name "$STACK" >/dev/null 2>&1; then
  aws_ cloudformation delete-stack --stack-name "$STACK"
  aws_ cloudformation wait stack-delete-complete --stack-name "$STACK" || echo "WARN: 削除待ちが失敗" >&2
fi

# 関数が終わったあとに拡張機能のログで再作成されたロググループを消す（lgtm-lab-e12 で始まるものだけ）
sleep 5
for g in $(aws_ logs describe-log-groups --log-group-name-prefix /aws/lambda/lgtm-lab-e12 --query 'logGroups[].logGroupName' --output text); do
  aws_ logs delete-log-group --log-group-name "$g"
done

ng=0
if aws_ cloudformation describe-stacks --stack-name "$STACK" >/dev/null 2>&1; then
  st=$(aws_ cloudformation describe-stacks --stack-name "$STACK" --query 'Stacks[0].StackStatus' --output text)
  [ "$st" = "DELETE_COMPLETE" ] || { echo "NG: スタックが残っています ($st)"; ng=1; }
fi
fn=$(aws_ lambda list-functions --query "Functions[?starts_with(FunctionName,'lgtm-lab-e12')].FunctionName" --output text)
lg=$(aws_ logs describe-log-groups --log-group-name-prefix /aws/lambda/lgtm-lab-e12 --query 'logGroups[].logGroupName' --output text)
[ -z "$fn" ] || { echo "NG: 関数が残っています: $fn"; ng=1; }
[ -z "$lg" ] || { echo "NG: ロググループが残っています: $lg"; ng=1; }
[ "$ng" = 0 ] && echo "OK: スタック・関数・ロググループは残っていません"
exit "$ng"
