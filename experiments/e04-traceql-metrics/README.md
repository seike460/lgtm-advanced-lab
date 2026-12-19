# E4: TraceQL metrics の精度・表現力・応答時間

E3（[`../e03-span-metrics/`](../e03-span-metrics/README.md)）の 3 方式のうち、TraceQL metrics を掘り下げます。
「次元にしていない属性で集計できるか」「集計どうしの割り算でエラー率が出るか」「偏りを見つけられるか」「スパンが増えると遅くなるか」を、真の値と比べます。

結果は [`results/e04.json`](../../results/e04.json) です。`measurements.methods.{classic,native,traceql}` は E3 と同じキー名です。

## 手順

```bash
bash experiments/e04-traceql-metrics/run.sh
```

- 所要時間は約 5 分です（送信 4 分、全件が見えるまでの待ち、測定）。
- E3 と同じ分布のスパン 72,000 本（毎秒 300 本、240 秒）を、2 つのテナントへ同じ内容で送ります（スパンの作り方は E3 の README を参照）。
  - `e04-traceql`: classic と native の両方を出す。TraceQL metrics もここへ問い合わせる。
  - `e04-dims`: classic だけ。次元に `customer_tier` と `region` を足す。
- `customer_tier=free` かつ `region=ap-northeast-3` のエラー率だけ 40%、ほかは 2.2% です（全体で約 5.1%）。`compare()` が、この偏りを見つけられるかを見ます。
- 環境変数 `E04_SECONDS`、`E04_PER_SEC` で量を変えられます。

## 設定の要点

[`config/tempo/overrides.yaml`](../../config/tempo/overrides.yaml) の E3/E4 ブロックです。

```yaml
  "e04-traceql":
    ingestion: {rate_limit_bytes: 20000000, burst_size_bytes: 40000000}
    metrics_generator:
      processors: ["span-metrics"]
      generate_native_histograms: both
  "e04-dims":
    ingestion: {rate_limit_bytes: 20000000, burst_size_bytes: 40000000}
    metrics_generator:
      processors: ["span-metrics"]
      generate_native_histograms: classic
      max_active_series: 50000   # E3 のテナントの上限（20000）では 27,303 系列が入り切らないため上げる
      processor:
        span_metrics:
          dimensions:            # 上書きなので、既存の次元も全部書く
            - http.request.method
            - http.route
            - http.response.status_code
            - customer_tier
            - region
```

`e04-dims` は、27,303 系列が E3 のテナントの上限（20000）では入り切らないので、`max_active_series` を 50000 に上げています。

TraceQL metrics 側に特別な設定は要りません。3.x は live-store とバックエンドの両方を自動で引きます。
`query_frontend.metrics.max_duration`（既定 24 時間）だけ、長い期間を引くときに広げます。

参照したドキュメント:
<https://grafana.com/docs/tempo/v3.1.x/metrics-from-traces/metrics-queries/>、
<https://grafana.com/docs/tempo/v3.1.x/traceql/metrics-queries/functions/>

## クエリと結果

`F` は `{ resource.service.name = "shop-api" && span.lab.run_id = "<RUN_ID>" }` です。時間窓は送信開始の 30 秒前から終了の 30 秒後まで（300 秒）です。
応答時間は 7 回測った中央値です。

### 1. 分位点（`quantile_over_time`）

```traceql
F | quantile_over_time(duration, .5, .9, .99, .999)
```

| 分位点 | 真の値 | TraceQL の値 | 相対誤差 |
| --- | --- | --- | --- |
| p50 | 0.0824 秒 | 0.0844 秒 | 2.5% |
| p90 | 0.1788 秒 | 0.2137 秒 | 19.5% |
| p99 | 1.668 秒 | 1.814 秒 | 8.8% |
| p99.9 | 2.736 秒 | 3.558 秒 | 30.0% |

- 値はすべて真の値より大きく出ました。
- 誤差の出方は、ソースにある計算（duration を 2 の冪に切り上げて数え、バケットの間を対数補間する）と合うか確かめました。
  送った値からこの計算を再現した結果は、実測の値と 6 桁まで一致しました（差 0.0%、`traceql_bucket_model`）。つまり、誤差の正体は「2 倍幅のバケット」です。
