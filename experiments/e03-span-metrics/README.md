# E3: トレースからメトリクスを作る 3 方式（classic / native / TraceQL metrics）

「トレースからメトリクスを作る方法は 3 つある。系列の数、分位点の誤差、応答時間が違う」を、同じスパンで測ります。

1. span metrics の classic histogram（Tempo の metrics-generator が Mimir へ書く）
2. span metrics の native histogram（同じく Mimir へ書く）
3. TraceQL metrics（集計を持たない。問い合わせのときにスパンを数える）

結果は [`results/e03.json`](../../results/e03.json) にあります。数字は `measurements.methods.{classic,native,traceql}` に同じキー名で入っています。
E4（[`../e04-traceql-metrics/`](../e04-traceql-metrics/README.md)）は、TraceQL metrics の表現力と応答時間を掘り下げます。

## 手順

リポジトリ直下から実行します。Tempo と Mimir が起動している必要があります。

```bash
bash experiments/e03-span-metrics/run.sh
```

- 所要時間は約 5 分です（送信 4 分、全件が見えるまでの待ち 1 分弱、測定 1 分）。
- 環境変数 `E03_SECONDS`（送信秒数、既定 240）と `E03_PER_SEC`（毎秒の本数、既定 300）で量を変えられます。
- 終了コード 0 なら、すべての確認（`checks`）が通っています。

## 何を送るか

- 毎秒 300 本を 240 秒、合計 72,000 スパンを OTLP HTTP（JSON）で Tempo に直接送ります（`127.0.0.1:13318`）。
- 同じバイト列を、テナント `e03-classic` と `e03-native` の両方へ送ります。
- 所要時間は既知の分布です。95% は中央値 80ms（sigma 0.5）、5% は中央値 1.2 秒（sigma 0.4）の対数正規です。乱数の種は固定です（`E03_SEED`）。
- 送った値を全部手元に残し、真の p50、p90、p99、p99.9 を線形補間で計算します。
- 属性は `service.name`（1 種類）、ルート 20 種類、メソッド 4 種類、状態（OK か ERROR）です。
  span metrics の次元にしていない `customer_tier`（3 種類）と `region`（4 種類）も付けます。
- エラーは全体で約 5% です。`customer_tier=free` かつ `region=ap-northeast-3` だけ約 40% にしています（E4 で使います）。
- スパンの終了時刻は送信時刻にそろえます（metrics-generator は古いスパンを捨てるため）。
- trace ID は実行ごとに変えます。同じ ID を送り直すと Tempo が重複排除して、件数が合わなくなります。

次元の組み合わせ（メソッド、ルート、状態）は 160 通りです。

## 設定の要点

[`config/tempo/overrides.yaml`](../../config/tempo/overrides.yaml) の E3/E4 ブロックです。

```yaml
overrides:
  "e03-classic":
    ingestion: {rate_limit_bytes: 20000000, burst_size_bytes: 40000000}
    metrics_generator:
      processors: ["span-metrics"]
      generate_native_histograms: classic
      max_active_series: 20000
      collection_interval: 15s
  "e03-native":
    ingestion: {rate_limit_bytes: 20000000, burst_size_bytes: 40000000}
    metrics_generator:
      processors: ["span-metrics"]
      generate_native_histograms: native
      native_histogram_bucket_factor: 1.1      # 既定
      native_histogram_max_bucket_number: 100  # 既定
      max_active_series: 20000
      collection_interval: 15s
```

- `generate_native_histograms` は `classic`（既定）、`native`、`both` から選びます。
- span metrics の次元は [`config/tempo/tempo.yaml`](../../config/tempo/tempo.yaml) の `metrics_generator.processor.span_metrics.dimensions` です。
  `http.request.method`、`http.route`、`http.response.status_code`、`faas.coldstart` を足しています。
  既定の次元（`service`、`span_name`、`span_kind`、`status_code`）に加わります。
- Tempo から Mimir への書き込みは `send_native_histograms: true` です。
- 参照したドキュメント:
  - <https://grafana.com/docs/tempo/v3.1.x/configuration/#overrides>
  - <https://grafana.com/docs/tempo/v3.1.x/metrics-from-traces/span-metrics/span-metrics-metrics-generator/>
  - <https://grafana.com/docs/tempo/v3.1.x/metrics-from-traces/metrics-queries/>

## クエリ

