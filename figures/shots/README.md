# figures/shots（F7 の 4 枚と F13 の 9 枚の撮り方）

`f07-1.png` から `f07-4.png` は、そのまま `article/figures/f07a.png` から `f07d.png` として使っています。

画面は Grafana 13.4.0（`http://127.0.0.1:13000`）です。Playwright（Chromium）で、表示領域 1800×1043 CSS px、`deviceScaleFactor: 2`（画像は 3600×2086）で撮りました。Mac で Chrome を最大化したときの見え方です（画面 1800×1169 から、メニューバーとタブ・URL の欄を引いた大きさ）。
`kiosk` は使わず、上の帯もパンくずもそのまま写しています。画面には何も描き足しておらず、切り抜きも縮小もしていません。新しい browser context に `deviceScaleFactor: 2` を渡す方法を使います（CSS の zoom では吹き出しが出ません）。
ダッシュボードのパネル名は `p99 by route`、`Requests per second`、`Error rate (5xx)` です（`config/grafana/provisioning/dashboards/shop-overview.json`）。

## データ
- 負荷: `RUN_ID=f07-b`、20 rps、120 秒。2026-12-20 06:13:26〜06:15:27 UTC（15:13〜15:15 JST）にかけました。`compose/apps.yaml` の `load` プロファイルを `DURATION=120s RATE=20 RUN_ID=f07-b` で実行しています。`slow_inventory` は 17 件でした。
- trace_id: `8200f82c2ecfc5d958e2215b0a492357`（1.49 秒、2026-12-20 15:14:58 JST 開始、`fault=slow_inventory`）。4 枚とも同じトレースです。
- inventory の `POST /reserve` の span_id: `080773af419d08d8`（Pyroscope のリンクに入った値）。吹き出しの span_id `c803fada12628b39` は order-api 側です。
- ログ: 2 行（WARN「在庫の整合性チェックに時間がかかりました」`cpu_ms=1486`、INFO「在庫の引き当てを始めます」）。
- プロファイル: `main.recomputeStockChecksum`（1.49 s）の下に `crypto/sha256.Sum256`（1.49 s）。

## 押した順（最初の画面だけ URL で開き、あとはクリック）
1. `f07-1.png` グラフの点
   - 開いた URL: `/d/shop-overview/shop-overview?orgId=1&theme=light&from=1797747060000&to=1797747420000&refresh=1h&viewPanel=panel-1`
   - 右に出た「View panel」の設定欄は、その欄の × で閉じました。ひし形の点（15:14:59、1.49 s）を押して吹き出しを固定して撮りました。
2. `f07-2.png` トレース
   - 吹き出しの「Query with Tempo (team-a)」を押すと、同じタブで Explore が開き、同じトレースが出ます。ただし、このクリックの遷移では `theme=light` が引き継がれず、暗いテーマで開きます。そのため、開いた URL の末尾に `&theme=light` を足して開き直して撮りました（画面の中身は同じ）。
   - inventory のスパン（POST /reserve、1.49s）が全体の時間をほぼ使っています。子スパンの所要時間は、スパン名の横に出ています。
3. `f07-3.png` ログ
   - 在庫（shop/inventory）のスパンの行を押して開き、スパン詳細の「Links」を押すと、メニューは「Logs for this trace」「Profiles for this span」「Open in Profiles Drilldown」「リクエスト率」でした。「Logs for this trace」を押しました。
   - Grafana が作ったクエリ: `{service_name="inventory"} | label_format log_line_contains_trace_id=`{{ contains "8200f82c2ecfc5d958e2215b0a492357" __line__  }}` | log_line_contains_trace_id="true" or trace_id="8200f82c2ecfc5d958e2215b0a492357"`
   - 時間範囲: `from=1797746998166`、`to=1797747599653`（トレース開始の約 5 分前から約 10 分後）。
4. `f07-4.png` プロファイル
   - トレースを開き直し、在庫のスパンを開いて、「Links」→「Profiles for this span」を押しました。右に Pyroscope が開きます（`{service_name="inventory"}`、Span ID `080773af419d08d8`）。
   - フレームグラフの先頭の「total」を押し、「Expand group」を選ぶと、`main.recomputeStockChecksum` から `crypto/sha256.Sum256` までが読めます。

