# E5: TraceQL の構造演算子で原因を絞る

属性だけの検索は、関係のないトレースまで拾います。
構造演算子（`>>` `>` `~` など）で親子と兄弟の関係を指定すると、原因のトレースだけに絞れます。
この実験は、その差を適合率と再現率で測ります。

- 実行: リポジトリ直下で `bash experiments/e05-structural/run.sh`（約 7 分）
- 結果: `results/e05.json`
- 対象: Tempo 3.1.2（monolithic）、テナント `e05-struct`、ブロック形式 vParquet5
- 必要なもの: python3（標準ライブラリだけ）。Tempo が動いていること（`bash smoke/tempo.sh` が通る状態）
- 127.0.0.1 の Tempo に届く環境で実行します

## 何をしているか

1. 筋書き 3 つと「紛らわしいトレース」を合わせて 3,100 本（約 4.7 万スパン）を作ります。乱数の種は固定（460）です。
2. OTLP（HTTP、JSON）で `127.0.0.1:13318` に直接送ります。時刻は現在です。
3. 実行ごとの `lab.run_id` をリソース属性に付け、検索を絞ります。
4. 各トレースの正解（筋書きと種類）を `out/truth.json` に残します（`.gitignore` 済み）。
5. 筋書きごとに、属性だけの検索と構造演算子の検索を書き、見つかったトレースの集合を正解と比べます。
6. 同じ検索を 7 回ずつ測って、応答時間の中央値・最小・最大を残します。検索の `limit` は 5000 で、全トレースより大きくしています。

## 筋書きと、スパンの木

不具合のトレースと、紛らわしいが不具合ではないトレースを混ぜています。`(err)` はステータスがエラーのスパンです。

### A「N+1」

```text
A1 不具合（150 本）            A2 一括取り込み（200 本、正常）
GET /orders/{id} [server]      POST /bulk-import [server]
 ├ SELECT order_items [db] x20〜40   └ INSERT orders [db] x50〜80
 └ ...

A2b バッチ（150 本、正常）      A3 BFF が 2 つの API を並べて呼ぶ（100 本、正常）
sync-orders [internal]         GET /dashboard [server, bff]
 └ GET [client] x30             ├ GET [client] > GET /orders/{id} [server] > SELECT [db] x1〜3
    └ SELECT orders [db] x1     └ POST [client] > POST /bulk-import [server] > INSERT [db] x40〜60
```

### B「エラーの伝わり方」

```text
B1 不具合（200 本）                  B2 代わりの処理で成功（150 本）
POST /orders [server] (err)          POST /orders [server]
 └ reserve-stock [internal] (err)     ├ reserve-stock [internal]
    └ GET /stock [client] (err)       │  ├ GET /stock [client] (err) > GET /stock [inventory server] (err) > SELECT [db] (err)
       └ GET /stock [inventory] (err) │  └ use-cached-stock [internal]
          └ SELECT stock [db] (err)   └ POST /payments [client] > ...（成功）

B3 入力不正（150 本）                B4 決済の障害（150 本）
POST /orders [server] (err)          POST /orders [server] (err)
 └ validate-request (err)             ├ reserve-stock [internal]（B2 と同じ。inventory のエラーは握りつぶされる）
   （inventory は呼ばれない）          └ POST /payments [client] (err) > POST /payments [payment server] (err)
```

### C「リトライの連発」

```text
C1 不具合（150 本）                         C2 並列呼び出し（150 本、全部成功）
POST /checkout [server]                     charge-payment [internal]
 └ charge-payment [internal]                 ├ POST /charge [client] > ... 成功
    ├ POST /charge [client] (err) x(n-1)     └ ...（3〜6 本が重なる）
    └ POST /charge [client]（最後は成功）  
   n = 3〜5                                 C3 別々の親（100 本、再試行ではない）
                                            POST /checkout [server] (err)
C4 2 回で成功（100 本、3 回未満）            ├ charge-item (err) > POST /charge [client] (err)
 └ POST /charge (err) と POST /charge        ├ charge-item (err) > POST /charge [client] (err)
                                            └ charge-item        > POST /charge [client]
```

