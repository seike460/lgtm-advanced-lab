# E7: トレースからログ、トレースからプロファイルへ飛ぶ

Tempo のトレース画面から、Loki のログと Pyroscope のプロファイルへ飛べるかを測ります。
数字は `results/e07.json` が正本です。この文書の数字は、2026-12-19 17:04 UTC の実行（`RUN_ID=e07-20261219165946`）のものです。

## 実行

```bash
bash experiments/e07-trace-correlation/run.sh   # リポジトリ直下から。約 5 分。終了コード 0 で通る
```

- 前提は、デモアプリ（`compose/apps.yaml`）が動いていることです。
- 実行のたびに `RUN_ID` が変わります（`e07-<UTC 日時>`）。自分の実行の `trace_id` だけを数えます。
- 手順: 20 rps × 180 秒の負荷 → 正解ファイル `load/out/<RUN_ID>.jsonl` から `fault` ごとに最大 30 件を選ぶ（種は固定）→ Tempo から取得 → Loki と Pyroscope に問い合わせる。
- docker と 127.0.0.1 に届く環境で実行します。
- 共有の設定とコンテナは変えていません。読むだけです。

## 件数（分母）

| fault | 負荷で出た件数 | 使ったトレース |
| --- | --- | --- |
| なし | 3494 | 30 |
| n_plus_one | 81 | 30 |
| slow_inventory | 37 | 30 |
| inventory_error | 8 | 8（30 に届かない。あるだけ全部） |

`inventory_error` は 8 件なので、1 件で 12.5 ポイント動きます。負荷のたびに件数は変わります（別の実行では 13 件、4 件でした）。

## A. トレースからログ

### Grafana が作る実物のクエリ

Grafana 13.4.0 の画面で「Logs for this trace」を押したときに作られた形です（画面で確かめました）。

```logql
{service_name="order-api"} | label_format log_line_contains_trace_id=`{{ contains "<trace_id>" __line__  }}` | log_line_contains_trace_id="true" or trace_id="<trace_id>"
```

- 条件は「行の文字列に trace_id を含む」または「structured metadata の `trace_id` が一致」の OR です。
- 絞り込みは、押したスパンのサービスです。span_id では絞りません。ルートスパンから押すと `order-api`、inventory のスパンから押すと `inventory` になります。
- 時間範囲は、開始の約 5 分前から終了の約 10 分後でした。`datasources.yaml` の `spanEndTimeShift` は `+5m` なので、画面の実測とは食い違います。この実験は画面の実測に合わせています（`-5m` / `+10m`）。
- `datasources.yaml` の `tracesToLogsV2`（`filterByTraceID: true`、`filterBySpanID: false`、タグ `service.name` → `service_name`）は変えていません。

### 比べた引き方（すべて `order-api` のストリーム）

| 名前 | クエリ |
| --- | --- |
| `grafana_real` | 上の実物 |
| `structured_metadata` | `{service_name="order-api"} \| trace_id="<id>"` |
| `line_filter` | `{service_name="order-api"} \|= "<id>"` |

時間範囲は 3 つです。`grafana_window`（開始 5 分前から終了 10 分後）、`last_1h`、`last_6h`（どちらも「いま」から過去へ）。
応答時間は、各トレース × 各条件で 5 回測りました（条件ごとに 490 回）。

### 結果（98 トレース）

