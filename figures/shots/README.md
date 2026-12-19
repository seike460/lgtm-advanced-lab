# figures/shots（図 F7 の元画像の撮り方）

画面は Grafana 13.4.0（`http://127.0.0.1:13000`）です。Playwright（Chromium）で、表示領域 1800×1043 CSS px、`deviceScaleFactor: 2`（画像は 3600×2086）で撮りました。Mac で Chrome を最大化したときの見え方です（画面 1800×1169 から、メニューバーとタブ・URL の欄を引いた大きさ）。
`kiosk` は使わず、上の帯もパンくずもそのまま写しています。画面の中身は隠したり書き換えたりしていません。新しい browser context に `deviceScaleFactor: 2` を渡す方法を使います（CSS の zoom では吹き出しが出ません）。

## データ
- 負荷: 前回の `RUN_ID=f07-a`（20 rps、120 秒）のデータが残っていたので、そのまま使いました。
- trace_id: `2fba8ac17b09d8fba0de5062b0bfa244`（1.48 秒、2026-12-20 00:18:45 JST 開始、`fault=slow_inventory`）。4 枚とも同じトレースです。
- inventory の `POST /reserve` の span_id: `4266abfea0b79d05`。

## 押した順（最初の画面だけ URL で開き、あとはクリック）
1. `f07-1.png` グラフの点
   - 開いた URL: `/d/shop-overview/shop-overview?orgId=1&theme=light&from=1797693400000&to=1797693700000&refresh=1h&viewPanel=panel-1`
   - 右に出た「View panel」の設定欄は、その欄の × で閉じました。ひし形の点（00:18:47、1.48 s）を押して吹き出しを固定して撮りました。
   - 枠（CSS px）: x 790、y 328、幅 330、高さ 362。拡大は 2.5 倍。
2. `f07-2.png` トレース
   - 吹き出しの「Query with Tempo (team-a)」を押すと、同じタブで Explore が開き、同じトレースが出ます。ただし、このクリックの遷移では `theme=light` が引き継がれず、暗いテーマで開きます。そのため、開いた URL の末尾に `&theme=light` を足して開き直して撮りました（画面の中身は同じ）。
   - 子スパン（pool.acquire 16.08µs、BEGIN、SELECT、UPDATE、COMMIT など）の所要時間が、スパン名の横に出ています。
   - 枠: x 505、y 475、幅 780、高さ 230。拡大は 2.3 倍。
3. `f07-3.png` ログ
   - 在庫（shop/inventory）のスパンの行を押して開き、スパン詳細の「Links」を押すと、メニューは「Logs for this trace」「Profiles for this span」「Open in Profiles Drilldown」「リクエスト率」でした。「Logs for this span」という名前はありません。「Links」の「Logs for this trace」を押しました。
   - Grafana が作ったクエリ: `{service_name="inventory"} | label_format log_line_contains_trace_id=`{{ contains "2fba8ac17b09d8fba0de5062b0bfa244" __line__  }}` | log_line_contains_trace_id="true" or trace_id="2fba8ac17b09d8fba0de5062b0bfa244"`
   - 時間範囲: `from=1797693225597`、`to=1797693827076`（トレース開始の約 5 分前から約 10 分後）。
   - 結果は 2 行（WARN「在庫の整合性チェックに時間がかかりました」`cpu_ms=1477`、INFO「在庫の引き当てを始めます」）。スクロールなしで見えます。
   - 枠: x 1300、y 705、幅 445、高さ 170（ログの 2 行だけ）。拡大は 3.8 倍。
4. `f07-4.png` プロファイル
   - 同じスパンの「Links」→「Profiles for this span」。右に Pyroscope が開きました（`{service_name="inventory"}`、Span ID `4266abfea0b79d05`）。
   - 先頭の「(11) total」を押し、「Expand group」を選ぶと、`main.recomputeStockChecksum`（1.50 s）が読めます。
   - 枠: x 1082、y 415、幅 692、高さ 250（total から crypto/sha256.Sum256 まで）。拡大は 2.5 倍。

## 落とし穴
- Pyroscope 2 は span_id をラベルに持たないため、`spanSelector` で引きます（リンクが自動で付けます）。
- 分割表示の左の Tempo の欄は、Grafana の既定の幅のままで、右側が切れます（境目は動かしていません）。
- スパンの「Links」から押した「Logs for this trace」は、そのスパンの service_name（inventory）でクエリを作ります。
