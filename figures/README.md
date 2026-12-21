# figures（図の作り方）

記事の図は 2 種類です。構成図は Python の `diagrams` で描き、実験の結果は Grafana の画面を撮っています。

## 構成図

```bash
bash figures/diagrams/build.sh   # article/figures/ に f01、d04、d05、d07、d09、d11、d13、d13_pipelines、d13_routes、d13_failover、d13_temporality、d13_trace_metrics の PNG を作る
```

- 1 枚が 1 つのスクリプトです（`figures/diagrams/*.py`）。共通の設定は `_common.py` にあります。
- E13 の図は 6 枚です。`d13_multi_vendor.py` が `article/figures/d13.png`、`d13_pipelines.py` が `article/figures/d13_pipelines.png` を作ります。
- `d13_routes.py` が `article/figures/d13_routes.png`（11 月の経路と 12 月の経路を上下に並べた図）、`d13_failover.py` が `article/figures/d13_failover.png`（送り先の片方を止める実験の構成図）を作ります。
- `d13_temporality.py` が `article/figures/d13_temporality.png`（メトリクスの temporality を a・b・c の 3 つの設定で上下に並べた図）を作ります。
- `d13_trace_metrics.py` が `article/figures/d13_trace_metrics.png`（トレースから作るメトリクスを、Datadog は Collector で、Grafana Cloud は送り先の中で作る構成図）を作ります。
- 前提は python3、`diagrams`（`pip install diagrams`）、Graphviz、rsvg-convert、magick です。
- アイコンは `figures/icons.sh` が作る 512px の PNG（`figures/diagrams/icons/`）を使います。先に `DOCKER_CONTEXT=colima bash figures/icons.sh` を実行して、SVG を `tmp/icons-src/` に取っておきます。

## 結果の画面

```bash
python3 figures/dashboards/e02.py      # results/e02.json を読み、Grafana のダッシュボードを書く
bash figures/dashboards/shoot.sh e02   # 画面を撮って article/figures/f04.png に置く
bash figures/dashboards/shoot.sh       # 8 本まとめて撮る
```

- `figures/dashboards/eNN.py` は `results/eNN.json` の値を読み、ダッシュボード `config/grafana/provisioning/dashboards/results-eNN.json` に埋め込みます。
- Grafana は provisioning のフォルダを 30 秒ごとに読み直します。スクリプトを実行したら、撮る前に 30 秒ほど待ちます。
- `shoot.sh` はヘッドレスの Chrome で、表示領域 1800×1043 CSS px、2 倍で撮ります（画像は 3600×2086）。時間範囲はダッシュボードの `time` から取ります。
- Chrome の場所は環境変数 `CHROME`、出力先は `OUT` で変えられます。

| スクリプト | 読む結果 | 図 |
| --- | --- | --- |
| `e01.py` | `results/e01.json` | `f03.png` |
| `e02.py` | `results/e02.json` | `f04.png` |
| `e03.py` | `results/e03.json`、`results/e04.json` | `f05.png` |
| `e05.py` | `results/e05.json` | `f06.png` |
| `e09.py` | `results/e09.json` | `f08.png` |
| `e10.py` | `results/e10.json` | `f09.png` |
| `e08.py` | `results/e08.json` | `f10.png` |
| `e12.py` | `results/e12.json` | `f11.png` |

`make figures` は、構成図、ダッシュボード、撮影をこの順に実行します。

## F7 の 4 枚

`f07a.png` から `f07d.png` は Grafana でグラフの点、トレース、ログ、プロファイルの順に押して進んだ画面です。撮り方は [shots/README.md](shots/README.md) にあります。

## F13 の 9 枚

`f13a.png` から `f13c.png` は、E13 で送り先の片方を止めたときの Collector 自身のメトリクスを、Grafana の Explore で開いた画面です。順に、exporter ごとの送信スパン数、キューの大きさ、受信を拒んだスパン数です。撮り方は [shots/README.md](shots/README.md) にあります。

`f13d.png` から `f13i.png` は、E13 で Datadog と Grafana Cloud に届いたデータを、それぞれの画面で開いたものです。順に、Datadog の histogram の件数、Grafana Cloud の histogram の件数、Datadog のサービスの画面、同じトレースを Datadog と Grafana Cloud で開いた画面、Datadog の histogram の件数を env で分けた画面です。撮り方は [shots/README.md](shots/README.md) にあります。

## 公式アイコン

記事に載せる Loki・Grafana・Tempo・Mimir・Pyroscope・Alloy のアイコンは、検証環境で動かしている公式のイメージから取ります。

```bash
DOCKER_CONTEXT=colima bash figures/icons.sh   # tmp/icons-src/ に SVG を取り、article/figures/icon-<name>.png を作る
```

- 取得元: Grafana のコンテナ（`grafana/grafana`）の中の SVG 5 つと、Alloy の画面（127.0.0.1:12345）が配る JS に入っているロゴ 1 つです。SVG はリポジトリに入れません（`tmp/` は git の対象外）。
- 加工: 大きさを変えるだけです。縦横比を保ったまま 192×192 に収まる最大の大きさにして、透明な地の中央に置きます。色・形・比率は変えず、切り抜き・影・枠・文字も足しません。同じ入力からは同じバイト列になります。
- 置き場所: `article/figures/icon-loki.png`、`icon-grafana.png`、`icon-tempo.png`、`icon-mimir.png`、`icon-pyroscope.png`、`icon-alloy.png`。Datadog は `bash figures/icons.sh datadog`（docker 不要）で `icon-datadog.png` を作ります。元は構成図と同じ、`diagrams` パッケージ同梱の `datadog.png` です。
- アイコンは Grafana Labs の商標で、このリポジトリの MIT ライセンスの対象ではありません（https://grafana.com/trademark-policy/）。
- Datadog のアイコンは Datadog, Inc. の商標で、こちらも MIT ライセンスの対象ではありません。
