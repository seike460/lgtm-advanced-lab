# E2: ログからメトリクスを作る（unwrap と recording rule）

## 目的

アクセスログから、ルート別のリクエスト数、エラー率、p95 を作ります。
作り方は 2 つです。

- (a) LogQL を、見るたびにその場で計算する（range query）
- (b) Loki の ruler が recording rule で計算し、Mimir に remote write する。見るときは PromQL で読む

値は合うのか、どれくらい速さが違うのか、期間を伸ばすとどうなるのかを測ります。

## 手順

```bash
bash experiments/e02-logs-to-metrics/run.sh   # 約 8 分。共有の Loki（13100）と Mimir（19009）が動いていること
```

1. 共有の Loki のテナント `e02-logs` に、先に過去 14 分分（約 84 万行）を入れます。
2. 続けて毎秒約 1,000 行を 6 分間送ります（4 ストリーム、ルート 20 種）。第 k 秒の行は `[k-1, k)` の時刻を持ち、k 秒に送ります。つまり、送信の遅れが 0〜1 秒（平均 0.5 秒）あります。
3. 送り始めて 20 秒後に recording rule（`config/loki/rules/e02-logs/rules.yaml`）を置きます。実行の初めにファイルをいったん外し、反映の時間を測るためです。終わると必ず元に戻します。
4. 送り終えたら、(a) と (b) を比べます。

送った値（約 120 万行）は `tmp/e02-work/sent-<RUN_ID>.csv.gz` に残ります（git の対象外）。

## 設定の要点

- ログ本文は JSON です: `{"route":"/api/v1/orders","method":"GET","status":200,"duration_ms":123.4,"user":"u1"}`。ストリームのラベルは `service_name`、`instance`、`run`（実行ごとの ID）です。
- 所要時間は route ごとの対数正規分布に、1% の確率で 3〜8 倍の遅い値を足しました。エラー率も route ごとに 0.5〜8% です。
- rule は 4 つで、評価の間隔は 15 秒です。

```logql
# 件数
sum by (route, run) (count_over_time({service_name="e02-api"} | json | __error__="" [1m]))
# p95
quantile_over_time(0.95, {service_name="e02-api"} | json | __error__="" | unwrap duration_ms | __error__="" [1m]) by (route, run)
# エラー率は、5xx の件数 / 全件数（rules.yaml の e02:http_error_ratio:1m）
```

- `__error__=""` を `json` のあとと `unwrap` のあとの 2 か所に置きます。パースの失敗と、数値への変換の失敗は、別の段階で出るからです。
- `run` を `by` に残すので、実行ごとに別の系列になります。
- 比べる (a) は、rule と同じ式の `{service_name="e02-api"}` を `{service_name="e02-api", run="<RUN_ID>"}` に置き換えたものです（`lab.py` が `rules.yaml` から読みます）。
- (b) は `e02:http_requests:count1m{run="<RUN_ID>"}` のような PromQL です。
- 参照: https://grafana.com/docs/loki/v3.7.x/alert/ 、https://grafana.com/docs/loki/v3.7.x/query/metric_queries/

## 結果（`results/e02.json`、2026-12-20 の実行）

比べた区間は 285 秒（刻み 15 秒、20 route × 20 点 = 400 点）です。応答時間は 7 回の中央値 [最小, 最大] です。

| | (a) LogQL range | (b) Mimir range | 比 |
| --- | --- | --- | --- |
| 件数 | 373 ms [350, 405] | 2.0 ms [1.9, 4.3] | 約 185 倍 |
| p95 | 406 ms [392, 414] | 3.5 ms [2.1, 4.3] | 約 118 倍 |
| エラー率 | 362 ms [355, 376] | 2.3 ms [1.9, 3.2] | 約 160 倍 |

(a) の走査量: 件数と p95 は 50 MB、36.0 万行。エラー率は分子と分母の 2 回走査するので 100 MB、72.1 万行です。(b) は Loki を走査しません。

### 値の一致

- 同じ格子で range query を比べると（15 秒の倍数の時刻）、件数は平均 1.4%、最大 4.6% ずれました。Mimir は、直前の評価の値を拾うためです（評価の時刻は 15 秒の格子と、約 6.7 秒ずれています）。
- 記録された点の時刻ちょうどで LogQL を計算し直すと（19 時刻 × 20 route = 380 点）、件数の差は平均 1.2%、最大 2.0% でした。原因は送信の遅れです。評価の時点で、直近 1 秒に満たない行がまだ届いていません。「記録値 = 評価の秒の頭までに送った行数」は 380 点すべてで成り立ちました。
- 同じ条件で、送信後に計算した LogQL の件数は、送った行数と全点で一致しました（差 0）。
- p95 は、記録値と LogQL の差が平均 0.21%、最大 3.1%（4.4 ms）です。件数と同じ理由で、直近の行が欠けるためです。
- 送った値から計算した真の p95 と比べると、LogQL の p95 は線形補間（Prometheus と同じ `rank = q × (n-1)`）と 380 点すべてで一致しました（差 0）。「その値以下が 95% になる最小の値」（nearest-rank）とは平均 0.12%、最大 2.3%（3.1 ms）ずれます。

