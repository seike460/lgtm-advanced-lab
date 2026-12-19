# 落とし穴集

この検証で実際に踏んだ落とし穴を、部品ごとにまとめました。
どの件も手元の環境で起きたか、実測で確かめたものです。
ソースを読んだだけで、手元では再現していないものはそのとおり書きました。
数字は `results/*.json` か各実験の README にある値だけを使い、出どころを添えています。

1 件の形は次のとおりです。

- 見出し: 症状を 1 文で
- 原因
- 直し方
- 確かめた場所: 実験の README、`results/` のキー、`docs/source-reading.md`、設定ファイル

## バージョン

| 部品 | バージョン |
| --- | --- |
| Grafana | 13.4.0 |
| Loki | 3.7.11 |
| Tempo | 3.1.2 |
| Mimir | 3.2.7 |
| Pyroscope | 2.5.1 |
| Alloy | 1.23.0 |

## 目次

- [Loki](#loki)
- [Tempo](#tempo)
- [Mimir](#mimir)
- [Grafana](#grafana)
- [Alloy と OTel Collector](#alloy-と-otel-collector)
- [Pyroscope](#pyroscope)
- [AWS Lambda（OTel のレイヤー）](#aws-lambdaotel-のレイヤー)
- [計測のしかた](#計測のしかた)

---

## Loki

### L1. OTLP で送ると、Pod 名と instance ID がラベルになり、ストリームが Pod の数だけ増える

- 原因: OTLP の resource 属性にはインデックスのラベルにする既定の一覧があります。`k8s.pod.name` と `service.instance.id` が入っています。
  テナント側で structured metadata に降ろそうとしても、既定の一覧が先頭に足され、最初に一致した設定が勝ちます。
- 直し方: テナントの `otlp_config.resource_attributes` に `ignore_defaults: true` を書き、ラベルにする属性だけを `index_label` で並べます。
- 結果: 同じ 20 万行で、ストリームは 2,000 本から 20 本になりました（100 分の 1）。
- 確かめた場所
  - [E1 の README](../experiments/e01-loki-labels/README.md)
  - [results/e01.json](../results/e01.json) の `measurements.streams`、`measurements.chunks`
  - [設定の例](../experiments/e01-loki-labels/config/overrides-b.yaml)
  - [source-reading.md](source-reading.md) の Loki 表（1〜2 行目）

### L2. 集計クエリが HTTP 400 `maximum number of series (500) reached` で失敗する

- 原因: `max_query_series` の既定が 500 です。1 回のクエリが返せる系列の上限です。
  Pod 別の集計（`sum by (k8s_pod_name)`）は 2,000 系列になります。structured metadata に降ろした側でも、同じ上限に当たります。
- 直し方: 上限を上げるか、集計の `by` を減らします。この環境は 5000 にしています。
- 確かめた場所
  - [E1 の README](../experiments/e01-loki-labels/README.md)（「落とし穴」の 1 つ目）
  - [results/e01.json](../results/e01.json) の `measurements.limit_events`
  - [config/loki/loki.yaml](../config/loki/loki.yaml)（`max_query_series`）

### L3. `/ready` が 200 を返しても、書き込みが約 15 秒は断られる

- 原因: 3.7 は ingester と pattern ingester が起動後に約 15 秒待ちます。この間は `/ready` が 200 でも書き込みを受けません。
- 直し方: ready を確認したあと、さらに 20 秒待ってから送ります。
- 確かめた場所
  - [E1 の README](../experiments/e01-loki-labels/README.md)（「落とし穴」の 2 つ目）
  - [experiments/e01-loki-labels/lab.py](../experiments/e01-loki-labels/lab.py)（待ち時間）

### L4. ストリーム数の上限を超えると HTTP 429 が返り、待っても直らない

- 原因: 判定は ingester が行います。アクティブなストリームが上限以上だと、新しいストリームを断ります。
  返るのは文言が固定の 429 です。数字入りの詳細は debug ログにしか出ません。
  アクティブなストリームは、書き込みが止まってからも約 30 分は数えられます。
- 直し方: ラベルを減らします。再試行しても通りません。拒否の件数は `loki_discarded_samples_total{reason="stream_limit"}` で数えます。
- 結果: 上限 100 のテナントに 150 ストリームを送ると、100 本が保存され、50 本が `stream_limit` で拒否されました。push API と OTLP の両方で同じでした。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（結果 A、落とし穴）
  - [results/e09.json](../results/e09.json) の `measurements.responses`、`measurements.loki_stream_detail`、`notes`
  - [source-reading.md](source-reading.md) の Loki 表（3 行目）

### L5. recording rule で作ったエラー率から、エラーが 0 件の route が消える

- 原因: `エラー件数 / 全件数` の rule では、分子の系列がない route は割り算の結果に出ません。
- 直し方: 件数を別々に記録し、PromQL で割ります。
- 確かめた場所
  - [E2 の README](../experiments/e02-logs-to-metrics/README.md)（「落とし穴」）
  - [results/e02.json](../results/e02.json) の `notes`（5 つ目）

### L6. recording rule の値が、LogQL で計算し直した値より約 1% 少ない

- 原因: 2 つあります。
  - ruler が評価する時点で、直近 1 秒に満たない行がまだ届いていません。記録された点はあとから直りません。
  - 評価の時刻が 15 秒の格子の倍数にならず（約 6.7 秒のずれ）、range query は直前の評価の値を拾います。
- 結果: 記録された点の時刻で LogQL を計算し直すと、件数の差は平均 1.2%、最大 2.0% でした。
  同じ格子で range query を比べると、平均 1.4%、最大 4.6% ずれました。
- 直し方: ダッシュボードを LogQL から Mimir に替えると、値が少し低く出ると見込みます。
  3.7 の設定リファレンスに、評価を遅らせる項目（`evaluation_delay` に相当するもの）は見つかりませんでした。
- 確かめた場所
  - [E2 の README](../experiments/e02-logs-to-metrics/README.md)（「値の一致」「落とし穴」）
  - [results/e02.json](../results/e02.json) の `measurements.aligned_instant_vs_recorded`、`measurements.vs_truth`、`notes`

### L7. rule ファイルを置いても、Mimir に最初の点が出るまで数秒から 25 秒ほどかかる

- 原因: ruler の API は保存先のファイルを読むだけです。ファイルを置いた直後に rule が見えますが、評価の開始は別です。
  ruler の `poll_interval` は 10 秒、group の `interval` は 15 秒です。
- 直し方: Mimir に最初の点が出たことで、評価の開始を確かめます。API に rule が出ただけでは、確かめたことになりません。
- 結果: 最初の点まで 24.3 秒でした（別の実行では 7.1 秒と 12.1 秒）。
- 確かめた場所
  - [E2 の README](../experiments/e02-logs-to-metrics/README.md)（「落とし穴」の 1 つ目）
  - [results/e02.json](../results/e02.json) の `measurements.rule_listed_sec`、`measurements.rule_first_sample_sec`

### L8. structured metadata に降ろすと、1 つの Pod だけを引く問い合わせが重くなる

- 原因: structured metadata での絞り込みは、ストリームを選んだあと、チャンクを展開して 1 行ずつ行います。インデックスでは絞れません。
  B（降ろした側）はサービス全体の 1 万行を読みます。
- 結果: 1 Pod の問い合わせは、読んだ量が 18 KB から 2.2 MB に、中央値が 5.9 ms から 8.9 ms になりました（別の実行では 6.5 ms から 9.7 ms）。
  一方、全体を数える問い合わせ（Pod 別のエラー上位 10 件）は、139 ms から 107 ms に縮みました。
- 直し方: どちらが得かは問い合わせの型で決まります。Pod 単位の調査が中心か、全体の集計が中心かで選びます。
- 確かめた場所
  - [E1 の README](../experiments/e01-loki-labels/README.md)（結果と読み方）
  - [results/e01.json](../results/e01.json) の `measurements.queries`
  - [source-reading.md](source-reading.md) の Loki 表（4 行目）

---

## Tempo

### T1. テナント別の上書きを書くと、defaults が効かなくなり、全部 429 になる

- 原因: Tempo のテナント別ブロックは defaults とフィールド単位で混ざりません。書かなかった項目は 0 になります。
  `ingestion` を書かないと、取り込みレートが 0 になり、何を送っても `RATE_LIMITED` で断られます。
  span metrics の `dimensions` も上書きなので、既存の次元も全部書く必要があります。
- 直し方: そのテナントのブロックに、`ingestion`、`metrics_generator.processors`、`dimensions` など必要な値を全部書きます。
- 確かめた場所
  - [config/tempo/overrides.yaml](../config/tempo/overrides.yaml)
  - [E3 の README](../experiments/e03-span-metrics/README.md)（「落とし穴」）、[E4 の README](../experiments/e04-traceql-metrics/README.md)（「設定の要点」）
  - [E9 の README](../experiments/e09-limits/README.md)（「落とし穴」の 1 つ目）
  - [results/e03.json](../results/e03.json) の `notes`（1 つ目）

### T2. `/api/v2/traces/<id>` は、トレースが無くても 200 を返す

- 原因: v2 は存在しない trace ID にも 200 と `{"trace":{},"metrics":{}}` を返します。v1（`/api/traces/<id>`）は 404 です。
  v2 のステータスだけで「開けた」と判定すると、到達率が必ず 100% になります。
- 直し方: 本文にスパンが 1 つ以上あるかで判定します。存在しない ID を引く陰性対照を、確認項目に入れます。
- 確かめた場所
  - [E6 の README](../experiments/e06-exemplars/README.md)（「落とし穴: トレースの有無はステータスコードで判定できない」）
  - [results/e06.json](../results/e06.json) の `measurements.negative_control`、`measurements.reach_criterion`
  - [E9 の README](../experiments/e09-limits/README.md)（「落とし穴」）

### T3. metrics-generator の系列が上限を超えても、エラーにならず、`metric_overflow="true"` の系列に畳まれる

- 原因: `max_active_series` を超えた新しい系列は捨てられず、`{metric_overflow="true"}` の 1 系列にまとまります。
  既存の系列は更新され続けます。取り込みの応答は 200 のままです。
  公式の設定ドキュメントは「新規系列は追加されない」と書いていますが、実装のふるまいはこちらです。
- 直し方: 畳まれた系列と `tempo_metrics_generator_registry_series_limited_total` を監視します。
- 結果: 上限 200 に 60 種類の `span_name` を送ると、超過分は overflow の系列に入りました。上限後に初めて来た名前は個別の系列になりませんでした。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（結果 A）
  - [results/e09.json](../results/e09.json) の `measurements.generator`（`overflow_series_by_metric`、`late_new_name_calls`）
  - [source-reading.md](source-reading.md) の Tempo 表（3 行目）

### T4. Tempo が付ける exemplar は、ラベル名も単位も、アプリが付けるものと違う

- 原因
  - Tempo の exemplar のラベルは `traceID` だけです（大文字小文字が違います）。`span_id` はありません。アプリ側は `trace_id` と `span_id` です。
  - 値の単位は秒です。サービスのラベルは `service` です（アプリ側は `job`）。
  - 片方の前提で集計すると、0 件になります。
- 直し方: アプリ由来と Tempo 由来で、ラベル名を分けてクエリを書きます。
- 確かめた場所
  - [E6 の README](../experiments/e06-exemplars/README.md)（「D. アプリと Tempo の違い」）
  - [results/e06.json](../results/e06.json) の `measurements.exemplar_label_keys`

### T5. exemplar の点が、遅いリクエストやエラーのトレースを指すとは限らない

- 原因: exemplar はヒストグラムのバケットごとに「最後に観測したスパン」の trace ID を 1 件持つだけです。収集（15 秒）のたびに消えます。
  遅いスパンやエラーのスパンを選んだものではありません。
- 結果（RUN_ID e06-165554）: p99 以上の点で不具合に当たった割合（的中率）は、アプリ側が 100%（17/17）、Tempo 側が 85.7%（12/14）でした。p95 以上では 47.2% と 50.0% に下がります。
  リクエスト全体のうち exemplar が残ったのは 2.7% と 2.4% です。`n_plus_one` のリクエストで exemplar が残った割合は、アプリ側が 1.2%、Tempo 側が 8.6% でした。
  的中率は実行ごとにぶれます（不具合の数が 1 回に数件のため）。別の実行（RUN_ID e06-153208）では、p99 以上の的中率が 73.7%（14/19）と 66.7%（10/15）でした。
- 直し方: exemplar は、点からトレースへ飛ぶ手がかりとして使います。的中を前提にしません。
- 確かめた場所
  - [E6 の README](../experiments/e06-exemplars/README.md)（「B・C・D」の結果）
  - [results/e06.json](../results/e06.json) の `measurements.app`、`measurements.tempo`（`hit_rate`、`request_share_with_exemplar`、`coverage_by_fault`）
  - [source-reading.md](source-reading.md) の Tempo 表（4 行目）

### T6. TraceQL metrics が全件を数えるまで、最後の送信から約 35 秒かかる

- 原因: Mimir に全件が届いたあとも、TraceQL metrics が引く側（live-store とバックエンド）に全スパンが見えるまで時間がかかります。
  その間は直近の数秒ぶんが欠けた件数が返ります。
- 結果: 72,000 本を送ったあと、最後の送信から 35.3 秒で 72,000 に揃いました。別の実行では、途中の値が 67,460、68,966、70,457、71,951 と増えました。
- 直し方: 精度を測る前に、件数が送った本数に一致するのを待ちます。
- 確かめた場所
  - [E3 の README](../experiments/e03-span-metrics/README.md)（「落とし穴」）
  - [results/e03.json](../results/e03.json) の `measurements.tempo_traceql_visible_after_last_send_sec`

### T7. instant の `rate()` が、窓の長さで割った値より約 9% 大きく出る

- 原因: instant クエリの窓の始めがデータより前にあると、分母が「窓の終わり − データの最初の時刻」になりました。窓 300 秒に対して 275 秒です。
  ブロックの時間範囲に窓を切り詰める処理（`TrimToBlockOverlap`）が原因とみています。これはソースからの推測です。確かめたのは分母の値だけです。
- 直し方: 件数が欲しいときは `count_over_time()` を使います。割り算で割合を出す式（エラー率など）は、分母が打ち消されるので影響を受けません。
- 確かめた場所
  - [E4 の README](../experiments/e04-traceql-metrics/README.md)（「落とし穴」の 1 つ目）
  - [results/e04.json](../results/e04.json) の `measurements.rate_by`（`effective_denominator_seconds`、`max_relative_error_vs_window`）

### T8. 検索の `limit` に大きい値を入れると、環境によって 400 になる

- 原因: Grafana Cloud の Tempo の検索 API は、`limit` が 1000 までです。5000 を入れると 400 でした。
  手元の Tempo 3.1.2 は 5000 を受け付けました（`query_frontend.search.max_result_limit` の既定は 262144）。
  `limit` の既定は 20、1 つのスパンセットで返すスパン数 `spss` の既定は 3 です。
- 直し方: 件数を数えるときは `limit` を大きくします。ただし、送り先の上限を先に確かめます。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「落とし穴」）
  - [E5 の README](../experiments/e05-structural/README.md)（「落とし穴」）

### T9. connector 由来と Tempo 由来で、span metrics の名前、ラベル、単位が違う

- 原因: Collector（Alloy）の `spanmetrics` connector と、Tempo の metrics-generator は、別の名前で出力します。

  | | connector | Tempo |
  | --- | --- | --- |
  | リクエスト数 | `traces_span_metrics_calls`（`_total` なし） | `traces_spanmetrics_calls_total` |
  | サービスのラベル | `service_name` | `service` |
  | 所要時間の単位 | ms | 秒 |

- 直し方: 同じ式は使えません。どちらの出力かを決め、クエリとダッシュボードを分けます。
  このリポジトリの Grafana 設定（`tracesToMetrics`）は、Tempo 由来の名前を前提にしています。
- 確かめた場所
  - [E10 の README](../experiments/e10-sampling-order/README.md)（「読み方の注意と落とし穴」）
  - [config/grafana/provisioning/datasources/datasources.yaml](../config/grafana/provisioning/datasources/datasources.yaml)（`tracesToMetrics`）

### T10. 古い時刻のスパンが、span metrics にならない

- 原因: `metrics_ingestion_time_range_slack` の既定は 30 秒です。これより古いスパンは metrics-generator が捨てます。
- 直し方: 古い時刻のスパンを送る実験では値を広げます。この環境は 10 分です。スパンの終了時刻を送信時刻にそろえる方法もあります。
- 確かめた場所
  - [config/tempo/tempo.yaml](../config/tempo/tempo.yaml)（`metrics_ingestion_time_range_slack`）
  - [E3 の README](../experiments/e03-span-metrics/README.md)（「何を送るか」）

### T11. 構造演算子が、属性の共起と同じ結果になる場合がある

- 原因: `>>` は「子孫のどこかにエラーがある」までしか言えません。エラーが握りつぶされて別の原因で失敗したトレースも拾います。
- 結果: 筋書き B では属性の共起（`b_attr`）と `>>`（`b_desc`）が、同じ適合率 0.57 でした。
  `>` を連結して、エラーが親から子へ 4 段つながる形を指定すると、1.00 になりました。
- 補足
  - `{a} > {b} | count() > 15` の `count()` は、トレース全体で右に合ったスパンの数です。親ごとの数ではありません。親ごとなら `span:childCount` を使います。
  - 「祖先ではない」（`!<<`）は「原因ではない」と同じではありません。
  - 親が欠けたトレースは、構造演算子で拾えません。これはソースを読んで確かめた内容で、この実験では再現していません。
- 確かめた場所
  - [E5 の README](../experiments/e05-structural/README.md)（「結果の読み方」「落とし穴」）
  - [results/e05.json](../results/e05.json) の `measurements.queries`、`measurements.summary_by_scenario`
  - [source-reading.md](source-reading.md) の Tempo 表（6 行目）

### T12. トレースが大きすぎると、取り込みの応答は 200 のまま、あとからスパンを捨てられる

- 原因: トレースの大きさの上限は取り込んだあとに live-store が判定します。送る側の応答は 200 のままです。
- 結果: 50 スパンの 1 バッチは全部捨てられました。3 スパンの小バッチを同じトレースに 8 回重ねると、24 中 6 が残りました。後から来たスパンから捨てられます。
- 直し方: 送る側では気づけません。`tempo_discarded_spans_total{reason="trace_too_large"}` を監視します。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（結果 A）
  - [results/e09.json](../results/e09.json) の `measurements.trace_size_detail`

### T13. span metrics に次元を足すと、系列が掛け算で増える

- 原因: classic histogram の系列数は「次元の組み合わせの数 × 19」です。native histogram は × 3 です。
- 結果: `customer_tier`（3 種類）と `region`（4 種類）を足すと、系列は 3,040 から 27,303 になりました（約 9 倍）。実際に現れた 1,437 組 × 19 と一致します。
  TraceQL metrics は次元を足さなくても同じ問いに答えます。系列は増えません。
- 直し方: 常時表示する集計だけを span metrics にします。調査の切り口は TraceQL metrics に任せます。
- 確かめた場所
  - [E4 の README](../experiments/e04-traceql-metrics/README.md)（「6. 同じ問いを span metrics で答えるには」）
  - [results/e04.json](../results/e04.json) の `measurements.span_metrics_with_dimensions`
  - [results/e03.json](../results/e03.json) の `measurements.methods`

### T14. instant クエリには exemplar が付かない

- 原因: instant クエリは exemplar を計算しません（ソースで `req.Exemplars = 0`）。
- 直し方: exemplar を見るには range クエリを使います。`with(exemplars=true)` は、step 15 秒の range クエリで 32 件、instant で 0 件でした。
- 確かめた場所
  - [E4 の README](../experiments/e04-traceql-metrics/README.md)（「7. 3.1 の `with(...)`」）
  - [results/e04.json](../results/e04.json) の `measurements.hints_3_1`

---

## Mimir

### M1. 系列数の上限を超えると、remote write は 400、OTLP は 200 が返る

- 原因: この上限（`max_global_series_per_user`）のエラーは、429 ではなく 400 に写ります。待っても通らないためです。
  OTLP では、同じエラーが HTTP 200 の `partial_success` になります。拒否は本文の `rejected_data_points` に入ります。
- 結果: 上限を超える新規系列を 100 本送ると、remote write は 400、OTLP は 200 で `rejected_data_points` は 100 でした。取り込みレートの超過はどちらも 429 で `Retry-After` が付きます。
- 直し方: 429 を前提にした再試行の設計は、系列数の超過には効きません。OTLP の送り手は本文の `partial_success` を読みます。
  OTLP の仕様では 400 と partial success は再試行しません。OTel Collector と Alloy の個別の設定値は、確かめていません。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（結果 A）
  - [results/e09.json](../results/e09.json) の `measurements.responses`
  - [source-reading.md](source-reading.md) の Mimir 表（1〜2 行目）

### M2. `max_global_exemplars_per_user` が 0 のテナントは、exemplar を何も知らせずに捨てる

- 原因: 上流の既定は 0 で、0 だと取り込みません。応答は 200 で本文は `{}`、ログにも出ません。
  `cortex_discarded_exemplars_total` も増えません。サンプル本体は入ります。
- 見つけ方: 痕跡は 1 つだけです。distributor の `cortex_distributor_exemplars_in_total` は増えるのに、ingester の `cortex_ingester_tsdb_exemplar_exemplars_appended_total` が増えません。
- 直し方: テナントに上限を設定します。このラボは `mimir.yaml` の `limits` で 100000 にしています。上流の既定 0 を再現するには、テナントに 0 を明示します。
- 確かめた場所
  - [E6 の README](../experiments/e06-exemplars/README.md)（「A. 手順とクエリ」）
  - [results/e06.json](../results/e06.json) の `measurements.part_a_tenants`
  - [config/mimir/mimir.yaml](../config/mimir/mimir.yaml)、[config/mimir/runtime.yaml](../config/mimir/runtime.yaml)（`e06-off`、`e06-on`）
  - [source-reading.md](source-reading.md) の Mimir 表（4 行目）

### M3. OTLP の histogram に unit を付けても、メトリクス名に `_seconds` が付かない

- 原因: この経路では、unit は名前に反映されません。アプリが出す `http_server_request_duration_bucket` は、単位の接尾辞がありません（値は秒）。
- 直し方: 値の単位を確かめてから、クエリを書きます。名前から単位は分かりません。
- 確かめた場所
  - [E6 の README](../experiments/e06-exemplars/README.md)（「D. アプリと Tempo の違い」の表）

### M4. カーディナリティ分析の API が `cardinality analysis is disabled for the tenant` を返す

- 原因: 既定で無効です。
- 直し方: limits に `cardinality_analysis_enabled: true` を書きます。
- 確かめた場所
  - [config/mimir/mimir.yaml](../config/mimir/mimir.yaml)（`limits`）
  - [smoke/mimir.sh](../smoke/mimir.sh)

### M5. `runtime.yaml` を書き換えたのに、コンテナに反映されない

- 原因: bind mount したファイルを `sed -i` で編集すると、inode が変わります。コンテナからは、元のファイルが見えたままです。
- 直し方: 設定はフォルダごとマウントします。ファイルの書き換えは中身を上書きする方法にします。反映は 5 秒以内でした。
- 確かめた場所
  - [compose/mimir.yaml](../compose/mimir.yaml)（`volumes` のコメント）、[compose/loki.yaml](../compose/loki.yaml)

### M6. 止めた系列も約 2 時間はメモリに残り、暴走テナントの実験を繰り返せない

- 原因: ingester は書き込みの止まった系列も約 2 時間はメモリに持ちます。
- 結果: 上限なしの暴走テナントに 10 万系列を送ると、全部が受理されました。コンテナのメモリは 379 MiB から 713 MiB に増えました（1 万系列あたり約 33 MiB）。
  この環境（メモリ上限 1536m）では、メモリの安全装置は働きませんでした。上限 5,000 のテナントは、受理が 5,000 で止まりました。
  メモリ上限 1 GiB の別の環境では、上限なしのテナントで、1 万系列の時点で安全装置が働きました。今回の環境では起きていません。
- 直し方: 実験の前に、系列が残っていないことを確かめます。この環境では、残っていると実験が理由を出して止まります。メモリに余裕の小さい環境では、上限を決めてから流します。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（結果 B、落とし穴の最後）
  - [results/e09.json](../results/e09.json) の `measurements.isolation`（`container_mem_mib`、`memory_series`）

### M7. ruler の評価の遅延が既定で 1 分あり、アラートの発火が 1 分遅れる

- 原因: `ruler_evaluation_delay_duration` の既定は 1 分です。recording rule とアラートは、1 分前の時点のデータで評価されます。
- 結果: 症状は、`lastEvaluation` は今なのに、recording rule の系列の最新サンプルが約 62 秒前になることでした。記録されるサンプルの時刻が 1 分遅れ、発火も 1 分遅れます。
- 直し方: 遅れを許せないテナントは、`ruler_evaluation_delay_duration` を `0s` にします。このラボは E8 のテナントだけ `runtime.yaml` で `0s` にしています。本番で下げるときは、取り込みの遅れ（remote write の遅延）を見込みます。
- 確かめた場所
  - [E8 の README](../experiments/e08-slo-burn/README.md)（「落とし穴」の 1 つ目）
  - [config/mimir/runtime.yaml](../config/mimir/runtime.yaml)
  - [source-reading.md](source-reading.md) の Mimir 表（最終行）、[limits.go#L461-L462](https://github.com/grafana/mimir/blob/mimir-3.2.7/pkg/util/validation/limits.go#L461-L462)

### M8. alertmanager の設定を入れた直後は、API が数秒 406 を返す

- 原因: テナントに設定を入れた直後は、alertmanager がまだ初期化中です。`/alertmanager/api/v2/alerts` が `Not initializing the Alertmanager` を付けて 406 を返します。
- 結果: E8 の実行では、設定を入れた直後の数秒、406 が返ることがありました。
- 直し方: 406 が返ったら、取り直します。E8 の `measure.py` は取り直しています。
- 確かめた場所
  - [E8 の README](../experiments/e08-slo-burn/README.md)（「落とし穴」の 4 つ目）

---

## Grafana

### G1. トレースの「Logs for this trace」は、押したスパンのサービスのログだけを出す

- 原因: スパン詳細の Links から押すと、そのスパンの `service_name` で絞ったクエリを Grafana が作ります。`span_id` では絞りません。
  「Logs for this span」という名前の項目はありません。
  このリポジトリの設定も `filterBySpanID: false` です。
- 結果: inventory のスパンから押すと、`{service_name="inventory"} | label_format ... or trace_id="..."` でした。ほかのサービスのログは出ません。
  原因のログ（inventory の WARN か ERROR）が出た割合は、入口のスパンから押す形で 0/38、inventory のスパンから押す形で 38/38 でした。
- 直し方: 別のサービスのログを見たいときは、そのサービスのスパンから押します。ルートスパンから押すと、入口サービスのログしか出ません。原因のログは、原因のスパンから押します。
- 確かめた場所
  - [figures/shots/README.md](../figures/shots/README.md)（3 枚目の手順と「落とし穴」）
  - [E7 の README](../experiments/e07-trace-correlation/README.md)（「落とし穴まとめ」）
  - [config/grafana/provisioning/datasources/datasources.yaml](../config/grafana/provisioning/datasources/datasources.yaml)（`tracesToLogsV2`）

### G2. プロファイルのフレームグラフを開くと、先頭が畳まれている

- 原因: 先頭の `(11) total` が畳まれた状態で出ます。
- 直し方: `total` を押して「Expand group」を選ぶと、`main.recomputeStockChecksum` が読めます。
- 確かめた場所
  - [figures/shots/README.md](../figures/shots/README.md)（4 枚目の手順）

### G3. 吹き出しの「Query with Tempo」を押すと、`theme=light` の指定が外れる

- 原因: クリックによる遷移で、URL の `theme` が引き継がれません。暗いテーマで開きます。
- 直し方: 同じ URL の末尾に `&theme=light` を足して開き直します。
- 確かめた場所
  - [figures/shots/README.md](../figures/shots/README.md)（2 枚目の手順）

### G4. trace_id で行を検索すると 0 件になる（structured metadata で絞ると引ける）

- 原因: OTLP で入ったログの `trace_id` は、Loki では structured metadata です。行の本文には入りません。
  Grafana が作るクエリは、本文の文字列と `trace_id` の両方を条件にし（`or`）、開始の 5 分前から終了の 10 分後までを引きます。
- 結果: 98 本のトレースで、`| trace_id="<id>"`（structured metadata）は 98/98 本で引けました。行フィルター（`|= "<id>"`）は 0/98 本でした。
  Grafana と同じクエリの応答時間は中央値 10.07 ms でした。
- 直し方: `| trace_id="<id>"` で絞ります。
- 確かめた場所
  - [E7 の README](../experiments/e07-trace-correlation/README.md)（「落とし穴まとめ」）
  - [results/e07.json](../results/e07.json) の `measurements.logs`（`grafana_real/grafana_window`、`structured_metadata/grafana_window`、`line_filter/grafana_window`）、`notes`（1 つ目）
  - [figures/shots/README.md](../figures/shots/README.md)（3 枚目に Grafana が作ったクエリ）

### G5. provisioning のデータソースが 0 件で、エラーも出ない

- 原因: `docker compose` に `--project-directory .` を付けると、compose ファイルの相対パスはリポジトリ直下が基準です。`../config` と書くと、リポジトリの外を指し、空のディレクトリがマウントされます。
- 直し方: `./config/...` と書きます。
- 確かめた場所
  - [compose/grafana.yaml](../compose/grafana.yaml)、[compose/alloy.yaml](../compose/alloy.yaml)（`volumes`）

### G6. provisioning の YAML で、`${__value.raw}` が空になる

- 原因: provisioning は `$` を環境変数として展開します。
- 直し方: `$${__value.raw}` と書きます。
- 確かめた場所
  - [config/grafana/provisioning/datasources/datasources.yaml](../config/grafana/provisioning/datasources/datasources.yaml)（`derivedFields`、`correlations`）

### G7. exemplar から Tempo へ飛ぶ設定は、Tempo 由来の exemplar に効くか確かめていない

- 内容: データソースの `exemplarTraceIdDestinations` は、ラベル名 `trace_id` を指定しています。Tempo 由来の exemplar のラベルは `traceID` です（T4）。
  画面でクリックして Tempo が開く操作は、確かめていません。
- 確かめた場所
  - [config/grafana/provisioning/datasources/datasources.yaml](../config/grafana/provisioning/datasources/datasources.yaml)（`exemplarTraceIdDestinations`）
  - [E6 の README](../experiments/e06-exemplars/README.md)（「確かめていないこと」）

---

## Alloy と OTel Collector

span metrics の名前の違い（connector と Tempo）は、Tempo の章の T9 にあります。

### A1. 間引いたあとで span metrics を作ると、エラー率 2% が 14% に見える

- 原因: tail sampling はエラーと遅いトレースを全部残します。残ったスパンから数えると、エラー率と p99 が上にずれ、件数は約 1/7 になります。
- 結果: 真の値はエラー率 2.03%、200 リクエスト/秒です。間引いてから数えると、13.9%（6.9 倍）、29.1 リクエスト/秒（0.15 倍）でした。
  間引く前（connector）は、真の値との差が 0.2% 以内でした。
- 直し方: span metrics は間引く前の流れで作ります。
- 補足: tail sampling は、同じトレースの全スパンが同じ Alloy に届く必要があります。複数台の構成は確かめていません。
  送信が終わってから値が落ち着くまでは、間引く前が約 10 秒、間引いてからが約 16 秒でした（`decision_wait` の 10 秒を含みます）。
- 確かめた場所
  - [E10 の README](../experiments/e10-sampling-order/README.md)
  - [results/e10.json](../results/e10.json) の `measurements.arms`、`measurements.timing`
  - [config/alloy/50-e10-sampling-order.alloy](../config/alloy/50-e10-sampling-order.alloy)

### A2. 確率サンプリングは比率を保つが、件数は 1/10 になり、補正には tracestate の確率が要る

- 原因: 確率 10% のサンプリングでは、エラー率と p50 は保たれますが、リクエスト数は 1/10 になります。
  Tempo の `with(extrapolate=true)` は、スパンの tracestate にあるサンプリング確率で件数を補正します。確率が無いスパンでは、値は変わりません。
- 結果: 補正なしの 4,739 件が補正ありで 47,387 件になりました（真の値 48,000、誤差 -1.3%）。
  Alloy の `probabilistic_sampler` を `proportional` モードにすると、tracestate に確率が入りました。
- 直し方: 補正したいときは確率を tracestate に残すモードで間引きます。3.1 では実験的な機能です。
- 確かめた場所
  - [E10 の README](../experiments/e10-sampling-order/README.md)
  - [results/e10.json](../results/e10.json) の `measurements.extrapolate`
  - [E4 の README](../experiments/e04-traceql-metrics/README.md)（「7. 3.1 の `with(...)`」）

### A3. Alloy に設定ファイルを足しても、反映されない

- 原因: Alloy は起動時に、ディレクトリの `*.alloy` をまとめて読みます。bind mount した設定を変えても、compose はコンテナを作り直しません。
- 直し方: コンテナを再起動します（`docker restart`）。
- 確かめた場所
  - [compose/alloy.yaml](../compose/alloy.yaml)（`command` のコメント）
  - [config/alloy/](../config/alloy/)

### A4. Alloy の設定で `concat` が非推奨と警告される

- 原因: `concat` は非推奨です。
- 直し方: `array.concat` を使います。
- 確かめた場所
  - [config/alloy/30-self-metrics.alloy](../config/alloy/30-self-metrics.alloy)

---

## Pyroscope

### P1. `span_id` でラベル指定しても、プロファイルが空で返る

- 原因: Pyroscope 2 は `span_id` を普通のラベルとして持ちません。ラベルで指定すると空になります。
- 直し方: `SelectMergeSpanProfile` に `spanSelector` で `span_id`（スパンの `pyroscope.profile.id` の値）を渡します。Grafana の Links はこれを自動で付けます。
  Tempo の v2 API が返す span_id は base64 です。`pyroscope.profile.id` は 16 進です。
- 確かめた場所
  - [figures/shots/README.md](../figures/shots/README.md)（「落とし穴」）
  - [E7 の README](../experiments/e07-trace-correlation/README.md)（「B. トレースからプロファイル」の落とし穴）
  - [results/e07.json](../results/e07.json) の `notes`（2 つ目）、`measurements.profiles`

### P2. 短いスパンには、プロファイルの標本が入らない

- 原因: CPU の標本は 1 秒に 100 回です。10 ms 未満のスパンには、標本が入らないことが多くなります。
- 結果: 不具合なしの inventory スパン（中央値 1.5 ms）は、プロファイルが返ったのが 12 件中 1 件だけでした（標本数の中央値は 0）。遅い `slow_inventory` のスパン（中央値 1095 ms）は、30/30 でプロファイルが返りました。
  self 時間が最大の関数は、30 件すべてで `crypto/internal/fips140/sha256.blockSHA2` でした。`recomputeStockChecksum` から呼ばれる関数です。呼び出しの根元をたどると、原因が分かります。
- 確かめた場所
  - [E7 の README](../experiments/e07-trace-correlation/README.md)（「B. トレースからプロファイル」の結果）
  - [results/e07.json](../results/e07.json) の `notes`（2 つ目）、`measurements.profiles.by_fault`、`checks`

### P3. プロファイルを引く時間範囲をスパンぴったりにすると、空で返る

- 原因: プロファイルは約 10 秒ごとのまとまりで保存されます。スパンの開始から終了までで引くと、まとまりに掛かりません。
- 結果: スパンぴったりの範囲では 1/30（29 件が空）、前後 5 分の範囲では 30/30 でした。
  Grafana の `tracesToProfiles` が、`spanStartTimeShift` などを設定しない限りスパンの範囲そのままで引くかどうかは、画面で確かめていません。
- 直し方: スパンの前後に余裕を持たせます。
- 確かめた場所
  - [E7 の README](../experiments/e07-trace-correlation/README.md)（「B. トレースからプロファイル」）
  - [results/e07.json](../results/e07.json) の `measurements.profiles.by_fault`（`hit_rate_pm5m`、`bands.*.hit_exact`）

### P4. 起動後 15〜30 秒は `/ready` が返らず、healthcheck も書けない

- 原因: metastore、ingester、segment-writer がそれぞれ起動後に待ちます。イメージは distroless で、shell も curl もありません。
- 直し方: `-metastore.min-ready-duration=0`、`-ingester.min-ready-duration=0`、`-segment-writer.min-ready-duration=0` を付けます。単一インスタンスの検証用です。
  ready は別のコンテナや、ホストから確かめます。
- 確かめた場所
  - [compose/pyroscope.yaml](../compose/pyroscope.yaml)

### P5. マルチテナントで、自己プロファイルの push が 401 `no org id` になり続ける

- 原因: 自己プロファイルの push には、テナントが付きません。
- 直し方: `-self-profiling.tenant-id=lab-meta` を付けます。
- 確かめた場所
  - [compose/pyroscope.yaml](../compose/pyroscope.yaml)

---

## AWS Lambda（OTel のレイヤー）

実測は 1 回の実行です。ネットワークの揺れは最小と最大で見てください。

### La1. コレクターの設定に `batch` を書くと、レイヤーが `decouple` を自動で足す

- 原因: batch を使うと、レイヤーが decouple processor を足します。V2（同期）に batch を書くと、V3（非同期）と同じになります。
- 直し方: 同期にしたい構成には batch を書きません。decouple は processors の最後に置きます。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「設定の要点」「落とし穴」）
  - [experiments/e12-lambda/collector/v2-gc.yaml](../experiments/e12-lambda/collector/v2-gc.yaml)、[v3-gc.yaml](../experiments/e12-lambda/collector/v3-gc.yaml)
  - [results/e12.json](../results/e12.json) の `measurements.variants`

### La2. otlphttp exporter の `sending_queue` は、何も書かなくても有効で、送信が非同期になる

- 原因: `sending_queue` の初期値は有効です。応答のあとで送られます。
- 直し方: 同期にしたい構成には `sending_queue: {enabled: false}` を書きます。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「設定の要点」）
  - [experiments/e12-lambda/collector/v2-gc.yaml](../experiments/e12-lambda/collector/v2-gc.yaml)

### La3. スタックを消したあと、再デプロイが「already exists」で失敗する

- 原因: スタックの削除後に、拡張機能のログでロググループが作り直されます。
- 直し方: 削除の手順で、`lgtm-lab-e12` で始まるロググループも消します。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「落とし穴」）
  - [experiments/e12-lambda/teardown.sh](../experiments/e12-lambda/teardown.sh)

### La4. 同期で送る構成は、応答時間に送信の往復が乗る

- 原因: SDK 直送（V1）と、同期のコレクター（V2）は、ハンドラーの終わりに送信を待ちます。
  計装を足すと、Init も伸びます。コレクターのレイヤーはさらに最大メモリを約 70 MB 足します。
- 結果（中央値）: ウォームの Duration は計装なし 106 ms、V1 が 410 ms、V2 が 444 ms でした。Init は 416 ms から 1,436 ms（V1）、1,782 ms（V2）になりました。
  呼び出した側の待ち時間は、計装なしより V1 が 327 ms、V2 が 293 ms 長くなりました。
- 直し方: 送信を応答のあとに回す V3（batch と decouple）が選べます。V3 の呼び出した側の待ち時間は、計装なしとほぼ同じでした（28.5 ms 短い）。ただし、トレースの届き方と課金に別の注意があります（La5、La6）。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（結果）
  - [results/e12.json](../results/e12.json) の `measurements.variants`（`init_ms`、`warm_duration_ms`、`max_memory_mb`）、`measurements.caller_wait_c1`

### La5. decouple を使うと、直近の呼び出しのトレースが、次に呼ぶまで届かないことがある

- 原因: V3 は応答のあとで送ります。コレクターの README は、batch と組み合わせると、データが届くのは呼び出しのしばらくあとになり、最大で 5 分かかると書いています（5 分は、次の呼び出しが無いときに実行環境が終了するまでの時間です）。今回の測定で確かめたのは、次に呼ぶと届くという現れ方です。
- 結果: 実行環境を作り直して 1 回呼ぶと、1 回目のトレースが 60 秒以内に届いたのは 10 回中 3 回でした。2 回目を呼ぶと、10 回とも届きました（0〜3 秒）。2 回目のトレースが 30 秒以内に届いたのは 10 回中 2 回です。
  呼んですぐに実行環境を捨てると、90 秒以内に届いたのは 10 回中 0 回でした（V2 は 5 回中 5 回）。90 秒より後に届いたのか、失われたのかは見ていません。
  全部の呼び出しを、最後の呼び出しの約 35 分後にまとめて数えると、V1、V2、V3 とも 119/119 が届いていました。
- 前の測定との違い: 1 回目の測定では V3 が 119 回中 107 回しか届かず、失われたように見えました。最後の呼び出しの約 45 秒後に数えたためで、遅れて届くものを数え損ねたと推測しています。
- 直し方: 直近の数字を見たいときは、decouple を避けるか、遅れて届く前提で数えます。どれくらい遅れるかは測っていません。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「結果」「1 回目の測定で「119 回中 107 回」に見えた理由」「確かめられなかったこと」）
  - [results/e12.json](../results/e12.json) の `measurements.first_call`、`measurements.variants.v3.delivered_ratio`、`notes`
  - [decouple プロセッサーの README（layer-collector/0.25.0）](https://github.com/open-telemetry/opentelemetry-lambda/blob/layer-collector/0.25.0/collector/processor/decoupleprocessor/README.md)

### La6. decouple で応答が速くなっても、Duration と課金は計装なしより長い

- 原因: REPORT の Duration と Billed Duration には、応答のあとに拡張機能が使う時間が入ります。
- 結果: V3 のウォームの Duration は 308 ms で、計装なし（106 ms）より約 200 ms 長くなりました。CloudWatch の `PostRuntimeExtensionsDuration` は約 196 ms で、この差とほぼ同じ大きさです。
  V3 の呼び出した側の待ち時間は、計装なしとほぼ同じでした。ウォームの Billed Duration は、V2 が 444 ms、V3 が 309 ms でした。
- 直し方: decouple の効果は、呼び出した側の待ち時間で比べます。Duration と課金は、応答のあとの送信ぶんだけ計装なしより長くなります。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「読み方（測れたこと）」）
  - [results/e12.json](../results/e12.json) の `measurements.variants`（`warm_duration_ms`、`warm_billed_ms`）、`measurements.cloudwatch_c2`
  - [decouple プロセッサーの README（layer-collector/0.25.0）](https://github.com/open-telemetry/opentelemetry-lambda/blob/layer-collector/0.25.0/collector/processor/decoupleprocessor/README.md)

### La7. 集計に失敗すると、測定の生データが消える

- 原因: 1 回目の本番の実行で、集計に失敗して生データが消えました。
- 直し方: 生データを `experiments/e12-lambda/.raw/` に残すようにしました。`report.py` に `OUT` などの環境変数を渡すと、再集計できます。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「落とし穴」）

### La8. Lambda の環境変数にトークンが平文で入る

- 原因: Grafana Cloud のトークンは、CloudFormation の `NoEcho` パラメーターで渡しても、関数の環境変数には平文で入ります。
- 直し方: 検証用の使い捨て環境だけに使います。本番では Secrets Manager を使います。
- 確かめた場所
  - [E12 の README](../experiments/e12-lambda/README.md)（「設定の要点」「落とし穴」）

---

## 計測のしかた

### Z1. 応答時間が、実行ごとに数倍ぶれることがある

- 原因: 手元の 1 台の VM で測っています。ほかの負荷が重なると、応答時間に入ります。
- 結果: classic の p99 の応答時間は、今回は E3 の実行で 9.0 ms、E4 の実行で 7.6 ms と近い値でした。別の実行では、E3 が 11.5 ms、E4 が 28.7 ms で、同じ測定が約 2.5 倍違いました。
  E1 の 1 Pod の問い合わせも、中央値 5.9 ms に対して最大は 25.4 ms でした。
- 直し方: 5〜7 回測って、中央値と最小・最大を残します。絶対値ではなく、桁と順位を見ます。
- 確かめた場所
  - [E3 の README](../experiments/e03-span-metrics/README.md)（「確かめられなかったこと」）、[E4 の README](../experiments/e04-traceql-metrics/README.md)（「5. スパンの本数を変えたときの応答時間」）
  - [results/e01.json](../results/e01.json) の `measurements.queries`（最小・最大）

### Z2. 上限の実験は、続けて繰り返せない

- 原因: 上限に達した状態がしばらく残ります。
  - Loki のストリームは約 30 分アクティブのままです。
  - Tempo の generator の系列は約 15 分（`stale_duration` の既定）枠を使います。
  - Mimir の系列は約 2 時間メモリに残ります。
- 直し方: Loki は 4 組、Tempo は 6 組のテナントを用意し、空いているものを選びます。Mimir は作り直した環境で 1 回だけ流します。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（「落とし穴」）
  - [config/loki/overrides.yaml](../config/loki/overrides.yaml)（`e09-lstream-*`）

### Z3. 過去の実行のデータが混ざって、件数が合わなくなる

- 原因と例
  - 同じ trace ID を送り直すと、Tempo が重複排除します。
  - Tempo のカウンタは同じサービス名なら実行をまたいで累積します。
  - `run` ラベルが実行ごとに変わるので、Mimir に実行のたびに 80 系列が増えます。
  - ほかの実行の trace_id が exemplar に混ざります（E6 の Tempo 側では、97 点のうち 10 点）。
- 直し方: 実行ごとの ID（`RUN_ID`）を、サービス名、ラベル、属性に付けます。trace ID は実行ごとに変えます。正解ファイルにある ID だけを数えます。
- 確かめた場所
  - [E3 の README](../experiments/e03-span-metrics/README.md)（「落とし穴」）
  - [E10 の README](../experiments/e10-sampling-order/README.md)（実行）
  - [E2 の README](../experiments/e02-logs-to-metrics/README.md)（「Mimir にできた系列」）
  - [E6 の README](../experiments/e06-exemplars/README.md)（「結果」の表）

### Z4. メモリの数字が、`docker stats` と `heap_inuse` で違う

- 原因: `docker stats` のメモリはページキャッシュを含みます。flush のあとに増えるのは、チャンクを書くためです。
  また、flush 後の問い合わせも、3 時間以内のデータは ingester 側の store 経由で読まれます（`query_ingesters_within`）。「ストレージだけから読んだ場合」の測定ではありません。
- 直し方: メモリは `go_memstats_heap_inuse_bytes` で比べます。
- 確かめた場所
  - [E1 の README](../experiments/e01-loki-labels/README.md)（「落とし穴」の 3〜4 つ目）
  - [results/e01.json](../results/e01.json) の `measurements.after_ingest`

### Z5. コンテナのメモリ上限 1g で、Tempo と Mimir が OOM で落ちる

- 原因: Tempo は、2 テナントへ毎秒 600 本を送り続けると落ちました。Mimir は、約 2.7 万系列を加えると落ちました。
- 直し方: どちらも 1536m に上げました。ほかの実験の負荷が重なると、さらに足りなくなることがあります。
- 確かめた場所
  - [compose/tempo.yaml](../compose/tempo.yaml)、[compose/mimir.yaml](../compose/mimir.yaml)（`mem_limit` のコメント）
  - [E3 の README](../experiments/e03-span-metrics/README.md)、[E4 の README](../experiments/e04-traceql-metrics/README.md)（「落とし穴」）

### Z6. 上限や設定を変えても、すぐには効かない

- 原因: 再読み込みの周期と、limiter が上限を取り直す周期が重なります。
  Loki の overrides は 10 秒、Mimir の runtime は 5 秒、Tempo の overrides は 10 秒で再読み込みします。Tempo の取り込みレートの limiter は、さらに 10 秒周期で上限を取り直します。
  反映の直後に送ると、古い上限で断られます。
- 直し方: 変更のあと、28 秒待ってから送ります。
- 確かめた場所
  - [E9 の README](../experiments/e09-limits/README.md)（「落とし穴」の 2 つ目）

### Z7. 窓が満ちる前に障害を起こすと、発火の時刻が理論と合わない

- 原因: 長い窓にデータが満ちる前は、窓の中のデータが少なく、バーンレートが理論より早く上がります。
- 結果: 平常 60 秒の短い予定表では、窓にデータが 203 秒分しかなく、発火が 143 秒に早まりました（理論の 216 秒より 73 秒早い）。起動直後の約 15 秒は、サンプルが少なく、長い窓のルールが誤って発火することもありました。
- 直し方: 平常の時間を、長い窓の長さ以上に取ります。E8 は 5 分の窓に対して平常を 300 秒置いています。
- 確かめた場所
  - [E8 の README](../experiments/e08-slo-burn/README.md)（「仕組み」と「落とし穴」の 2 つ目）
