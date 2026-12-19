"""E3: トレースからメトリクスを作る 3 方式の比較（classic / native / TraceQL metrics）。

同じスパンを、テナント e03-classic（classic のみ）と e03-native（native のみ）の両方へ送る。
TraceQL metrics は、送ったスパンをそのまま問い合わせのときに数える（e03-classic のスパンを使う）。
結果は results/e03.json。
"""
import datetime
import json
import os
import sys
import time

import common as c

SEED = int(os.environ.get("E03_SEED", "20261220"))
PER_SEC = int(os.environ.get("E03_PER_SEC", "300"))
SECONDS = int(os.environ.get("E03_SECONDS", "240"))
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OUT = os.environ.get("E03_OUT", os.path.join(ROOT, "results", "e03.json"))
T_CLASSIC, T_NATIVE = "e03-classic", "e03-native"

started = time.time()
run_id = "e03-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
total = PER_SEC * SECONDS
print(f"RUN_ID={run_id} spans={total} seed={SEED}")
spans = c.build_spans(SEED, total, run_id)
n_err = sum(s["err"] for s in spans)
print(f"エラー率 {n_err / total:.3%}（free かつ {c.BIAS_REGION} 以外 / 以内は別集計）")


def cumulative_calls(tenant, at):
    v, _ = c.mimir_scalar(tenant, f'sum(last_over_time(traces_spanmetrics_calls_total{{service="{c.SERVICE}"}}[30m]))', at)
    return v or 0.0


base = {t: cumulative_calls(t, time.time()) for t in (T_CLASSIC, T_NATIVE)}
print("基準（送信前の累計）:", base)

t0_send = time.time()
first, last, rejected = c.send_load(spans, [T_CLASSIC, T_NATIVE], PER_SEC, SECONDS, run_id)
print(f"送信完了 rejected={rejected}")

# Mimir に全スパンぶんが届くまで待つ（累計の増分が送った本数になるまで）
reached = {}
deadline = time.time() + 240
while time.time() < deadline and len(reached) < 2:
    for t in (T_CLASSIC, T_NATIVE):
        if t in reached:
            continue
        cur = cumulative_calls(t, time.time())
        delta = cur - base[t] if cur >= base[t] else cur  # 系列が作り直されて累計が戻った場合
        if round(delta) >= total:
            reached[t] = delta
    time.sleep(5)
print("Mimir に到達:", reached)

visible_lag, visible_count = c.wait_tempo_count(T_CLASSIC, run_id, first - 60, last + 60, total, last)
print(f"TraceQL metrics が {visible_count} 件を数えた（最後の送信から {visible_lag} 秒）")
at = time.time()
w = int(at - (first - 30)) + 1
print(f"評価時刻 at={at:.0f} 窓 W={w}s")

# ---- 方式ごとの測定 ----
methods, truth = c.measure_methods(
    spans, run_id, {"classic": T_CLASSIC, "native": T_NATIVE, "traceql": T_CLASSIC},
    first, last, at, w, timing_n=7)

# 系列数
sc_classic = c.series_counts(T_CLASSIC, at)
sc_native = c.series_counts(T_NATIVE, at)
combos = {(s["method"], s["route"], s["err"]) for s in spans}
methods["classic"]["series"] = sum(sc_classic.values())
methods["classic"]["series_by_name"] = sc_classic
methods["native"]["series"] = sum(sc_native.values())
methods["native"]["series_by_name"] = sc_native
methods["traceql"]["series"] = 0
methods["traceql"]["series_by_name"] = {}
calls = sc_classic.get("traces_spanmetrics_calls_total", 0)
methods["classic"]["series_per_combination"] = round(methods["classic"]["series"] / calls, 2) if calls else None
methods["native"]["series_per_combination"] = round(
    methods["native"]["series"] / max(sc_native.get("traces_spanmetrics_calls_total", 0), 1), 2)

# バケット
tempo_defaults = [0.002 * 2 ** k for k in range(14)]
r, _ = c.mimir_query(T_CLASSIC, "count by (le) (traces_spanmetrics_latency_bucket)", at)
le_values = sorted(float(x["metric"]["le"]) for x in r if x["metric"]["le"] != "+Inf")
has_inf = any(x["metric"]["le"] == "+Inf" for x in r)
methods["classic"]["buckets"] = {"boundaries_seconds": le_values, "count_with_inf": len(le_values) + (1 if has_inf else 0)}
nb = c.native_bucket_stats(T_NATIVE, at)
methods["native"]["buckets"] = nb
methods["native"]["config"] = {"native_histogram_bucket_factor": 1.1, "native_histogram_max_bucket_number": 100,
                               "native_histogram_min_reset_duration": "15m（既定）"}

