# E13: 1 つの Collector から Datadog と Grafana Cloud へ OTLP を送る

## 目的

アプリは OTLP で Collector に送るだけにします。送り先ごとの違い（認証、圧縮、メトリクスの temporality）は、Collector の設定が受け持ちます。
この設定と、片方の送り先が止まったときの様子を確かめます。

## 流れの図

```
delivery
order-api --+                                  +--> Datadog       (dd-api-key、zstd)
            +--OTLP HTTP--> otelcol (:4318) ---+
inventory --+                                  +--> Grafana Cloud (Basic 認証)

failover（送り先の代わりに受け口を置く）
order-api --+                                  +--> sink-a
            +--OTLP HTTP--> otelcol ----------+
inventory --+                                  +--> sink-b  (負荷の途中で 90 秒止める)
```

## 前提

- Docker です。このリポジトリのほかの実験と同じです。
- 既存の 7 つの compose project とは別の project（`lgtm-lab-e13`）で動きます。ネットワークもポートも別です。
  - order-api は `127.0.0.1:18081`、Collector 自身のメトリクスは `127.0.0.1:18888` です。
  - ほかの実験の環境は、起動していなくてかまいません。
- failover は外部のサービスが要りません。
- delivery は Datadog と Grafana Cloud が要ります。接続情報は 2 つの設定ファイルに置きます（`chmod 600` にします）。値はリポジトリにも画面にも出さないでください。
  - `~/.config/lgtm-advanced-lab/datadog.conf`: `DD_SITE`（組織のサイト。例: `datadoghq.com`）、`DD_API_KEY`、`DD_APP_KEY`。`DD_APP_KEY` は読み取りに使います。無いときは、Datadog 側の読み取りを飛ばします。Application key のスコープを絞るときは、`apm_read`、`logs_read_data`、`timeseries_query`、`metrics_read` を付けます。
  - `~/.config/lgtm-advanced-lab/grafana-cloud.conf`: E12 と同じファイルです。変数は次のとおりです。
    - `GC_OTLP_ENDPOINT`、`GC_OTLP_INSTANCE_ID`、`GC_OTLP_TOKEN`（送信に使う。3 つとも必須）
    - `GC_GRAFANA_URL`、`GC_GRAFANA_TOKEN`（読み取りに使う。2 つが揃わないときは、Grafana Cloud 側の読み取りを飛ばします）

## 実行

リポジトリ直下から実行します。

```bash
bash experiments/e13-multi-vendor-otlp/failover.sh   # 約 14 分。結果は results/e13.json の failover に出ます
bash experiments/e13-multi-vendor-otlp/run.sh        # delivery。a、b、c で約 20 分。run.sh b のように 1 つだけも流せます
```

- 環境変数で、delivery の負荷を変えられます。`E13_RATE`（毎秒のリクエスト数。既定 20）、`E13_LOAD_SECONDS`（負荷の秒数。既定 120）、`E13_SETTLE`（負荷のあと数える前に待つ秒数。既定 120）です。
- delivery は、3 つの設定を数えたあとにもう一度読み直します。送り先への反映が遅れた分を見るためです。待つ秒数は `E13_RECHECK`（既定 300）で、0 にすると読み直しません。
- failover は毎秒 20 リクエスト、210 秒です。開始 30 秒後に `sink-b` を止め、90 秒後に起動し、負荷が終わってから 60 秒待って数えます。
- failover に `E13_SELFMON=1` を付けると、Collector が自分のメトリクス（8888 番）を 5 秒おきに取り、手元の Alloy（`alloy:4318`）を通して Mimir に送ります。
  - `compose/e13.selfmon.yaml` と `collector/selfmon.yaml` を重ねます。付けないときの動きは変わりません。
  - alloy と mimir の環境（ネットワーク `lgtm-lab-net`）が起動している必要があります。
  - Grafana のデータソース `Mimir (team-a)` で引けます。`e13_case` のラベルが `default`、`small`、`noqueue` です。`job` は `otelcol-contrib` になります。
