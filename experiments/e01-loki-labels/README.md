# E1: 入れ替わる値をラベルに置くか、structured metadata に置くか

## 目的

Loki は OTLP で受けたログの `k8s.pod.name` と `service.instance.id` を、既定でインデックスのラベルにします。
Pod が入れ替わるたびにストリームが増えます。
これを structured metadata に降ろすと何が変わるかを、手元で小さく測ります。
公開事例では、LY Corporation が pod や nodename を structured metadata へ移し、ストリーム数を最大約 20K から約 3K、ingester のメモリを 90GB から 21GB に減らしました。

## 手順

```bash
bash experiments/e01-loki-labels/run.sh   # 約 3 分。docker と 127.0.0.1 への通信が要る
```

1. 専用の Loki を 2 つ起動します（`grafana/loki:3.7.11`、`mem_limit: 1g`、127.0.0.1 の 13101 と 13102）。プロジェクト名は `lgtm-lab-e01`。
2. 20 サービス × Pod 100 個 × 100 行 = 20 万行を作ります。時刻は現在から過去 30 分に散らし、全体を時刻順に並べて 2,000 行ずつ OTLP(HTTP, JSON) で送ります。
3. エラー行は 2% です。ただし 10 個の Pod にだけエラーを集め（その Pod の 50%）、上位 10 件の問い合わせに差が付くようにしています。
4. 取り込み後に `POST /flush` で全チャンクを書き出し、メトリクスでチャンク数と大きさを読みます。
5. 問い合わせ 3 種を 7 回ずつ測ります。終了時に `down -v` で片付けます。

## 設定の要点

| | A「既定」 | B「降ろす」 |
| --- | --- | --- |
| 設定ファイル | `config/overrides-a.yaml`（空） | `config/overrides-b.yaml` |
| インデックスのラベル | 既定の 18 個から届いた分。今回は `service_name`、`k8s_namespace_name`、`deployment_environment_name`、`k8s_pod_name`、`service_instance_id` | `service_name`、`k8s_namespace_name`、`deployment_environment_name` だけ |
| Pod 名 | ラベル | structured metadata |

B の鍵は `ignore_defaults: true` です。
これがないと、既定の一覧が先頭に足され、最初に一致した設定が勝つので、`k8s.pod.name` はラベルのままになります。

- `ignore_defaults` の定義: `pkg/loghttp/push/otlp_config.go` の `ResourceAttributesConfig`（L192）
- 既定の一覧を先頭に足す処理: 同ファイル `ApplyGlobalOTLPConfig`（L80）。一致しない属性は `actionForAttribute`（L91）が StructuredMetadata を返します。
- 既定の一覧: 同ファイル `RegisterFlags`（L55）
- 公式: https://grafana.com/docs/loki/v3.7.x/send-data/otel/
- ソース（v3.7.11）: https://github.com/grafana/loki/blob/v3.7.11/pkg/loghttp/push/otlp_config.go

共通の設定（`config/loki.yaml`）は、認証なし（テナント名は `fake`）、`ingestion_rate_mb: 64`、パターン ingester なしです。ストリーム上限（`max_global_streams_per_user`）は既定の 5000 のままにしました。

## クエリ

- 問い合わせ 1（1 つの Pod）: A `{service_name="svc-05", k8s_pod_name="<pod>"}`、B `{service_name="svc-05"} | k8s_pod_name="<pod>"`
- 問い合わせ 2（1 サービスのエラー数、5 分刻み）: `sum(count_over_time({service_name="svc-05"} |= "level=error" [5m]))`
- 問い合わせ 3（Pod 別エラー数の上位 10 件、全期間）: `topk(10, sum by (k8s_pod_name) (count_over_time({service_name=~".+"} |= "level=error" [2400s])))`（A と B で同じ式。B では `k8s_pod_name` が structured metadata のラベルとして集計に使える）

## 結果（`results/e01.json`、2026-12-20 の実行）

