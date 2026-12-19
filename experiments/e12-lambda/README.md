# E12: 実機の AWS Lambda から OTLP で送る

Lambda から OTLP で送るとき、構成によってコールドスタートと届き方がどう変わるかを測ります。
同じハンドラーを 4 つの構成で動かし、REPORT 行の数字と、テレメトリの届き方を比べます。
日本の公開事例では、Lambda から Grafana 系へ送る本番事例が見つかりませんでした。そのため、実機で確かめました。

## 構成図

```
V0 計装なし
  [Lambda: handler]

V1 SDK から直接送る
  [Lambda: handler + OTel Python layer] --OTLP/HTTP(同期 flush)--> [Grafana Cloud / OTLP gateway]

V2 コレクターのレイヤーを通す
  [Lambda: handler + OTel Python layer] --localhost:4318--> [Collector extension] --OTLP/HTTP(同期)--> [Grafana Cloud]

V3 V2 に batch + decouple を足す
  [Lambda: handler + OTel Python layer] --localhost:4318--> [Collector extension: batch -> decouple] ...応答のあと非同期...> [Grafana Cloud]
```

| 構成 | レイヤー | 送り方 |
| --- | --- | --- |
| V0 | なし | 送らない |
| V1 | Python 自動計装 | SDK が、ハンドラーの終わりに同期で flush する |
| V2 | Python 自動計装 + コレクター | コレクターは batch なし・sending_queue なし。送信が終わるまで応答が戻らない |
| V3 | 同上 | batch → decouple。送信は応答のあとに行う |

共通条件は、Python 3.13、arm64、メモリ 512MB、ap-northeast-1 です。
ハンドラー（`handler.py`）は、30 万回のループ計算のあと、STS GetCallerIdentity を 1 回呼びます。
1 回の呼び出しで出るスパンは 2 つです（Lambda の server span と、STS の client span）。

## 使うもの（公式資料で確かめた値）

- レイヤーの配布元: https://github.com/open-telemetry/opentelemetry-lambda
- コレクター: `layer-collector/0.25.0`（2026-12-10。コレクター v0.167.0）
  - `arn:aws:lambda:ap-northeast-1:184161586896:layer:opentelemetry-collector-arm64-0_25_0:1`
- Python 自動計装: `layer-python/0.23.0`（2026-12-07。SDK 1.46.1）
  - `arn:aws:lambda:ap-northeast-1:184161586896:layer:opentelemetry-python-0_23_0:1`
  - 関数の環境変数に `AWS_LAMBDA_EXEC_WRAPPER=/opt/otel-instrument` を置いて有効にします。
- 上の 2 つは、`aws lambda get-layer-version-by-arn` で ap-northeast-1 に存在することを確かめました（コレクターは arm64 のみ、Python は両方）。
- コレクターの部品: https://github.com/open-telemetry/opentelemetry-lambda/blob/layer-collector/0.25.0/collector/lambdacomponents/default.go
  - exporter は debug・otlp・otlphttp・prometheusremotewrite、extension は basicauth・sigv4auth、processor に batch・decouple などが入っています。

## 設定の要点

- コレクターの設定は、S3 にも zip にも置かず、環境変数で渡します。
  `OPENTELEMETRY_COLLECTOR_CONFIG_URI=env:OTEL_COLLECTOR_CONFIG` とし、YAML 本文を `OTEL_COLLECTOR_CONFIG` に入れます（envprovider）。
  Lambda の環境変数は合計 4KB までです。この設定は約 0.7KB です。
- 設定の本文は `collector/v{2,3}-{debug,gc}.yaml` にあります。`deploy.sh` が CloudFormation のパラメーターとして渡します。
- Grafana Cloud への認証は Basic です。ユーザーがインスタンス ID、パスワードがトークンです。
  - V1（SDK 直送）: `OTEL_EXPORTER_OTLP_HEADERS=Authorization=Basic%20<base64(id:token)>`。テンプレートの `Fn::Base64` で作ります。
  - V2・V3: コレクターの `basicauth` extension に `${env:GC_OTLP_INSTANCE_ID}` と `${env:GC_OTLP_TOKEN}` を渡します。
