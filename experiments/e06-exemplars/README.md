# E6: exemplar でメトリクスからトレースへ飛ぶ

目的は 4 つの問いに、実測で答えることです。

- A. 上限が 0 のままで、exemplar は入るか。捨てたことは、どこかに記録されるか。
- B. exemplar の点から、Tempo のトレースを開ける割合（到達率）はいくつか。
- C. 遅い点を選ぶと、不具合のあるトレースに当たる割合（的中率）はいくつか。
- D. アプリが付ける exemplar と、Tempo が付ける exemplar は何が違うか。

## 実行

```bash
bash experiments/e06-exemplars/run.sh   # リポジトリ直下から。約 4 分
```

- `E06_RATE`（既定 20）と `E06_DURATION`（既定 180s）で負荷を変えられます。
- 実行のたびに `RUN_ID=e06-HHMMSS` を作ります。正解ファイルは `load/out/<RUN_ID>.jsonl` です。
- 結果は `results/e06.json` に書きます。checks が 1 つでも落ちたら終了コード 1 です。
- docker と 127.0.0.1 に届く環境で実行します。

## 設定

| 項目 | 値 | 場所 |
| --- | --- | --- |
| 全体の既定 | `max_global_exemplars_per_user: 100000` | `config/mimir/mimir.yaml` の `limits` |
| `e06-off` | `0`（上流の既定に戻す） | `config/mimir/runtime.yaml` |
| `e06-on` | `100000` | `config/mimir/runtime.yaml` |

- 上流の既定は 0 です（`pkg/util/validation/limits.go`）。このラボは `mimir.yaml` で 100000 に上げています。
- つまり、このラボの他のテナントは、何も書かなくても exemplar が入ります。0 を再現するには明示的に 0 を書く必要があります。
- 参照: https://grafana.com/docs/mimir/v3.2.x/configure/configuration-parameters/ （`max_global_exemplars_per_user`、experimental）

## A. 手順とクエリ

1. OTLP HTTP（JSON）で `127.0.0.1:19009/otlp/v1/metrics` へ直接送ります。ヒストグラム 1 本に、時刻をずらした 50 点、各点に exemplar 1 つ（traceId、spanId つき）です。
2. 送信の前後で `/metrics` のカウンタ差を取ります。
3. `GET /prometheus/api/v1/query_exemplars?query=e06_probe_bucket{run_id="<RUN_ID>"}` で件数を数えます。
4. サンプルの本体が入っているかを `count(e06_probe_bucket{run_id=...})` で確かめます。
5. Mimir のログ（直近 30 秒）に、テナント名と exemplar の語があるかを調べます。

remote write は使いません。標準ライブラリだけで snappy 圧縮が作れないためです。

### 結果

| 項目 | e06-off（0） | e06-on（100000） |
| --- | --- | --- |
| HTTP 応答 | 200、本文 `{}` | 200、本文 `{}` |
| query_exemplars の件数（送信 50） | 0 | 50 |
| サンプル本体の系列数 | 2（入る） | 2 |
| `cortex_distributor_exemplars_in_total` の増分 | 50 | 50 |
| `cortex_ingester_tsdb_exemplar_exemplars_appended_total` の増分 | 0 | 50 |
| `cortex_discarded_exemplars_total` の増分 | 0 | 0 |
| ログに残った行 | 0 | 0 |

読み方は次のとおりです。

- 上限 0 のとき、exemplar は保存されません。応答は 200 で、discard のカウンタも増えず、ログにも出ません。
- 痕跡は 1 つだけあります。distributor の `in_total` は送った分だけ増えるのに、ingester の `appended_total` が増えません。この 2 本の差が、捨てられた件数です。
- `cortex_discarded_exemplars_total` は、上限があるときの理由（`exemplar_too_old` や `rate_limited`）を数えるものです。0 のテナントの分は数えません。
- ソース上は、上限が 0 だと ingester の書き込み側で分岐に入らないためです（`pkg/ingester/ingester_push.go`）。

## B・C・D. 手順

1. デモアプリ（order-api）に 20 rps で 180 秒の負荷をかけます。
2. 負荷の終了後、5 秒ごとに exemplar の件数を数え、連続 4 回変わらなければ安定とみなします（最長 240 秒）。
3. 実行の時間範囲で、次の 2 つのクエリから exemplar を取ります（テナントは `team-a`）。
   - アプリ: `http_server_request_duration_bucket{job="shop/order-api"}`
   - Tempo: `traces_spanmetrics_latency_bucket{service="order-api",span_kind="SPAN_KIND_SERVER"}`
4. `trace_id` ごとに重複を除きます。正解ファイルにあるものだけを「自分の実行」として数えます。ほかは「ほかの実行のもの」として件数だけ残します。
5. 到達率: 自分の `trace_id` で `GET /api/traces/<id>`（Tempo v1、`X-Scope-OrgID: team-a`）を呼び、「200 で、本文にスパンが 1 つ以上ある」割合を出します。ステータスコードだけでは判定しません。存在しない `trace_id` を 1 つ引く陰性対照も、checks に入れています。
6. 的中率: exemplar の値（秒）を ms にして、しきい値以上を「遅い点」とします。そのうち、正解ファイルで fault が空でないものの割合です。
7. 網羅率: fault の種類ごとに、そのリクエストのうち exemplar が残った割合です。

