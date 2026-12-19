# E9: テナントの上限。超えたとき何が返るか、暴走テナントを隔離できるか

公開事例では、マルチテナントの上限が基盤を守る要になっています（GO はテナント 40 超、CERN は 29、Unity は 80）。
ところが、上限を超えたときの返り方は、部品とプロトコルで違います。送る側の作りに響きます。
この実験は、それを実測し、1 枚の図（左に「何が返るか」、右に「隔離できたか」）の材料にします。

- 入口: `bash experiments/e09-limits/run.sh`（リポジトリ直下。docker と 127.0.0.1 に届く環境で）
- 結果: `results/e09.json`（`measurements.responses` が A の一覧、`measurements.isolation` が B の段階別の値）
- バージョン: Mimir 3.2.7、Loki 3.7.11、Tempo 3.1.2

## 流し方

作り直した環境（compose を `down -v` してから上げ直し、ほかの実験を流す前か、1 本ずつ流す途中）で、次の 1 行です。

```bash
bash experiments/e09-limits/run.sh
```

- `E09_PART` で範囲を選びます。`a`（A だけ、約 2 分）、`b`（B だけ、約 6 分）、`all`（両方、既定）です。
- A は繰り返し流せます。B は作り直した直後に 1 回だけ流せます。
- B の開始時に、Mimir の系列数とメモリを `measurements.isolation_start` に記録します。
  - 暴走役のテナントに前の実行の系列が残っているとき、またはコンテナのメモリが上限の 50% を超えているときは、B を始めず、理由を出して終了コード 1 にします。
- メモリの安全装置は、コンテナの上限（`docker inspect`）の 80% です。読めないときは 800 MiB です。使った値は `params.memory_limit_mib`、`params.memory_stop_mib` に残ります。
- 前の実行の B を使いたいときだけ、`E09_PART=a E09_REUSE_B=1` と明示します。`experiments/e09-limits/data/isolation-run.json` を読みます（Mimir の上限が 1 GiB のときの古い測定で、今回の結果とは別です）。
- 小さく試すとき（共有の Mimir に負荷をかけない）:
  `E09_PART=b E09_B_TEST=1 E09_STEP=500 E09_STEPS=2 E09_FRESH_MEM_FRAC=0.95 E09_OUT=/tmp/e09-btest.json bash experiments/e09-limits/run.sh`
  専用のテナント `e09-capped-test`（上限 700）と `e09-loose-test` を使い、結果は `E09_OUT` に書きます。
- A の内容: 部品とプロトコルごとに上限を超えさせ、HTTP の状態、本文、拒否が見える場所を記録します。
- B の内容: Mimir に暴走テナントを置き、10 万系列まで 1 万ずつ送ります。同時に、巻き添え役が毎秒書き込み、0.5 秒ごとに問い合わせます。

## 結果 A: 上限を超えたとき何が返るか

| 部品 | プロトコル | 上限 | HTTP | 拒否が見える場所 | 送る側は再試行すべきか |
| --- | --- | --- | --- | --- | --- |
| Mimir | remote write | 系列数 | 400 | `cortex_discarded_samples_total{reason="per_user_series_limit",user}` | しない。待っても通らない |
| Mimir | OTLP | 系列数 | **200** | 本文の `partial_success.rejected_data_points`、同じメトリクス | しない。ただし本文を読まないと失敗に気づけない |
| Mimir | remote write / OTLP | 取り込みレート | 429（Retry-After あり） | `cortex_discarded_samples_total{reason="rate_limited"}` | する。ヘッダーに従って待つ |
| Loki | push API / OTLP | ストリーム数 | 429 | `loki_discarded_samples_total{reason="stream_limit"}` | 待っても直らない（アクティブなストリームが減るまで）。ラベルを減らす |
| Loki | push API / OTLP | 取り込みレート | 429（Retry-After なし） | `loki_discarded_samples_total{reason="rate_limited"}` | する。指数バックオフ |
| Tempo | OTLP HTTP | 取り込みレート | 429（RetryInfo 5 秒、Retry-After あり） | `tempo_discarded_spans_total{reason="rate_limited"}` | する。ただしバッチがバーストより大きければ、分割しないと通らない |
| Tempo | OTLP HTTP | トレースの大きさ | **200** | `tempo_discarded_spans_total{reason="trace_too_large"}` | 気づけない。再送しても無駄 |
| Tempo | metrics-generator | 系列数 | 200（エラーなし） | Mimir の `{metric_overflow="true"}` 系列、`tempo_metrics_generator_registry_series_limited_total` | 対象外 |

本文の抜粋と全項目は `results/e09.json` にあります。

### 読み取れること

- 同じ「系列数の上限」でも、Mimir は remote write で 400、OTLP で 200 です。
  - 429 を前提にした再試行の設計は、系列数の超過には効きません（ソース: 400 に写る）。
  - OTLP の 200 は、本文の `partial_success` を見ないと失敗に気づけません。