## 落とし穴
- Pyroscope 2 は span_id をラベルに持たないため、`spanSelector` で引きます（リンクが自動で付けます）。
- 分割表示の左の Tempo の欄は、Grafana の既定の幅のままで、右側が切れます（境目は動かしていません）。
- スパンの「Links」から押した「Logs for this trace」は、そのスパンの service_name（inventory）でクエリを作ります。
- 吹き出しの「Query with Tempo」から開くと、選ばれるスパンは order-api 側です。在庫のスパンは行を押して選び直します。

## F13 の 3 枚（E13 の送り先の片方を止める実験）

`f13-1.png` から `f13-3.png` は、そのまま `article/figures/f13a.png` から `f13c.png` として使っています。撮り方は F7 と同じです（Grafana 13.4.0、表示領域 1800×1043 CSS px、`deviceScaleFactor: 2`、描き足しも切り抜きもなし）。

### データ
- `E13_SELFMON=1 bash experiments/e13-multi-vendor-otlp/failover.sh` の実行です（2026-12-21 15:55〜16:09 JST。failover の 2 回目）。Collector 自身のメトリクスを 5 秒おきに取り、Alloy を通して Mimir（team-a）に入れています。
- 3 通りを続けて流しています。時刻は順に、負荷の開始、sink-b を止めた時刻、起動し直した時刻、負荷の終わりです（JST）。
  - `default`（`queue_size` 1000）: 15:55:31、15:56:02、15:57:32、15:59:02
  - `small`（`queue_size` 5）: 16:00:16、16:00:46、16:02:17、16:03:47
  - `noqueue`（キューなし）: 16:04:58、16:05:28、16:07:00、16:08:29
- 見分けるラベルは `e13_case` です。`exporter` は `otlp_http/a`（sink-a 向け）と `otlp_http/b`（sink-b 向け）です。

### 開いた URL（3 枚とも Explore。クリックはしていません）
`/explore?schemaVersion=1&orgId=1&theme=light&panes=<JSON>` を開いて、8 秒待って撮りました。`panes` の JSON は次の形です（URL エンコードして渡します）。時間範囲は 15:55:00〜16:10:00 JST です。

```json
{"e13":{"datasource":"mimir-team-a","queries":[{"refId":"A","datasource":{"type":"prometheus","uid":"mimir-team-a"},"editorMode":"code","expr":"<クエリ>","legendFormat":"<Legend>","range":true,"instant":false,"interval":"5s"}],"range":{"from":"1797836100000","to":"1797837000000"}}}
```

| 画像 | クエリ | Legend |
| --- | --- | --- |
| `f13-1.png` | `sum by (e13_case, exporter) (rate(otelcol_exporter_sent_spans{exporter=~"otlp_http/[ab]"}[30s]))` | `{{e13_case}} {{exporter}}` |
| `f13-2.png` | `otelcol_exporter_queue_size{exporter=~"otlp_http/[ab]"}` | `{{e13_case}} {{exporter}}` |
| `f13-3.png` | `otelcol_receiver_refused_spans` | `{{e13_case}}` |

### 落とし穴
- メトリクス名に `_total` は付きません。Collector の `/metrics` の名前のまま入ります。
- `job` は `otelcol-contrib` になります。E13 の系列は `e13_case` で見分けます。
- 自分のメトリクスを送る exporter（`otlp_http/selfmon`）も `exporter` のラベルに出るので、`otlp_http/[ab]` で絞っています。
- キューなしの `noqueue` には、`otelcol_exporter_queue_size` の系列がありません。

## F13 の残りの 6 枚（Datadog と Grafana Cloud の画面）

`f13-4.png` から `f13-9.png` は、そのまま `article/figures/f13d.png` から `f13i.png` として使っています。

### 撮り方
- ふだん使いの Chrome を最大化して撮りました。表示領域は 1800×952 CSS px、2 倍表示で、画像は 3600×1904 です。ページのズームは 100% です。
- 表示領域を横 4 × 縦 2 の 8 つに分けて元の解像度で撮り、Pillow で 1 枚につないでいます。縮小も切り抜きもしていません。
- Grafana Cloud の 2 枚（`f13-5.png`、`f13-8.png`）は、データソース名に入るスタック名を灰色の四角で塗りました。ほかは何も描き足していません。
- Datadog は左のメニューが暗い既定の表示のまま、Grafana Cloud は URL に `theme=light` を付けています。
- 撮る前に、ポインターを画面の右下の隅へ動かしています。

