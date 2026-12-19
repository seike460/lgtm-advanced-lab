# E8: SLO の複数ウィンドウ・バーンレートアラート

同じ障害でも、アラートの作り方で、気づく早さと解除の早さが変わります。
Mimir の ruler に 3 つのルールを載せ、発火と解除の時刻を実測して、理論値と比べました。

## 結果（results/e08.json、1 回の実行は約 20 分）

障害は、エラー率 2%（バーンレート 20）を 8 分間流したものです。

| ルール | 発火（障害の開始から） | 理論値 | 解除（復旧から） | 理論値 |
| --- | --- | --- | --- | --- |
| 複数ウィンドウ（5 分 かつ 25 秒） | 217 秒 | 216 秒 | 12 秒 | 7 秒 |
| 長い窓だけ（5 分） | 217 秒 | 216 秒 | 92 秒 | 84 秒 |
| 素朴なしきい値（1 分で 1% 超が 2 分） | 153 秒 | 150 秒 | 32 秒 | 30 秒 |

- 複数ウィンドウは、長い窓だけと同じ時刻に発火し、80 秒早く解除されました。
- 素朴なしきい値は 64 秒早く発火しました。ただし、バーンレート 14.4 を超えない小さな障害にも反応します。しきい値 1% は、バーンレートでは 10 倍です。
- 実測と理論値の差は、発火で 1〜3 秒、解除で 2〜8 秒でした。評価（5 秒）、収集（5 秒）、2 秒ごとの観測の遅れで説明できる範囲です。
- ルールの評価間隔は、最小・中央値・最大のすべてが 5.0 秒でした（244 回）。Mimir の ruler は 5 秒の `interval` をそのまま受け付けました。
- alertmanager（テナント `e08-slo`）には、3 つとも active として届きました。受け先の webhook は存在しない URL なので、通知の到達までは確かめていません。

## 仕組み

```
発生器（100 件/秒、エラー率は予定表どおり）
  → Prometheus（5 秒ごとに取得）→ remote write（X-Scope-OrgID: e08-slo）→ Mimir
Mimir ruler（5 秒ごとに評価）→ ALERTS と alerts API、alertmanager
measure.py（2 秒ごとに alerts API を見る）→ results/e08.json
```

- 予定表: 平常 300 秒（0.05%）→ 障害 480 秒（2%）→ 復旧 360 秒（0.05%）。
- 時間は 1/12 に縮めています。SRE Workbook の「1 時間と 5 分で 14.4 倍」を「5 分と 25 秒」にしました。
- 平常を 300 秒置くのは、長い窓を満たすためです。短い予定表（平常 60 秒）では、窓にデータが 203 秒分しかなく、発火が 143 秒に早まりました（別の実行での観察です）（理論の 216 秒より 73 秒早い）。窓が満ちる前の値は理論と合いません。

## ルール

`rules.yaml` の全文です。`__RUN_ID__` は実行ごとに置き換えます。実行ごとの ID で系列を分け、過去の実行のデータと混ざらないようにしています。

```yaml
name: e08-slo-burn
interval: 5s
rules:
  - record: slo:error_ratio:rate5m
    expr: sum(rate(demo_requests_total{code="error",run_id="__RUN_ID__"}[5m])) / sum(rate(demo_requests_total{run_id="__RUN_ID__"}[5m]))
  - record: slo:error_ratio:rate25s
    expr: sum(rate(demo_requests_total{code="error",run_id="__RUN_ID__"}[25s])) / sum(rate(demo_requests_total{run_id="__RUN_ID__"}[25s]))
  - record: slo:error_ratio:rate1m
    expr: sum(rate(demo_requests_total{code="error",run_id="__RUN_ID__"}[1m])) / sum(rate(demo_requests_total{run_id="__RUN_ID__"}[1m]))
  - record: slo:burn_rate:rate5m
    expr: slo:error_ratio:rate5m / 0.001
  - record: slo:burn_rate:rate25s
    expr: slo:error_ratio:rate25s / 0.001
  - alert: BurnMultiWindow
    expr: slo:burn_rate:rate5m > 14.4 and slo:burn_rate:rate25s > 14.4
    labels: {severity: page}
  - alert: BurnLongOnly
    expr: slo:burn_rate:rate5m > 14.4
    labels: {severity: page}
  - alert: NaiveThreshold
    expr: slo:error_ratio:rate1m > 0.01
    for: 2m
    labels: {severity: page}
```