- 最悪で約 2 倍ずれ得ます。今回の最大は p99.9 の 30% でした。バケットの境界に近い値ほど誤差は小さくなります。
- 3 方式の比較は E3 と同じ形で `measurements.methods` に入っています。この実行の p99 の誤差は、classic 9.9%、native 0.8%、TraceQL 8.8% でした。

### 2. 次元にしていない属性での集計

```traceql
F | rate() by (span.customer_tier)
F | rate() by (span.region)
F | rate() by (span.customer_tier, span.region)
```

| 集計 | 組の数 | 各組の件数の比と真の値の最大相対誤差 | 応答時間（中央値） |
| --- | --- | --- | --- |
| by tier | 3 | 0.0% | 3.8 ms |
| by region | 4 | 0.0% | 2.0 ms |
| by tier と region | 12 | 0.0% | 2.4 ms |

- `count_over_time() by (span.customer_tier)` は、送った件数と完全に一致しました。
- `rate()` は件数を割った値です。分母が窓の長さにならないことがあります（落とし穴を参照）。
  分母を換算して比べると、誤差は 0 でした。窓の長さ（300 秒）で換算すると 9% ずれました。

### 3. 集計どうしの割り算でエラー率

```traceql
({ ... && status = error } | rate()) / (F | rate())
({ ... && status = error } | rate() by (span.customer_tier)) / (F | rate() by (span.customer_tier))
({ ... && status = error } | rate() by (span.customer_tier, span.region)) / (F | rate() by (span.customer_tier, span.region))
```

| 集計 | 真の値との最大の差（絶対値） | 応答時間（中央値） |
| --- | --- | --- |
| 全体 | 0.0（5.107%） | 2.2 ms |
| by tier | 0.0 | 2.6 ms |
| by tier と region | 0.0 | 2.7 ms |

- `by` と組み合わせられます。割り算なので、分母の問題は打ち消されます。
- 式の両辺を丸括弧で囲みます。3.1 で追加された構文です。`compare()` は式に使えません。

### 4. `compare()` で偏りを見つける

```traceql
F | compare({status = error})
```

エラーのスパンの属性の分布を、それ以外のスパン（baseline）と比べます。
各属性値について「エラーの中での割合 − baseline での割合」の大きい順に並べると、上位は次のとおりでした。
`status` などエラーを選んだ時点で偏る属性（`status`、`statusMessage`、`http.response.status_code`）は除いています。

| 順位 | 属性 | エラーの中の割合 | baseline の割合 | 比 |
| --- | --- | --- | --- | --- |
| 1 | `span.region` = `ap-northeast-3` | 68.1% | 22.7% | 3.0 倍 |
| 2 | `span.customer_tier` = `free` | 70.7% | 27.9% | 2.5 倍 |

- 仕込んだ偏り（free かつ ap-northeast-3）の 2 つの属性が、1 位と 2 位に出ました。
- 3 位以降は割合が 100% の属性（`kind`、`service.name` など、全スパンで同じ値のもの）で、差は 0 です。
- 件数の多い順（`selection` の件数）で並べると、free は 7 位、ap-northeast-3 は 8 位でした。偏りを見つけるには、件数ではなく割合の差で見る必要があります。
- 応答時間は 8.3 ms（中央値、最小 8.1 ms、最大 110.6 ms）でした。返ってくる系列は 138 本です。

### 5. スパンの本数を変えたときの応答時間

| スパンの本数 | `quantile_over_time` p99 | `rate() by (tier, region)` | span metrics classic の p99 |
| --- | --- | --- | --- |
| 17,992 | 2.2 ms | 3.2 ms | 7.4 ms |
| 35,973 | 2.3 ms | 2.5 ms | 6.6 ms |
| 72,000 | 1.9 ms | 2.6 ms | 8.2 ms |