- OTLP の仕様（公式の <https://opentelemetry.io/docs/specs/otlp/>）は、次のとおりです。
  - 408、429、502、503、504 は再試行します。それ以外の 4xx と 5xx は再試行しません。
  - `Retry-After` があれば、それに従います。
  - 400 と、200 の partial success は、再試行してはなりません。
  - つまり、上の表の「する・しない」は、仕様どおりのクライアントなら自然にそうなります。
  - OTel Collector や Alloy の個別の設定値は、この実験では確かめていません。
- Tempo のトレースの大きさの上限は、受け口が先に 200 を返します。あとから live-store が捨てます。
  - 50 スパンの 1 バッチは、全部捨てられました（取得できたスパン 0）。
  - 3 スパンの小さいバッチを同じトレースに 8 回重ねると、24 スパン中 18 が捨てられ、6 が残りました。後から来たスパンから捨てられます。
- Tempo の系列数の上限は、エラーになりません。
  - 200 系列の上限に対し、60 種類の `span_name` を送りました。
  - 上限に届くと、新しい系列は `metric_overflow="true"` の 1 系列に畳まれました（calls は 1 系列、latency_bucket は 15 系列、など 5 メトリクス分）。
  - 既存の系列は更新され続けました（calls が 1 から 6 に増えた）。上限後に初めて来た名前は、個別の系列になりませんでした。
  - 同じ名前でも、メトリクスごとに入る・入らないが分かれます。系列は 1 本ずつ枠を使うためです。

## 結果 B: 暴走テナントを隔離できるか（Mimir）

巻き添え役（`e09-victim`、既定の上限）は、毎秒 50 系列を書き、0.5 秒ごとに `sum(e09_victim)` を問い合わせます。
各段階で問い合わせは 22〜27 回です。

| 暴走役 | 送信 | 受理 | 拒否 | 巻き添えの書き込み成功率 | 問い合わせ p50 / p95 |
| --- | --- | --- | --- | --- | --- |
| 上限あり（5,000） | 1 万〜10 万（10 段階） | 5,000 のまま | 9.5 万まで増える | 全段階で 100% | 4.1〜13.5 ms / 6.7〜22.9 ms |
| 上限なし（100 万） | 1 万〜10 万（10 段階） | 送った分すべて（10 万） | 0 | 全段階で 100% | 8.6〜13.9 ms / 16.0〜21.2 ms |

- 上限ありでは、10 万系列を送っても、受理は 5,000 で止まりました。
  - 送信は HTTP 400 で拒否されます。拒否の件数は `cortex_discarded_samples_total` で数えられます。
  - 巻き添え役の書き込みは落ちず、問い合わせの応答も大きくは悪化しませんでした。
  - 暴走を始める前の基準（段階 0）は、p50 が 13.0 ms、p95 が 20.6 ms でした。
- 上限を緩めた側は、10 万系列まで、送った分がすべて受理されました。メモリの安全装置は働きませんでした。
  - コンテナの使用量は 379 MiB から 713 MiB に増えました。停止の目安は 1,229 MiB です。
  - 10 万系列で約 334 MiB、1 万系列あたり約 33 MiB の増加です。
  - 巻き添え役の書き込みは落ちず、問い合わせも基準（p50 12.4 ms、p95 21.5 ms）と同じ範囲でした。
  - つまり、この環境（`mem_limit: 1536m`）では、上限を緩めたままでも、10 万系列ではメモリが逼迫しませんでした。
- 土台の状態: B の開始時、Mimir には 22,696 系列があり、前の実行の暴走役の系列は残っていませんでした。コンテナの使用量は 156.7 MiB から始まっています。
- 巻き添えの問い合わせは、暴走役のテナントとは別のテナントなので、問い合わせ時間では差が見えにくいです。差が出るのは、メモリが逼迫したときだと考えられます。この実験では、そこまで押していないので、確かめていません。

## 設定の要点

- Mimir: `config/mimir/runtime.yaml` の `e09-*` ブロック（`max_global_series_per_user`）。取り込みレートは既存の `e09-noisy`（500 件/秒、バースト 2,000）を使います。
- Loki: `config/loki/overrides.yaml` の `max_global_streams_per_user: 100`、`ingestion_rate_mb: 0.01`。
- Tempo: `config/tempo/overrides.yaml` の `ingestion.rate_limit_bytes`、`global.max_bytes_per_trace`、`metrics_generator.max_active_series`。
- 差し込みは、`# e09-begin` と `# e09-end` の間だけを置き換えます。ほかのテナントのブロックには触れません。
- 設定の根拠（固定したバージョンのドキュメント）:
  - <https://grafana.com/docs/mimir/v3.2.x/configure/about-runtime-configuration/>
  - <https://grafana.com/docs/loki/v3.7.x/configure/>
  - <https://grafana.com/docs/tempo/v3.1.x/configuration/#overrides>

