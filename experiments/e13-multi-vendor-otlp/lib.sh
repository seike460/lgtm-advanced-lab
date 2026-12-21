#!/usr/bin/env bash
# shellcheck disable=SC2034
# E13 の共通の関数。リポジトリ直下で scripts/lib.sh のあとに source する。
E13_DIR=experiments/e13-multi-vendor-otlp
E13_TMP=tmp/e13
E13_APP_URL=http://127.0.0.1:18081
E13_COLLECTOR_METRICS_URL=http://127.0.0.1:18888/metrics

# E13_SELFMON=1 のときだけ、e13 の compose に compose/e13.selfmon.yaml を重ねる（既定は変えない）
dc() {
  local name=$1; shift
  if [ "$name" = e13 ] && [ "${E13_SELFMON:-0}" = 1 ]; then
    docker compose -p "lgtm-lab-$name" -f "compose/$name.yaml" -f compose/e13.selfmon.yaml --project-directory . "$@"
  else
    docker compose -p "lgtm-lab-$name" -f "compose/$name.yaml" --project-directory . "$@"
  fi
}

# Grafana Cloud の接続情報を読む。値は表示しない
e13_load_grafana() {
  GC_OTLP_ENDPOINT="" GC_OTLP_INSTANCE_ID="" GC_OTLP_TOKEN="" GC_GRAFANA_URL="" GC_GRAFANA_TOKEN=""
  local conf="$HOME/.config/lgtm-advanced-lab/grafana-cloud.conf"
  # shellcheck disable=SC1090
  [ -f "$conf" ] && source "$conf"
  local v miss=""
  for v in GC_OTLP_ENDPOINT GC_OTLP_INSTANCE_ID GC_OTLP_TOKEN; do
    [ -n "${!v}" ] || miss="$miss $v"
  done
  if [ -n "$miss" ]; then
    echo "Grafana Cloud の設定が足りません:$miss" >&2
    return 1
  fi
  export GC_OTLP_ENDPOINT GC_OTLP_INSTANCE_ID GC_OTLP_TOKEN GC_GRAFANA_URL GC_GRAFANA_TOKEN
  if [ -n "$GC_GRAFANA_URL" ] && [ -n "$GC_GRAFANA_TOKEN" ]; then export E13_GC_READ=1; fi
  return 0
}

# Datadog の接続情報を読む。値は表示しない
e13_load_datadog() {
  DD_SITE="" DD_API_KEY="" DD_APP_KEY=""
  local conf="$HOME/.config/lgtm-advanced-lab/datadog.conf"
  if [ ! -f "$conf" ]; then
    echo "Datadog の設定ファイルがありません" >&2
    return 1
  fi
  # shellcheck disable=SC1090
  source "$conf"
  local v miss=""
  for v in DD_SITE DD_API_KEY; do
    [ -n "${!v:-}" ] || miss="$miss $v"
  done
  if [ -n "$miss" ]; then
    echo "Datadog の設定が足りません:$miss" >&2
    return 1
  fi
  export DD_SITE DD_API_KEY
  if [ -n "${DD_APP_KEY:-}" ]; then export DD_APP_KEY E13_DD_READ=1; fi
  return 0
}

# $1=config（no-convert | datadog-delta | failover） $2=環境名 $3=SDK の temporality（既定 cumulative）
e13_up() {
  local cfg=$1 env_name=$2 temp=${3:-cumulative}
  export E13_CONFIG="$cfg" E13_ENV="$env_name" E13_SDK_TEMPORALITY="$temp"
  mkdir -p "$E13_TMP/sink" "$E13_TMP/load-out"
  dc e13 up -d --build --force-recreate postgres inventory order-api otelcol
  local waited=0
  until curl -fsS -o /dev/null --max-time 3 "$E13_APP_URL/healthz" 2>/dev/null \
    && curl -fsS -o /dev/null --max-time 3 "$E13_COLLECTOR_METRICS_URL" 2>/dev/null; do
    if [ "$waited" -ge 180 ]; then
      echo "e13 が応答しません" >&2
      return 1
    fi
    sleep 3; waited=$((waited + 3))
  done
}

# 負荷を最後まで流す（前面）。$1=run_id $2=rate $3=duration（120s の書き方）
e13_run_load() {
  mkdir -p "$E13_TMP/load-out"
  RUN_ID=$1 RATE=$2 DURATION=$3 dc e13 --profile load run --rm load
}

# Collector 自身の /metrics の本文を $1 に保存する
e13_scrape_collector() {
  curl -fsS --max-time 10 "$E13_COLLECTOR_METRICS_URL" -o "$1"
}

# project lgtm-lab-e13 を profile も含めて止めて消す（volume も消す）
e13_down() {
  dc e13 --profile load --profile failover down -v --remove-orphans
}
