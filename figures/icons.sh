#!/usr/bin/env bash
# 公式アイコンの取り出し: 検証環境の公式コンテナ・画面から SVG を取り、article/figures/icon-<name>.png（192×192、透明）にする
# 使い方: bash figures/icons.sh     何度実行しても同じバイト列になります。
# 元の SVG: Grafana のコンテナ（lgtm-lab-grafana-grafana-1）の中の 5 つと、Alloy の画面（127.0.0.1:12345）の JS に入っているロゴ。tmp/icons-src/ に置きます（git の対象外）。
# 加工: 縦横比を保ったまま 192×192 に収まる最大の大きさにして、中央に置くだけです（色・形・比率は変えません）。
# 構成図用: bash figures/icons.sh diagrams  は tmp/icons-src/ の SVG だけを使い（docker 不要）、512×512 の PNG を figures/diagrams/icons/ に作ります。
# Datadog 用: bash figures/icons.sh datadog  は Python の diagrams パッケージに同梱の datadog.png（構成図と同じ画像）から icon-datadog.png を作ります（docker 不要、magick だけ）。
# 前提: docker、curl、rsvg-convert と magick（brew install librsvg imagemagick）。docker の接続先は DOCKER_CONTEXT 環境変数で選ぶ。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONTAINER=lgtm-lab-grafana-grafana-1
ALLOY=http://127.0.0.1:12345
SRC="$ROOT/tmp/icons-src"
OUT="$ROOT/article/figures"
SIZE=192
D="docker"

# Datadog だけを作るモード: diagrams パッケージ同梱の PNG（構成図と同じ画像）を 192×192 に収めて中央に置く
if [ "${1:-}" = "datadog" ]; then
  command -v magick >/dev/null 2>&1 || { echo "magick がありません。brew install imagemagick で入れてください" >&2; exit 1; }
  DD_SRC=$(python3 -c '
import os, diagrams
from diagrams.onprem.monitoring import Datadog
print(os.path.join(os.path.dirname(os.path.dirname(diagrams.__file__)), Datadog._icon_dir, Datadog._icon))
' 2>/dev/null) || { echo "Python の diagrams パッケージが見つかりません。pip install diagrams で入れてください" >&2; exit 1; }
  [ -f "$DD_SRC" ] || { echo "diagrams パッケージの中に datadog.png が見つかりません（$DD_SRC）" >&2; exit 1; }
  mkdir -p "$OUT"
  magick "$DD_SRC" -background none -resize "${SIZE}x${SIZE}" -gravity center -extent "${SIZE}x${SIZE}" -strip \
    -define png:exclude-chunk=all PNG32:"$OUT/icon-datadog.png"
  echo "icon-datadog.png を $OUT に作りました"
  exit 0
fi

for c in rsvg-convert magick; do
  command -v "$c" >/dev/null 2>&1 || { echo "$c がありません。brew install librsvg imagemagick で入れてください" >&2; exit 1; }
done

# 構成図用の 512px 版だけを作るモード（変換は下の 192px 版と同じで、大きさだけ違う）
if [ "${1:-}" = "diagrams" ]; then
  DOUT="$ROOT/figures/diagrams/icons"
  mkdir -p "$DOUT"
  for name in loki grafana tempo mimir pyroscope alloy; do
    [ -f "$SRC/$name.svg" ] || { echo "$SRC/$name.svg がありません。DOCKER_CONTEXT=colima bash figures/icons.sh を先に実行してください" >&2; exit 1; }
    rsvg-convert -a -w 512 -h 512 "$SRC/$name.svg" \
      | magick png:- -background none -gravity center -extent 512x512 -gravity north -background none -extent 512x700 -strip \
          -define png:exclude-chunk=all PNG32:"$DOUT/$name.png"
  done
  echo "512px のアイコンを $DOUT に作りました"
  exit 0
fi
[ "$($D inspect -f '{{.State.Running}}' "$CONTAINER" 2>/dev/null || echo no)" = "true" ] \
  || { echo "コンテナ $CONTAINER が動いていません。make up で起動してください" >&2; exit 1; }

mkdir -p "$SRC" "$OUT"

# Grafana のコンテナから 5 つ
while read -r name path; do
  $D cp "$CONTAINER:$path" "$SRC/$name.svg"
done <<'LIST'
grafana /usr/share/grafana/public/img/grafana_icon.svg
loki /usr/share/grafana/data/plugins-bundled/loki/img/loki_icon.svg
tempo /usr/share/grafana/data/plugins-bundled/tempo/img/tempo_logo.svg
mimir /usr/share/grafana/public/img/alerting/mimir_logo.svg
pyroscope /usr/share/grafana/data/plugins-bundled/grafana-pyroscope-datasource/img/grafana_pyroscope_icon.svg
LIST

# Alloy: index.html が読む ./assets/index-*.js の中の data:image/svg+xml,… を取り出して URL デコードする
js=$(curl -fsS "$ALLOY/" | grep -o '\./assets/index-[^"]*\.js' | head -1 || true)
[ -n "$js" ] || { echo "Alloy の画面（$ALLOY）から JS の名前を読めません。alloy が動いているか確かめてください" >&2; exit 1; }
curl -fsS "$ALLOY/${js#./}" | python3 -c '
import re, sys, urllib.parse
t = sys.stdin.read()
i = t.index("data:image/svg+xml,")
q = t[i - 1]
j = t.index(q, i)
sys.stdout.write(urllib.parse.unquote(t[i + len("data:image/svg+xml,"):j]))
' > "$SRC/alloy.svg"

# PNG にする（日時などのメタデータは入れない）
printf '%-10s %-9s %7s  %s\n' name size bytes sha1
for name in loki grafana tempo mimir pyroscope alloy; do
  png="$OUT/icon-$name.png"
  rsvg-convert -a -w "$SIZE" -h "$SIZE" "$SRC/$name.svg" \
    | magick png:- -background none -gravity center -extent "${SIZE}x${SIZE}" -strip \
        -define png:exclude-chunk=all PNG32:"$png"
  dims=$(magick identify -format '%wx%h' "$png")
  printf '%-10s %-9s %7s  %s\n' "icon-$name" "$dims" "$(wc -c < "$png" | tr -d ' ')" "$(shasum -a 1 "$png" | cut -d' ' -f1)"
done