- 集計だけをやり直すときは `python3 experiments/e13-multi-vendor-otlp/failover.py` です。delivery の読み取りだけをやり直すときは `bash experiments/e13-multi-vendor-otlp/run.sh recollect` です。
- 終わると `lgtm-lab-e13` を消します。途中で失敗したときや、Ctrl-C で止めたときも消します。
- 生データは `tmp/e13/` に残ります。Git の対象外です。

delivery の 3 つの設定は次のとおりです。

| 名前 | Collector の設定 | 目印（`deployment.environment.name`） | アプリの SDK の temporality |
| --- | --- | --- | --- |
| a | `collector/no-convert.yaml`（何も変換しない） | `e13-a` | cumulative（既定） |
| b | `collector/datadog-delta.yaml`（Datadog 向けのメトリクスだけ delta に変換） | `e13-b` | cumulative |
| c | `collector/no-convert.yaml` | `e13-c` | delta（`OTEL_EXPORTER_OTLP_METRICS_TEMPORALITY_PREFERENCE=delta`） |

## Collector の設定の要点（`collector/datadog-delta.yaml`）

Datadog 向けの値は、Datadog のドキュメント（https://docs.datadoghq.com/opentelemetry/setup/collector_exporter/）の例に合わせています。`span_metrics` connector と `otlp_http` exporter の設定は、値を変えずに写しました。

| pipeline | receivers | processors | exporters |
| --- | --- | --- | --- |
| traces | otlp | resource | otlp_http/datadog、otlp_http/grafana、span_metrics |
| metrics/datadog | otlp、span_metrics | resource、cumulative_to_delta | otlp_http/datadog |
| metrics/grafana | otlp | resource | otlp_http/grafana |
| logs | otlp | resource | otlp_http/datadog、otlp_http/grafana |

- exporter 2 つの違い
  - Datadog（`otlp_http/datadog`）: endpoint は `https://otlp.${DD_SITE}`。認証は `dd-api-key` ヘッダー。圧縮は zstd（level 3）。`sending_queue.batch` は bytes 単位で、最小 2MiB、最大 4MiB。
  - Grafana Cloud（`otlp_http/grafana`）: `basic_auth` extension で Basic 認証。ユーザーがインスタンス ID、パスワードがトークンです。
- `span_metrics` connector は Datadog 向けだけです。traces の出力の 1 つとして受け、`metrics/datadog` に流します。aggregation temporality は delta、ヒストグラムは exponential です。
- `cumulative_to_delta` は `metrics/datadog` だけに入れています。Grafana Cloud 向けは cumulative のままです。
- `resource` processor は、`deployment.environment.name`（`E13_ENV` の値）と `host.name`（`e13-lab`）を付けます。
- `no-convert.yaml` との差は、`cumulative_to_delta` の有無と、metrics の分け方です。`no-convert.yaml` は、メトリクスを 1 本の pipeline から両方へ送り、`span_metrics` は別の pipeline で Datadog にだけ送ります。この別の pipeline には `resource` processor がありません。`span_metrics` の入力（traces の pipeline）で同じ属性を付けているので、出力は変わりません。
- 入れていないもの: `host_metrics` receiver、`resource_detection` processor、`datadog` extension、`forward/traces_sample` connector、`service.telemetry` の自己送信。設定ファイルの先頭のコメントにも書いています。
- failover は `collector/failover.yaml` を使います。exporter が `otlp_http/a`（sink-a）と `otlp_http/b`（sink-b）で、`sending_queue` の有効と大きさだけを環境変数で切り替えます。`retry_on_failure` は既定のままです。メトリクスとログは受けて捨てます。

## 数え方

細かい式は、`failover.py` と `measure.py` にあります。

- failover
  - 受け口のファイルにあるスパン（trace_id と span_id の組）を数えます。
  - 負荷の道具が記録した trace_id と受け口のスパンを突き合わせ、リクエスト単位で、どちらの受け口に届いたかを見ます。時間は、止めた時刻と起動した時刻で 3 つに分けます。
  - Collector 自身のメトリクス（受信、拒否、送信、失敗）と、アプリのログの送信エラーを数えます。