- decouple processor は processors の最後に置きます。
  batch を使うと、レイヤーが decouple を自動で足します。そのため、V2 に batch を書くと V3 と同じになります。V2 には batch を書きません。
  [decouple プロセッサーの README（layer-collector/0.25.0）](https://github.com/open-telemetry/opentelemetry-lambda/blob/layer-collector/0.25.0/collector/processor/decoupleprocessor/README.md)
- otlphttp exporter の `sending_queue` は初期値で有効（非同期）です。V2 を「同期」にするため、V2・V3 とも `enabled: false` にしています。
- 計装の設定は、トレースだけにしています（`OTEL_METRICS_EXPORTER=none`、`OTEL_LOGS_EXPORTER=none`）。
- トークンは CloudFormation の `NoEcho` パラメーターで渡し、一時ファイル（0600）経由にしています。コマンドラインに出しません。
  ただし関数の環境変数には平文で入ります。検証用の使い捨て環境だから許しています。本番では Secrets Manager を使います。
- Telemetry API receiver（`telemetryapi`）はコレクターのレイヤーに入っています。
  関数のログやプラットフォームのイベントを OTLP に流せます。今回は構成を比べやすくするため、使っていません。

## 手順

必要なもの: AWS CLI、jq、python3。AWS は `default` プロファイル、ap-northeast-1 だけを使います。

```bash
# リポジトリ直下から。デプロイ → 測定 → 削除まで通す（失敗しても削除する）
bash experiments/e12-lambda/run.sh
# 残したいとき
KEEP=1 bash experiments/e12-lambda/run.sh
# 手で消すとき
bash experiments/e12-lambda/teardown.sh
```

作るものは、CloudFormation スタック `lgtm-lab-e12` の中の Lambda 関数 4 個、IAM ロール 1 個、ロググループ 4 個だけです。
S3、API Gateway、VPC は作りません。関数の公開 URL もありません。

### Grafana Cloud の情報の用意

1. Grafana Cloud の無料枠でスタックを作ります。
2. 「Connections → OpenTelemetry」で、OTLP の endpoint、Instance ID、トークン（`traces:write` 権限）を作ります。
3. Grafana にサービスアカウントのトークン（読み取り）を作ります。Tempo への検索に使います。
4. 次のファイルに書きます（値は、リポジトリにも画面にも出さないでください）。

```bash
# ~/.config/lgtm-advanced-lab/grafana-cloud.conf  (chmod 600)
GC_OTLP_ENDPOINT=   # 例: https://otlp-gateway-<region>.grafana.net/otlp
GC_OTLP_INSTANCE_ID=
GC_OTLP_TOKEN=
GC_GRAFANA_URL=     # 例: https://<stack>.grafana.net
GC_GRAFANA_TOKEN=
```

OTLP の 3 つが揃うと `params.backend` が `grafana-cloud` になります。
`GC_GRAFANA_*` も揃うと、Tempo に届いたトレース数と、検索できるまでの秒数も測ります。

## 測り方

`bash experiments/e12-lambda/run.sh` が、デプロイ → 測定 → 削除まで通します。測定（`measure.sh`）には、Grafana Cloud の送信と読み取りの情報が要ります。
数字は `results/e12.json` にあります。以下の（）は、その JSON のキーです。
実行 1 回の所要時間は約 50 分です（B の待ち時間が長いため）。

REPORT 行（`aws lambda invoke --log-type Tail`）から、Init Duration、Duration、Billed Duration、Max Memory Used を取ります。

| 段階 | 内容 |
| --- | --- |
| cold | 16 回。環境変数 `COLD_NONCE` を書き換え、更新の完了を待ってから 1 回呼ぶ。毎回、新しい実行環境になる |
| warm | 100 回。同じ環境を順に呼ぶ |
| last | 3 回。20 秒あけて 1 回だけ呼び、Tempo に出るまで 2 秒おきに最大 90 秒見る |

ハンドラーは、その呼び出しの trace_id を応答に入れて返します。測定の最後に、呼び出した全ての trace_id を Tempo の `GET /api/v2/traces/<trace_id>` で引きます。
「届いた」は、**本文にスパンが 1 つ以上ある**ことです。v2 の API は、トレースが無くても HTTP 200 と空の本文を返します。そのため、ステータスでは判定できません。
存在しない trace_id を 1 つ引く陰性対照も入れました（`negative_control_spans`。結果は 0）。
引くのは、全ての測定が終わった後（最後の呼び出しから約 35 分後）です。「いつか届いた」を数えます。

### B1・B2: 最初の 1 回は、いつ届くか（V3 は各 10 回、V2 は各 5 回。`first_call`）

- B1: 環境を作り直す → 1 回呼ぶ → 何もせず 60 秒、2 秒おきに Tempo を見る → 2 回目を呼ぶ → 30 秒、1 回目と 2 回目のトレースを見る。
  - `first_arrival_sec`: 1 回目を呼んでから届くまでの秒数。
  - `first_after_second_call_sec`: 60 秒で届かなかった 1 回目が、2 回目の呼び出しの後に届くまでの秒数。
  - `second_arrival_sec`: 2 回目のトレースが、呼んでから届くまでの秒数。
  - 値が `-1.0` のときは、見ていた時間（60 秒、または 30 秒）の中で届かなかったことを意味します。`0.0` は、最初の確認（呼び出しの直後）で既に届いていたことを意味します。
- B2: 環境を作り直す → 1 回呼ぶ → すぐに、もう一度環境変数を更新して実行環境を捨てる → 90 秒、2 秒おきに見る。`arrival_sec` の `-1.0` は、90 秒の間に届かなかったことを意味します。

### C1・C2: 呼び出した側の待ち時間（`caller_wait_c1`、`cloudwatch_c2`）

- C1: 手元から `aws lambda invoke` を 1 回ずつ実行し、かかった時間を測る。V0 → V1 → V2 → V3 の順に 40 周。CLI の起動時間は全構成に同じだけ乗るので、各周の「V0 との差」の中央値（`diff_vs_v0_ms`）で比べます。
- C2: CloudWatch の Lambda メトリクス `Duration` と `PostRuntimeExtensionsDuration` の p50。`p1` は段階 1（cold・warm・last）の時間帯、`c1` は C1 の時間帯です。

## 結果（backend=grafana-cloud、2026-12-20 の 1 回の実行）

中央値です。単位は ms です（JSON のキーは `measurements.variants.<構成>.<キー>`）。

| 項目（キー） | V0 計装なし | V1 SDK 直送 | V2 コレクター | V3 + decouple |
| --- | --- | --- | --- | --- |
| Init（`init_ms`） | 416 | 1,436 | 1,782 | 2,183 |
| コールドの Duration（`cold_duration_ms`） | 201 | 554 | 794 | 257 |
| ウォームの Duration（`warm_duration_ms`） | 106 | 410 | 444 | 308 |
| ウォームの p95 | 120 | 496 | 516 | 381 |
| コールドの Billed（`cold_billed_ms`） | 622 | 2,010 | 2,574 | 2,472 |
| ウォームの Billed（`warm_billed_ms`） | 106 | 410 | 444 | 309 |
| 最大メモリ MB（`max_memory_mb`） | 92 | 119 | 187 | 184 |

届き方（`delivery_by_stage`、`delivered_ratio`）: V1・V2・V3 とも、cold 16/16、warm 100/100、last 3/3、合計 119/119 でした。V0 は計装なしなので対象外です。

最後の 1 回が Tempo に出るまで（`visible_after_sec`、last 3 回）: V1 は 1〜3 秒、V2 は 0〜3 秒。V3 は **3 回とも 90 秒では出ませんでした**（`visible_timeouts` が 3）。

B（`first_call`）:

| | 1 回目が 60 秒以内に届いた（B1） | 2 回目の呼び出しの後に 1 回目が届いた（B1） | 2 回目が 30 秒以内に届いた（B1） | 90 秒以内に届いた（B2） |
| --- | --- | --- | --- | --- |
| V3（10 回） | 3 | 10 | 2 | 0 |
| V2（5 回） | 5 | 5 | 5 | 5 |

呼び出した側の待ち時間（C1。`diff_vs_v0_ms.median`）: V1 +327、V2 +293、V3 −28.5。
CloudWatch（C2。`duration.p50` / `post_runtime_ext.p50`）:

| 時間帯 | V0 | V1 | V2 | V3 |
| --- | --- | --- | --- | --- |
| p1 の Duration | 108 | 424 | 454 | 319 |
| p1 の PostRuntimeExtensionsDuration | - | - | 26 | 196 |
| c1 の Duration | 141 | 441 | 441 | 320 |
| c1 の PostRuntimeExtensionsDuration | - | - | 26 | 201 |

### 読み方（測れたこと）

- 計装を足すと、Init は約 3.5〜5 倍になります。コレクターのレイヤーは、さらに Init を約 350〜750ms、最大メモリを約 70MB 増やします。
- V1 と V2 では、ハンドラーの終わりに同期で送るため、呼び出した側の待ち時間が約 300ms 増えます（C1）。V2 の Duration の増え方（+338）と、C1 の差（+293）は、ほぼ合っています。
- V3 の Duration は V0 より約 200ms 長い（308 と 106）のに、呼び出した側の待ち時間は V0 とほぼ同じです（C1 の差が −28.5ms）。
  V3 の `PostRuntimeExtensionsDuration` は約 200ms で、Duration の延びとほぼ同じ大きさです。
  このことから、**REPORT の Duration（と Billed Duration）には、応答のあとに拡張機能が使う時間が入っている**と読めます。コレクターの README も、課金される実行時間に送信の時間が入ると書いています。decouple の効果は、呼び出した側の待ち時間に出ます。課金の時間は、計装なしの 106 ms には戻りません（V3 は 309 ms です。同期の V2 の 444 ms よりは短くなりました）。
- V3 は、直近の呼び出しのテレメトリが、すぐには届きません。B1 では、1 回目が 60 秒以内に届いたのは 10 回中 3 回です。残りの 7 回は、2 回目を呼んだ後（0〜3 秒）に届きました。2 回目のトレースも、30 秒以内に届いたのは 10 回中 2 回です。last の 3 回は、90 秒では届きませんでした。V2 は、すべて届いています。
- V3 で、1 回呼んですぐに実行環境を捨てると（B2）、90 秒の間に届いたのは 10 回中 0 回でした。V2 は 5 回中 5 回が届きました。

### 1 回目の測定で「119 回中 107 回」に見えた理由

1 回目の測定は、V3 のトレースが 107/119 でした（同じ条件で、送信先なしの試し実行でも 111/119）。今回は、全ての trace_id を最後にまとめて引き、V3 も 119/119 でした。

- 分かったこと: V3 のデータは、次の呼び出しが来るまで、送信されないことがあります（B1）。実行環境をすぐに捨てた B2 では、90 秒たっても届きませんでした。
- 推測（確かめていません）: 1 回目の測定は、最後の呼び出しの約 45 秒後に数えました。そのとき届いていなかった 12 回分は、失われたのではなく、まだ届いていなかっただけかもしれません。今回の 119/119 は、最後の呼び出しの約 35 分後に数えた結果です。
- 確かめていないこと: 今回の B2 の 10 回が、90 秒より後に届いたのか、失われたのかは見ていません。cold 段階の 16 回は、毎回、呼んだ直後に環境を捨てましたが、40 分あまりあとの集計では、全て届いていました。この点は B2 の結果と合わせて考えると、「失われた」ではなく「遅れて届いた」可能性が高いと考えますが、遅れの長さは測っていません。

## 落とし穴

- batch を書くと、レイヤーが decouple を自動で足します。V2（同期）を作るときは、batch を書きません。
- otlphttp exporter の `sending_queue` は初期値で有効です。同期にしたいときは、`enabled: false` にします。
- decouple を使うと、直近の呼び出しのテレメトリは、次の呼び出しか、実行環境の終了まで送られないことがあります。データが必要なときに見えない、という形で出ます。
- REPORT の Duration と Billed Duration には、応答のあとの送信の時間も入ります。decouple で、呼び出した側の待ち時間は計装なしとほぼ同じになります。Duration と課金は、計装なしより長いままです（V3 は 309 ms、計装なしは 106 ms）。応答の速さは、呼び出した側の待ち時間で比べます。
- Tempo の `/api/v2/traces/<id>` は、トレースが無くても HTTP 200 と空の本文を返します。本文のスパンを数えて判定します（v1 は 404）。
- Tempo の検索 API の `limit` は 1000 までです。
- スタックを削除したあと、拡張機能のログでロググループが再作成されることがあります。次のデプロイが「already exists」で失敗します。`teardown.sh` が消します。
- 集計に失敗すると、生データが消えます（1 回目の本番実行で起きました）。今は `experiments/e12-lambda/.raw/` に残し、`report.py` に `OUT` などの環境変数を渡して、再集計できます。
- Lambda の環境変数にトークンが平文で入ります。検証用の使い捨て環境だけにします。

## 確かめられなかったこと

- V3 の「届くのが遅れる」の長さ。コレクターの README は、batch と組み合わせると、データが届くのは呼び出しのしばらくあとになり、最大で 5 分かかると書いています（5 分は、次の呼び出しが無いときに実行環境が終了するまでの時間です）。今回確かめたのは、次に呼ぶと届くことと、90 秒では届かないことだけです。
- B2 で、90 秒より後に届いたかどうか。
- Telemetry API receiver（使っていません）。
- メモリ、region、ランタイムを変えたときの差。1 回の実行だけです。V1 の最大値（C1 で 2,554ms の差）のような外れ値の原因。