このほかに、1 割が自身の DB エラーで失敗する `GET /products`（400 本、`N0`）と、各筋書きの正常なトレース（A0 400、B0 250、C0 300 本）を混ぜています。

## クエリ

`<RUN_ID>` は実行ごとの値（`resource.lab.run_id`）です。読みやすいように、各スパンセットの `resource.lab.run_id = "<RUN_ID>" &&` は省いて書きます。実際の文字列は `results/e05.json` の `measurements.queries[].traceql` にあります。

| ID | 筋書き | 種類 | TraceQL（`<RUN_ID>` の条件は省略） |
| --- | --- | --- | --- |
| `a_naive` | A | 素直 | `{ service = "order-api" && span.db.system = "postgresql" } \| count() > 15` |
| `a_attr` | A | 属性だけの最良 | `({ span.http.route = "/orders/{id}" } && { span.db.system = "postgresql" }) \| count() > 15` |
| `a_childcount` | A | 組み込み属性 | `{ span.http.route = "/orders/{id}" && span:childCount > 15 }` |
| `a_struct` | A | 構造 | `{ kind = server && span.http.route = "/orders/{id}" } > { span.db.system = "postgresql" } \| count() > 15` |
| `b_naive` | B | 素直 | `{ service = "order-api" && status = error }` |
| `b_attr` | B | 属性だけの最良 | `{ order-api の POST /orders のサーバー && status = error } && { inventory のサーバー && status = error }` |
| `b_desc` | B | 構造 | `{ 上と同じ左 } >> { inventory のサーバー && status = error }` |
| `b_chain` | B | 構造 | `{ order-api の POST /orders のサーバー && status = error } > { status = error } > { kind = client && status = error } > { inventory のサーバー && status = error }` |
| `b_neg_a` | B | 否定 | `{ order-api のサーバー && status = error } !>> { inventory のサーバー && status = error }` |
| `b_neg_b` | B | 否定 | `{ inventory のサーバー && status = error } !<< { order-api のサーバー && status = error }` |
| `b_pos_ok` | B | 構造 | `{ order-api の POST /orders のサーバー && status != error } >> { inventory のサーバー && status = error }` |
| `b_union` | B | 和集合 | `{ order-api のサーバー && status = error } &>> { status = error }` |
| `c_naive` | C | 素直 | `{ kind = client && name = "POST /charge" } \| count() > 2` |
| `c_attr` | C | 属性だけの最良 | `{ kind = client && name = "POST /charge" && status = error } \| count() >= 2` |
| `c_struct` | C | 構造 | `{ POST /charge の client && status = error } ~ { POST /charge の client && status = error }` |
| `c_struct_last` | C | 構造 | `{ 上のエラー } ~ { 上のエラー } ~ { POST /charge の client && status != error }` |
| `c_union` | C | 和集合 | `{ POST /charge の client && status = error } &~ { POST /charge の client }` |

使った演算子と、それぞれが選ぶもの（Tempo の公式ドキュメントの定義。結果に残るのは右側の条件に合うスパンです）:

| 演算子 | 選ぶもの |
| --- | --- |
| `>>` | 左に合うスパンの子孫である、右に合うスパン |
| `>` | 左に合うスパンの直接の子である、右に合うスパン。`{a} > {b} > {c}` と連結できる |
| `~` | 左に合うスパンの兄弟（同じ親）である、右に合うスパン |
| `!>>` `!<<` | 否定。左と関係を持たない、右に合うスパン（公式は実験的で、誤検出があり得ると書いています） |
| `&>>` `&~` | 和集合。関係にある左右のスパンを両方返す |

残りの 8 種類（`<<` `<` `&>` `&<` `&<<` `!>` `!<` `!~`）は、この実験では使っていません。

## 結果

3,100 本のうち、正解は A1 が 150 本、B1 が 200 本、C1 が 150 本です。再現率はすべて 1.0 でした。
応答時間は、ほかの実験を止めて 1 本ずつ流した環境で測った、7 回の中央値です（最小〜最大は JSON にあります）。