- delivery
  - Collector 自身のメトリクスで、exporter ごとの送信数と失敗数を数えます。
  - Datadog は API、Grafana Cloud は問い合わせで、届いた数を読みます。問い合わせの区間は、あとで読み直しても変わらないように固定しています。
    - Grafana Cloud のログとスパンは、負荷の開始から、数えはじめた時刻の 60 秒後までです。数えはじめるのは、負荷が終わって 120 秒待ったあとです。
    - Grafana Cloud のメトリクスと Datadog は、負荷の開始の 60 秒前から、数えはじめた時刻までです。Datadog の区間をこう決めた理由は「つまずいたところ」に書いています。
  - 比べる基準は、負荷の道具が送ったリクエストの数です。order-api の HTTP サーバーの histogram の件数と比べます。
  - Datadog のスパンは、検索用に保持された分だけを数えています。全部の数の代わりに、`span_metrics` から作られた `trace.http.server.request.hits` を、送ったリクエストの数と比べます。
  - 数えたのは、読んだ時点で送り先に反映されていた分です。測定の区間の終わりから読むまでの秒数（`read_delay_sec`）を結果に残します。

## 結果（failover。2026-12-21 の実行、`results/e13.json`）

2 回流しました。ここの数字は 2 回目（15:55 JST 開始、`E13_SELFMON=1`）のもので、`results/e13.json` も 2 回目です。1 回目（11:59 JST 開始）の結果は `results/e13-failover-run1.json` に残しています。

止めている 90 秒間（`requests.during`）の数字です。スパンの数字は、実行全体の合計です。sink-b の数には、起動し直したあとに届いた分も入っています。

| 設定 | 止めている間に送ったリクエスト | sink-a にトレースが届いたリクエスト | sink-b にトレースが届いたリクエスト | どちらにも届かなかったリクエスト | sink-a の重複スパン | sink-b に届かなかったスパン | Collector が受信を拒んだスパン | アプリの送信エラーの行 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 既定（`queue_size` 1000） | 1,803 | 1,803 | 1,803 | 0 | 0 | 0 | 0 | 0 |
| `queue_size` 5 | 1,770 | 1,287 | 679 | 483 | 8,007 | 4,934 | 12,941 | 18 |
| キューなし | 1,809 | 836 | 591 | 973 | 0 | 2,878 | 2,878 | 18 |

ログで確かめた失敗の起き方は次のとおりです。

- 既定: Collector のログに、sink-b への `no such host` が 53 行ありました。スパンは両方の受け口に全部届き、アプリの送信エラーはありませんでした。
- `queue_size` 5: sink-b 向けの exporter で、`no such host`（32 行）と `sending queue is full`（43 行）が出ました。アプリ側にも `sending queue is full` の送信エラーが出ました。sink-a には同じスパンが重ねて届いています。
- キューなし: sink-b 向けは `no such host`（計 61 行）と `context canceled`（計 2 行）でした。sink-a 向けの失敗はありません。アプリ側は `exporter export timeout` の送信エラーでした。

Collector 自身のメトリクス（`E13_SELFMON=1` で Mimir に入れた 5 秒おきの値）では、次のように見えました。画面は `article/figures/f13a.png`、`f13b.png`、`f13c.png` です。撮り方は [figures/shots/README.md](../../figures/shots/README.md) にあります。

- 既定: sink-b 向けのキュー（`otelcol_exporter_queue_size`）は 88 まで増え、起動し直したあとに 0 に戻りました。sink-a 向けは 0 のままです。
- `queue_size` 5: sink-b 向けのキューは 5 で止まり、受信の拒否（`otelcol_receiver_refused_spans`）が 12,941 まで増えました。
- キューなし: キューの系列はありません。受信の拒否は 2,878 まで増えました。

### 1 回目との違い

既定と `queue_size` 5 は、2 回とも同じ形でした。`queue_size` 5 の 1 回目は、止めている間の 1,804 件中 sink-a に 1,339 件、sink-b に 570 件、重複 9,028、拒否 14,980 です。キューなしは形が違いました。