- 上の 3 行は、全体の 1/4、1/2、全部の期間です。
- 窓を過去 15、30、60、120 分に広げても、窓の中のスパンは 72,000 本のままでした（環境を作り直したあと、この実行のぶんだけが入っているため）。`quantile_over_time` の中央値は 2.0〜2.2 ms、`rate() by (tier, region)` は 2.4〜5.8 ms で、72,000 本のときと変わりません。
- 今回の実行では、7 万本までスパンの本数による差は見えませんでした。TraceQL metrics も span metrics も、中央値は 10 ms 未満です。
- 別の実行では、同じテナントに過去の実行が残っていて、窓の中のスパンが 18 万〜30 万本になりました。そのときは、p99 が 50〜60 ms、`rate() by` が 300〜460 ms でした（7 万本のときは p99 が 14 ms、`rate() by` が 6.6 ms）。本数が約 4 倍になると、p99 は約 4.5 倍、`rate() by` は約 65 倍でした。この観察は 1 回だけで、今回の実行では再現を確かめていません。
- span metrics（Mimir）は、スパンの本数に関係なく、系列の数で決まります。窓を変えても 6.6〜8.2 ms でした。
- 時間は他の実験と同じ VM で測っています。E3 の classic は 9.0 ms、この実行は 7.6 ms で、近い値でした。前の実行では、同じ測定が数倍遅く出たので、絶対値ではなく、桁と順位を見てください。

### 6. 同じ問いを span metrics で答えるには

`e04-dims` は、`customer_tier` と `region` を次元に足した classic の span metrics です。

| 項目 | 値 |
| --- | --- |
| 次元の組み合わせ（足す前） | 160（メソッド、ルート、状態） |
| 次元の組み合わせ（足した後） | 1,437（実際に現れた組み合わせ） |
| 系列数（足す前、classic） | 3,040 |
| 系列数（足した後、classic） | 27,303（8.98 倍） |
| 計算 | 1,437 組 × 19 系列 = 27,303（実測と一致） |

- 計算式は「次元の組み合わせの数 × 1 組あたりの系列数」です。classic は 1 組あたり 19 系列（calls と size で 2、histogram で 17）です。
- 理論上の最大は、80（メソッド × ルート）× 2（状態）× 3（tier）× 4（region）= 1,920 組、× 19 = 36,480 系列です。実際は、稀な組み合わせが現れなかったので 1,437 組でした。
- 足した次元の値の数（3 × 4 = 12）の分だけ、系列は最大 12 倍になります。実測は約 9 倍でした。
- 次元を足すと、`sum by (customer_tier)(increase(traces_spanmetrics_calls_total[...]))` で tier 別の件数が出ます（応答 5.9 ms、中央値）。
  `increase` の外挿で、件数の誤差は最大 1.9% でした。エラー率（割り算）は、外挿が打ち消されて、差は最大 0.0003 でした。
- TraceQL metrics は、次元を足さなくても同じ問いに答えます。系列は増えません。代わりに、問い合わせのたびにスパンを数えます。

### 7. 3.1 の `with(...)`（時間が余ったので試した）

| ヒント | 動いたか | 結果 |
| --- | --- | --- |
| `with(sample=true)` | 動いた | p99 の誤差 12.3%（全件の 8.8% より大きい）、8.9 ms（1 回だけ測定） |
| `with(sample=0.25)` | 動いた | p99 の誤差 10.0%（全件の 8.8% より大きい）、12.8 ms（1 回だけ測定） |
| `with(exemplars=true)` | 動いた（range クエリで） | step 15 秒の range クエリで 32 件。instant クエリは 0 件 |
| `with(extrapolate=true)` | 動いた | スパンの tracestate にサンプリング確率が無いので、値は変わらない |

- ヒントごとの応答時間は 1 回だけの測定です。ヒントなしの同じクエリ（中央値 1.9 ms）より遅く出ており、サンプリングで速くなったとは言えません。効果は、本数が多いときに出るはずですが、ここでは測れていません。
- instant クエリは exemplar を計算しません（ソースで `req.Exemplars = 0`）。exemplar を見るには range クエリを使います。

## 結果の読み方

