# 公開事例の表

調べた日: 2026-12-20。全 43 件（参考 13 件を含む）、組織は 34 です（組織名の文字列で数えます）。
内訳は日本 27 件、海外 16 件です。同じ組織の資料は、資料ごとに 1 行です（GO 7 行、グリー 3 行、LY Corporation 2 行）。
型で多いのは、migration（20）、cost-control（17）、self-hosted-scale（9）、multi-tenant（7） です。logs-to-metrics は 1 件、profiles は 2 件にとどまります。
日本の事例では、Lambda からの送信、Fargate の Alloy サイドカー、本番での exemplar、Tempo の span metrics は見つかりませんでした。存在しないとは断定しません。
データは [data/cases.json](../data/cases.json) にあります。「型」は出典の記述だけを根拠に付け、根拠は JSON の `pattern_evidence` に残しています。

## 表 1: 日本

| 組織と公開日 | 構成 | 規模と移行 | 使い方の型 | 落とし穴 | 出典 |
|---|---|---|---|---|---|
| J01 GO<br>2025-09-02 | 自前。loki・mimir・tempo・grafana・oncall | ログ 2〜3TB/日、トレース 100GB/日、テナント 40 以上。Loki 100 pod、Mimir 70 pod、Tempo 20 pod（p13）。専用 EKS、S3。移行元: SaaS（メトリクス）、BigQuery（ログ）<br>注: 移行元は「SaaS と BigQuery で料金が高かった」と書く（BigQuery の従量課金という語は資料にない）。OnCall は p50 で 2026 年 3 月末にアーカイブ予定。同じ資料の通常ページ: https://speakerdeck.com/mot_techtalk/grafanasutatukuwohuruhuo-yong-sitaobuzababiriteiji-pan-noshao-jie | multi-tenant、self-hosted-scale、slo-alerting、cost-control、migration | 障害時に Mimir がメモリ不足で停止（p27）；replication factor 1 で運用（p26） | [出典](https://speakerdeck.com/player/46fd2892cc3d48d08e8244c86c4799cb) |
| J02 GO<br>2025-02-05 | 自前。loki・grafana | Loki 専用 EKS、Promtail、S3。SRE 7 名（p3）。移行元: Google Cloud Logging、BigQuery Streaming Insert<br>注: 80% は「最大」。50% 減は読み込み側の計算費。資料は RI 購入で約 30% 減も挙げる。登壇は 2025-01-28。 | cost-control、migration | — | [出典](https://speakerdeck.com/mot_techtalk/grafana-loki-niyorusabarogunokosutoxue-jian) |
| J03 OPEN8<br>2023-12-26 | 自前。loki・grafana | 規模の数字なし。ECS 上の Loki モノリシック、S3 のみ、Amazon Managed Grafana。移行元: Splunk Cloud<br>注: 採用したのは Fluentd。Loki と S3 の両方へ送る。 | migration | Promtail は S3 への転送に未対応で不採用；Fluent Bit は S3 キーを JST にできず不採用 | [出典](https://zenn.dev/open8/articles/564b77ae994d64) |
| J04 note<br>2024-12-23 | 自前。loki・grafana | 保持 3 年（retention_period 1095d）。distributor・ingester は HPA で 4〜40。ingestion_rate_mb を 100 に設定。移行元: Datadog<br>注: 100MB/s ではなく、設定値 ingestion_rate_mb: 100 と書く。 | migration、self-hosted-scale、cost-control | Amazon Managed Grafana のタイムアウトが 60 秒固定で、logcli で回避 | [出典](https://qiita.com/takashi-fkd/items/54bd8d349ee70b9734fd) |
| J05 匿名 S 社インターン<br>2025-10-28 | 自前。loki・grafana | 検証。Grafana 側 18.99 ドル、CloudWatch 14.42 ドル（差は約 4.6 ドル）<br>注: 保存単価は CloudWatch が S3 の約 50 倍。 | cost-control | 小規模では自前 Loki が割高 | [出典](https://zenn.dev/shunsei/articles/6ba398ec17ca2c) |
| J06 フューチャーアーキテクト<br>2025-09-10 | 運用形態の記載なし。alloy・loki・mimir | 規模の数字なし。移行元: EC2 上の Alloy<br>注: 公開日は 09-10（09-02 は Meetup の開催日）。「S3 から設定を取得」「サイドカー」は記事にない。S3（remote.s3）は質疑で出た未検証の案。 | serverless、as-code | — | [出典](https://future-architect.github.io/articles/20250910a/) |
| J08 グリー<br>2026-07-29 | Grafana Cloud。grafana | 約 60 サービス。監視チームは 8 名（実働は約 5 名）。移行元: Ganglia（オンプレ）、OSS Prometheus（クラウド）<br>注: Mimir・Loki の名称は出てこない。Grafana と Prometheus は AWS 移行時（2015 年）に採用したもの。 | cardinality、migration | 高カーディナリティで Prometheus が停止 | [出典](https://grafana.com/ja/blog/gree-modernized-monitoring-migrating-60-services-grafana-cloud/) |
| J09 CTW<br>2026-06-30 | Grafana Cloud。loki・mimir・tempo・grafana・alloy | アクティブ系列を約 40% 削減（2026 年 5 月）。移行元: 自社 ELK（ログ）、Datadog（メトリクス）<br>注: 「Terraform」は本文にない。 | migration、cardinality、multi-tenant、as-code、ai-agent | — | [出典](https://grafana.com/ja/blog/how-ctw-provisions-full-stack-game-observability-in-seconds-with-grafana-cloud/) |
| J12 GO<br>2023-09-12 | 自前。loki・mimir・tempo・grafana | 専用 EKS、S3 はコンポーネントごと。稼働半年以上。ログ反映の遅延は 2〜10 分。移行元: fluent-bit から BigQuery<br>注: OpenSearch、New Relic、Cloud Operations、CloudWatch と 10 項目で採点比較。第 2 話の公開 URL は未確認。 | migration、cost-control、multi-tenant、self-hosted-scale | NAT と Streaming Insert の費用が旧基盤の課題；EKS は VPC ピアリング、GKE は Cloud NAT の固定 IP で IP 制限 | [出典](https://techblog.goinc.jp/entry/2023/09/12/090000) |
| J13 GO<br>2024-05-17 | 自前。tempo・grafana | 規模の数字なし。Tempo（S3）、OTel Collector、Istio<br>注: span metrics と exemplar は記載なし。 | sampling、correlation | Beyla は成熟度が足りず本番では見送り；Redis の DB 文は本番では記録しない | [出典](https://techblog.goinc.jp/entry/2024/05/17/153729) |
| J15 GO<br>2025-06-26 | 自前。mimir | 規模の数字なし。Prometheus Agent モード → cortex-tenant → Mimir<br>注: Alloy は登場しない（実験導入は OTel Collector）。アラートは Mimir Rules と Alertmanager。 | multi-tenant | Remote Write 2.0 でドット入りラベルが Mimir に拒否された（write_relabel_configs で置換）；le ラベルの値の変化（50 → 50.0）で histogram_quantile のグラフが乱れた疑い；cortex-tenant の max_conns_per_host（既定 64）不足で 400 エラー | [出典](https://techblog.goinc.jp/entry/2025/06/26/131419) |
| J16 GO<br>2025-03-04 | 自前。loki | 削減額の数字なし。移行元: マネージドサービス、SaaS（検討のみ）<br>注: 開催は 2025-01-28。Mimir と Tempo の記述なし。 | cost-control | — | [出典](https://techblog.goinc.jp/entry/2025/03/04/200956) |
| J17 ABEMA（AbemaTV）<br>2024-10-10 | 運用形態の記載なし。loki・tempo・pyroscope・alloy・grafana | メトリクス 23 兆超データポイント、アクティブ 1,000 万系列超、毎秒 45 万超、20TiB。EKS と GKE のマルチクラウド<br>注: 自前か Cloud かは不明。VictoriaMetrics は構成図に描かれているだけで説明なし。Prometheus は Agent モードで 1 つに統合。開催レポート: https://dev.classmethod.jp/articles/abema-ztv-grafana-meetup-japan-3-grafanajp（開催日は本文になく、10-14 と推測されるが未確定） | traces-to-metrics、sampling、profiles、as-code | — | [出典](https://speakerdeck.com/tetsuya28/grafana-ekosisutemunohuo-yong-shi-li-on-abema) |
| J18 LY Corporation<br>日付なし | 自前。loki | ingester の replica 12（helm 設定例）。zone-aware。チャンクキャッシュのヒット率は大半の時間で 70% 以上<br>注: 繁体字版のみ（日本語版 URL は 404）。公開日と Loki のバージョンは本文になし。replica 12 は設定例で、実配備数とは書かれていない。tenant 別の上限は推奨手順で、実測値は載っていない。 | self-hosted-scale、query-protection、multi-tenant | Memcached を既定設定で入れると cache 比率が低く、チャンク取得が 10 秒超でタイムアウト | [出典](https://techblog.lycorp.co.jp/zh-hant/Loki-io-performance-tunning) |
| J19 LY Corporation<br>日付なし | 自前。loki | ストリーム数 最大約 20K → 約 3K。ingester 30 → 12 replica。メモリ 90GB → 21GB。専用ノード 30 → 12 台（月約 7 万円減の見込み）。移行元: Loki 2.8<br>注: 繁体字版。公開日は本文になし。月 7 万円は見込み。 | migration、cardinality、logs-to-metrics、cost-control、self-hosted-scale | 移行前は S3 の 429（レート制限）が出ていた（新しいバージョンでは解消） | [出典](https://techblog.lycorp.co.jp/zh-hant/grafana-loki-upgrade-1) |
| J20 千株式会社<br>2025-10-02 | 運用形態の記載なし。loki・tempo・grafana | 規模の数字なし。Amazon Managed Grafana、OTel。カートのレイテンシ SLO が 91% から 99%<br>注: Loki と Tempo の運用形態は本文に記載なし。ページ中の英語表記は「Chi Corp」。 | slo-alerting、correlation | バーンレートアラートの運用は未達；SLO の見直しは開発者だけでは手間が大きい | [出典](https://aws.amazon.com/jp/builders-flash/202510/sen-sli-slo-initiatives/) |
| J21 グリー<br>2025-02-25 | Grafana Cloud。grafana | 系列数や人数は記載なし。移行元: Ganglia（オンプレ）、OSS Grafana と Prometheus<br>注: J08 と同じ組織。 | migration | — | [出典](https://grafana.com/events/observabilitycon-on-the-road/2025/tokyo/agenda/gree-grafana-cloud) |
| J22 tripla<br>2026-12-14 | Grafana Cloud。grafana | 約 10,000 施設（導入先の数で、テレメトリ量ではない）<br>注: Loki と Tempo の名称は本文になし。東京発表は 12-15。 | as-code、cost-control | — | [出典](https://grafana.com/ja/blog/jp-tripla-selects-grafana-cloud-for-self-service-engineering) |

## 表 2: 海外

| 組織と公開日 | 構成 | 規模と移行 | 使い方の型 | 落とし穴 | 出典 |
|---|---|---|---|---|---|
| W01 Dropbox<br>2025-06-28 | 自前。loki | 5〜6GB/秒、30 日保持で常時 4〜5PB<br>注: 「自前運用」の語はなく、「Dropbox hosted Grafana Loki」から読み取る。 | self-hosted-scale、cardinality | 高カーディナリティで OOM；単一拠点に置いて停電で停止 | [出典](https://grafana.com/blog/2025/06/27/how-dropbox-rebuilt-its-logging-stack-with-grafana-loki-after-a-data-center-went-dark/) |
| W02 CERN<br>2025-01-03 | 自前。mimir・grafana | pilot で 3,000 万系列・29 テナント。試算上は最大 1.5 億系列。保持 40 日。移行元: InfluxDB を中心にした構想（2020 年着手、将来のスケールが難しいと判断）<br>注: 3,000 万系列は 2023 年開始の pilot の数字。Tempo は検討中。 | multi-tenant、migration、self-hosted-scale | — | [出典](https://grafana.com/blog/2025/01/02/how-cern-uses-grafana-and-mimir-to-monitor-the-worlds-largest-computer-grid) |
| W03 Unity<br>2024-09-25 | 運用形態の記載なし。mimir・loki・tempo | 題名は 1.5 億系列、本文は約 2 億系列。80 テナント、600 万サンプル/秒<br>注: 題名（1.5 億）と本文（約 2 億）が食い違う。自前か Grafana Cloud かの記載なし。 | multi-tenant | — | [出典](https://grafana.com/events/observabilitycon/2024/how-unity-scaled-grafana-mimir-to-150-million-active-series/) |
| W04 Booking.com<br>2025-04-26 | Grafana Cloud。mimir・loki・pyroscope・grafana | Graphite 約 8 億 active series（300 台超）。移行後は Mimir に約 8,500 万 metrics（series とは書かれていない）。移行元: Graphite、Elasticsearch（一部）、Thanos、AppDynamics<br>注: 公開日はページのメタデータで 2025-04-26。 | migration、profiles | 「人」が最大の障害と記述 | [出典](https://grafana.com/blog/one-platform-for-logs-metrics-traces-profiles-and-opentelemetry-inside-booking-coms-move-to-grafana-cloud/) |
| W05 Ocado<br>2026-01-06 | Grafana Cloud。loki・grafana | 1 日あたりメトリクス 18TB、ログ 15TB。ツールは 16 系統。移行元: New Relic、OpenSearch | migration | — | [出典](https://grafana.com/blog/cost-efficient-and-open-observability-why-ocado-migrated-to-grafana-cloud) |
| W06 Delivery Hero<br>日付なし | Grafana Cloud。grafana | 人数は 2,000 超（ページ題）、約 3,100（現時点）、約 5,000（総数）と講演で揺れる。移行元: New Relic、Datadog、既存 Grafana<br>注: コスト比率 15〜25% から約 6% は発表者が直接比較できないと断っている。日付はページになし。 | migration | 失敗の中心は技術より計画と人 | [出典](https://grafana.com/events/observabilitycon/2025/agenda/deliveryhero-grafana-cloud-migration-at-scale) |
| W07 Property Finder<br>日付なし | Grafana Cloud。mimir・loki・alloy | マイクロサービス 300 超、Lambda 数千。移行元: Datadog<br>注: 「約 3 か月」は期限の記述。数千の Lambda は規模の記述で、Lambda からの送信の説明ではない。日付なし。 | migration、cost-control | — | [出典](https://grafana.com/success/property-finder/) |
| W08 Ataccama<br>2025-04-04 | 自前。loki・mimir・tempo・grafana | 日次取り込み ログ 62GB、メトリクス 47GB、トレース 64.5GB。全リージョン合計で月約 7,400 ドル。EKS・S3・複数リージョン。移行元: Elastic Cloud | self-hosted-scale、cost-control、migration | AZ 間転送費が想定外；データ量の見積もりが甘かった | [出典](https://jobs.ataccama.com/blog/observability-at-ataccama) |
| W09 STCLab<br>2025-12-16 | 自前。loki・mimir・tempo・grafana | 前のベンダー比でコスト 72% 減（根拠の記載なし） | sampling、cost-control | DaemonSet でメトリクスが 20〜40 倍；Target Allocator 0.127.0 と Collector 0.128.0 の不整合 | [出典](https://www.cncf.io/blog/2025/12/16/how-to-build-a-cost-effective-observability-platform-with-opentelemetry/) |
| W10 匿名の金融系・ブロックチェーン企業<br>日付なし | Grafana Cloud。mimir・tempo | 10 million series 超を使用。Adaptive Metrics で約 2,000 万から 1,300 万へ（別の記述）。移行元: Datadog、Sumo Logic、Sentry<br>注: 日付はページになし。既存に Grafana Enterprise と Prometheus。 | cardinality、cost-control、migration | ダッシュボードとアラートの変換が重い | [出典](https://grafana.com/success/blockchain-from-datadog-to-grafana-cloud/) |
| W11 Apify<br>2025-02-18 | 自前。mimir・loki・grafana | アクティブ系列 600〜1,000 万、ログ 130GB。EKS・Graviton。単一 AZ。移行は 6 か月超。移行元: New Relic（2020 年から） | cost-control、traces-to-metrics、migration、self-hosted-scale | Tempo は予算超過で調整（削除したとは明記されていない） | [出典](https://blog.apify.com/scaling-observability-hub/) |
| W12 Gopuff<br>2026-03-10 | Grafana Cloud。loki・tempo・mimir・alloy | 500 超のマイクロサービス。複数クラウド。2024 年に移行。総支出を約 40% 減<br>注: 移行元ベンダー名は記載なし。クラウドの数は書かれていない（複数クラウド）。 | cardinality、cost-control | 高カーディナリティなラベルが、気づかないうちにコストを押し上げた | [出典](https://grafana.com/events/observabilitycon-on-the-road/2026/new-york-city/agenda/how-gopuff-cut-observability-costs-40-with-grafana-cloud) |

## 表 3: 参考

規模や移行元の記載が薄い資料、または LGTM が中心でない資料です。

| 組織と公開日 | 構成 | 規模と移行 | 使い方の型 | 落とし穴 | 出典 |
|---|---|---|---|---|---|
| J07 MIXI みてね<br>2024-04-24 | 運用形態の記載なし。grafana・loki | 規模の数字なし。Prometheus、AMP、Promtail、New Relic 併用<br>注: Loki は「ログを見る」程度の記述で、LGTM の事例としては薄い。毎朝の朝会でダッシュボードを見る運用。 | — | — | [出典](https://speakerdeck.com/isaoshimizu/grafana-meetup-japan-vol-dot-1-lt) |
| J10 パナソニック コネクト<br>2026-11-16 | Grafana Cloud。grafana | 規模の数字は記載なし。Azure 上の Kubernetes。既存の OTel Collector を継続<br>注: 日本語版は 2026-11-16、英語版 URL は 2026/11/10。 | ai-agent | — | [出典](https://grafana.com/ja/blog/jp-panasonic-connect-selects-grafana-cloud-as-the-unified-observability-platform/) |
| J11 DearOne<br>2026-11-27 | Grafana Cloud。grafana・alloy | ModuleApps 上のアプリの累計ダウンロード 1 億 5,000 万回超（DearOne 自身のアプリではない）<br>注: 移行元の記載なし。 | cost-control、ai-agent | — | [出典](https://grafana.com/ja/blog/jp-dearone-selects-grafana-cloud-as-the-observability-platform-for-moduleapps) |
| J14 GO<br>2024-12-05 | 自前。loki | 規模の数字なし<br>注: 上限の既定値 500 は本文が既定と明言していない。recording rule の記述なし。 | query-protection | 系列数が上限に達してクエリが失敗 | [出典](https://techblog.goinc.jp/entry/2024/12/05/183855) |
| J23 FRAIM<br>2024-10-15 | Grafana Cloud。loki・tempo・mimir | 5 分の LT。規模の数字なし<br>注: 本番事例ではない。公開日は開催レポートの日付。 | — | トレース・メトリクス・ログでデータ構造の対応づけに注意 | [出典](https://dev.classmethod.jp/articles/abema-ztv-grafana-meetup-japan-3-grafanajp) |
| J24 グリー<br>日付なし | Grafana Cloud。grafana | 運用負荷を半減、60 サービスを統合監視（記事の記述）。移行元: AWS 上の OSS Grafana<br>注: 掲載日は本文になく、URL から 2026-02 頃と推測。Grafana Labs 寄りの内容。Loki・Tempo・Mimir の名称なし。 | migration | — | [出典](https://special.nikkeibp.co.jp/atclh/NXT/26/grafana0220/) |
| J25 個人<br>2025-06-15 | 自前。loki・tempo | 検証。タスク数は 1 に制限<br>注: 検証記事。更新は 2025-10-12。 | serverless、correlation | exemplar の設定が AWS 上でうまくいかない；AMG は IP を固定できず NLB で遮断しきれない；2 タスク以上でデータ不整合（作者は本番は EKS を推奨） | [出典](https://qiita.com/ht_okg/items/39c6bc76fd79b214ed6e) |
| R01 Grafana Labs<br>日付なし | 自前。mimir・tempo | 記載なし<br>注: 事案は 2023 年 3 月の Mimir 最大クラスタの件。講演日の記載なし。 | query-protection | query of death；Tempo の OOM | [出典](https://grafana.com/events/grafanacon/2026/agenda/operating-mimir-tempo-at-scale) |
| R02 JAXA<br>2026-04-01 | 運用形態の記載なし。grafana | 記載なし<br>注: Grafana の変数機能と JAXA 製プラグインが主役。Loki は Web サーバーログの言及のみ。 | — | — | [出典](https://grafana.com/ja/blog/jaxa-s-lunar-mission-instant-landing-attitude-analysis-with-grafana/) |
| R03 インターステラテクノロジズ<br>2026-09-18 | 運用形態の記載なし。grafana | 記載なし<br>注: InfluxDB と Grafana Live が中心。登壇は 09-07。 | — | — | [出典](https://dev.classmethod.jp/articles/grafanameetup10-ist-report/) |
| R04 Blinkit ほか 3 社（Paradigm、Houzz、Exabeam）<br>2023-12-05 | Grafana Cloud。loki | Blinkit は月最大 60TB のログ。移行元: ELK（Blinkit） | migration | — | [出典](https://grafana.com/blog/log-management-with-grafana-cloud-4-observability-experts-share-their-move-from-oss-to-grafana-cloud-logs/) |
| R05 LexisNexis<br>2025-02-11 | Grafana Cloud。grafana | 4 か月で移行。コスト 50% 超減。クエリ 30 秒から 1 秒未満（一部のユースケース）。移行元: Datadog<br>注: ページの日付は 02-11（URL は 02/10）。 | migration、cost-control | — | [出典](https://grafana.com/blog/2025/02/10/from-datadog-to-grafana-cloud-why-companies-migrate-and-how-it-changes-business-for-the-better/) |
| R06 MiQ<br>日付なし | Grafana Cloud。grafana | 送信量を約 80% 削減（手作業の整理による）<br>注: 記事内に数字の食い違いあり（対応時間の削減、費用、ツール数）。 | cost-control | — | [出典](https://grafana.com/success/miq/) |

## 型ごとの件数

| 軸 | 型 | 件数 |
|---|---|---|
| connect | logs-to-metrics（ログからメトリクスを作る） | 1 |
| connect | traces-to-metrics（トレースからメトリクスを作る） | 2 |
| connect | correlation（トレースとログの相関（exemplar を含む）） | 3 |
| connect | profiles（継続プロファイリング） | 2 |
| connect | slo-alerting（SLO とアラート、自動ロールバック） | 2 |
| guard | multi-tenant（マルチテナントと上限） | 7 |
| guard | cardinality（カーディナリティの削減） | 6 |
| guard | sampling（サンプリング） | 3 |
| guard | cost-control（費用の統制） | 17 |
| guard | query-protection（重いクエリからの保護とキャッシュ） | 3 |
| platform | migration（他の製品からの移行） | 20 |
| platform | self-hosted-scale（自前運用の規模と調整） | 9 |
| platform | serverless（Lambda や Fargate からの送信） | 2 |
| platform | as-code（設定のコード化） | 4 |
| platform | ai-agent（MCP や AI アシスタント） | 3 |

## 日本の公開事例で見つからなかったもの

- **Lambda からの送信**: 日本の本番事例は見つからなかった。W07（Property Finder、海外）は数千の Lambda を持つが、送信方法の記述ではない。探した範囲: 第 1・2 回の調査で出た日本の資料 25 件と、メルカリ、ZOZO、DeNA、freee、SmartHR、リクルート、楽天、LayerX など 23 社の技術ブログの検索結果。存在しないとは断定しない。
- **Fargate の Alloy サイドカー**: J06（フューチャーアーキテクト）は Alloy を ECS Fargate で動かすが、記事に「サイドカー」の語はない。海外の W05（Ocado）は Fluent Bit サイドカー。J25 は Fargate の 1 コンテナに同居させた検証。日本の本番事例としては見つからなかった。
- **本番での exemplar**: 日本の事例で、本番で exemplar を使った記述は見つからなかった。J25（個人の検証）は exemplar が AWS 上で動かなかったと書く。J13（GO 第 3 話）は trace_id をログに出す形で、exemplar の記載なし。
- **Tempo の span metrics**: 日本の事例で span metrics の記述は見つからなかった。近い例は J17（ABEMA）の TraceQL によるエラースパン数のメトリクス化で、span metrics ではない。J13 は記載なし。海外の W11（Apify）は OTel Collector 内でトレースをメトリクス化している。
- **SRE NEXT、CloudNative Days、Platform Engineering Kaigi、JAWS-UG**: LGTM の顧客事例の発表は検索に出なかった（Grafana Labs の SRE NEXT 2026 資料は Loki の設計解説で、顧客事例ではない）。ObservabilityCON Tokyo 2025 は J21 以外を確認できなかった。

## 読むときの注意

- 出典どうしで数字が食い違う場合は、両方を書いています（Unity は題名 1.5 億・本文約 2 億、Delivery Hero は人数が 2,000 超・約 3,100・約 5,000）。
- R04 は 4 社の合同記事なので、1 組織として数えています。
- LY Corporation の 2 件は繁体字版のページを読みました。日本語版の URL は 404 でした。
- 公開日がページに無いものは「日付なし」としています。
- 「つなぐ」の型に入れた 8 件（J01、J13、J17、J19、J20、J25、W04、W11）と、ほかの 7 件（J03、J06、J09、J12、J15、W08、W12）は、表にまとめたあとで出典のページをもう一度開き、内容を照合しました。