窓 `W` は、送信開始の 30 秒前から測定時刻までの秒数です（今回は 306 秒）。

```promql
# classic
histogram_quantile(0.99, sum by (le) (increase(traces_spanmetrics_latency_bucket{service="shop-api"}[306s])))
# native
histogram_quantile(0.99, sum(increase(traces_spanmetrics_latency{service="shop-api"}[306s])))
# 1 つのルートだけ（どちらも http_route="/api/products" を足す）
```

```traceql
{ resource.service.name = "shop-api" && span.lab.run_id = "<RUN_ID>" }
  | quantile_over_time(duration, .5, .9, .99, .999)
```

TraceQL metrics は instant クエリ（`/api/metrics/query`）で、全期間を 1 回で取ります。

## 結果（2026-12-20 の実行）

真の値（秒）は p50 0.0824、p90 0.1788、p99 1.668、p99.9 2.736 です。

| 項目 | classic | native | TraceQL metrics |
| --- | --- | --- | --- |
| Mimir の系列数 | 3,040 | 480 | 0 |
| 1 組み合わせあたりの系列 | 19 | 3 | 0 |
| p50 の誤差 | 8.4% | 0.02% | 2.5% |
| p90 の誤差 | 23.4% | 0.24% | 19.5% |
| p99 の誤差 | 9.9% | 0.80% | 8.8% |
| p99.9 の誤差 | 32.3% | 0.25% | 30.0% |
| p99 の誤差（1 ルートだけ） | 13.4% | 0.64% | 12.0% |
| 応答時間（p99、中央値） | 9.0 ms | 4.7 ms | 1.8 ms |
| 応答時間（最小〜最大） | 7.4〜31.1 ms | 4.1〜5.7 ms | 1.5〜13.5 ms |

- 誤差は真の値との相対誤差の絶対値です。符号つきの値は JSON の `quantile_error_signed` にあります。
- 応答時間は 7 回測った値です。classic と native は PromQL の instant クエリ 1 本、TraceQL は `quantile_over_time(duration, .99)` 1 本です。
  4 分位点を 1 本で取ると、TraceQL は中央値 1.7 ms でした。
- 別の実行（同じ種で 3 回）での p99 の誤差は、classic が 9.95%、9.95%、9.93%、native が 0.14%、0.14%、0.80%、TraceQL が 8.2%、8.2%、8.8% でした。native は件数の外挿（`increase`）で数字が少し動きます。

### 系列数と次元の組み合わせ

classic の 3,040 系列は、次元の組み合わせ 160 通りの内訳です。

| メトリクス | 1 組あたり | 合計 |
| --- | --- | --- |
| `traces_spanmetrics_calls_total` | 1 | 160 |
| `traces_spanmetrics_size_total` | 1 | 160 |
| `traces_spanmetrics_latency_bucket` | 15（14 個の境界と `+Inf`） | 2,400 |
| `traces_spanmetrics_latency_count` | 1 | 160 |
| `traces_spanmetrics_latency_sum` | 1 | 160 |

native は histogram が 1 系列にまとまるので、1 組あたり 3 系列（calls、size、histogram）です。
系列数は「次元の組み合わせの数 × 1 組あたりの系列数」で決まります。classic は 19 倍、native は 3 倍です。classic の native に対する比は 6.3 倍でした。
TraceQL metrics は Mimir に何も書きません。

### バケット

- classic の境界は 2ms から 2 倍刻みの 14 個です（0.002、0.004、…、16.384 秒）。Mimir で確かめた値が、ソースの既定値（`ExponentialBuckets(0.002, 2, 14)`）と一致しました。
- native の設定は、伸び率 1.1、最大 100 個です（どちらも既定）。
  実際の系列あたりのバケット数は、最大 67、中央値 26 でした。全系列を足した histogram では 71 個です。
  値が入ったバケットだけが保存されるので、上限 100 には届きません。

## 結果の読み方

- classic の誤差は、バケットが粗いことが原因です。p99 は 1.024〜2.048 秒のバケットに入ります。
  Prometheus の `histogram_quantile` は、バケットの中が一様だと仮定して線形補間します。
  対数正規の裾は一様ではないので、値が上にずれます（classic の符号つきの誤差はすべて正でした）。