# 数の確認: TraceQL が見た件数と、Mimir の増分
tempo_count = visible_count
cnt, _ = c.mimir_scalar(T_CLASSIC, f'sum(increase(traces_spanmetrics_calls_total{{service="{c.SERVICE}"}}[{w}s]))', at)

measurements = {
    "spans_sent": total,
    "send_seconds": SECONDS,
    "send_rate_per_sec": PER_SEC,
    "error_rate": round(n_err / total, 4),
    "dimension_combinations": len(combos),
    "dimension_combinations_note": "span_name（メソッド＋ルート）と status_code の組み合わせ。service は 1 つ",
    "truth_seconds": {k: {n: round(v, 6) for n, v in d2.items()} for k, d2 in truth.items()},
    "tempo_traceql_count": tempo_count,
    "tempo_traceql_visible_after_last_send_sec": visible_lag,
    "mimir_increase_count": round(cnt, 1) if cnt else None,
    "default_classic_boundaries_seconds": tempo_defaults,
    "methods": methods,
}

# ---- 確認 ----
checks = []


def chk(name, ok, detail):
    checks.append({"name": name, "pass": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + " : " + detail)


chk("送った全スパンを Tempo が受け付けた", rejected == 0, f"rejected={rejected}")
chk("全スパンが classic の Mimir に届いた", T_CLASSIC in reached, f"累計の増分={reached.get(T_CLASSIC)} 期待={total}")
chk("全スパンが native の Mimir に届いた", T_NATIVE in reached, f"累計の増分={reached.get(T_NATIVE)} 期待={total}")
chk("TraceQL metrics が数えた件数が送った本数と同じ", round(tempo_count) == total, f"{tempo_count} / {total}")
chk("classic のバケット境界が 2ms から 2 倍刻みの 14 個", [round(x, 6) for x in le_values] == [round(x, 6) for x in tempo_defaults],
    f"{le_values}")
chk("native のバケット数が上限 100 以下", nb["per_series_max"] is not None and nb["per_series_max"] <= 100, str(nb))
chk("classic の系列数が native より多い", methods["classic"]["series"] > methods["native"]["series"],
    f"classic={methods['classic']['series']} native={methods['native']['series']}")
for m, bound in (("classic", 1.0), ("traceql", 1.0), ("native", 0.10)):
    # 理論上の上限: 2 倍幅のバケットは最大でほぼ 100%、native（伸び率 1.1）はおよそ 10% 以内
    worst = max(methods[m]["quantile_error"].values())
    chk(f"{m} の分位点の誤差が理論上の上限（{bound:.0%}）以内", worst <= bound, f"最大 {worst:.3%}")

notes = [
    "テナントの上書きは defaults と混ざらない。ingestion の上限も書かないと 429 になる（rate_limit_bytes が 0 になる）",
    "increase() は系列の作成直後に外挿が働く。窓の始めを送信開始の 30 秒前にして影響を小さくしている",
    "TraceQL metrics の分位点は 2 の冪のバケットを対数補間する。誤差の出方は README を参照",
    "Mimir に届く時刻は collection_interval（15 秒）単位。送信完了後に累計が送った本数になるまで待っている",
]
result = {
    "experiment": "e03",
    "title": "トレースからメトリクスを作る 3 方式（classic / native / TraceQL metrics）の比較",
    "ran_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "duration_sec": int(time.time() - started),
    "versions": {"tempo": "3.1.2", "mimir": "3.2.7"},
    "params": {"seed": SEED, "spans_per_sec": PER_SEC, "seconds": SECONDS, "run_id": run_id,
               "tenants": [T_CLASSIC, T_NATIVE], "focus_route": c.FOCUS_ROUTE, "increase_window_seconds": w},
    "measurements": measurements,
    "checks": checks,
    "notes": notes,
}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
print("結果:", OUT)
sys.exit(0 if all(x["pass"] for x in checks) else 1)
