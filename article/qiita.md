# LGTM スタックの exemplar、span metrics、tail sampling を手元で試してみた

この記事は [Grafana Advent Calendar 2026](https://qiita.com/advent-calendar/2026/grafana) の19日目の記事です。

株式会社Fusic の清家（@seike460）です。

LGTM スタック（Loki、Grafana、Tempo、Mimir）を手元で動かして、exemplar や span metrics、tail sampling、テナントごとの上限を試してみました。

![試した使い方は、つなぐと守るの 2 つ](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f01.png)

設定とクエリ、測った値は [seike460/lgtm-advanced-lab](https://github.com/seike460/lgtm-advanced-lab) に置いています。途中でつまずいたところも書いています。

## 構成

- Grafana 13.4.0
- Loki 3.7.11
- Tempo 3.1.2
- Mimir 3.2.7
- Pyroscope 2.5.1
- Alloy 1.23.0

実験は手元の PC 1 台で動かしていて、データも合成です。本番の性能ではないので、数字は傾向として見てください。Lambda だけは AWS の東京リージョンから Grafana Cloud に送りました。

## シグナルをつなぐ

### ログからメトリクスを作る

![LogQL の集計は、見る期間に比例して遅くなる。recording rule なら、19 分でも約 2ms で返る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f04.png)

ダッシュボードやアラートのように同じ集計を繰り返し見るものは、recording rule に移す候補だと思います。

### トレースからメトリクスを作る

![native histogram なら、系列は 6 分の 1。p99 の誤差も 1% 未満に収まる](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f05.png)

Tempo の span metrics は既定だと classic histogram です。native histogram にはテナントごとの設定で切り替えました。

### トレースの形で絞る

![属性を足して絞っても、約 4 割がはずれ。構造演算子なら、不具合のトレースだけが残る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f06.png)

エラーがどのサービスから伝わったかのように、スパンどうしの関係を見ないと絞れない不具合がありました。

### グラフの点から遅い関数まで

グラフの点（exemplar）からトレース、ログ、プロファイルと順にたどると、遅い関数の名前まで読めました。

![グラフの点が、遅いリクエストのトレースを指している](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07a.png)

![トレースを開くと、時間を使っているのは在庫サービスだと分かる](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07b.png)

![遅いスパンのログに、原因の手がかりが出ている](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07c.png)

![同じスパンのプロファイルで、遅い関数の名前が読める](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07d.png)

ここで注意したいのは、Mimir の exemplar の上限の既定が 0 だったことです。上げるまで点は保存されませんでした。保存された点も遅いリクエストを指すとは限りませんでした。「Logs for this trace」も押したスパンのサービスでログを絞るので、原因のサービスのスパンから開く必要がありました。

## 基盤を守る

### Loki のラベル

![Loki の OTLP は既定で Pod 名をラベルにする。外すとストリームは 100 分の 1](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f03.png)

外した Pod 名は structured metadata に入り、検索には使えます。ただ index では絞れないので、1 つの Pod だけを引く検索は読む量が増えました。

### 上限を超えたときの応答

![上限を超えても、11 通りのうち 3 通りは 200 が返る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f08.png)

送る側は HTTP のステータスだけを見ていると、拒否に気づけませんでした。OTLP の応答本文と、捨てた数のメトリクスも見る必要があると考えています。

### サンプリングの順序

![間引いたあとに数えると、エラー率 2% が 14% に見える](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f09.png)

tail sampling でエラーと遅いトレースを優先して残したので、残りから作ったメトリクスは偏りました。span metrics は間引く前に作るのがよさそうです。

### SLO のアラート

![短い窓を足すと、アラートは復旧の 12 秒後に解除される。長い窓だけだと、92 秒残る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f10.png)

Mimir の ruler は既定で評価を 1 分遅らせるので、発火も 1 分遅れます。この遅れはテナントごとの `ruler_evaluation_delay_duration` で変えられます。

## Lambda から送る

![decouple なら、呼び出し側の待ち時間は増えない。ただしトレースは、10 回中 7 回が次に呼ぶまで届かなかった](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f11.png)

コレクターの decouple プロセッサーは応答を返したあとにテレメトリを送ります。トレースをすぐに見たい関数では、同期で送る構成がよさそうです。

## まとめ

![設定だけで試せたものが 3 つ。データの流れを変えたものが 3 つ](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f12.png)

exemplar の上限のように、既定値が結果に影響する設定がいくつもあることがわかりました。Lambda 以外は `make up` で同じ環境が立ち上がるので、興味のある方は手元で試してみてください。
