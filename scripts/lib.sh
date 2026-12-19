#!/usr/bin/env bash
# shellcheck disable=SC2034
# 共通の関数（source して使う）。docker の接続先は DOCKER_CONTEXT 環境変数で選ぶ。
NET=lgtm-lab-net
# 断片の名前（起動の順番）。mimir と loki と tempo は alloy と grafana より先に上げる
PARTS="mimir loki tempo pyroscope alloy grafana apps"

# 断片を 1 つ、リポジトリ直下から操作する（$1=名前、残り=docker compose の引数）
dc() {
  local name=$1; shift
  docker compose -p "lgtm-lab-$name" -f "compose/$name.yaml" --project-directory . "$@"
}

# ready の URL（名前 URL の組）
READY_URLS="mimir=http://127.0.0.1:19009/ready
loki=http://127.0.0.1:13100/ready
tempo=http://127.0.0.1:13200/ready
pyroscope=http://127.0.0.1:14040/ready
alloy=http://127.0.0.1:12345/-/ready
grafana=http://127.0.0.1:13000/api/health
apps=http://127.0.0.1:18080/healthz"

# 指定した名前（空白区切り）が全部 ready になるまで待つ。上限は $2 秒（既定 180）
wait_ready() {
  local names=$1 limit=${2:-180} waited=0 pending line n u
  while :; do
    pending=""
    for n in $names; do
      line=$(printf '%s\n' "$READY_URLS" | grep "^$n=" || true)
      u=${line#*=}
      curl -fsS -o /dev/null --max-time 5 "$u" 2>/dev/null || pending="$pending $n"
    done
    [ -z "$pending" ] && return 0
    if [ "$waited" -ge "$limit" ]; then
      echo "ready にならなかった部品:$pending" >&2
      return 1
    fi
    sleep 3; waited=$((waited + 3))
  done
}

# Loki 3.7 は /ready が 200 でも約 15 秒は書き込みを断るため、余裕を見て待つ
settle() { echo "書き込みが通るまで 20 秒待ちます"; sleep 20; }