### 期間を伸ばしたときの (a)

| 期間 | 点の数 | 件数の中央値 | p95 の中央値 | 走査量（件数） | (b) の件数 |
| --- | --- | --- | --- | --- | --- |
| 1 分 | 5 | 128 ms | 141 ms | 17 MB | 1.8 ms |
| 2 分 | 9 | 186 ms | 213 ms | 26 MB | 2.0 ms |
| 5 分 | 21 | 377 ms | 416 ms | 52 MB | 3.8 ms |
| 10 分 | 41 | 698 ms | 765 ms | 94 MB | 1.9 ms |
| 15 分 | 61 | 1,022 ms | 1,108 ms | 134 MB | 2.3 ms |
| 19 分 | 77 | 1,232 ms | 1,356 ms | 166 MB | 2.2 ms |

(a) は、期間に応じて伸びました。期間が 15 倍（1 分から 15 分）になると、走査量は約 8 倍、応答時間も約 8 倍です。1 分の窓でも、range の 1 分ぶんを先に読む固定の費用があるため、比例よりゆるやかです。
(b) は、保存されている系列を読むだけなので、期間によらず数 ms です（Mimir の記録がある送信中の 6 分間の範囲のみ。期間が 5 分を超える行は、範囲の前半に点がありません）。
応答時間は実行によって揺れます（別の実行では 5 分の件数が 394 ms、15 分が 1,023 ms でした）。

### Mimir にできた系列

4 つの rule × 20 route = 80 系列（`e02:http_requests:count1m`、`e02:http_errors:count1m`、`e02:http_error_ratio:1m`、`e02:http_duration_ms:p95_1m` が各 20）。`run` が実行ごとに変わるので、実行のたびに 80 系列が増えます。

## 落とし穴（実測）

- rule を置いてから Mimir に最初の点が出るまで、24.3 秒かかりました（別の実行では 7.1 秒と 12.1 秒でした）。ruler の `poll_interval` が 10 秒、group の `interval` が 15 秒なので、待ち時間は実行ごとに数秒から 25 秒ほどの間で散ります。ruler の API（`/loki/api/v1/rules`）は保存先のファイルを読むだけなので、ファイルを置いた直後に見えます。「API に出た」ことは「評価が始まった」ことを意味しません。
- 評価の遅れ: 記録された点は、評価の時点でまだ届いていない行を数えません。送信の遅れが 1 秒のとき、1 分の窓で最大 1/60（約 1.7%）、平均 0.8〜1.2% 少なく出ます。しかも、記録された点は後から直りません。ダッシュボードを (a) から (b) に替えると、値が少しだけ低く出ます。
- 評価した時刻は、15 秒の格子の倍数になりません（今回は 6.7 秒ずれ）。`range query` の格子と評価時刻が合わないので、Mimir の値は直前の評価の値になります。
- 送信が終わった直後、Mimir の最新の点は 4.3 秒前のものでした（評価の間隔は 15 秒）。
- エラー率を `A / B` の rule で作ると、分子の系列が無い route（エラーが 0 件）は結果から消えます。今回はすべての route にエラーがあったため 20 系列でしたが、エラーが少ないと欠けます。件数を別々に記録し、PromQL で割るほうが安全です。
- ruler から Mimir への remote write のヘッダー `X-Scope-OrgID` は、ruler がテナント名から自動で付けます。利用者が指定しても消されます（ソースの確認のみ。`pkg/ruler/registry.go`）。共有の Loki でこの経路が動くことは、`smoke/loki.sh` で確認済みです。
- 3.7 の設定リファレンスには、ruler に評価の遅れを足す項目（`evaluation_delay` 相当）が見つかりませんでした（Mimir の ruler にはあります）。
- `max_query_series` の既定は 500 です。今回の rule は route 20 系列なので影響はありません（E1 では当たりました）。
- Mimir が他の作業で再起動されると、実行が途中で落ちます。30 秒待って再実行します（rule は `finally` で元に戻ります）。

## ソースの該当箇所（v3.7.11）

- ruler の remote write: `pkg/ruler/registry.go` の `newWALRegistry`（L55）。`remote_write.enabled` が false だと `nullRegistry`（L499）で何もしない。
- 詳細は次を参照: https://github.com/grafana/loki/blob/v3.7.11/pkg/ruler/registry.go