| キューなし | 止めている間に送ったリクエスト | sink-a に届いた | sink-b に届いた | どちらにも届かなかった | 送信に失敗したスパン（`otelcol_exporter_send_failed_spans`） | Collector のログ |
| --- | --- | --- | --- | --- | --- | --- |
| 1 回目 | 1,806 | 587 | 587 | 1,219 | `otlp_http/a` 3,850、`otlp_http/b` 3,850 | sink-b 向け `no such host` 計 59 行、sink-a 向け `context canceled` 計 36 行 |
| 2 回目 | 1,809 | 836 | 591 | 973 | `otlp_http/b` だけ 2,878 | sink-b 向け `no such host` 計 61 行と `context canceled` 計 2 行 |

Collector のコード（v0.167.0）で確かめたことは次のとおりです。

- pipeline に exporter が複数あると、Collector は exporter を 1 つずつ順に呼びます。1 つが error を返しても次を呼び、error はまとめて呼び出し元に返します（`internal/fanoutconsumer/traces.go`）。呼ぶ順は、設定ファイルに書いた順とは限りません（`service/internal/graph/graph.go`）。
- OTLP の HTTP receiver は、permanent でない error を 503 に対応づけています（`receiver/otlpreceiver/internal/errors/errors.go`）。アプリの SDK のログにも `retry-able request failure` と出ました。
- キューが無効だと、再試行は呼び出し元を待たせたまま行います。呼び出し元の context が取り消されると、`request is cancelled or timed out` を返します（`exporter/exporterhelper/internal/retry_sender.go`）。

ここから、次のように読んでいます。確かめたのは上のコードとログまでです。

- `queue_size` 5 の重複: sink-b 向けのキューがあふれると、受信全体が失敗になり、アプリの SDK が同じデータを送り直します。sink-a 向けは最初の送信も成功しているので、同じスパンが重ねて届きます。
- キューなしの 1 回目: sink-b 向けが先に呼ばれたと読んでいます。sink-b 向けの再試行が続くあいだ、呼び出し元は待たされます。アプリの送信が時間切れになると context が取り消され、そのあとで呼ばれた sink-a 向けの送信も失敗します。
- キューなしの 2 回目: sink-a 向けが先に呼ばれたと読んでいます。sink-a 向けは成功し、そのあとの sink-b 向けだけが失敗します。Collector が受け取ったスパンは全部 sink-a に届いています（sink-a の 24,871 = 受信 21,993 + 拒否 2,878）。
- キューなしでは、どちらの回も、止めている間に sink-a へ届いたリクエストが半分以下でした。Collector が応答を返すまでアプリの SDK の送信が待たされ、そのあいだに SDK がためきれないスパンを捨てたと読んでいます。SDK の側は確かめていません。

sink-b を起動したあとの区間（`requests.after`）でも、どちらにも届かないリクエストがありました。`queue_size` 5 は 1,724 件中 99 件、キューなしは 1,777 件中 44 件、既定は 0 件です。1 回目は順に 1,798 件中 186 件、1,794 件中 13 件、0 件でした。sink-b が戻ったあとの回復の詳しい経過は調べていません。

区間の境目には誤差があります。止めた時刻は `docker compose stop` が終わったあとに記録していて、スパンの時刻はコンテナの時計です。キューなしでは、止める前に送ったリクエストにも届かないものがありました。2 回目は sink-b に届かなかったものが 615 件中 35 件、1 回目はどちらにも届かなかったものが 620 件中 21 件です。既定と `queue_size` 5 では、止める前のリクエストは全部届いています。

## 結果（delivery。2026-12-21 の実行、`results/e13.json`）

負荷は、設定ごとに毎秒 20 リクエストを 120 秒です。数字は、数えはじめた時刻の 17〜25 分後に `run.sh recollect` で読み直した値です（`read_delay_sec`）。

送ったリクエストの数と、order-api の `http.server.request.duration`（histogram）に入った件数です。右端は、`span_metrics` から作られた Datadog のメトリクスです。

