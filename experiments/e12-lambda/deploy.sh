#!/usr/bin/env bash
# E12: CloudFormation スタック lgtm-lab-e12 を作る（S3 は使わない）。
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_backend
RUN_ID="${RUN_ID:-$(date -u +%Y%m%dT%H%M%SZ)}"
case "$BACKEND" in grafana-cloud) sfx=gc ;; *) sfx=debug ;; esac

# トークンはコマンドラインに出さず、0600 の一時ファイルで渡す
tmp="$(mktemp -d)"; chmod 700 "$tmp"; trap 'rm -rf "$tmp"' EXIT
jq -n \
  --arg backend "$BACKEND" --arg run "$RUN_ID" \
  --rawfile handler "$EXP_DIR/handler.py" \
  --rawfile c2 "$EXP_DIR/collector/v2-$sfx.yaml" \
  --rawfile c3 "$EXP_DIR/collector/v3-$sfx.yaml" \
  --arg ep "$GC_OTLP_ENDPOINT" --arg id "$GC_OTLP_INSTANCE_ID" --arg tok "$GC_OTLP_TOKEN" \
  '{Backend:$backend,RunId:$run,HandlerCode:$handler,CollectorConfigV2:$c2,CollectorConfigV3:$c3,
    OtlpEndpoint:$ep,OtlpInstanceId:$id,OtlpToken:$tok}
   | to_entries | map({ParameterKey:.key,ParameterValue:.value})' > "$tmp/params.json"
chmod 600 "$tmp/params.json"

aws_ cloudformation create-stack --stack-name "$STACK" \
  --template-body "file://$EXP_DIR/template.yaml" \
  --parameters "file://$tmp/params.json" \
  --capabilities CAPABILITY_IAM \
  --tags Key=project,Value=lgtm-lab-e12 >/dev/null
aws_ cloudformation wait stack-create-complete --stack-name "$STACK"
echo "deployed backend=$BACKEND run_id=$RUN_ID" >&2
echo "$RUN_ID" > "$EXP_DIR/.run_id"
