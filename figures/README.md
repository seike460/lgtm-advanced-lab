# figures（図の土台）

記事の図は 1 枚 1 ファイルの HTML です。共通の見た目は `kit/` にあります。数字は `results/*.json` と `data/*.json` から読みます。HTML に数字を書きません。

## 描き出し

```bash
bash figures/render.sh          # 全部 -> article/figures/fNN.png（1600x900）
bash figures/render.sh f01 f02  # 選んで描く
bash figures/render.sh --stop   # 配信用コンテナ lgtm-lab-figures を消す
```

- 方法: リポジトリを `python:3.13-alpine` の `http.server` で 127.0.0.1:13080 に配り（コンテナ名 `lgtm-lab-figures`、読み取り専用マウント）、ホストの Google Chrome のヘッドレスで撮ります。`--force-device-scale-factor=2` と `--virtual-time-budget` で、JSON の読み込みと描画の完了を待ちます。
- 当初案の `alpine:3.20` の busybox には httpd がありませんでした（`applet not found`）。そのため python のイメージにしました。
- fetch を使うので、`file://` ではなく HTTP で配ります。Playwright は使っていません。
- docker と Chrome に届く環境で実行します。

## 図の足し方

1. `figures/_template.html` を `figures/fNN-名前.html` にコピーします。
2. `Kit.loadFirst([...])` で JSON を読み、`Kit.frame({title, sub, foot})` で枠を作り、`Kit.hbar` などで描きます。最後に `Kit.done()` を呼びます。
3. `bash figures/render.sh fNN` で PNG を作り、必ず自分で開いて確かめます。400px に縮めても題名と主要な数字が読めるかも見ます。

## 作法

- 題名は結論の 1 文（全角 34 字まで、25px 太字）。副題は何をどの条件で測ったか。脚注は元データのファイル名とバージョン。
- 図の中の文字は 12px 以上。主要な数字は 20px 以上にします。値は主要なものだけを直接書きます。ホバーは作りません。
- 色は役割で決めます。つなぐ = 青 `--connect`、守る = 橙 `--guard`、土台 = 水色 `--platform`、中立 = 灰色 `--neutral`。良い・悪いの意味があるときだけ状態色（`--good` など）を使います。
- 棒は太さ 24px 以下、データ側の端だけ角丸 4px。線は 2px。目盛り線は実線のヘアライン。2 軸グラフ、棒の枠線、全点への数値の表示はしません。
- 地は白です（透過にしません）。外部ライブラリは使いません（`kit/vendor/` は未使用）。

## 色の検証

dataviz の `validate_palette.js` を、`--pairs all` で実行しました（青・橙・水色の 3 色。散布図なみに厳しい検査です）。

```

Palette (light, surface #ffffff, categorical): 3 slots
  [PASS] Lightness band         all 3 inside L 0.43–0.78
  [PASS] Chroma floor           all 3 >= 0.1
  [PASS] CVD separation         worst all-pairs #00b894↔#f47230 ΔE 12.6 (deutan) · tritan 10.8
  [PASS] Normal-vision floor    worst all-pairs #00b894↔#257de0 ΔE 23.0 (normal)
  [WARN] Contrast vs surface    below 3:1 — relief required (visible labels or table view): [["#f47230",2.88],["#00b894",2.54]]
```

- 橙と水色は白地で 3:1 を下回ります。逃げ道として、すべての棒と箱に値や名前を直接書いています。
- 色だけに頼らないため、F1 は矢印の太さと札の形、F2 は 0 件の札と値の直接表示を併用しています。

## F2 の形の選び方

型ごとの件数を、軸（つなぐ・守る・基盤）ごとの 3 列に分け、日本と海外の積み上げ横棒にしました。横軸は 3 列で共通です。調べ方が日本寄りなので、日本と海外の差ではなく、型ごとの件数の偏りを主役にしています。

| 案 | 評価 |
| --- | --- |
| 15 行の 1 列の横棒 | 行が細くなり、スマートフォンで読めない |
| ヒートマップ（型 × 国） | 件数の大小は見えるが、偏りが一目で伝わらない |
| 3 列の積み上げ横棒（採用） | 1 行 40px 前後で読める。列をまたいで長さを比べられる |

題名は `data/cases.json` から組み立てます。件数の上位 2 つが移行とコスト管理でなくなると、エラーで止まります。F2 は `data/cases.json` だけを読みます（仮データはありません）。

## 4 枚組の図（F7）の作り方

- Grafana の実画面（1800×1043 CSS px、2 倍）を 1 画面 = 1 枚にします。`f07a` 〜 `f07d` の HTML は、画像・枠の位置（`crop`、撮った画面の CSS px 座標）・倍率（`scale`）・文言だけを持ちます。枠、拡大、番号の丸は `f07-common.js` と `f07-common.css` が作ります。
- 画面の全体は等倍（幅 1800px、図の幅 1848px）で載せ、拡大は同じ画像から CSS で切り出します（別撮りしません）。`bash figures/render.sh f07a f07b f07c f07d` で描きます（高さは各 HTML の `figure-size`）。撮り方は `shots/README.md` です。
