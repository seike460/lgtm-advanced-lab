# figures/shots（F7 の 4 枚の撮り方）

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