- native は伸び率 1.1 のバケットなので、誤差は 1% 前後です。系列数は classic の 6 分の 1 でした。
- TraceQL metrics は、span duration を 2 の冪（ナノ秒）に切り上げて数える histogram です。バケットの幅は classic と同じ 2 倍ですが、境界が違います（1.024 秒ではなく 2^30 ns = 1.074 秒など）。
  分位点はバケットの間を対数で補間します。誤差が classic と同程度に出たのは、このためです。
  E4 で、この計算を送った値から再現して、実測と一致することを確かめました。
- 応答時間の中央値は、TraceQL metrics が 1.8 ms、native が 4.7 ms、classic が 9.0 ms でした。順位は付きますが、どれも 10 ms 以下です。この規模（72,000 スパン、160 組）では、応答時間は選ぶ理由になりません。
  TraceQL metrics はスパンの本数に応じて伸びます。伸び方は E4 に書きました。
- 1 つのルートだけを見ると、classic と TraceQL の p99 の誤差が少し大きくなります。サンプル数が約 4,000 本と少ないためです（native は p99 で 0.6% のまま。p99.9 は 5.6% に広がりました）。

## 落とし穴

- テナントごとの上書きは、`defaults` と混ざりません。`ingestion` の上限を書き忘れると、上限が 0 になり、送信が 429（`RATE_LIMITED`）で止まります。
- `increase()` は、系列が作られた直後に外挿が働きます。今回は窓の始めを送信開始の 30 秒前にしています。
  Mimir の `increase` で数えた件数は 71,652 で、送った 72,000 より 0.5% 少なく出ました（累計そのものは 72,000 に一致）。
  分位点は比で決まるので、ほとんど影響しません。
- Mimir に全件が届いても、TraceQL metrics が全件を数えるまで、さらに約 35 秒かかりました（最後の送信から 35.3 秒）。
  その間は、直近の数秒ぶんが欠けた件数が返ります（別の実行では、途中で 67,460、68,966、70,457、71,951 と増えました）。精度を測る前に件数が一致するのを待っています。
- Tempo のコンテナ（`mem_limit: 1g`）は、2 テナントへ毎秒 600 本を送り続けると OOM で落ちました。1536m に上げています（`compose/tempo.yaml`）。
- 同じ trace ID を違う実行で送り直すと、Tempo が重複排除します。件数が合わなくなるので、実行ごとに trace ID を変えています。
- 全体の p99.9 は、5% の遅い山の裾にあたります。72,000 本のうち上位 72 本で決まるので、classic も TraceQL も誤差が大きく出ます。

## ソースの該当箇所

Tempo v3.1.2 です（`B` = <https://github.com/grafana/tempo/blob/v3.1.2>）。行は自分でも開いて確かめました。

- メトリクス名（calls、latency、size）: [spanmetrics.go#L23-L25](https://github.com/grafana/tempo/blob/v3.1.2/modules/generator/processor/spanmetrics/spanmetrics.go#L23-L25)
- 既定のバケット `ExponentialBuckets(0.002, 2, 14)` と既定が classic であること: [config.go#L69-L70](https://github.com/grafana/tempo/blob/v3.1.2/modules/generator/processor/spanmetrics/config.go#L69-L70)
- native histogram の設定値と既定値（伸び率 1.1、最大 100、リセット 15 分）: [overrides/config.go#L156-L158](https://github.com/grafana/tempo/blob/v3.1.2/modules/overrides/config.go#L156-L158)、[#L411-L415](https://github.com/grafana/tempo/blob/v3.1.2/modules/overrides/config.go#L411-L415)
- `generate_native_histograms`（classic / native / both）: [overrides/config.go#L147](https://github.com/grafana/tempo/blob/v3.1.2/modules/overrides/config.go#L147)
- TraceQL metrics の分位点（2 の冪への切り上げ）: [engine_metrics.go#L2323-L2335](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/engine_metrics.go#L2323-L2335)、[ast_metrics.go#L282-L288](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/ast_metrics.go#L282-L288)
- 対数補間: [engine_metrics.go#L2337-L2410](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/engine_metrics.go#L2337-L2410)

## 確かめられなかったこと

- 1 つの実行環境（Colima の VM、6 CPU、実験は 1 本ずつ直列に実行）の値です。応答時間の絶対値は環境で変わります。順位と桁を見てください。
- 時間をかけて系列が増える場合（次元の値が時間とともに入れ替わる）は測っていません。
- Mimir の結果キャッシュは使っていません（instant クエリは対象外）。Tempo のフロントエンドのキャッシュも未設定です。