| 項目 | A 既定 | B 降ろす |
| --- | --- | --- |
| ストリーム数（series API、`loki_ingester_memory_streams`） | 2,000 | 20 |
| 取り込み後のコンテナのメモリ（起動直後は 37 MB と 41 MB） | 204 MB | 127 MB |
| 取り込み後の `go_memstats_heap_inuse_bytes`（起動直後は 48 MB と 52 MB） | 185 MB | 128 MB |
| チャンク数（flush 後） | 2,000 | 25 |
| チャンクの平均の大きさ（圧縮後） | 3.3 KB（100 行） | 211 KB（8,000 行） |
| 取り込み時間（20 万行） | 2.0 秒 | 1.8 秒（別の実行では 7.6 秒に延びたことがありました。ほかの作業の負荷で揺れます） |
| 問い合わせ 1 の中央値 [最小, 最大] | 5.9 ms [4.3, 25.4] | 8.9 ms [8.1, 12.5] |
| 　走査量（bytes / lines） | 18 KB / 100 | 2.2 MB / 10,000 |
| 問い合わせ 2 の中央値 | 9.1 ms [8.4, 17.4] | 7.4 ms [7.0, 9.6] |
| 　走査量 | 1.8 MB / 10,000 | 2.2 MB / 10,000 |
| 問い合わせ 3 の中央値 | 139 ms [131, 197] | 107 ms [106, 133] |
| 　走査量 | 36.8 MB / 200,000 | 44.8 MB / 200,000 |

読み方です。

- ストリーム数は 100 分の 1 になりました。メモリも減りましたが、差はストリーム数ほど大きくありません。コンテナで約 4 割、`heap_inuse` で約 3 割の減りです。LY の事例と同じ向きですが、減り方はずっと小さい結果です。
- 1 つの Pod を引く問い合わせは、A が速く、走査量は 100 分の 1 です。B は「サービスを選び、structured metadata で 1 行ずつ絞る」ため、サービス全体の 1 万行を読みます。
- 全体を数える問い合わせ 3 は、B が約 2 割速くなりました。走査量は B のほうが多い（structured metadata の分だけ）ので、差は主にストリーム数（2,000 本を束ねる手間）から来ていると考えられます。この点は原因まで切り分けていません。
- 問い合わせ 2 は、今回の規模では差があるとは言えません。今回は B が 2 ms ほど速く出ましたが、別の実行では A が速い回もありました。
- 実行をまたぐと、応答時間の中央値は数 ms 単位で揺れます（別の実行では、問い合わせ 1 は A 6.5 ms、B 9.7 ms、問い合わせ 2 は A 15.1 ms、B 8.8 ms でした）。ミリ秒単位の差は、傾向として読んでください。
- 規模が小さいため、取り込み時間は差が出ませんでした。

## 落とし穴

- 上限は取り込みではなく問い合わせで当たりました。A のストリームは 2,000 本で、`max_global_streams_per_user` の既定（5000）には届きません。取り込みの拒否は A も B も 0 件でした。代わりに、問い合わせ 3 が A と B の両方で HTTP 400 になりました: `maximum number of series (500) reached for a single query; ...`。`max_query_series` の既定は 500 です。B でも structured metadata のラベルまで含めて系列を数えるため、同じ上限に当たります。実験では 5,000 に上げて続けました（`results/e01.json` の `limit_events`）。
- `/ready` が 200 を返してからも約 15 秒は書き込みを断ります（ingester の待ち時間）。`lab.py` は 20 秒待ちます。
- `docker stats` のメモリはページキャッシュを含みます。flush 後に増えるのはチャンクの書き込みのためです。比べるなら `heap_inuse` のほうが素直です。
- flush 後の問い合わせでも、応答の stats では querier の store の値が 0 で、ingester 側の store 経由で読まれています（`raw_stats.ingester.store`）。3 時間以内のデータは ingester に問い合わせる設定（`query_ingesters_within`）のためで、「ストレージだけから読んだ場合」の測定ではありません。
- A の既定の一覧は 3.7 の公式ドキュメントで `k8s.pod.name` と `service.instance.id` が非推奨と注記されています。
- 規模を変えた測定はしていません（2,000 Pod、20 万行、1 回の実行）。

## ソースの該当箇所（v3.7.11。主な事実は [docs/source-reading.md](../../docs/source-reading.md) にもあります）

- structured metadata は問い合わせ時、ストリーム選択のあとにチャンクを展開してから 1 行ずつ絞られる: `pkg/chunkenc/memchunk.go`（head block の形式は L50 付近）、`pkg/logql/log/pipeline.go`
- ストリーム上限の判定は ingester: `pkg/ingester/instance.go` L305（`AssertNewStreamAllowed`）、`pkg/ingester/limiter.go` L229。上限超過は 429 で、文言は固定（数字は debug ログにしか出ません）。