| 設定 | 送ったリクエスト | Datadog の件数 | Grafana Cloud の件数 | Datadog の `trace.http.server.request.hits`（order-api） |
| --- | --- | --- | --- | --- |
| a（変換しない。SDK は cumulative） | 2,390 | 系列なし | 2,390 | 2,390 |
| b（Datadog 向けだけ delta に変換する） | 2,379 | 2,379 | 2,379 | 2,379 |
| c（SDK が delta。変換しない） | 2,392 | 2,392 | 系列なし | 2,392 |

Collector が送った数と、送り先に入った数です。Collector が送ったスパンとログの数は、2 つの exporter で同じでした。

| 設定 | Collector が送ったスパン | Datadog で検索できたスパン | Grafana Cloud のスパン | Collector が送ったログ | Datadog のログ | Grafana Cloud のログ |
| --- | --- | --- | --- | --- | --- | --- |
| a | 18,279 | 1,685 | 18,279 | 3,161 | 3,161 | 3,161 |
| b | 18,294 | 1,855 | 18,294 | 3,152 | 3,152 | 3,152 |
| c | 18,419 | 1,865 | 18,419 | 3,176 | 3,176 | 3,176 |

- a では、Datadog にアプリの histogram の系列がありませんでした。Collector は Datadog に 494 点を送っています（アプリの 360 点と `span_metrics` の 134 点）。失敗の系列も、警告やエラーのログもありません。Datadog のドキュメント（https://docs.datadoghq.com/opentelemetry/setup/otlp_ingest/metrics/）には、cumulative の histogram は、成功の応答を返したうえで捨てると書いてあります（2026-12-21 時点）。
- c では、Grafana Cloud にアプリの histogram の系列がありませんでした。入ったのは `target_info` だけです。Collector は Grafana Cloud に 132 点を送っていて、こちらも失敗の系列や警告のログはありません。
- b では、両方の件数が送ったリクエストの数と一致しました。inventory の件数も、両方とも 753 で同じです。
- `trace.http.server.request.hits` は、3 つの設定とも送ったリクエストの数と一致しました。inventory の hits は、`POST /orders` の数と一致しました（746、753、755）。Datadog には `trace.http.server.request`、`trace.http.client.request`、`trace.postgresql.query` と、それぞれの `.hits` などが出ました。
- Datadog で検索できたスパンは、Collector が送った数の 9〜10% でした。Datadog は、取り込んだスパンの一部を retention filter で保持します（https://docs.datadoghq.com/tracing/trace_pipeline/trace_retention/）。取り込んだ数の見積もりのメトリクス（`datadog.estimated_usage.apm.ingested_spans`）は 18,579、18,646、18,713 で、送った数とは一致しませんでした。
- Grafana Cloud には、送っていない `traces_spanmetrics_calls_total`、`traces_spanmetrics_latency`、`traces_spanmetrics_size_total`、`traces_target_info` がありました（`results/e13.json` に記録しています）。あとでメトリクス名の一覧を引くと、`traces_service_graph_request_total` と `traces_service_graph_request_failed_total` もありました。Grafana Cloud のドキュメント（https://grafana.com/docs/grafana-cloud/send-data/traces/metrics-generator/）には、metrics-generator がトレースからメトリクスを作り、同じスタックの Prometheus に書くとあります。既定では無効で、作られたメトリクスは active series として課金の対象になる、とも書いてあります（2026-12-21 時点）。このスタックでは動いていました。

届いたデータを Datadog と Grafana Cloud の画面で開いたものが、`article/figures/f13d.png` から `f13i.png` です。順に、Datadog の histogram の件数、Grafana Cloud の histogram の件数、Datadog のサービスの画面（設定 c）、同じトレース（設定 b）を Datadog と Grafana Cloud で開いた画面、Datadog の histogram の件数を env で分けた画面です。撮り方は [figures/shots/README.md](../../figures/shots/README.md) にあります。

## 読み方の注意