| 筋書き | 検索 | 件数 | 適合率 | F1 | 誤って拾ったもの | 中央値 |
| --- | --- | ---: | ---: | ---: | --- | ---: |
| A | `a_naive` | 600 | 0.25 | 0.40 | A2 200、A2b 150、A3 100 | 123 ms |
| A | `a_attr` | 250 | 0.60 | 0.75 | A3 100 | 61 ms |
| A | `a_childcount` | 150 | 1.00 | 1.00 | なし | 20 ms |
| A | `a_struct`（`>`） | 150 | 1.00 | 1.00 | なし | 59 ms |
| B | `b_naive` | 1,032 | 0.19 | 0.32 | B2 150、B3 150、B4 150、C1 150、C3 100、C4 100、N0 32 | 133 ms |
| B | `b_attr` | 350 | 0.57 | 0.73 | B4 150 | 66 ms |
| B | `b_desc`（`>>`） | 350 | 0.57 | 0.73 | B4 150 | 47 ms |
| B | `b_chain`（`>` の連結） | 200 | 1.00 | 1.00 | なし | 46 ms |
| C | `c_naive` | 400 | 0.38 | 0.55 | C2 150、C3 100 | 64 ms |
| C | `c_attr` | 250 | 0.60 | 0.75 | C3 100 | 49 ms |
| C | `c_struct`（`~`） | 150 | 1.00 | 1.00 | なし | 41 ms |
| C | `c_struct_last`（`~` の連結） | 150 | 1.00 | 1.00 | なし | 38 ms |

否定と和集合（正解の集合が筋書きごとに違います）:

| 検索 | 問い | 結果 |
| --- | --- | --- |
| `b_neg_a`（`!>>`） | inventory がエラーだったが、order-api は成功した（B2 の 150 本） | 適合率 1.0、再現率 1.0 |
| `b_pos_ok`（`>>`、否定なし） | 同じ問い | 適合率 1.0、再現率 1.0。否定を使わなくても書ける |
| `b_neg_b`（`!<<`） | inventory とは無関係に order-api が失敗した（B3 の 150 本） | 適合率 1.0、再現率 1.0 |
| `b_union`（`&>>`） | 失敗した order-api と、その子孫のエラーをまとめて返す | B1 は 1 本あたり 5 スパン（失敗の経路全体）。ただしトレース集合は B3、B4 も含み、適合率 0.40 |
| `c_union`（`&~`） | 兄弟のエラーと、その兄弟をまとめて返す | C1 は 1 本あたり 3〜5 スパン。トレース集合は C4 も含み、適合率 0.60 |

## 結果の読み方

- 素直な検索は、再現率は 1.0 でも適合率が 0.19〜0.38 です。紛らわしいトレースを区別できません。
- 構造演算子は、適合率を 1.0 に上げました。ただし、効き方は筋書きごとに違います。
  - A: 親子を見ない「ルートを指定した属性検索」（`a_attr`）は、BFF の A3 を拾います。`>`（直接の子）で A3 を外せます。
  - A: ところが、組み込み属性 `span:childCount`（直接の子の数）でも同じ 1.0 が出ました。この問いでは、構造演算子でなくても足ります。`childCount` は、DB の子だけを数えたいときには使えません。
  - B: 属性の共起（`b_attr`）と `>>` は同じ結果（B4 を拾う）でした。`>>` は「子孫のどこかにエラーがある」までしか言えません。`>` を連結して、エラーが途切れず親から子へ 4 段つながっている形を指定すると、B4（inventory のエラーは握りつぶされ、別の原因で失敗）を外せます。
  - C: 属性だけ（`c_attr`）は、別々の親の下で起きた失敗（C3）を拾います。`~`（兄弟）で「同じ親の下」を指定すると外せます。
- 否定演算子は、動きました。ただし、書き方に注意が要ります。
  - `!>>` は「左と関係を持たない右」を返します。`b_neg_a` で、左の `{エラーの order-api}` が空の B2 の inventory エラーを返しました（ソース上は、左に合うスパンが無ければ右をそのまま返す実装です）。
  - 「成功した order-api の子孫」と肯定形で書く `b_pos_ok` も同じ結果です。肯定形で書けるなら、そのほうが意図が読めます。
  - `!<<` の `b_neg_b` は「inventory のエラーの祖先ではない order-api のエラー」です。B3（入力不正）を返します。B4（決済の障害）は返しません。inventory のエラーが子孫にあると、原因が別でも祖先になるからです。「祖先ではない」は「原因ではない」と同じではありません。
