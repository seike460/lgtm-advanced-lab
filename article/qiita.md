# LGTM の高度な使い方は「つなぐ」と「守る」。公開事例 43 件と実験 11 本で確かめた

この記事は [Grafana Advent Calendar 2026](https://qiita.com/advent-calendar/2026/grafana) の 19 日目です。

LGTM（Loki、Grafana、Tempo、Mimir）の高度な使い方を、公開事例 43 件と実験 11 本で調べました。高度な使い方はシグナルを「つなぐ」ものと、基盤を「守る」ものに分かれます。

![LGTM の高度な使い方は、つなぐと守るの 2 つ](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f01.png)

設定、クエリ、測定値と、踏んだ落とし穴 61 件は [seike460/lgtm-advanced-lab](https://github.com/seike460/lgtm-advanced-lab) に置きました。`make up` で同じ環境が立ち上がります。

## 公開事例

日本 27 件、海外 16 件の利用例を読みました。日本の事例では Lambda からの送信、本番での exemplar、Tempo の span metrics が見つかりませんでした。この 3 つは実際に動かして確かめました。

![利用例 43 件の中心は移行と費用。「つなぐ」話は 8 件だけ](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f02.png)

## つなぐ

### ログからメトリクスを作る

![LogQL の集計は、見る期間に比例して遅くなる。recording rule なら、19 分でも約 2ms で返る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f04.png)

同じ集計を繰り返し見るダッシュボードとアラートが、recording rule に移す候補です。

### トレースからメトリクスを作る

![native histogram なら、系列は 6 分の 1。p99 の誤差も 1% 未満に収まる](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f05.png)

Tempo の span metrics の既定は classic histogram です。native histogram にはテナントごとの設定で切り替えます。

### トレースの形で絞る

![属性を足して絞っても、約 4 割がはずれ。構造演算子なら、不具合のトレースだけが残る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f06.png)

属性では書けないのは、エラーがどのサービスから伝わったかのような、スパンどうしの関係で決まる不具合です。

### グラフの点から遅い関数まで

グラフの点（exemplar）からトレース、ログ、プロファイルへ進むと、遅い関数の名前まで読めます。

![グラフの点が、遅いリクエストのトレースを指している](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07a.png)

![トレースを開くと、時間を使っているのは在庫サービスだと分かる](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07b.png)

![遅いスパンのログに、原因の手がかりが出ている](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07c.png)

![同じスパンのプロファイルで、遅い関数の名前が読める](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f07d.png)

Mimir の exemplar の上限は既定が 0 で、上げるまで点は保存されません。「Logs for this trace」は押したスパンのサービスでログを絞るので、原因のサービスのスパンから開きます。

## 守る

### Loki のラベル

![Loki の OTLP は既定で Pod 名をラベルにする。外すとストリームは 100 分の 1](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f03.png)

外した Pod 名は structured metadata に入り、検索には使えます。ただし index では絞れないので、1 つの Pod だけを引く検索は読む量が増えました。

### 上限を超えたときの応答

![上限を超えても、11 通りのうち 3 通りは 200 が返る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f08.png)

送る側は HTTP のステータスだけでは拒否に気づけません。OTLP の応答本文と、捨てた数のメトリクスを監視します。

### サンプリングの順序

![間引いたあとに数えると、エラー率 2% が 14% に見える](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f09.png)

tail sampling でエラーと遅いトレースを優先して残したので、残りから作ったメトリクスは偏りました。span metrics は間引く前に作ります。

### SLO のアラート

![短い窓を足すと、アラートは復旧の 12 秒後に解除される。長い窓だけだと、92 秒残る](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f10.png)

Mimir の ruler は既定で評価を 1 分遅らせるので、発火も 1 分遅れます。この遅れはテナントごとの `ruler_evaluation_delay_duration` で変えられます。

## Lambda から送る

![decouple なら、呼び出し側の待ち時間は増えない。ただしトレースは、10 回中 7 回が次に呼ぶまで届かなかった](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f11.png)

コレクターの decouple プロセッサーは応答を返したあとにテレメトリを送ります。トレースをすぐに見たい関数には同期で送る構成を選びます。

## 入れる順番

![最初に入れるのは、設定だけで済む 3 つ。次の 3 つは、データの流れを変える](https://raw.githubusercontent.com/seike460/lgtm-advanced-lab/main/article/figures/f12.png)

## 測定の条件

実験は手元の PC 1 台で動かしました。各部品は 1 つずつで、データは合成です。Lambda だけは AWS の東京リージョンから Grafana Cloud へ送りました。数字は傾向を見るためのもので、本番の性能値ではありません。

バージョンは Grafana 13.4.0、Loki 3.7.11、Tempo 3.1.2、Mimir 3.2.7、Pyroscope 2.5.1、Alloy 1.23.0 です。