- 手元の 1 台、合成の負荷です。failover は 2 回流し、キューなしの結果は 2 回で形が違いました。数字は傾向を見るためのものです。
- 止め方は `docker compose stop` です。Collector からは、名前が引けない失敗（`no such host`）に見えました。HTTP の 5xx や応答の遅れは試していません。
- 止めた 90 秒は、再試行の既定の打ち切り（`retry_on_failure.max_elapsed_time` 300 秒）より短い時間です。300 秒を超えて止めたときは調べていません。
- デモアプリが出すメトリクスは histogram だけです（otelhttp の自動計装と DB の計装）。Counter と UpDownCounter はありません。そのため、temporality の違いが出るのは histogram の分だけです。
- delivery は、設定ごとに 1 回ずつの実行です。Datadog はトライアルの組織で、retention filter は既定のままです。Grafana Cloud は無料枠です。
- delivery の 3 つの設定は、同じ `host.name` で続けて流しました。Datadog 側の数は、区間を固定して数えています（「つまずいたところ」）。
- SDK を delta にして、Grafana Cloud 向けだけ cumulative に変換する形は試していません。

## つまずいたところ

- Grafana Cloud には、同じ種類のデータソースが複数あります。Loki を種類で選ぶと、ログ本体ではないデータソースに当たり、ログが 0 件に見えました。標準の uid（`grafanacloud-traces`、`grafanacloud-prom`、`grafanacloud-logs`）で選ぶようにしました。
- Tempo の検索は、1 回に返すトレースの数（今回は 1,000）で頭打ちになります。スパンの数は、TraceQL metrics の `count_over_time()` で数えました。
- Mimir への瞬間の問い合わせは、直近の 5 分しか見ません。負荷のあと時間をおいて数えると、系列が見つからなくなりました。問い合わせの時刻は、測定の区間に固定しています。
- Collector 自身のメトリクスの名前は、0.167.0 では `_total` が付きません（`otelcol_exporter_sent_spans` など）。失敗の系列（`otelcol_exporter_send_failed_spans` など）は、値が 0 の間は出ません。
- 送り先に届かないまま再試行を続けている exporter には、送信数の系列も失敗数の系列も出ませんでした。送り先を名前の引けないホストにして、負荷の 60 秒と待ちの 60 秒のあとで見たときの結果です（再試行の打ち切りは 300 秒です）。Collector のログでは、再試行の行は info で出ます。
- Datadog は、`host.name`（3 つの設定とも `e13-lab`）の名前でホストを作り、env を OTel 由来のホストのタグとして持ちました（`GET /api/v1/hosts` の `tags_by_source`）。設定を続けて流したので、次の設定のデータに、前の設定の env のタグも付きました。
  - b のログ 3,152 件のうち 1,880 件に `env:e13-a` が、c のログ 3,176 件のうち 2,046 件に `env:e13-b` が付いています（`logs_with_previous_env`）。
  - メトリクスも同じです。b の最初の約 80 秒の点は、`env:e13-a` でも引けました。
  - Datadog のドキュメント（https://docs.datadoghq.com/getting_started/tagging/）には、ホストのタグは、そのホストから届いたメトリクス、ログ、トレースにも付くと書いてあります。env がホストのタグになる条件は、ドキュメントでは見つけられていません。
- はじめは Datadog の区間を、数えはじめた時刻の 60 秒後まで延ばしていました。次の設定は 16 秒後に始まるので、読み直したときに次の設定のデータが混ざりました。a の histogram は系列なしから 1,016 件（order-api 767 件、inventory 249 件）に、a のログは 3,161 件から 4,019 件に増えて見えました。いまは区間の終わりを延ばしていません。
- `span_metrics` から作られた `trace.` のメトリクスは、Datadog では集計の区間の始まりの時刻に置かれていました。最初の点は、負荷の開始の 0〜5 秒前です。区間を負荷の開始からにすると、a と b の hits は約 56% しか数えられませんでした。いまは区間の始まりを 60 秒早めています。
- a のメトリクス名の一覧（`datadog.metrics.metric_names`）には、読み直したあと、アプリの histogram の名前が入っています。b のデータに `env:e13-a` も付いたためです。負荷の 120 秒後に読んだ 1 回目の一覧にはありませんでした。
- Datadog のスパンとログの集計 API は、データが 1 件も無い新しい組織では 400（`No valid indexes specified`）を返しました。データが届くと 200 になります。
- Datadog のログの集計 API は、10 秒に 10 回までです。超えると 429 が返りました。