- 分位点の精度は、classic と同程度です。TraceQL metrics の利点は精度ではなく、集計を持たなくてよいことです。
  次元を足すたびに系列が増える（約 9 倍）ことが無く、後から属性を選べます。
- 応答時間は、今回の 7 万本までは、どの方式も数 ms でした。別の実行では、30 万本で 50〜60 ms（分位点）、300〜460 ms（12 組の `rate() by`）まで伸びました（再現は未確認）。
  TraceQL metrics は問い合わせのたびにスパンを数えるので、本数が増えるほど遅くなる可能性があります。常時表示するダッシュボードには、span metrics が向きます。調査のときの切り口は、TraceQL metrics が向きます。
- 偏りを見つけるには `compare()` が使えます。件数ではなく、割合の差で見ます。

## 落とし穴

- **`rate()` の分母が窓の長さではなくなる。** instant クエリの窓の始めがデータより前にあると、分母は「窓の終わり − データの最初の時刻」になりました（今回 275 秒、窓は 300 秒）。
  `rate()` が窓の長さで割った値より約 9% 大きく出ます。件数そのものが欲しいときは `count_over_time()` を使います。割合や割り算は影響を受けません。
  原因はブロックの時間範囲に窓を切り詰める処理とみられます（`TrimToBlockOverlap`）。切り詰めた範囲で instant の step を取り直します。
  確かめたのは「分母が窓の長さにならない」ことで、原因はソースからの推測です。
- Mimir に全件が届いても、TraceQL metrics が全件を数えるまで約 35 秒かかりました。この間は、直近の数秒ぶんが欠けた件数が返ります（E3 の実行では途中の値が 67,460、68,966、70,457、71,951 と増えました）。
- テナントごとの上書きは `defaults` と混ざりません。`ingestion` の上限を書かないと 429 になります。`dimensions` も上書きなので、既存の次元を全部書きます。
- `compare()` の baseline には、選んだスパン（selection）が含まれません。`baseline_total + selection_total` が全体です。
- 割合が 100% の属性（`instrumentation:name`、`kind` など）が上位に並びます。差が 0 のものは見分けて除きます。
- 共有の Tempo は 1g のメモリでは、2 テナントへの毎秒 600 本で落ちました（OOM）。Mimir も、`e04-dims`（約 2.7 万系列）を加えると 1g で落ちました。
  どちらも 1536m に上げています（`compose/tempo.yaml`、`compose/mimir.yaml`）。

## ソースの該当箇所

Tempo v3.1.2 です。行は自分でも開いて確かめました。

- 2 の冪への切り上げと分位点の補間: [engine_metrics.go#L2323-L2410](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/engine_metrics.go#L2323-L2410)、[ast_metrics.go#L282-L288](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/ast_metrics.go#L282-L288)
- 集計どうしの四則演算の文法（`metricsExpression`）: [expr.y#L395-L409](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/expr.y#L395-L409)
- `compare()` の上位 N 件（既定 10、上限 1000）: [engine_metrics_compare.go#L21](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/engine_metrics_compare.go#L21)
- `with(...)` のヒント名: [enum_hints.go#L11-L36](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/enum_hints.go#L11-L36)
- ブロックの範囲への切り詰め（`rate()` の分母の原因とみられる処理）: [engine_metrics.go#L86-L126](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/engine_metrics.go#L86-L126)
- instant クエリは exemplar を計算しない: [metrics_query_range_sharder.go#L113-L116](https://github.com/grafana/tempo/blob/v3.1.2/modules/frontend/metrics_query_range_sharder.go#L113-L116)

## 確かめられなかったこと

- 本数が 100 万を超える規模の応答時間は測っていません。今回の表は 72,000 本までです。30 万本までの値は別の実行の観察で、再現を確かめていません。
- サンプリング（`with(sample=...)`）が、本数の多いときに応答時間を縮めるかは測っていません。
- `rate()` の分母の原因は、ソースからの推測です（実機では分母の値だけを確かめました）。
- 応答時間は 1 つの VM で測った値です。前の実行と今回で、同じ測定が数倍ちがいました。