| 条件 | ヒット | 返った行（中央値） | 応答 中央値 / p95 / 最大 (ms) | 処理バイト（中央値） | 処理行（中央値） |
| --- | --- | --- | --- | --- | --- |
| grafana_real / grafana_window | 98/98 | 1 | 10.1 / 24.8 / 38.1 | 2.58 MB | 10,334 |
| grafana_real / last_1h | 98/98 | 1 | 10.1 / 25.5 / 35.6 | 2.58 MB | 10,335 |
| grafana_real / last_6h | 98/98 | 1 | 10.5 / 28.2 / 45.9 | 2.58 MB | 10,335 |
| structured_metadata / grafana_window | 98/98 | 1 | 5.7 / 23.3 / 38.4 | 2.58 MB | 10,334 |
| structured_metadata / last_1h | 98/98 | 1 | 5.6 / 22.3 / 45.2 | 2.58 MB | 10,335 |
| structured_metadata / last_6h | 98/98 | 1 | 6.0 / 20.1 / 39.3 | 2.58 MB | 10,335 |
| line_filter / grafana_window | 0/98 | 0 | 5.6 / 20.3 / 33.9 | 2.58 MB | 10,334 |
| line_filter / last_1h | 0/98 | 0 | 5.5 / 19.9 / 35.1 | 2.58 MB | 10,335 |
| line_filter / last_6h | 0/98 | 0 | 5.8 / 18.0 / 30.4 | 2.58 MB | 10,335 |

- `order-api` のストリームでは、`structured_metadata` と `grafana_real` はどの時間範囲でも全トレースが引けました。
- 今回は、3 つの時間範囲で処理量がほぼ同じでした。作り直した環境のデータが、どの範囲にも収まっていたためと考えられます。範囲を狭める効果は、この実行では確かめられていません。
- 別の実行（保持データが約 1 時間分あった環境）では、範囲を狭めると、処理バイトが約 8 分の 1、応答が約 4 から 9 分の 1 になりました。
- Grafana の形（OR 条件）は、structured metadata だけの形より、応答時間の中央値が 4.4 ms から 4.5 ms ほど長くなりました（別の実行では 3.5 ms から 40 ms）。行の文字列を `label_format` で全行に評価するためと考えられますが、原因までは確かめていません。
- `inventory_error` のトレースで、エラーのログ（`severity_text=ERROR`）が結果に含まれた割合は、`grafana_real` と `structured_metadata` で 8/8 でした。ただしこれは `order-api` 自身が出す ERROR 行（「inventory がエラーを返しました」）です。原因側（inventory）のエラーではありません。次の表を見てください。

### 引けなかったトレース（行の文字列検索）

`line_filter` は 98 件すべてが 0 行でした。理由は 1 件ずつ調べ、全件が同じでした。

- `trace_id` は structured metadata にだけあり、行の本文には入っていません。
- そのため `|= "<id>"` は何も一致しません。ログ自体は Loki にあり、`| trace_id="<id>"` なら引けます。
- 結果の JSON の `log_misses_line_filter_last_6h` に、トレースごとの理由が入っています。

Grafana の形（`grafana_real`）と `structured_metadata` では、引けなかったトレースはありませんでした（`log_misses_grafana_real_grafana_window` は空）。

### 押す場所で何が出るか（原因のログの割合）

原因のログは「inventory の WARN または ERROR」と定義しました。全サービスのログ（`{service_name=~"order-api|inventory"} | trace_id="<id>"`）にその行があるトレースを分母にします。

| fault | トレース | 原因のログがあるトレース | ルートスパンから押した形（`order-api`）で出た | inventory のスパンから押した形（`inventory`）で出た | 行数の中央値: 全サービス / ルート形 / inventory 形 |
| --- | --- | --- | --- | --- | --- |
| なし | 30 | 0 | - | - | 1 / 1 / 0 |
| n_plus_one | 30 | 0 | - | - | 1 / 1 / 0 |
| slow_inventory | 30 | 30 | 0/30 | 30/30 | 3 / 1 / 2 |
| inventory_error | 8 | 8 | 0/8 | 8/8 | 3 / 1 / 2 |

- ルートスパンから押すと、原因のログは 1 件も出ませんでした。`order-api` の 1 行しか出ないためです。
- 原因のスパン（inventory）から押すと、全件で出ました。
- inventory のスパンが無いトレース（GET で inventory を呼ばないもの）では、inventory の形は 0 行です。`grafana_real_inventory_span` のヒットが 50/98 なのはこのためです。
- 「この形に、原因が出るかは、どのスパンから押すか次第」が結論です。`tracesToLogsV2` の `filterBySpanID: false` のままでは、サービス単位でしか絞れません。

