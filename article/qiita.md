# LGTM スタックの exemplar、span metrics、tail sampling を手元で試してみた

この記事は [Grafana Advent Calendar 2026](https://qiita.com/advent-calendar/2026/grafana) の19日目の記事です。

清家（@seike460）です。

LGTM スタック（Loki、Grafana、Tempo、Mimir）を手元で動かして、exemplar や span metrics、tail sampling、テナントごとの上限を試してみました。

設定とクエリ、測った値は [seike460/lgtm-advanced-lab](https://github.com/seike460/lgtm-advanced-lab) に置いています。途中でつまずいたところも書いています。

## 構成

LGTM は Loki、Grafana、Tempo、Mimir の頭文字です。どれも Grafana Labs が開発しているオープンソースです。今回は Pyroscope と Alloy も使いました。

![Architecture](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f01.png)

デモアプリ（order-api と inventory）のログ、トレース、メトリクス、プロファイルを Alloy で受けて、Loki、Tempo、Mimir、Pyroscope に送っています。

| 名前 | 役割 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-loki.png" width="48" alt="Loki のアイコン" /> Loki | ログを保存して検索します。索引（index）を作るのはラベルだけで、ログの本文には作りません。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-grafana.png" width="48" alt="Grafana のアイコン" /> Grafana | Loki や Tempo、Mimir に入れたデータを検索して、グラフやダッシュボードで見る画面です。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-tempo.png" width="48" alt="Tempo のアイコン" /> Tempo | 分散トレースを保存して検索します。トレースは、1 つのリクエストがたどった処理（スパン）のつながりです。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-mimir.png" width="48" alt="Mimir のアイコン" /> Mimir | Prometheus のメトリクスを長期間保存します。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-pyroscope.png" width="48" alt="Pyroscope のアイコン" /> Pyroscope | プロファイルを保存して検索します。プロファイルは、プログラムのどこが CPU やメモリを使ったかの記録です。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-alloy.png" width="48" alt="Alloy のアイコン" /> Alloy | ログやメトリクス、トレース、プロファイルを集めて送るコレクターです。 |

バージョンは Loki 3.7.11、Grafana 13.4.0、Tempo 3.1.2、Mimir 3.2.7、Pyroscope 2.5.1、Alloy 1.23.0 です。

実験は手元の PC 1 台で動かしていて、データも合成です。本番の性能ではないので、数字は傾向として見てください。Lambda だけは AWS の東京リージョンから Grafana Cloud に送りました。

## シグナルをつなぐ

### ログからメトリクスを作る

ログの集計をダッシュボードで繰り返し見るとき、LogQL のままの場合と recording rule に移した場合で、返るまでの時間を比べました。

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-loki.png" width="32" alt="Loki のアイコン" /> LogQL | Loki のクエリ言語です。ログの行を取り出すほかに、ログから数値を集計できます。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-loki.png" width="32" alt="Loki のアイコン" /> recording rule | よく使う集計を前もって計算して、結果を新しい時系列として保存するルールです。今回は Loki で計算して、結果を Mimir に書き込みました。 |

![Recording rule](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d04.png)

![Query time](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f04.png)

19 分の範囲を集計すると、LogQL は 1,232 ms かかりました。recording rule で Mimir に書き込んだ値は 2.2 ms で返りました。ダッシュボードやアラートのように同じ集計を繰り返し見るものは、recording rule に移す候補だと思います。

### トレースからメトリクスを作る

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-tempo.png" width="32" alt="Tempo のアイコン" /> span metrics | トレースのスパンから作るメトリクスです。リクエスト数、エラー数、所要時間が分かります。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-tempo.png" width="32" alt="Tempo のアイコン" /> TraceQL metrics | トレースの検索結果から、問い合わせのたびにメトリクスを計算する Tempo の機能です。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-mimir.png" width="32" alt="Mimir のアイコン" /> native histogram | Prometheus のヒストグラムのデータ型で、Mimir にそのまま保存できます。標準ではバケットの境界が式で決まり、ヒストグラム全体が 1 つの時系列に収まります。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-mimir.png" width="32" alt="Mimir のアイコン" /> classic histogram | バケットの境界を自分で決める、これまでのヒストグラムです。バケットごとに時系列が分かれます。 |

![Span metrics](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d05.png)

![Span metrics results](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f05.png)

classic histogram は 3,040 系列で p99 の誤差が 9.9%、native histogram は 480 系列で 0.8% でした。TraceQL metrics は Mimir に系列を作りませんが、p99 の誤差は 8.8% でした。誤差の基準にした p99（1.668 秒）は送ったスパンの所要時間から直接計算しました。

Tempo の span metrics は既定だと classic histogram です。native histogram にはテナントごとの設定で切り替えました。

### トレースの形で絞る

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-tempo.png" width="32" alt="Tempo のアイコン" /> TraceQL | Tempo でトレースを選ぶためのクエリ言語です。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-tempo.png" width="32" alt="Tempo のアイコン" /> 構造演算子 | 親子や兄弟のような、スパンどうしの関係で絞る TraceQL の演算子です。直接の子は `>`、子孫は `>>`、兄弟は `~` と書きます。 |

![TraceQL structural operators](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f06.png)

不具合は N+1、別のサービスから伝わったエラー、リトライの連発の 3 種類を用意しました。属性の条件を足した検索では、見つかったトレースのうち本当の不具合は 250 本中 150 本、350 本中 200 本、250 本中 150 本でした。構造演算子を使った検索では、見つかったトレースがすべて本当の不具合でした。

リトライの連発を例にすると、属性の条件だけの検索は次のとおりです。実行を区別する条件は省いています。

```
{ kind = client && name = "POST /charge" && status = error } | count() >= 2
```

決済の呼び出し（`POST /charge`）のエラーが 2 本以上あるトレースを探すので、別々の親の下で 1 回ずつ失敗したトレースも見つかります。構造演算子の `~` を使って、同じ親の下に並んだエラーだけを探しました。

```
{ kind = client && name = "POST /charge" && status = error }
  ~ { kind = client && name = "POST /charge" && status = error }
```

エラーがどのサービスから伝わったかのように、スパンどうしの関係を見ないと絞れない不具合がありました。

### グラフの点から遅い関数まで

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-grafana.png" width="32" alt="Grafana のアイコン" /> exemplar | 測定値の一部にトレース ID を付けて保存したものです。Grafana のグラフに点で出て、その点からトレースを開けます。 |

グラフの点（exemplar）からトレース、ログ、プロファイルと順にたどると、遅い関数の名前まで読めました。

![Correlation](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d07.png)

p99 のグラフの点を押すと、trace_id と Tempo へのリンクが出ます。

![Exemplar](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07a.png)

リンクからトレースを開くと、在庫サービス（inventory）のスパンが時間のほとんどを使っていました。

![Trace](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07b.png)

このスパンの「Logs for this trace」を押すと、在庫サービスのログが出ます。

![Logs](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07c.png)

同じスパンの「Profiles for this span」でプロファイルを開くと、関数の名前が読めます。

![Profile](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07d.png)

ここで注意したいのは、Mimir の exemplar の上限（`max_global_exemplars_per_user`）の既定が 0 だったことです。0 のままだと点は保存されず、エラーも出ませんでした。今回は 100,000 に上げています。

exemplar として残るのはヒストグラムのバケットごとに最後に観測した 1 件です。遅いものを選んではいないので、保存された点も遅いリクエストを指すとは限りませんでした。「Logs for this trace」も押したスパンのサービスでログを絞るので、原因のサービスのスパンから開く必要がありました。

## 基盤を守る

### Loki のラベル

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-loki.png" width="32" alt="Loki のアイコン" /> ラベルとストリーム | Loki は、ラベルの組み合わせが同じログを 1 つのストリームにまとめます。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-loki.png" width="32" alt="Loki のアイコン" /> structured metadata | 索引を作らずにログへ付けるメタデータです。Pod 名のように値の種類が多いものを入れます。 |

![Loki labels](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f03.png)

Loki は OTLP で受けたログの `k8s.pod.name` と `service.instance.id` を、既定でラベルにします。既定のままの Loki（A）と、この 2 つをラベルから外した Loki（B）を比べると、ストリームは 2,000 から 20 に減りました。

外した Pod 名は structured metadata に入り、検索には使えます。ただ index では絞れないので、1 つの Pod だけを引く検索は読む量が 18.4 KB から 2.2 MB に増えました。

### 上限を超えたときの応答

Loki、Tempo、Mimir は 1 つの基盤をチームなどの単位（テナント）で分けて使えます。系列の数や取り込みの速さの上限は、テナントごとに設定します。上限を超えたときに何が返るかは送る側の作りに関わるので、上限の種類ごとに確かめました。

![Tenant limits](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f08.png)

上限の種類と送り方を変えて 11 通り試すと、次の 3 通りは上限を超えても 200 が返りました。

| 送り先 | 超えた上限 | 超えたことが分かる場所 |
| --- | --- | --- |
| Mimir（OTLP） | 系列の数 | 応答本文の `partial_success` |
| Tempo（OTLP） | 1 トレースの大きさ | `tempo_discarded_spans_total` |
| Tempo（span metrics） | 作る系列の数 | `metric_overflow="true"` の系列 |

同じ Mimir の系列の数の上限でも、remote write で送ると 400 が返りました。送る側は HTTP のステータスだけを見ていると、拒否に気づけませんでした。OTLP の応答本文と、捨てた数のメトリクスも見る必要があると考えています。

系列数の上限を 5,000 にしたテナントに 10 万系列を送っても、受け付けたのは 5,000 までで、隣のテナントの書き込みはすべて成功しました。

### サンプリングの順序

費用を下げるためにトレースを間引くと、span metrics の値がどう変わるかを確かめました。

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-alloy.png" width="32" alt="Alloy のアイコン" /> tail sampling | トレースのスパンがそろってから、残すか捨てるかを決めるサンプリングです。今回は Alloy で行いました。 |

![Sampling order](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d09.png)

![Sampling order results](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f09.png)

tail sampling のあとで span metrics を作ると、本当は 2.0% のエラー率が 13.9% になりました。tail sampling でエラーと遅いトレースを優先して残したので、残りから作ったメトリクスは偏りました。確率で 10% に間引いたほうは、件数だけが約 10 分の 1 になり、エラー率は 2.0% のままでした。

span metrics は間引く前に作るのがよさそうです。

### SLO のアラート

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-mimir.png" width="32" alt="Mimir のアイコン" /> ruler | recording rule とアラートのルールを、決まった間隔で評価する Mimir の部品です。 |

![SLO burn rate](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f10.png)

SLO のバーンレートのアラートを、窓の組み合わせを変えて試しました。窓は 1 時間と 5 分を 12 分の 1 に縮めて、5 分と 25 秒にしています。長い窓と短い窓の両方を条件にしたアラートは、復旧の 12 秒後に解除されました。長い窓だけのアラートは 92 秒残りました。

Mimir の ruler は既定で評価を 1 分遅らせるので、発火も 1 分遅れます。この遅れはテナントごとの `ruler_evaluation_delay_duration` で変えられます。今回は `0s` にして測りました。

## Lambda から送る

Lambda から OTLP で送るとき、構成によって待ち時間とトレースの届き方がどう変わるかを測りました。

| 用語 | 説明 |
| --- | --- |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-grafana.png" width="32" alt="Grafana のアイコン" /> Grafana Cloud | Grafana Labs が運用するマネージドサービスです。LGTM スタックを自分で動かさずに使えます。 |

![Lambda to Grafana Cloud](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d11.png)

計装なし（V0）、SDK から直接送る（V1）、コレクターのレイヤーを通す（V2）、V2 に batch と decouple のプロセッサーを足す（V3）の 4 つの構成を比べました。

![Lambda results](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f11.png)

V1 と V2 はテレメトリを送り終えてから応答を返します。呼び出した側の待ち時間は V0 と比べて V1 で 327 ms、V2 で 293 ms 長くなりました（中央値）。

コレクターの decouple プロセッサーは応答を返したあとにテレメトリを送ります。V3 では呼び出した側の待ち時間は増えませんでした。ただ、最初の 1 回のトレースが 60 秒以内に届いたのは 10 回中 3 回でした。V2 は 5 回中 5 回届きました。トレースをすぐに見たい関数では、V1 か V2 のように応答の前に送り終える構成がよさそうです。

## まとめ

exemplar の上限のように、既定値が結果に影響する設定がいくつもあることがわかりました。Lambda 以外は `make up` で同じ環境が立ち上がるので、興味のある方は手元で試してみてください。

The Grafana Labs Marks are trademarks of Grafana Labs, and are used with Grafana Labs’ permission. We are not affiliated with, endorsed or sponsored by Grafana Labs or its affiliates.
