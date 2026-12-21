# lgtm-advanced-lab

Grafana の LGTM スタック（Loki、Grafana、Tempo、Mimir）の使い方を、手元の 1 台で試した検証一式です。
設定、クエリ、測定値、落とし穴を、実験ごとに置いています。
[Grafana Advent Calendar 2026](https://qiita.com/advent-calendar/2026/grafana) の記事は図で要点を伝え、このリポジトリが再現の手順と数字を持つ「長い版」です。

## つなぐと守る

試した使い方を 2 つに分けています。
1 つはシグナルをつなぐ使い方です。ログやトレースからメトリクスを作り、構造演算子でトレースを絞り、exemplar からトレース、ログ、プロファイルへたどります。
もう 1 つは基盤を守る使い方です。Loki のラベル、テナントごとの上限、サンプリングの順序、SLO のアラートを扱います。

## 実験の一覧

| ID | 題材 | 分かったこと | 図 | 手順 | 結果 |
| --- | --- | --- | --- | --- | --- |
| E1 | Loki のラベルと structured metadata | 既定では `k8s.pod.name` と `service.instance.id` がラベルになる。2 つをラベルから外すと、ストリームは 2,000 から 20 に減った | [f03](article/figures/f03.png) | [README](experiments/e01-loki-labels/README.md) | [e01.json](results/e01.json) |
| E2 | ログからメトリクスを作る | 19 分の範囲の集計は、LogQL が 1,232 ms かかった。recording rule で Mimir に書き込んだ値は 2.2 ms で返った | [d04](article/figures/d04.png)、[f04](article/figures/f04.png) | [README](experiments/e02-logs-to-metrics/README.md) | [e02.json](results/e02.json) |
| E3 | トレースからメトリクスを作る 3 方式 | p99 の誤差は、classic histogram（3,040 系列）が 9.9%、native histogram（480 系列）が 0.8% だった | [d05](article/figures/d05.png)、[f05](article/figures/f05.png) | [README](experiments/e03-span-metrics/README.md) | [e03.json](results/e03.json) |
| E4 | TraceQL metrics の精度と応答時間 | TraceQL metrics は Mimir に系列を作らない。p99 の誤差は 8.8% だった | [f05](article/figures/f05.png) | [README](experiments/e04-traceql-metrics/README.md) | [e04.json](results/e04.json) |
| E5 | TraceQL の構造演算子 | 属性の条件を足した検索は、不具合でないトレースも拾った。構造演算子を使った検索は、不具合のトレースだけを拾った | [f06](article/figures/f06.png) | [README](experiments/e05-structural/README.md) | [e05.json](results/e05.json) |
| E6 | exemplar でメトリクスからトレースへ | Mimir の exemplar の上限は既定が 0 で、上げるまで点は保存されなかった。上げたあとは、グラフの点から Tempo のトレースを開けた | [d07](article/figures/d07.png)、[f07a](article/figures/f07a.png) | [README](experiments/e06-exemplars/README.md) | [e06.json](results/e06.json) |
| E7 | トレース、ログ、プロファイルの相関 | 「Logs for this trace」は、押したスパンのサービスでログを絞る。原因のログは、在庫サービスのスパンから開くと出た。プロファイルでは遅い関数の名前が読めた | [f07b](article/figures/f07b.png)、[f07c](article/figures/f07c.png)、[f07d](article/figures/f07d.png) | [README](experiments/e07-trace-correlation/README.md) | [e07.json](results/e07.json) |
| E8 | SLO のバーンレートアラート | 長い窓と短い窓の両方を条件にしたアラートは、復旧の 12 秒後に解除された。長い窓だけのアラートは 92 秒残った | [f10](article/figures/f10.png) | [README](experiments/e08-slo-burn/README.md) | [e08.json](results/e08.json) |
| E9 | テナントの上限と隔離 | 上限の種類と送り方を変えた 11 通りのうち、3 通りは上限を超えても 200 が返った | [f08](article/figures/f08.png) | [README](experiments/e09-limits/README.md) | [e09.json](results/e09.json) |
| E10 | tail sampling と span metrics の順序 | tail sampling のあとで span metrics を作ると、2.0% のエラー率が 13.9% になった | [d09](article/figures/d09.png)、[f09](article/figures/f09.png) | [README](experiments/e10-sampling-order/README.md) | [e10.json](results/e10.json) |
| E12 | AWS Lambda から OTLP で送る | batch と decouple のプロセッサーを足した構成は、呼び出した側の待ち時間が増えなかった。最初の 1 回のトレースが 60 秒以内に届いたのは 10 回中 3 回だった | [d11](article/figures/d11.png)、[f11](article/figures/f11.png) | [README](experiments/e12-lambda/README.md) | [e12.json](results/e12.json) |
| E13 | 1 つの Collector から Datadog と Grafana Cloud へ OTLP を送る | SDK の既定（cumulative）のままだと Datadog にアプリの histogram が入らず、SDK を delta にすると Grafana Cloud に入らなかった。Datadog 向けだけ Collector で delta に変換すると、両方の件数が送ったリクエストの数と一致した | [d13](article/figures/d13.png)、[d13_pipelines](article/figures/d13_pipelines.png)、[d13_temporality](article/figures/d13_temporality.png)、[f13d](article/figures/f13d.png)、[f13e](article/figures/f13e.png)、[f13a](article/figures/f13a.png) | [README](experiments/e13-multi-vendor-otlp/README.md) | [e13.json](results/e13.json) |

## 動かし方

必要なものは次のとおりです。

- Docker（VM のメモリ 8GB、CPU 6 以上）
- bash、curl、jq、python3、make
- 図を作り直すときだけ、Python の `diagrams`、Graphviz、librsvg、ImageMagick、macOS の Google Chrome（`figures/dashboards/shoot.sh` が `/Applications/Google Chrome.app` を使います。別の場所にあるときは、環境変数 `CHROME` で指定します）

```bash
git clone https://github.com/seike460/lgtm-advanced-lab.git
cd lgtm-advanced-lab
export DOCKER_CONTEXT=colima   # Colima を使う場合。Docker 標準の環境変数で接続先を選びます
make up           # ネットワークを作り、Mimir、Loki、Tempo、Pyroscope、Alloy、Grafana、デモアプリを起動し、ready を待つ
make smoke        # 部品ごとの動作確認
make experiments  # E1〜E10 を 1 本ずつ直列で流す（約 70 分）
make e03          # 1 本だけ流す（例は E3）
make figures      # 構成図と結果の画面を作り直す
make down         # コンテナとボリュームを消す
```

- 初回の `make up` はイメージの取得とデモアプリのビルドに数分かかります。
- Grafana は http://127.0.0.1:13000 です。匿名で入れます。
- E12 は別枠です。AWS のアカウントと Grafana Cloud が要ります。1 回の実行は約 50 分です。手順は [experiments/e12-lambda/README.md](experiments/e12-lambda/README.md) にあります。
- E13 は別枠です。Datadog と Grafana Cloud が要ります（送り先が止まったときの確認だけなら、外部のサービスは要りません）。手順は [experiments/e13-multi-vendor-otlp/README.md](experiments/e13-multi-vendor-otlp/README.md) にあります。

## 構成

![Architecture](article/figures/f01.png)

デモアプリ（order-api と inventory）のログ、トレース、メトリクス、プロファイルを Alloy で受けて、Loki、Tempo、Mimir、Pyroscope に送っています。

### バージョン

| 部品 | バージョン |
| --- | --- |
| Grafana | 13.4.0 |
| Loki | 3.7.11 |
| Tempo | 3.1.2 |
| Mimir | 3.2.7 |
| Pyroscope | 2.5.1 |
| Alloy | 1.23.0 |
| OpenTelemetry Collector Contrib（E13） | 0.167.0 |

### ポート

すべて 127.0.0.1 にだけ公開します。

| 部品 | ホスト側のポート |
| --- | --- |
| Grafana | 13000 |
| Mimir | 19009 |
| Loki | 13100 |
| Tempo | 13200（API）、13318（OTLP HTTP） |
| Pyroscope | 14040 |
| Alloy | 12345（UI）、34317（OTLP gRPC）、34318（OTLP HTTP）、34041（プロファイル受信）、34328（E10 用の OTLP HTTP） |
| デモアプリ（order-api） | 18080 |

### テナント

Loki、Tempo、Mimir、Pyroscope はマルチテナントです。ヘッダーは `X-Scope-OrgID` です。

| テナント | 用途 |
| --- | --- |
| `team-a` | デモアプリ |
| `team-b` | 2 つ目のチーム |
| `lab-meta` | 基盤自身のメトリクス |
| `e01-label` など | 実験用。実験番号を頭に付けます |

### フォルダ

| フォルダ | 中身 |
| --- | --- |
| `compose/` | 部品ごとの compose ファイル |
| `config/` | 各部品の設定、Grafana の provisioning、Alloy、recording rule |
| `apps/` | デモアプリ（order-api、inventory、postgres） |
| `load/` | 負荷発生器。不具合を仕込んだ正解ファイルは、実行すると `load/out/` にできます |
| `experiments/` | 実験ごとの手順（`eNN-<名前>/`）。入口は `run.sh` と README（E13 は `run.sh` と `failover.sh`） |
| `results/` | 実験の結果（`eNN.json`。E13 は failover の 1 回目を `e13-failover-run1.json` に残しています） |
| `figures/` | 構成図のスクリプト、結果の画面を作るスクリプト、画面の撮り方 |
| `article/` | 記事の原稿（`article/qiita.md`。E13 の記事は `article/fusic-advent-2026.md`）と図（`article/figures/`） |
| `data/` | 公開事例のデータ（`cases.json`） |
| `docs/` | 事例の表、ソースリーディング、落とし穴集 |
| `scripts/` | `make` の入口の中身（起動、停止、動作確認、実験の一括実行、記事のプレビュー） |
| `smoke/` | 部品ごとの動作確認 |

## 資料

- [docs/cases.md](docs/cases.md): 公開事例 43 件の表です。データは [data/cases.json](data/cases.json) にあります。
- [docs/source-reading.md](docs/source-reading.md): ソースを読んで確かめたことです。Loki、Tempo、Mimir の該当行を、バージョンを固定した permalink で示します。
- [docs/pitfalls.md](docs/pitfalls.md): この検証で踏んだ落とし穴を、部品ごとにまとめたものです。

## 測定の条件

E12 以外の測定は手元の 1 台で行いました。各部品は 1 台で、データは合成です。E12 は実機の AWS Lambda で測りました。E13 は、手元の 1 台から実物の Datadog と Grafana Cloud へ送りました。
実験は 1 本ずつ直列に流しました。それでも応答時間は実行ごとに揺れ、別の実行では同じ測定が数倍違うことがありました。数字は傾向を見るためのもので、本番の性能値ではありません。

## ライセンス

[MIT License](LICENSE) です。
