# lgtm-advanced-lab

Grafana の LGTM スタック（Loki、Grafana、Tempo、Mimir）の高度な使い方を、手元の 1 台で確かめる検証一式です。
設定、クエリ、測定値、落とし穴を、実験ごとに置いています。
[Grafana Advent Calendar 2026](https://qiita.com/advent-calendar/2026/grafana) の記事は図で要点を伝え、このリポジトリが再現の手順と数字を持つ「長い版」です。

## つなぐと守る

LGTM の高度な使い方は 2 つに分かれます。
1 つはシグナルを「つなぐ」使い方です。ログやトレースからメトリクスを作り、exemplar や相関でシグナルを行き来し、構造演算子と SLO アラートで原因に近づきます。
もう 1 つは基盤を「守る」使い方です。カーディナリティ、テナントの上限、サンプリングで、基盤そのものを壊さないようにします。
この検証には 2 つの使い方を確かめる実験が 11 本あります。

![LGTM の高度な使い方は、つなぐと守るの 2 つ](article/figures/f01.png)

## 実験の一覧

「分かったこと」は記事の図の題名です。

| ID | 題材 | 分かったこと | 図 | 手順 | 結果 |
| --- | --- | --- | --- | --- | --- |
| E1 | Loki のラベルと structured metadata | Loki の OTLP は既定で Pod 名をラベルにする。外すとストリームは 100 分の 1 | [F3](article/figures/f03.png) | [README](experiments/e01-loki-labels/README.md) | [e01.json](results/e01.json) |
| E2 | ログからメトリクスを作る | LogQL の集計は、見る期間に比例して遅くなる。recording rule なら、19 分でも約 2ms で返る | [F4](article/figures/f04.png) | [README](experiments/e02-logs-to-metrics/README.md) | [e02.json](results/e02.json) |
| E3 | トレースからメトリクスを作る 3 方式 | native histogram なら、系列は 6 分の 1。p99 の誤差も 1% 未満に収まる | [F5](article/figures/f05.png) | [README](experiments/e03-span-metrics/README.md) | [e03.json](results/e03.json) |
| E4 | TraceQL metrics の精度と応答時間 | E3 と同じ図 | [F5](article/figures/f05.png) | [README](experiments/e04-traceql-metrics/README.md) | [e04.json](results/e04.json) |
| E5 | TraceQL の構造演算子 | 属性を足して絞っても、約 4 割がはずれ。構造演算子なら、不具合のトレースだけが残る | [F6](article/figures/f06.png) | [README](experiments/e05-structural/README.md) | [e05.json](results/e05.json) |
| E6 | exemplar でメトリクスからトレースへ | グラフの点が、遅いリクエストのトレースを指している | [F7a](article/figures/f07a.png) | [README](experiments/e06-exemplars/README.md) | [e06.json](results/e06.json) |
| E7 | トレース、ログ、プロファイルの相関 | トレースを開くと、時間を使っているのは在庫サービスだと分かる。遅いスパンのログに、原因の手がかりが出ている。同じスパンのプロファイルで、遅い関数の名前が読める | [F7b](article/figures/f07b.png)、[F7c](article/figures/f07c.png)、[F7d](article/figures/f07d.png) | [README](experiments/e07-trace-correlation/README.md) | [e07.json](results/e07.json) |
| E8 | SLO のバーンレートアラート | 短い窓を足すと、アラートは復旧の 12 秒後に解除される。長い窓だけだと、92 秒残る | [F10](article/figures/f10.png) | [README](experiments/e08-slo-burn/README.md) | [e08.json](results/e08.json) |
| E9 | テナントの上限と隔離 | 上限を超えても、11 通りのうち 3 通りは 200 が返る | [F8](article/figures/f08.png) | [README](experiments/e09-limits/README.md) | [e09.json](results/e09.json) |
| E10 | tail sampling と span metrics の順序 | 間引いたあとに数えると、エラー率 2% が 14% に見える | [F9](article/figures/f09.png) | [README](experiments/e10-sampling-order/README.md) | [e10.json](results/e10.json) |
| E12 | AWS Lambda から OTLP で送る | decouple なら、呼び出し側の待ち時間は増えない。ただしトレースは、10 回中 7 回が次に呼ぶまで届かなかった | [F11](article/figures/f11.png) | [README](experiments/e12-lambda/README.md) | [e12.json](results/e12.json) |

どれから入れるかを探すときは、図 [F12](article/figures/f12.png)「最初に入れるのは、設定だけで済む 3 つ。次の 3 つは、データの流れを変える」を見てください。

## 動かし方

必要なものは次のとおりです。

- Docker（VM のメモリ 8GB、CPU 6 以上）
- bash、curl、jq、python3、make
- 図を描き直すときだけ、macOS の Google Chrome（`figures/render.sh` が `/Applications/Google Chrome.app` を使います。別の場所にあるときは、環境変数 `CHROME` で指定します）

```bash
git clone https://github.com/seike460/lgtm-advanced-lab.git
cd lgtm-advanced-lab
export DOCKER_CONTEXT=colima   # Colima を使う場合。Docker 標準の環境変数で接続先を選びます
make up           # ネットワークを作り、Mimir、Loki、Tempo、Pyroscope、Alloy、Grafana、デモアプリを起動し、ready を待つ
make smoke        # 部品ごとの動作確認
make experiments  # E1〜E10 を 1 本ずつ直列で流す（約 70 分）
make e03          # 1 本だけ流す（例は E3）
make figures      # results/ と data/ から図を描き直す
make down         # コンテナとボリュームを消す
```

- 初回の `make up` は、イメージの取得とデモアプリのビルドに数分かかります。
- Grafana は http://127.0.0.1:13000 です。匿名で入れます。
- E12 は別枠です。AWS のアカウントと Grafana Cloud が要ります。1 回の実行は約 50 分です。手順は [experiments/e12-lambda/README.md](experiments/e12-lambda/README.md) にあります。

## 構成

### バージョン

| 部品 | バージョン |
| --- | --- |
| Grafana | 13.4.0 |
| Loki | 3.7.11 |
| Tempo | 3.1.2 |
| Mimir | 3.2.7 |
| Pyroscope | 2.5.1 |
| Alloy | 1.23.0 |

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
| 図の配信（描き出しのときだけ） | 13080 |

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
| `experiments/` | 実験ごとの手順（`eNN-<名前>/`）。入口は `run.sh` と README |
| `results/` | 実験の結果（`eNN.json`） |
| `figures/` | 図の HTML と共通部品、描き出しの手順 |
| `article/` | 記事用の図（`article/figures/fNN.png`） |
| `data/` | 公開事例のデータ（`cases.json`） |
| `docs/` | 事例の表、ソースリーディング、落とし穴集 |
| `scripts/` | `make` の入口の中身（起動、停止、動作確認、実験の一括実行、記事のプレビュー） |
| `smoke/` | 部品ごとの動作確認 |

## 資料

- [docs/cases.md](docs/cases.md): 公開事例 43 件の表です。データは [data/cases.json](data/cases.json) にあります。
  図は [F2](article/figures/f02.png) です。利用例 43 件の中心は移行と費用で、「つなぐ」話は 8 件だけでした。
- [docs/source-reading.md](docs/source-reading.md): ソースを読んで確かめたことです。Loki、Tempo、Mimir の該当行を、バージョンを固定した permalink で示します。
- [docs/pitfalls.md](docs/pitfalls.md): この検証で踏んだ落とし穴を、部品ごとにまとめたものです。

## 測定の条件

E12 以外の測定は、手元の 1 台で行いました。各部品は 1 台で、データは合成です。E12 は実機の AWS Lambda で測りました。
実験は 1 本ずつ直列に流しました。それでも応答時間は実行ごとに揺れ、別の実行では同じ測定が数倍違うことがありました。数字は傾向を見るためのもので、本番の性能値ではありません。

## ライセンス

[MIT License](LICENSE) です。
