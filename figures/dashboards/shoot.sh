#!/usr/bin/env bash
# 実験結果の Grafana 画面を撮って PNG にします。
# 使い方: bash figures/dashboards/shoot.sh [e01 e02 ...]（引数なしは 8 本全部）
# 前提: Grafana が動いていること（GRAFANA_URL の既定は http://127.0.0.1:13000）と、
#       config/grafana/provisioning/dashboards/results-eNN.json があること（figures/dashboards/eNN.py が書く）。
# 出力先は OUT（既定は article/figures）。Chrome の場所は CHROME で変えられます。
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
ROOT="$(pwd)"
GRAFANA_URL="${GRAFANA_URL:-http://127.0.0.1:13000}"
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
OUT="${OUT:-$ROOT/article/figures}"
mkdir -p "$OUT"

# 実験の名前と図の番号の対応
fig_of() {
  case "$1" in
    e01) echo f03 ;; e02) echo f04 ;; e03) echo f05 ;; e05) echo f06 ;;
    e09) echo f08 ;; e10) echo f09 ;; e08) echo f10 ;; e12) echo f11 ;;
    *) echo "未対応の実験です: $1" >&2; return 1 ;;
  esac
}

# ダッシュボード JSON から uid と時間範囲（ミリ秒）を読み、URL を作る
url_of() {
  python3 - "$ROOT/config/grafana/provisioning/dashboards/results-$1.json" "$GRAFANA_URL" <<'PY'
import json, sys
from datetime import datetime
d = json.load(open(sys.argv[1]))
ms = lambda s: int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)
print(f"{sys.argv[2]}/d/{d['uid']}?orgId=1&theme=light&from={ms(d['time']['from'])}&to={ms(d['time']['to'])}")
PY
}

if [ "$#" -gt 0 ]; then targets=("$@"); else targets=(e01 e02 e03 e05 e09 e10 e08 e12); fi

PROFILE="$(mktemp -d)"
trap 'rm -rf "$PROFILE"' EXIT

shoot() {
  "$CHROME" --headless=new --disable-gpu --hide-scrollbars --no-first-run \
    --user-data-dir="$PROFILE" --window-size=1800,1043 --force-device-scale-factor=2 \
    --virtual-time-budget=20000 --screenshot="$1" "$2" >/dev/null 2>&1
}

bad=0
for e in "${targets[@]}"; do
  f="$(fig_of "$e")"
  url="$(url_of "$e")"
  png="$OUT/$f.png"
  shoot "$png" "$url"   # 1 回目は初回起動の表示が混じるので捨てる
  shoot "$png" "$url"
  size="$(magick identify -format '%wx%h' "$png")"
  if [ "$size" != "3600x2086" ]; then
    echo "$f.png: 大きさが違います（$size）" >&2
    bad=1
  else
    echo "$e -> $f.png: ok"
  fi
done
exit "$bad"