## B. トレースからプロファイル

手順: Tempo の v2 API でトレースを取り、inventory の `POST /reserve` スパンから `pyroscope.profile.id`（16 進の span_id）を読む。Pyroscope の `SelectMergeSpanProfile` に `spanSelector` で渡す。

```json
{"profileTypeID": "process_cpu:cpu:nanoseconds:cpu:nanoseconds",
 "labelSelector": "{service_name=\"inventory\"}",
 "spanSelector": ["<span_id>"], "start": <ms>, "end": <ms>}
```

時間範囲は 2 通り測りました。`pm5m`（スパンの前後 5 分）と `exact`（スパンの開始から終了まで）。

### 結果

| 区分 | スパン数 | 10ms 未満 | 10〜100ms | 100ms 以上 | プロファイルが返った（pm5m） | 返った（exact） |
| --- | --- | --- | --- | --- | --- | --- |
| slow_inventory | 30 | 0 | 0 | 30 | 30/30 | 1/30 |
| 不具合なし | 12 | 12 | 0 | 0 | 1/12 | 0/12 |

- `slow_inventory` のスパン（中央値 1095 ms）では、標本数の中央値が 109.5 でした。1 秒 100 回の期待値 109.5 と一致します。
- 自分の時間（self）が最大の関数は、30 件すべてで `crypto/internal/fips140/sha256.blockSHA2` でした。これは `recomputeStockChecksum` から呼ばれる関数です（フレームグラフの親子をたどって確認）。つまり 30/30 で、原因の関数の配下が先頭でした。ただし先頭の名前そのものは `recomputeStockChecksum` ではありません。「関数名で原因が分かる」のではなく、「呼び出しの根元をたどると原因が分かる」形です。
- 不具合なしの inventory スパンは中央値 1.5 ms で、期待される標本数は 0.15 個でした。実測の標本数の中央値は 0 で、プロファイルが返ったのは 12 件中 1 件だけでした。その 1 件で self が最大の関数は `runtime.memclrNoHeapPointers` で、原因の関数ではありません。
- 10 から 100 ms の帯は、この負荷ではスパンが出なかったため、測れていません。
- 応答時間は 210 回で、中央値 2.3 ms、p95 6.9 ms、最大 27.7 ms でした。

### 落とし穴

- 時間範囲をスパンぴったりにすると、30 件中 29 件で空でした（返ったのは 1 件だけ）。プロファイルは約 10 秒ごとのまとまりで保存されるため、スパンの前後に余裕が必要です。Grafana の `tracesToProfiles` は `spanStartTimeShift` などを設定しない限り、スパンの範囲そのままで引く可能性があります。この点は画面で確かめていません。
- span_id は普通のラベルではありません。`SelectMergeStacktraces` にラベルで指定しても空になります。
- Tempo v2 API の span_id は base64 です。`pyroscope.profile.id` は 16 進です。

## 落とし穴まとめ

- 行の文字列で `trace_id` を探しても、0 件です（structured metadata のため）。
- Grafana が作る形は、ルートスパンから押すと入口サービスのログしか出ません。原因のログは、原因のスパンから押します。
- 画面の時間範囲（+10m）と設定（+5m）に食い違いがありました。
- 短いスパン（10 ms 未満）には、プロファイルがほとんど付きません（12 件中 1 件）。

## 参照

- Grafana の Tempo データソース（トレースからログ、プロファイル）: https://grafana.com/docs/grafana/latest/datasources/tempo/configure-tempo-data-source/
- Loki の structured metadata: https://grafana.com/docs/loki/latest/get-started/labels/structured-metadata/
- Pyroscope の span profile（`SelectMergeSpanProfile`）: https://grafana.com/docs/pyroscope/latest/
- 設定: `config/grafana/provisioning/datasources/datasources.yaml`