## 落とし穴

- Tempo のテナント別ブロックは、defaults と混ざりません。書かない項目は 0 になります。
  - 最初は `global.max_bytes_per_trace` だけを書きました。すると取り込みレートが 0 になり、何を送っても 429（RATE_LIMITED）でした。
  - `ingestion` の値もテナントのブロックに書きます。
- 設定を変えたあと、すぐには効きません。再読み込み（10 秒）のあと、取り込みレートの limiter が上限を取り直すまで（再確認の周期は 10 秒）かかります。
  - 反映の直後に送ると、古い上限で拒否されました。このため、設定の変更後に 28 秒待ちます。
- Loki のストリームは、約 30 分アクティブのまま残ります。上限に達したテナントは、実行をやり直しても新しいストリームを受け付けません。
  - そのため、ストリーム数の実験には 4 組のテナント（`e09-lstream-*-1`〜`-4`）を用意し、空いているものを使います。
- Tempo の generator の系列は、約 15 分（`stale_duration` の既定）枠を使い続けます。
  - 前回の系列で枠が埋まっていると、今回の名前はすべて overflow になりました。
  - そのため、6 つのテナント（`e09-tgen-1`〜`-6`）から、アクティブ系列が空のものを使います。
- Mimir は、拒否の最初の数件だけを本文に書きます（`sampled 1/10`）。本文の件数と、メトリクスの件数は一致しません。
- Mimir の取り込みレートの 429 は、1 回の件数がバーストより大きいと「burst size limit」の文面になります（3,000 点を 1 回で送ったため）。レートだけの超過とは文面が違います。
- Loki の OTLP の拒否本文には、先頭に protobuf の制御文字が付きます。抜粋では取り除いています。
- Tempo の `GET /api/v2/traces/<id>` は、トレースが見つからなくても 200 で `{"trace":{}}` を返します。取得できたか否かは、スパンの数で見ます。
- B は繰り返し流せません。
  - Mimir の ingester は、書き込みの止まった系列も約 2 時間はメモリに持ちます。
  - 暴走役の系列が残ったまま流すと、メモリの余裕が違い、測定が比べられなくなります。
  - そのため、前の実行の系列が残っているときは、B が理由を出して終了コード 1 で止まります。
  - 上の測定は、Mimir の上限が 1536 MiB の環境を作り直した直後に、1 回だけ流したものです。

## 後片付け

- 暴走役のテナント（`e09-capped`、`e09-loose`、`e09-noisy`、`e09-series`）の系列は、Mimir に残っています。
  - `e09-capped` は 5,000 系列、`e09-loose` は 10 万系列、`e09-series` は 1,000 系列と 100 点（OTLP は拒否）です。
- 消し方:
  - 書き込みを止めれば、head の圧縮（約 2 時間後）でメモリから外れます。
  - すぐに消したいときは、Mimir のコンテナを再起動し、volume `lgtm-lab-mimir-data` を消します。ほかの実験のデータも消えるので、全体が止まっているときだけ行います。
- 設定のブロックは `# e09-begin` から `# e09-end` までを消せば戻ります。

## ソースの該当箇所

行番号は、固定したバージョンのタグを取得して数えました。
`Mimir`は `https://github.com/grafana/mimir/blob/mimir-3.2.7/`、`Loki` は `https://github.com/grafana/loki/blob/v3.7.11/`、`Tempo` は `https://github.com/grafana/tempo/blob/v3.1.2/` を先頭に付けます。

- Mimir
  - 系列数の判定: `pkg/ingester/user_tsdb.go#L367-L372`
  - 400 と 429 の振り分け: `pkg/distributor/errors.go#L420-L429`（tenant limit は 400、rate limited は 429）
  - 取り込みレート／バーストの拒否: `pkg/distributor/distributor.go#L1536-L1540`
  - Retry-After: `pkg/distributor/push.go#L72-L74`、`#L404-L408`
  - OTLP の partial_success: `pkg/distributor/otel.go#L228-L229`
- Loki
  - 取り込みレート（429）: `pkg/distributor/distributor.go#L793-L799`
  - ストリーム上限（429、`stream_limit` の記録）: `pkg/ingester/instance.go#L377-L383`
- Tempo
  - 取り込みレート（ResourceExhausted）: `modules/distributor/distributor.go#L418-L445`
  - RetryInfo の付与: `modules/distributor/receiver/shim.go#L85-L113`
  - limiter の再確認周期（10 秒）: `modules/distributor/distributor.go#L322`
  - トレースの大きさ（取り込み後に live-store が判定）: `modules/livestore/instance.go#L270-L310`
  - 系列数の上限と overflow: `modules/generator/localserieslimiter/local_series_limiter.go#L90-L109`、`modules/generator/registry/registry.go#L89`