- 和集合は、絞り込みではなく「何が巻き込まれたか」を見る道具です。`&>>` は、失敗した order-api と、その下のエラーのスパンをまとめて返します。トレースの集合は絞れません。
- 送信直後（live-store だけを引く、`start`/`end` なし）と、範囲つき（`start`/`end` あり）で、17 本すべてのクエリの結果が一致しました。

## backend に書き出されたあとの確認

今回の実行では、この確認を測っていません（`measurements.backend_check` は「未確認」です）。
送信から時間がたったあとに同じクエリを再実行する確認は、`bash experiments/e05-structural/run.sh verify-backend` で行えます。

次の表は、別の実行（同じ作りのデータ）で `verify-backend` を行ったときの観察です。今回の結果ではありません。

| 送信からの経過 | `start`/`end` なしの検索（直近の live-store だけ）で見えるトレース | `start`/`end` つきの検索 17 本 | テナントの backend ブロック数 |
| --- | --- | --- | --- |
| 数秒後（本編の測定） | 3,100 | 基準 | （未確認） |
| 16.8 分後 | 0 | 17 本すべて、送信直後と同じ集合 | 12 |
| 37.9 分後 | 0 | 17 本すべて、送信直後と同じ集合 | 12 |

- 16.8 分後は、検索範囲が `query_backend_after`（15 分）より古くなっています。したがって、このときの結果は backend から返っています。送信直後と同じ集合でした。構造演算子の結果は、live-store と backend で変わりませんでした。
- `start`/`end` なしの検索は、直近の live-store だけを引くため、16.8 分後は 0 件になりました。古いトレースを検索するときは、`start` と `end` を必ず付けます。
- ブロック数 12 は、そのテナントの全実行（その実行と、作り込み中の試行）の合計です。1 回の実行の分だけを数えたものではありません。
- 15 分より前と後の「境目をまたぐ範囲」（15〜30 分）で、両方から引いたときの重複の扱いは、この実験では確かめていません。

## 落とし穴

- **traceID の先頭の 0 が省かれます。** 検索の結果の `traceID` は、先頭の 0 を落とすことがあります（16 本に 1 本）。正解と突き合わせるときは、32 桁にそろえます。そろえずに比べると、再現率が 0.95 前後に見えます。
- **`childCount` は単独では書けません。** `span:childCount` と書きます（`childCount > 15` は構文エラーでした）。
- **スパンセットの `&&` のあとに集計を付けるときは、括弧が要ります。** `({a} && {b}) | count() > 15` と書きます。
- **構造演算子の結果は右側のスパンです。** `{a} > {b} | count() > 15` の `count()` は、トレース全体で右に合ったスパンの数です。親ごとの数ではありません。親ごとに数えたいときは `span:childCount` を使います。
- **`limit` の既定は 20、`spss`（1 つのスパンセットで返すスパン数）の既定は 3 です。** 件数を数えるときは `limit` を大きくします。この実験は 5000 にしました。`query_frontend.search.max_result_limit` の既定は 262144 です。
- **`start` と `end` を付けると backend も引きます。** 付けないと live-store だけです（公式ドキュメント）。ただし `query_backend_after`（既定 15 分）より新しい範囲は live-store だけで、古い範囲は backend だけです。
- **過去の時刻を散らして送ると、見えるトレースが減りました。（原因は特定できていません）** 初期の試行で、スパンの時刻を送信の 5 分前から 4 分間に散らしたところ、時間がたつにつれ、検索で見えるトレースが 3,100 本から 1,000 本台まで減りました。見えている最古のトレースの年齢は、約 320 秒で変わりませんでした。取得 API（`/api/v2/traces/<id>`）では全スパンが取れていました。時刻を送信の 20 秒前から 15 秒の間にすると、7 分間、3,100 本が見え続けました。この実験は後者です。実運用の「古い時刻のスパンを遅れて送る」使い方では、検索から漏れる可能性があります。
- **OTLP JSON の整数は文字列で送ります。** `intValue` は `"200"` のように文字列にしました（int64 の JSON 表現）。
- **値が 0 のスパン（親が見つからないなど）は、構造演算子で常に不一致になります。** ブロックには、書き込み時に計算した nested set（`NestedSetLeft`、`NestedSetRight`、`ParentID`）が入っています。親のスパンが欠けた（途中で落ちた）トレースは、構造演算子で拾えません。ソースを読んで確かめた内容で、この実験の中では再現していません。
- **否定演算子は公式に実験的です。** 誤検出があり得ると書かれています。この実験の範囲では、正解と一致しました。