### データ
- `bash experiments/e13-multi-vendor-otlp/run.sh` の実行です（2026-12-21）。設定ごとの区間は、a が 14:42:15〜14:46:17、b が 14:46:33〜14:50:34、c が 14:50:50〜14:54:54（JST）です。負荷をかけたのは、各区間の初めの約 2 分です。
- 時間範囲は 6 枚とも 14:40:00〜14:57:00 JST（`1797831600000`〜`1797832620000`）です。
- トレースは設定 b の `f1a135510c89f8d5b827b35bd9da8881`（16 スパン、1.05 秒、14:46:55.909 開始）です。

### 開いた URL と操作（ホスト名は省いています）

| 画像 | 画面 | URL のパスと、開いたあとの操作 |
| --- | --- | --- |
| `f13-4.png` | Datadog の Metrics Explorer | `/metric/explorer?exp_metric=http.server.request.duration&exp_scope=service%3Aorder-api&exp_agg=count&exp_row_type=metric&live=false&from_ts=1797831600000&to_ts=1797832620000`。上の案内の帯と吹き出しを閉じて、Display を Bars に変えました。 |
| `f13-5.png` | Grafana Cloud の Explore（`grafanacloud-prom`） | `/explore?schemaVersion=1&orgId=1&theme=light&panes=<JSON>`。上の案内の帯を閉じました。 |
| `f13-6.png` | Datadog のサービスの画面 | `/apm/entity/service%3Aorder-api?env=e13-c&start=1797831600000&end=1797832620000&paused=true` |
| `f13-7.png` | Datadog のトレース | `/apm/trace/f1a135510c89f8d5b827b35bd9da8881`。Waterfall のタブを押し、スパンを全部開いて、下の欄との境目を下げました。 |
| `f13-8.png` | Grafana Cloud の Explore（`grafanacloud-traces`） | `/explore?schemaVersion=1&orgId=1&theme=light&panes=<JSON>`。上の案内の帯を閉じ、クエリの行と Overview をたたんで、いちばん下まで送りました。 |
| `f13-9.png` | Datadog の Metrics Explorer | `f13-4.png` の URL に `&exp_group=env` を足したものです。Display を Bars に変えました。 |

`f13-5.png` の `panes` の JSON です（URL エンコードして渡します）。

```json
{"e13":{"datasource":"grafanacloud-prom","queries":[{"refId":"A","datasource":{"type":"prometheus","uid":"grafanacloud-prom"},"expr":"sum by (deployment_environment_name) (http_server_request_duration_seconds_count{service_name=\"order-api\"})","range":true,"instant":false,"editorMode":"code","legendFormat":"{{deployment_environment_name}}"}],"range":{"from":"1797831600000","to":"1797832620000"}}}
```

`f13-8.png` の `panes` の JSON です。

```json
{"e13":{"datasource":"grafanacloud-traces","queries":[{"refId":"A","datasource":{"type":"tempo","uid":"grafanacloud-traces"},"queryType":"traceql","query":"f1a135510c89f8d5b827b35bd9da8881"}],"range":{"from":"1797831600000","to":"1797832620000"}}}
```

### 落とし穴
- Datadog のサービスの画面で env に `e13-b` を選ぶと、リクエスト数は 4.77k と出ます。設定 b と c の合計（2,379＋2,392）と同じ数です。`e13-c` を選ぶと 2.39k で、設定 c の分だけになります。
- Datadog のトレースの画面は、タブの題名が `env:e13-a` になります。開いているのは設定 b のトレースです。
- Grafana Cloud の Explore は、表示領域の高さが 952 CSS px だと 16 スパンが入りきりません。クエリの行と Overview をたたんで下まで送ると、全部入ります。
- Datadog の Metrics Explorer は、Display が Lines のままだと、データの無い区間も前後の点が線で結ばれます。区間の切れ目が分かりにくいので Bars にしました。
