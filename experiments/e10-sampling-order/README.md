# E10: tail sampling と span metrics の順序

## 目的

トレースを間引いたあとで span metrics を作ると、リクエスト数もエラー率も実際とずれます。
間引く前に作れば合います。この差を、同じ負荷で 3 通りの流れに通して測ります。
費用を下げるためにサンプリングを入れる現場で、踏みやすい落とし穴です。

## 流れの図

```
                         +--> spanmetrics (間引く前) ----------------> Mimir  e10-before
負荷 --OTLP HTTP :4328-->|
 (gen.py)                +--> tail_sampling (エラー全部/500ms 超全部/残り 10%)
                         |        --> Tempo e10-after --(metrics-generator)--> Mimir e10-after
                         |
                         +--> probabilistic_sampler 10% (tracestate に確率)
                                  --> Tempo e10-prob --(metrics-generator)--> Mimir e10-prob
```

## 実行

リポジトリ直下から `bash experiments/e10-sampling-order/run.sh`。約 6 分です。結果は `results/e10.json` に出ます。
前提は、Mimir、Tempo、Alloy が起動していることと、`config/alloy/50-e10-sampling-order.alloy` が読み込まれていることです。
負荷は毎秒 200 リクエスト、240 秒、1 リクエスト 3〜5 スパン、乱数の種は固定です。
サービス名に実行 ID を入れる（`e10-gw-<RUN_ID>`）ので、過去の実行と混ざりません。

## 真の値の作り方

`gen.py` が、送った全リクエストから根スパンの所要時間、エラー、遅いもの（500ms 超）を数えます。
エラーは約 2%、遅いリクエストは約 3% です。

## Alloy の設定の要点（`config/alloy/50-e10-sampling-order.alloy`）

- 受信口は `otelcol.receiver.otlp "e10"` の HTTP 4328 だけ。既存の 4317、4318 とは別です。4328 はコンテナの中のポートです。ホストから送るときは `127.0.0.1:34328` です（`compose/alloy.yaml`、`gen.py`）。
- 流れ 1 は `otelcol.connector.spanmetrics`。ヒストグラムは `exponential`（Mimir にネイティブヒストグラムで入る）。`metrics_flush_interval = "15s"`。
- 流れ 2 は `otelcol.processor.tail_sampling`。`decision_wait = "10s"`。ポリシーは status_code ERROR、latency 500ms、probabilistic 10%。
- 流れ 3 は `otelcol.processor.probabilistic_sampler`。`mode = "proportional"`、10%。tracestate に採用確率が入ります。
- テナントは `otelcol.auth.headers` の `X-Scope-OrgID` で切り替えます。
- Tempo 側は `config/tempo/tempo.yaml` の既定のまま。metrics-generator が `e10-after`、`e10-prob` にも効きます。`overrides.yaml` は変えていません。

## クエリ

- 流れ 1（Mimir `e10-before`）
  - 件数: `sum(traces_span_metrics_calls{service_name="<gw>",span_kind="SPAN_KIND_SERVER"})`
  - エラー: 同じ式に `status_code="STATUS_CODE_ERROR"`
  - 分位: `histogram_quantile(0.99, sum(traces_span_metrics_duration{service_name="<gw>",span_kind="SPAN_KIND_SERVER"}))`（単位 ms）
- 流れ 2、3（Mimir `e10-after`、`e10-prob`）
  - 件数: `sum(traces_spanmetrics_calls_total{service="<gw>",span_kind="SPAN_KIND_SERVER"})`
  - 分位: `histogram_quantile(0.99, sum(traces_spanmetrics_latency{...}))`（単位 s）
- Tempo の保存スパン数: `{resource.service.name=~"e10-(gw|be)-<RUN_ID>"} | count_over_time()`（`/api/metrics/query`）
- 補正: `{resource.service.name="<gw>" && kind=server} | count_over_time() with(extrapolate=true)`

## 結果（2026-12-20 の実行、`results/e10.json`）

| 項目 | 真の値 | 間引く前 | 間引いてから | 確率 10%（補正なし） |
| --- | --- | --- | --- | --- |
| リクエスト数（毎秒） | 200.0 | 200.0（1.00 倍） | 29.1（0.15 倍） | 19.7（0.10 倍） |
| エラー率 | 2.03% | 2.03% | 13.9%（6.9 倍） | 2.00% |
| p50（ms） | 81.2 | 81.2 | 93.5（+15%） | 80.6 |
| p99（ms） | 1,536 | 1,539 | 1,929（+26%） | 1,639（+6.7%） |
| Tempo の保存スパン | 201,661（間引かない場合） | なし | 29,256（85% 減） | 19,898 |

- 間引いてからの集計は、エラーと遅いものを全部残すため、エラー率と p99 が上にずれます。件数は約 1/7 になります。
- 確率サンプリングは、比率（エラー率、p50）は保たれます。件数は 1/10 になります。
- `with(extrapolate=true)` を付けると、確率 10% の件数は 47,387 になりました（真の値 48,000、誤差 -1.3%）。付けないと 4,739 です。エラー数も 950 に補正されました（付けないと 95）。
- 遅れ: メトリクスが最初に見えるまでは、間引く前が約 23 秒、間引いてからが約 36 秒（送信開始から）。送信が終わってから値が落ち着くまでは、間引く前が約 10 秒、間引いてからが約 16 秒でした。間引いてからの流れは、tail sampling の `decision_wait` 10 秒のぶん遅れます。

## 読み方の注意と落とし穴

- 「間引いてから」の誤差は、サンプリングの方針で決まります。エラーを全部残す方針なら、エラー率は必ず高く出ます。
- 比率だけ見るなら確率サンプリングは合いますが、件数は補正が要ります。tracestate の確率を使う補正は、3.1 では実験的な機能です。
- p50、p99 は累積ヒストグラムから求めています。バケットの粗さによる誤差が少し入ります（間引く前の p99 は +0.2%）。
- spanmetrics connector の出力は、Mimir では `traces_span_metrics_calls`（`_total` なし）、ラベルは `service_name` です。Tempo の生成分は `traces_spanmetrics_calls_total`、ラベルは `service` です。同じ式は使えません。
- 単位も違います。connector は ms、Tempo は秒です。
- rate は、累積カウンタの最終値を送信時間で割った値です。`rate()` の窓の取り方で変わります。
- tail sampling は、同じトレースの全スパンが同じ Alloy に届く必要があります。複数台にするときは、トレース ID で振り分けます。
- 確かめていないこと: `decision_wait` や `num_traces` を変えたときの影響、複数台構成。

## 参照したドキュメント

- https://grafana.com/docs/alloy/v1.23/reference/components/otelcol/otelcol.connector.spanmetrics/
- https://grafana.com/docs/alloy/v1.23/reference/components/otelcol/otelcol.processor.tail_sampling/
- https://grafana.com/docs/alloy/v1.23/reference/components/otelcol/otelcol.processor.probabilistic_sampler/
- https://grafana.com/docs/tempo/v3.1.x/metrics-from-traces/span-metrics/span-metrics-metrics-generator/
- https://grafana.com/docs/tempo/v3.1.x/release-notes/v3-1/