## この結果の限界

- データは自作です。筋書きは実際の障害に近づけましたが、実運用のトレースはもっと崩れています。適合率 1.0 は「この作りのデータで 1.0」という意味です。
- 紛らわしいトレースの種類は、構造演算子が効くよう選びました。A3、B4、C3 がその例です。効かない種類（A2、A2b、B2、B3、C2、C4）は、属性だけの最良の検索でも外せました。
- 応答時間は 3,100 本のデータに対する値です。件数が桁違いに増える運用では、別の測定が要ります。時間は 1 回の実行の中央値なので、目安として読んでください。

## ソースの該当箇所（grafana/tempo v3.1.2）

`B` は `https://github.com/grafana/tempo/blob/v3.1.2` です。

- 演算子の字句: [B/pkg/traceql/lexer.go#L53-L64](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/lexer.go#L53-L64)（`childCount` は同ファイル L66）
- 演算子の種類（17 種類）: [B/pkg/traceql/enum_operators.go#L26-L42](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/enum_operators.go#L26-L42)
- 評価（フラグで 17 種類を 3 つの関数に集約）: [B/pkg/traceql/ast_execute.go#L100-L150](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/ast_execute.go#L100-L150)
- 子孫（`DescendantOf`）: [B/tempodb/encoding/vparquet5/block_traceql.go#L316-L388](https://github.com/grafana/tempo/blob/v3.1.2/tempodb/encoding/vparquet5/block_traceql.go#L316-L388)。値が 0 は不一致（L335-L342 付近）、`falseForAll`（否定）の返し方は L373-L374
- 兄弟（`SiblingOf`）: [B/tempodb/encoding/vparquet5/block_traceql.go#L468-L534](https://github.com/grafana/tempo/blob/v3.1.2/tempodb/encoding/vparquet5/block_traceql.go#L468-L534)
- 子（`ChildOf`）: [B/tempodb/encoding/vparquet5/block_traceql.go#L536-L600](https://github.com/grafana/tempo/blob/v3.1.2/tempodb/encoding/vparquet5/block_traceql.go#L536-L600)
- nested set の計算: [B/tempodb/encoding/vparquet5/nested_set_model.go#L24-L28](https://github.com/grafana/tempo/blob/v3.1.2/tempodb/encoding/vparquet5/nested_set_model.go#L24-L28)
- 列（`ParentID` `NestedSetLeft` `NestedSetRight` `ChildCount`）: [B/tempodb/encoding/vparquet5/schema.go#L208-L211](https://github.com/grafana/tempo/blob/v3.1.2/tempodb/encoding/vparquet5/schema.go#L208-L211)
- `span:childCount` の名前: [B/pkg/traceql/enum_attributes.go#L172-L173](https://github.com/grafana/tempo/blob/v3.1.2/pkg/traceql/enum_attributes.go#L172-L173)

## 参照したドキュメント（v3.1.x）

- 構造演算子: <https://grafana.com/docs/tempo/v3.1.x/traceql/construct-traceql-queries/>
- 検索 API（`limit` `spss` `start` `end`）: <https://grafana.com/docs/tempo/v3.1.x/api_docs/>
- 設定（`query_backend_after`、`complete_block_timeout`、`max_result_limit`）: <https://grafana.com/docs/tempo/v3.1.x/configuration/>

## ファイル

- `run.sh`: 入口。`run.sh verify-backend` は、送信から時間がたったあとの確認だけを行い、`results/e05.json` に追記します。
- `e05.py`: データの生成、送信、検索、評価、結果の書き出し。
- `out/`（`.gitignore`）: `truth.json`（トレースごとの正解）、`state.json`（検索の範囲と結果の集合）。