ruler API には、`groups:` で包まず、rule group 1 つ分をそのまま `POST /prometheus/config/v1/rules/<namespace>` へ送ります。

## 理論値

長い窓を W、しきい値を T、実際のバーンレートを B とします（T と B はエラー率に換算した値）。

- 発火: 障害の開始から約 W×T/B。5 分の窓なら 300×0.0144/0.02 = 216 秒。
- 解除（短い窓あり）: 復旧から約 短い窓×(1−T/B)。25×(1−0.72) = 7 秒。
- 解除（短い窓なし）: 復旧から約 W×(1−T/B)。300×0.28 = 84 秒。
- 素朴なしきい値: 発火は `for`（120 秒）＋ 1 分窓 ×(0.01/0.02) = 150 秒。解除は 60×(1−0.5) = 30 秒。

式の確かめ方は 2 つです。

1. `measure.py` の `simulate()` が、遅れのない理想の窓を 0.1 秒刻みで作り、平常の底（0.05%）も含めて条件を判定します。結果は 213.9 秒、7.2 秒、86.2 秒、149.3 秒、30.8 秒でした。式との差は 3 秒以内です。差は、平常のエラー率が窓の平均を少し押し上げるぶんです。
2. 実測との差は、発火で 1〜3 秒、解除で 2〜8 秒でした。

## 落とし穴

- **ruler の評価遅延は既定で 1 分**です。`ruler_evaluation_delay_duration` を 0 にしないと、記録されるサンプルの時刻が 1 分遅れ、発火も 1 分遅れます。症状は、`lastEvaluation` は今なのに、recording rule の系列の最新サンプルが約 62 秒前になることでした。このテナントだけ `config/mimir/runtime.yaml` で `0s` にしました。本番で下げるときは、取り込みの遅れ（remote write の遅延）を見込んでください。
- 窓が満ちる前は理論と合いません。上の「仕組み」を参照してください。起動直後の約 15 秒は、サンプルが少なく、長い窓のルールが誤って発火することがあります（`warmup_false_alerts`）。今回の実行では、誤った発火はありませんでした。
- 平常のエラー率が低いと、カウンターは 20 秒に 1 回しか増えません。25 秒の短い窓では、エラー率が約 0.05〜0.06% の間で揺れます。バーンレートのしきい値には届かないので、判定には影響しませんでした。
- テナントに alertmanager の設定を入れた直後は、`/alertmanager/api/v2/alerts` が数秒、406 を返すことがありました（"Not initializing the Alertmanager"）。`measure.py` は取り直しています。
- Mimir は `rule group` の評価間隔に下限を設けていませんでした。5 秒で動きました（確かめた範囲は 5 秒だけです）。
- 評価間隔の最小・最大は、以前は初回の未評価（`0001-01-01`）を拾う誤りがあり、null になっていました。`measure.py` を直したあとの今回の実行では、最小・最大とも 5.0 秒が入っています。

## 動かし方

```bash
# Mimir（compose/mimir.yaml）が起動済みであること
bash experiments/e08-slo-burn/run.sh
# 短い予定表で動作だけ見る（窓が満ちないので理論とは合わない）
E08_SCHEDULE=normal:60:0.0005,outage:120:0.02,recovery:90:0.0005 E08_OUT=/tmp/e08-dev.json bash experiments/e08-slo-burn/run.sh
```

終了コードは、`checks` に失敗が 1 つでもあれば 1 です。`run.sh` は終わりに `down -v` します。ホスト側のポートは `127.0.0.1:13808`（発生器の `/schedule`）です。

## 参照した資料

- Google SRE Workbook, Alerting on SLOs: https://sre.google/workbook/alerting-on-slos/
- Mimir v3.2 HTTP API（ruler、alertmanager）: https://grafana.com/docs/mimir/v3.2.x/references/http-api/
- Mimir v3.2 設定パラメーター（`ruler_evaluation_delay_duration`）: https://grafana.com/docs/mimir/v3.2.x/configure/configuration-parameters/
- Mimir ruler: https://grafana.com/docs/mimir/v3.2.x/references/architecture/components/ruler/