### しきい値の決め方

正解ファイルの `duration_ms` の p99 を使います（今回は 13.6 ms）。p95（8.5 ms）でも出して比べます。p99 の根拠は、不具合の割合が約 3.1% で、p99 に近いとほぼ不具合だけが残ると考えたためです。

### 結果（RUN_ID e06-165554、3,620 リクエスト）

| 指標 | アプリの exemplar | Tempo の exemplar |
| --- | --- | --- |
| 点の数（重複除去後、全員分） | 96 | 97 |
| 自分の実行の `trace_id` | 96 | 87 |
| ほかの実行のもの | 0 | 10 |
| リクエストのうち exemplar が残った割合 | 2.7% | 2.4% |
| 到達率（Tempo が 200） | 100%（96/96） | 100%（87/87） |
| 的中率（p99 以上） | 100%（17/17） | 85.7%（12/14） |
| 的中率（p95 以上） | 47.2%（17/36） | 50.0%（12/24） |
| 安定までの秒数（負荷終了から） | 10 秒 | 20 秒 |

不具合の種類ごとの網羅率は次のとおりです。

| fault | リクエスト数 | アプリ | Tempo |
| --- | --- | --- | --- |
| slow_inventory | 23 | 73.9% | 52.2% |
| inventory_error | 7 | 71.4% | 71.4% |
| n_plus_one | 81 | 1.2% | 8.6% |
| 不具合なし | 3,509 | 2.1% | 1.8% |

- 全リクエストのうち不具合は 3.1% です。exemplar だけに絞ると、アプリで 24.0%、Tempo で 27.6% まで上がります。
- n_plus_one は、あまり拾えません（アプリ 1.2%、Tempo 8.6%）。重い不具合ではなく、遅さが p95 付近にとどまり、バケットの「最後の 1 件」になりにくいためです。
- 数字は実行ごとにぶれます。別の実行（RUN_ID e06-153208、3,618 リクエスト）では、しきい値が p99 で 59.9 ms、的中率（p99 以上）がアプリ 73.7%（14/19）、Tempo 66.7%（10/15）でした。的中率は、遅さのしきい値と、その実行に混ざった不具合の種類で大きく動きます。1 回の値を一般の割合として読まないでください。

## 落とし穴: トレースの有無はステータスコードで判定できない

存在しないでたらめな 32 桁の `trace_id` を引いた結果です。

| API | ステータス | 本文 |
| --- | --- | --- |
| v1 `/api/traces/<id>` | 404 | 空 |
| v2 `/api/v2/traces/<id>` | 200 | `{"trace":{},"metrics":{}}` |

- v2 は、トレースが無くても 200 を返します。v2 でステータスだけを見ると、到達率が必ず 100% になります。
- このスクリプトは v1 を使い、本文にスパンがあるかで判定します（v2 の形でも判定できます）。
- 判定を直す前の到達率は、別の実行（RUN_ID e06-153208）で、アプリ 100%（88/88）、Tempo 100%（74/74）でした（v1 のステータスだけで判定）。v1 は無いと 404 なので、結果は変わらない見込みでした。
- 直したあと、今回の実行の到達率は、アプリ 100%（96/96）、Tempo 100%（87/87）です。

## D. アプリと Tempo の違い（落とし穴）

| 点 | アプリ | Tempo の metrics-generator |
| --- | --- | --- |
| メトリクス名 | `http_server_request_duration_bucket` | `traces_spanmetrics_latency_bucket` |
| サービスのラベル | `job="shop/order-api"` | `service="order-api"` |
| 値の単位 | 秒 | 秒（ms ではありません。Tempo 側の `duration` と取り違えやすい） |
| exemplar のラベル | `trace_id`、`span_id` | `traceID` のみ（大文字小文字が違う、span_id なし） |
| 付け方 | バケットごとに最後の観測 | バケットごとに最後のスパン。収集（15 秒）のたびに消える |
| 遅れ | 約 10 秒で安定 | 約 20 秒で安定 |

- ラベル名が `trace_id` と `traceID` で違うため、片方の前提で集計すると 0 件になります。最初の実行で Tempo 側が 0 件になったのはこれが原因です。
- Grafana のデータソースで exemplar からトレースへ飛ぶ設定は、ラベル名（`trace_id` か `traceID`）に合わせる必要があります。今回はそこまで確かめていません。
- どちらも「遅いもの」や「エラーのもの」を選んでいません。バケットごとの最新の 1 件です。

## ソースの該当箇所

- Mimir の上限: `pkg/util/validation/limits.go`、`pkg/ingester/ingester_push.go`、`pkg/ingester/ingester_tsdb.go`（https://github.com/grafana/mimir/tree/mimir-3.2.7）
- Tempo の exemplar: `modules/generator/registry/histogram.go`（https://github.com/grafana/tempo/tree/v3.1.2）

## 確かめていないこと

- Grafana の画面で、exemplar の点をクリックして Tempo が開く操作。
- remote write 経由で送った場合の応答。OTLP のみで測りました。
- native histogram の exemplar。クラシックなバケットだけを測りました。
