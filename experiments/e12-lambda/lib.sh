#!/usr/bin/env bash
# E12 共通関数。aws は default プロファイル・ap-northeast-1 に固定する。
export AWS_PAGER=""
STACK="lgtm-lab-e12"
REGION="ap-northeast-1"
EXP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$EXP_DIR/../.." && pwd)"
VARIANTS="v0 v1 v2 v3"

aws_() { aws --profile default --region "$REGION" "$@"; }

# Grafana Cloud の接続情報を読む（値は表示しない）。揃っていれば BACKEND=grafana-cloud。
load_backend() {
  GC_OTLP_ENDPOINT="" GC_OTLP_INSTANCE_ID="" GC_OTLP_TOKEN="" GC_GRAFANA_URL="" GC_GRAFANA_TOKEN=""
  local conf="$HOME/.config/lgtm-advanced-lab/grafana-cloud.conf"
  # shellcheck disable=SC1090
  [ -f "$conf" ] && source "$conf"
  if [ -n "$GC_OTLP_ENDPOINT" ] && [ -n "$GC_OTLP_INSTANCE_ID" ] && [ -n "$GC_OTLP_TOKEN" ]; then
    BACKEND="grafana-cloud"
  else
    BACKEND="debug"
  fi
  if [ -n "$GC_GRAFANA_URL" ] && [ -n "$GC_GRAFANA_TOKEN" ]; then CAN_READ=1; else CAN_READ=0; fi
}
