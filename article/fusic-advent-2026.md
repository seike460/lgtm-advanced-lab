# DatadogとGrafanaに対して、マルチベンダーへOTLPを送信するOpenTelemetry実装

この記事は [Fusic Advent Calendar 2026](https://qiita.com/advent-calendar/2026/fusic) の21日目の記事です。

清家（@seike460）です。

11 月に「[Datadog を OTel にするメリットを考察する](https://speakerdeck.com/seike460/datadog-otel-merit)」という題で登壇して、OpenTelemetry の SDK を選ぶのは送り先を変える予定があるときだと話しました。今回はその続きで、送り先を Datadog と Grafana Cloud の 2 つにしています。

11 月の検証では Datadog Agent を通して送りました。Datadog は Agent を置かなくても OTLP を受けられるようになっているので、今回は OpenTelemetry Collector から直接送ってみました。

設定と測った値は [seike460/lgtm-advanced-lab](https://github.com/seike460/lgtm-advanced-lab) の `experiments/e13-multi-vendor-otlp` に置いています。途中でつまずいたところも書いています。

## 構成

![Architecture](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d13.png)

デモアプリ（order-api と inventory）は、ログ、トレース、メトリクスを OTLP で OpenTelemetry Collector に送ります。Collector が Datadog と Grafana Cloud の両方へ送ります。アプリのコードは変えていません。

11 月の資料では OTel を使うかどうかを API、SDK、送信の 3 つに分けました（[6 枚目](https://speakerdeck.com/seike460/datadog-otel-merit?slide=6)）。今回のデモアプリは API も SDK も OpenTelemetry で、11 月の資料で C と呼んだ構成です（[7 枚目](https://speakerdeck.com/seike460/datadog-otel-merit?slide=7)）。11 月と違うのは 3 つ目の送信です。

| 名前 | 役割 |
| --- | --- |
| OTLP | OpenTelemetry が決めた、ログやトレース、メトリクスを送るためのプロトコルです。 |
| OpenTelemetry Collector | テレメトリを受けて、加工して、送り先へ送る中継のプログラムです。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-datadog.png" width="48" alt="Datadog のアイコン" /> Datadog | ログやトレース、メトリクスを集めて見る、監視の SaaS です。OTLP を直接受けるエンドポイントがあります。 |
| <img src="https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/icon-grafana.png" width="48" alt="Grafana のアイコン" /> Grafana Cloud | Grafana Labs が運用するマネージドサービスです。こちらにも OTLP を受けるエンドポイントがあります。 |

バージョンは OpenTelemetry Collector Contrib 0.167.0、OpenTelemetry の Go SDK 1.48.0 です。アプリには otelhttp 0.73.0 と otelpgx 0.14.0 を入れています。HTTP と Postgres の呼び出しをスパンにするライブラリです。

実験は手元の PC 1 台で動かしていて、データも合成です。本番の性能ではないので、数字は傾向として見てください。

## Collector の設定

| 用語 | 説明 |
| --- | --- |
| receiver と exporter | Collector がテレメトリを受ける部品と、送る部品です。 |
| pipeline | receiver から exporter までの通り道です。トレース、メトリクス、ログの種類ごとに作ります。 |
| connector | pipeline の出口と、別の pipeline の入口をつなぐ部品です。今回はトレースからメトリクスを作る `span_metrics` を使いました。 |

![Collector pipelines](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d13_pipelines.png)

トレースとログは、同じものを 2 つの exporter に渡しています。メトリクスだけは pipeline を送り先ごとに分けました。理由は次の節に書きます。

```yaml
exporters:
  otlp_http/datadog:
    endpoint: https://otlp.${env:DD_SITE}
    headers:
      dd-api-key: ${env:DD_API_KEY}
    compression: zstd
  otlp_http/grafana:
    endpoint: ${env:GC_OTLP_ENDPOINT}
    auth:
      authenticator: basic_auth/grafana

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [resource]
      exporters: [otlp_http/datadog, otlp_http/grafana, span_metrics]
    metrics/datadog:
      receivers: [otlp, span_metrics]
      processors: [resource, cumulative_to_delta]
      exporters: [otlp_http/datadog]
    metrics/grafana:
      receivers: [otlp]
      processors: [resource]
      exporters: [otlp_http/grafana]
    logs:
      receivers: [otlp]
      processors: [resource]
      exporters: [otlp_http/datadog, otlp_http/grafana]
```

設定は抜粋です。exporter はどちらも OTLP/HTTP の `otlp_http` で、Datadog 専用の exporter は使っていません。Datadog には API キーをヘッダーで渡し、Grafana Cloud には Basic 認証で渡します。Datadog 向けの圧縮やバッチの大きさは、[Datadog のドキュメントの例](https://docs.datadoghq.com/opentelemetry/setup/collector_exporter/)に合わせました。

## メトリクスの temporality

| 用語 | 説明 |
| --- | --- |
| temporality | メトリクスの値の数え方です。cumulative は起動してからの累計を、delta は前回送ってからの増分を送ります。OpenTelemetry の SDK の既定は cumulative です。 |

cumulative のままだと起動直後の計測が消えた、と 11 月の資料に書きました（[15 枚目](https://speakerdeck.com/seike460/datadog-otel-merit?slide=15)）。

![November slide 15](https://d24ujl2xtvrks4.cloudfront.net/media/posts/9500c205aa5e3478fa299e28f07e6e9235c3f7b9.jpg)

このときは Datadog Agent が OTLP を受けていました。今回は Agent を置かないので、送り先ごとに調べ直しました。

Datadog の[ドキュメント](https://docs.datadoghq.com/opentelemetry/setup/otlp_ingest/metrics/)には、Counter の値（単調に増える sum）と histogram は delta で送る必要がある、と書いてあります（2026-12-21 時点）。cumulative で送ると、成功の応答を返して、データは捨てるそうです。

Grafana Cloud の OTLP のドキュメントには、delta の扱いが見つかりませんでした。Grafana Labs の[ブログ](https://grafana.com/blog/how-to-monitor-hcp-terraform-and-terraform-enterprise-with-grafana-cloud/)（2026-08-05）には、Grafana Cloud のメトリクスは cumulative だけを受け付けるとあります。

そこで設定を 3 通りにして、両方にどう届くかを数えました。負荷はどれも毎秒 20 リクエストを 120 秒です。どの設定のデータかは `deployment.environment.name` の値で見分けています。

![Temporality settings](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d13_temporality.png)

| 設定 | 送ったリクエスト | Datadog | Grafana Cloud |
| --- | --- | --- | --- |
| a: 変換しない（SDK は cumulative） | 2,390 | 系列なし | 2,390 |
| b: Collector で Datadog 向けだけ delta に変換する | 2,379 | 2,379 | 2,379 |
| c: SDK を delta にする（Collector は変換しない） | 2,392 | 2,392 | 系列なし |

Datadog と Grafana Cloud の列は、order-api の histogram（`http.server.request.duration`）に入った件数です。

a では Datadog にアプリの histogram が出ませんでした。Datadog の Metrics Explorer で件数を見ると、設定 a を流した 14:42〜14:46 には棒がありません。

![Datadog histogram count](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13d.png)

c では逆に Grafana Cloud に出ませんでした。Grafana Cloud の Explore で設定ごとに分けると、線は e13-a と e13-b の 2 本です。Datadog の棒は 20 秒ごとの件数で、こちらの線は累計です。

![Grafana Cloud histogram count](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13e.png)

どちらも Collector の記録では送信は成功で、エラーのログもありません。届いていないことに、Collector の側からは気づけませんでした。

11 月に消えたのは起動直後の計測でしたが、Agent を置かない今回の設定 a では 1 件も入りませんでした。Datadog の[ドキュメント](https://docs.datadoghq.com/metrics/open_telemetry/otlp_metric_types/)には、cumulative の Counter は前の点との差分にして送り、最初の点は送らない、という説明があります。11 月の結果はこの説明と合っています。

b では両方の件数が送ったリクエストの数と一致しました。b は SDK を既定の cumulative のままにして、Datadog 向けの pipeline にだけ `cumulative_to_delta` を入れた設定です。送り先がこの 2 つなら、この設定がよさそうです。SDK を delta にして、Grafana Cloud 向けを cumulative に変換する設定は試していません。

b では起動直後の分も欠けていません。`cumulative_to_delta` が、自分より後に始まった系列なら最初の点も送るからだと思います（既定の `initial_value: auto`。[README](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/v0.167.0/processor/cumulativetodeltaprocessor/README.md)）。今回はアプリより先に Collector が起動していました。

ログは 3 つの設定とも、Collector が送った数と両方に入った数が同じでした。Grafana Cloud のスパンも Collector が送った数と同じでした。

Datadog のスパンは届いた数を確かめられていません。Datadog は取り込んだスパンの一部を検索用に保持していて（[Datadog のドキュメント](https://docs.datadoghq.com/tracing/trace_pipeline/trace_retention/)）、API で数えられたのは Collector が送ったスパンの約 1 割でした。届いたスパンを全部数える方法は見つけられませんでした。

## トレースから作るメトリクス

| 用語 | 説明 |
| --- | --- |
| trace metrics | トレースから作る、リクエスト数、エラー数、処理時間のメトリクスです。Datadog では名前が `trace.` で始まり、サービスごとの画面で使われます。 |

![Trace metrics](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d13_trace_metrics.png)

Datadog の[ドキュメント](https://docs.datadoghq.com/opentelemetry/setup/otlp_ingest/traces/)には、OTLP のエンドポイントへ直接送ったトレースからは、既定では trace metrics が計算されないと書いてあります。Collector から送る場合の[設定の例](https://docs.datadoghq.com/opentelemetry/setup/collector_exporter/)では、`span_metrics` connector でトレースからメトリクスを作っています。今回もこの connector を使いました。connector の出力は delta なので、Datadog 向けの pipeline にだけ入れています。

Datadog には `trace.http.server.request` や `trace.postgresql.query` といった名前で出ました。order-api の `trace.http.server.request.hits` は 3 つの設定とも送ったリクエストの数と一致しました（a 2,390、b 2,379、c 2,392）。

設定 c の order-api を、Datadog のサービスの画面で開きました。リクエスト数は 2.39k、エラーは 11 件です。負荷をかけた側で数えた 502 の応答も 11 件でした。

![Datadog service page](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13f.png)

11 月の構成 C でも、HTTP の受信は `trace.http.server.request` という名前でした（[14 枚目](https://speakerdeck.com/seike460/datadog-otel-merit?slide=14)）。今回は Agent が無いので connector で作りましたが、名前は同じです。

Grafana Cloud には connector の出力を送っていませんが、`traces_spanmetrics_calls_total` などのメトリクスができていました。届いたトレースからメトリクスを作る metrics-generator という機能があり（[Grafana Cloud のドキュメント](https://grafana.com/docs/grafana-cloud/send-data/traces/metrics-generator/)）、その出力だと思います。ドキュメントには既定で無効と書いてありますが、今回のスタックでは動いていました。こうしてできたメトリクスも active series として課金の対象になるそうです。

## 同じトレースを両方で開く

設定 b のトレースを 1 つ選んで、Datadog と Grafana Cloud の両方で開きました。trace_id は `f1a135510c89f8d5b827b35bd9da8881` です。

![Datadog trace](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13g.png)

![Grafana Cloud trace](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13h.png)

どちらも 16 スパン、1.05 秒で、開始の時刻も同じです。

名前の出方は違いました。Grafana Cloud では一番上のスパンがスパン名の `POST /orders` で出ています。Datadog では operation 名が `http.server.request`、resource 名が `POST` です。

Datadog の画面では、order-api から inventory を呼ぶスパンが `inventory`、DB のスパンが `shop`（DB の名前）と出ています。API で読むと、どちらも service は呼び出した側のままでした。画面では呼び出し先の名前で出しているのだと思います。

## 11 月の検証との違い

![Routes](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d13_routes.png)

11 月はアプリの OpenTelemetry SDK から Datadog Agent へ OTLP で送りました（[8 枚目](https://speakerdeck.com/seike460/datadog-otel-merit?slide=8)）。今回は Agent の位置に Collector を置いて、Datadog の OTLP のエンドポイントと Grafana Cloud へ送っています。

11 月の資料では OTel にするメリットを 4 つ挙げて仮に評価しました（[16 枚目](https://speakerdeck.com/seike460/datadog-otel-merit?slide=16)）。

![November slide 16](https://d24ujl2xtvrks4.cloudfront.net/media/posts/090258b209c155272b2db7bf51ce2e4631d4e698.jpg)

メトリクスの temporality と trace metrics の名前は上の節に書きました。11 月の資料に書いたほかのことも今回の結果と比べてみます。

| 11 月の資料 | 今回 |
| --- | --- |
| URL だけ変えて、トレースを test agent にも送りました（16 枚目）。 | exporter を 2 つ並べて、Datadog と Grafana Cloud へ送りました。 |
| FireLens と OTLP の両方から、同じログが届きました（15 枚目）。 | ログの経路は OTLP の 1 本で、Collector が送った数と同じ数が入りました。 |
| ログの Trace タブで、同じトレースを開けました（13 枚目）。 | 同じ trace_id のログが、Datadog にも Grafana Cloud にも 3 件ありました。 |
| postgres.js 用の公式の計装が無く、約 40 行を手書きしました（12 枚目）。 | アプリは Go で、otelpgx が Postgres のスパンを出しています。 |

11 月の資料には OTel のメトリクスのうち 2 種類が custom metrics に数えられたと書きました（15 枚目）。

今回アプリが送ったメトリクスは `http.server.request.duration`、`http.client.request.duration`、`db.client.operation.duration` の 3 種類です。Datadog の[ドキュメント](https://docs.datadoghq.com/opentelemetry/integrations/trace_metrics/)の表では、`span_metrics` connector で作る trace metrics は APM に含まれます。SDK が出す HTTP のメトリクスは、落とさないかぎり custom metrics として課金されるそうです。今回の分がいくつに数えられたかは確かめていません。

## 数えるときにつまずいたところ

あとで数え直すと、Datadog 側の件数が増えていました。設定 a のログは 3,161 件から 4,019 件になり、系列が無かった histogram にも件数が入っていました。次に流した設定 b のデータまで、設定 a の分として数えていたのが原因です。この記事に載せた数字はこれを直して数え直したものです。

3 つの設定は `deployment.environment.name` の値（Datadog では env のタグになります）で見分けていて、`host.name` は同じにして続けて流していました。`host.name` は Collector の `resource` processor で付けたもので、Datadog にはその名前のホストが 1 台できています。Datadog の[ドキュメント](https://docs.datadoghq.com/opentelemetry/setup/collector_exporter/)には、`host.name` を付けると Fargate や Lambda ではホストとして課金される、という注意があります。

調べると、設定 b のログ 3,152 件のうち 1,880 件に、設定 a の env のタグも付いていました。そのうちの 1 件のタグです。

```json
[
  "dd.otlp.intake:logs",
  "env.0:e13-b",
  "env.1:e13-a",
  "env:e13-a",
  "env:e13-b",
  "otel_source:protobuf_endpoint",
  "service.namespace:shop",
  "service:order-api",
  "source:otlp_log_ingestion"
]
```

Datadog のホストの一覧を API で見ると、env がホストのタグにもなっていました。設定 c を流したあとのホストのタグです。

```json
"tags_by_source": {
  "Datadog": ["host:e13-lab"],
  "OTel": ["env:e13-c"]
}
```

ホストのタグはそのホストから届いたメトリクスやログ、トレースにも付きます（[Datadog のドキュメント](https://docs.datadoghq.com/getting_started/tagging/)）。設定を切り替えた直後は、前の env がホストのタグに残っていたのだと思います。

Datadog の Metrics Explorer で、histogram の件数を env ごとに分けた画面です。設定 b は初めの 4 本、設定 c は初めの 3 本の棒が、前の設定の env も付いた系列（`e13-a, e13-b` と `e13-b, e13-c`）になっています。

![Datadog histogram count by env](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13i.png)

最初は数える区間を後ろへ 60 秒延ばしていたので、設定 a の env が付いた設定 b のデータまで区間に入っていました。Datadog 側は区間の終わりを延ばさずに数え直しました。env を変えて比べるときは、`host.name` も変えるほうがよさそうです。

## 送り先の片方が止まったとき

送り先が 2 つあると、片方が止まったときにもう片方へ影響が出ないかが気になります。ここは Datadog と Grafana Cloud の代わりに、手元に受信用の Collector を 2 つ置いて試しました。負荷の途中で片方を 90 秒止めて、exporter のキューの設定を 3 通りに変えています。

| 用語 | 説明 |
| --- | --- |
| sending_queue | exporter が送る前のデータをためるキューです。既定で有効になっていて、1,000 リクエストまでためます。 |
| retry_on_failure | 送信に失敗したときに、間隔をあけて送り直す設定です。既定で有効になっていて、300 秒で打ち切ります。 |

![Failover setup](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/d13_failover.png)

止めないほうの exporter が `otlp_http/a`、止めるほうが `otlp_http/b` です。

| キューの設定 | 止めていない側に届いたリクエスト | 止めた側に届いたリクエスト | 止めていない側の重複スパン |
| --- | --- | --- | --- |
| 既定（`queue_size` 1000） | 1,803 件中 1,803 | 1,803 件中 1,803 | 0 |
| `queue_size` 5 | 1,770 件中 1,287 | 1,770 件中 679 | 8,007 |
| 無効 | 1,809 件中 836 | 1,809 件中 591 | 0 |

リクエストの数は止めていた 90 秒の間に送ったもののうち、トレースが届いた数です。重複スパンは実行全体の数です。

Collector 自身のメトリクスを手元の Mimir に送って、Grafana でも見ました。既定、`queue_size` 5、無効の順に流していて、画面の凡例では default、small、noqueue です。

既定のキューでは、止めていない側は影響を受けませんでした。止めた側のキューは 88 リクエストまで増えて、起動し直したあとで全部届きました。

![Exporter queue size](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13b.png)

キューを 5 に絞ると、止めた側のキューがあふれて、Collector は 12,941 スパンの受信を拒みました。拒んだ分も止めていない側には届いています。アプリの SDK が同じデータを送り直したので、そのうち 8,007 スパンが重複になりました。残りの 4,934 スパンは止めた側には届いていません。

![Refused spans](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13c.png)

キューを無効にすると、止めていない側に届いたのは 1,809 件中 836 件でした。Collector は 2,878 スパンの受信を拒んでいて、止めた側の exporter が送信に失敗した数と同じです。pipeline に exporter が 2 つあると、Collector は 1 つの呼び出しが終わってから次の exporter を呼びます（v0.167.0 のコードで確かめました）。キューが無いと、止まった送り先への再試行が終わるまで、その exporter の呼び出しが終わりません。アプリの SDK のログには、送信の時間切れが 18 行出ていました。Collector の応答を待っているあいだに、SDK がためきれないスパンを捨てたのだと思います。

exporter ごとの毎秒の送信スパン数も見ました。止めた側の `otlp_http/b` が 0 になっているところが、止めていたあいだです。止めていない側の `otlp_http/a` は既定では変わらず、`queue_size` 5 と無効では止めているあいだに落ち込んでいます。

![Sent spans by exporter](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f13a.png)

この実験は 2 回流していて、表と画面は 2 回目のものです。キューを無効にした場合だけ、1 回目と結果が違いました。1 回目は止めていない側に届いたのが 1,806 件中 587 件で、止めた側と同じ数でした。Collector の記録では、1 回目は両方の exporter が 3,850 スパンずつ送信に失敗していて、2 回目は止めた側の exporter だけが 2,878 スパン失敗しています。2 つの exporter のどちらを先に呼ぶかは、設定ファイルに書いた順とは限りません。1 回目は止めた側が先に、2 回目は止めていない側が先に呼ばれたのだと思います。

送り先を 2 つにするときは、exporter のキューを有効のままにしておくのがよさそうです。ただ、止めたのは 90 秒で、再試行の打ち切り（300 秒）より短い時間です。それより長く止めた場合は試していません。

## まとめ

11 月は URL だけを変えて、トレースを別の送り先にも送りました。今回 Datadog と Grafana Cloud の 2 つへ送ってみて、トレースとログは exporter を 2 つ並べれば送れることがわかりました。メトリクスは同じ temporality のままだと片方には入りませんでした。

興味のある方は [seike460/lgtm-advanced-lab](https://github.com/seike460/lgtm-advanced-lab) の `experiments/e13-multi-vendor-otlp` を動かしてみてください。

The Grafana Labs Marks are trademarks of Grafana Labs, and are used with Grafana Labs’ permission. We are not affiliated with, endorsed or sponsored by Grafana Labs or its affiliates.
