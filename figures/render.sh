#!/usr/bin/env bash
# 図の描き出し: figures/fNN-*.html -> article/figures/fNN.png（1600×900）
# 使い方: bash figures/render.sh [f01 f02 ...]   引数なしは全部。
#         bash figures/render.sh --stop   配信用コンテナを止めて消す
# 方法: リポジトリを python:3.13-alpine の http.server のコンテナで配り（127.0.0.1:13080）、ホストの Chrome ヘッドレスで撮る。
# 前提: docker と、macOS の Google Chrome。Chrome が別の場所にあるときは、環境変数 CHROME で指定する。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME=lgtm-lab-figures
PORT=13080
CHROME="${CHROME:-/Applications/Google Chrome.app/Contents/MacOS/Google Chrome}"
D="docker"

if [ "${1:-}" = "--stop" ]; then $D rm -f "$NAME" >/dev/null 2>&1 || true; echo "停止しました"; exit 0; fi

# 配信コンテナ（自分の名前のものだけ触る）
if [ "$($D inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null || echo no)" != "true" ]; then
  $D rm -f "$NAME" >/dev/null 2>&1 || true
  $D run -d --name "$NAME" --memory 32m -p "127.0.0.1:${PORT}:80" -v "$ROOT:/www:ro" \
    python:3.13-alpine python -m http.server 80 --directory /www >/dev/null
fi
for _ in $(seq 1 30); do curl -fs "http://127.0.0.1:${PORT}/figures/kit/kit.css" >/dev/null 2>&1 && break; sleep 0.5; done

# 対象の図
if [ "$#" -gt 0 ]; then targets=("$@"); else targets=($(cd "$ROOT/figures" && ls f[0-9][0-9]*-*.html | sed 's/-.*//' | sort -u)); fi
mkdir -p "$ROOT/article/figures"
PROFILE="$(mktemp -d)"; trap 'rm -rf "$PROFILE"' EXIT
rc=0
for id in "${targets[@]}"; do
  html=$(cd "$ROOT/figures" && ls "${id}"-*.html 2>/dev/null | head -1 || true)
  if [ -z "$html" ]; then echo "見つかりません: $id" >&2; rc=1; continue; fi
  out="$ROOT/article/figures/${id}.png"
  # 大きさ: HTML の <meta name="figure-size" content="800x1150"> があれば、それに合わせる（無ければ 800x450 = 1600x900）
  size=$(sed -n 's/.*name="figure-size" content="\([0-9]*x[0-9]*\)".*/\1/p' "$ROOT/figures/$html" | head -1)
  size=${size:-800x450}; win="${size/x/,}"
  # --virtual-time-budget で fetch と描画の完了を待つ（kit.js が data-ready を立てる）
  # たまに Chrome が強制終了されるので、同じ図を最大 3 回まで試す（あいだに 5 秒待つ）
  ok=0
  for try in 1 2 3; do
    if "$CHROME" --headless=new --disable-gpu --hide-scrollbars --no-first-run \
      --user-data-dir="$PROFILE" --window-size="$win" --force-device-scale-factor=2 \
      --virtual-time-budget=8000 --screenshot="$out" "http://127.0.0.1:${PORT}/figures/${html}" >/dev/null 2>&1; then ok=1; break; fi
    [ "$try" -lt 3 ] && sleep 5
  done
  [ "$ok" -eq 1 ] || { echo "失敗: $id" >&2; rc=1; continue; }
  # sips が無い環境でも止めない（大きさの表示が空になるだけ）
  dims=$(sips -g pixelWidth -g pixelHeight "$out" 2>/dev/null | awk '/pixel/{printf "%s ", $2}' || true)
  echo "$id -> article/figures/${id}.png (${dims})"
done
exit $rc
