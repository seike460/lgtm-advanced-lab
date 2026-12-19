"""E4: TraceQL metrics の精度・表現力・応答時間（span metrics の 3 方式と比べる）。

E3 と同じ分布のスパンを、テナント e04-traceql（classic と native の両方を出す）と
e04-dims（classic のみ、次元に customer_tier と region を足す）へ送る。
結果は results/e04.json。
"""
import datetime
import json
import math
import os
import statistics
import sys
import time
from collections import Counter

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "e03-span-metrics"))
import common as c  # noqa: E402

SEED = int(os.environ.get("E04_SEED", "20261220"))
PER_SEC = int(os.environ.get("E04_PER_SEC", "300"))
SECONDS = int(os.environ.get("E04_SECONDS", "240"))
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
OUT = os.environ.get("E04_OUT", os.path.join(ROOT, "results", "e04.json"))
T_MAIN, T_DIMS = "e04-traceql", "e04-dims"
TIMING_N = 7

started = time.time()
run_id = "e04-" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
total = PER_SEC * SECONDS
print(f"RUN_ID={run_id} spans={total} seed={SEED}")
spans = c.build_spans(SEED, total, run_id)
checks = []


def chk(name, ok, detail):
    checks.append({"name": name, "pass": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + " : " + detail)


def cumulative_calls(tenant, at):
    v, _ = c.mimir_scalar(tenant, f'sum(last_over_time(traces_spanmetrics_calls_total{{service="{c.SERVICE}"}}[30m]))', at)
    return v or 0.0


base = {t: cumulative_calls(t, time.time()) for t in (T_MAIN, T_DIMS)}
first, last, rejected = c.send_load(spans, [T_MAIN, T_DIMS], PER_SEC, SECONDS, run_id)
print(f"送信完了 rejected={rejected}")
reached = {}
deadline = time.time() + 240
while time.time() < deadline and len(reached) < 2:
    for t in (T_MAIN, T_DIMS):
        if t in reached:
            continue
        cur = cumulative_calls(t, time.time())
        delta = cur - base[t] if cur >= base[t] else cur
        if round(delta) >= total:
            reached[t] = delta
    time.sleep(5)
visible_lag, visible_count = c.wait_tempo_count(T_MAIN, run_id, first - 60, last + 60, total, last)
print(f"TraceQL metrics が {visible_count} 件を数えた（最後の送信から {visible_lag} 秒）")
at = time.time()
w = int(at - (first - 30)) + 1
qs, qe = first - 30, last + 30
span_secs = qe - qs
print(f"評価 at={at:.0f} W={w}s 問い合わせ窓={span_secs:.0f}s")
chk("全スパンが Mimir の 2 テナントに届いた", len(reached) == 2, f"{reached} 期待={total}")
chk("全スパンを Tempo が受け付けた", rejected == 0, f"rejected={rejected}")

FILT = c.traceql_filter(run_id)
FILT_ERR = FILT[:-2] + " && status = error }"

# ---- 1. 3 方式の分位点（E3 と同じ形） ----
methods, truth = c.measure_methods(
    spans, run_id, {"classic": T_MAIN, "native": T_MAIN, "traceql": T_MAIN}, first, last, at, w, timing_n=TIMING_N)
sc_main = c.series_counts(T_MAIN, at)
classic_series = sum(v for k, v in sc_main.items() if k not in c.NATIVE_NAMES)
native_series = sum(v for k, v in sc_main.items() if k not in c.CLASSIC_NAMES)
methods["classic"]["series"] = classic_series
methods["native"]["series"] = native_series
methods["traceql"]["series"] = 0
methods["classic"]["series_by_name"] = {k: v for k, v in sc_main.items() if k not in c.NATIVE_NAMES}
methods["native"]["series_by_name"] = {k: v for k, v in sc_main.items() if k not in c.CLASSIC_NAMES}
methods["traceql"]["series_by_name"] = {}
# quantile_over_time の誤差が「2 の冪バケット＋対数補間」と合うかを、送った値から再現して確かめる
def log2_bucket_quantile(durs_ns, q):
    """src-tempo.md の説明どおり: duration(ns) を 2 の冪へ切り上げて数え、バケット間を対数補間する。"""
    cnt = Counter(2 ** math.ceil(math.log2(d)) for d in durs_ns if d >= 2)
    keys = sorted(cnt)
    target = q * sum(cnt.values())
    acc = 0.0
    prev_ub = None
    for ub in keys:
        if acc + cnt[ub] >= target:
            if acc + cnt[ub] == target or prev_ub is None:
                return ub / 1e9
            frac = (target - acc) / cnt[ub]
            lb = ub / 2
            return math.exp(math.log(lb) + frac * (math.log(ub) - math.log(lb))) / 1e9
        acc += cnt[ub]
        prev_ub = ub
    return keys[-1] / 1e9


durs_ns = [s["dur_ns"] for s in spans]
model = {n: log2_bucket_quantile(durs_ns, q) for n, q in zip(c.QNAMES, c.QS)}
model_vs_actual = {n: round(abs(model[n] - methods["traceql"]["quantile_seconds"][n]) / methods["traceql"]["quantile_seconds"][n], 5)
                   for n in c.QNAMES}
print("2 冪バケット＋対数補間の再現との差:", model_vs_actual)

# ---- 2. 次元にしていない属性での集計 ----
def instant(q, start=qs, end=qe, tenant=T_MAIN):
    return c.tempo_metrics(tenant, q, start, end)


def by_labels(d, keys):
    out = {}
    for s in d.get("series", []):
        lm = c.label_map(s)
        out[tuple(lm.get(k) for k in keys)] = s["value"]
    return out


def true_counts(keyf, pred=lambda s: True):
    return Counter(keyf(s) for s in spans if pred(s))


rate_by = {}
for label, keys, keyf in (
    ("tier", ["span.customer_tier"], lambda s: (s["tier"],)),
    ("region", ["span.region"], lambda s: (s["region"],)),
    ("tier_region", ["span.customer_tier", "span.region"], lambda s: (s["tier"], s["region"])),
):
    q = FILT + " | rate() by (" + ", ".join(keys) + ")"
    d, _ = instant(q)
    est = by_labels(d, keys)
    tc = true_counts(keyf)
    errs = {g: abs(est.get(g, 0) - n / span_secs) / (n / span_secs) for g, n in tc.items()}
    # rate() の分母が窓の長さと違うことがある（README の落とし穴）。実際の分母を、件数の合計 ÷ rate の合計で求める
    eff = sum(tc.values()) / sum(est.values())
    errs_eff = {g: abs(est.get(g, 0) * eff - n) / n for g, n in tc.items()}
    ms = c.timings(lambda: instant(q), TIMING_N)
    rate_by[label] = {"query": q, "groups": len(tc), "groups_returned": len(est),
                      "window_seconds": round(span_secs, 1), "effective_denominator_seconds": round(eff, 1),
                      "max_relative_error_vs_window": round(max(errs.values()), 6),
                      "max_relative_error": round(max(errs_eff.values()), 6), "query_ms": ms}
    print(f"  rate() by {label}: 組 {len(tc)} 分母 {eff:.1f}s（窓 {span_secs:.0f}s）比の最大相対誤差 {max(errs_eff.values()):.4%} {ms['median']} ms")
# count_over_time は件数そのもの
d, _ = instant(FILT + " | count_over_time() by (span.customer_tier)")
cot = by_labels(d, ["span.customer_tier"])
tc = true_counts(lambda s: (s["tier"],))
rate_by["count_over_time_tier_exact"] = all(round(cot.get(g, -1)) == n for g, n in tc.items())

# ---- 3. 集計どうしの四則演算でエラー率 ----
def ratio_q(keys=None):
    by = f" by ({', '.join(keys)})" if keys else ""
    return f"({FILT_ERR} | rate(){by}) / ({FILT} | rate(){by})"


error_ratio = {}
tot_all, tot_err = len(spans), sum(s["err"] for s in spans)
d, _ = instant(ratio_q())
v = list(by_labels(d, []).values())[0]
error_ratio["overall"] = {"truth": round(tot_err / tot_all, 6), "traceql": round(v, 6),
                          "abs_diff": round(abs(v - tot_err / tot_all), 8), "query": ratio_q()}
for label, keys, keyf in (
    ("by_tier", ["span.customer_tier"], lambda s: (s["tier"],)),
    ("by_tier_region", ["span.customer_tier", "span.region"], lambda s: (s["tier"], s["region"])),
):
    q = ratio_q(keys)
    try:
        d, _ = instant(q)
        est = by_labels(d, keys)
        tc_all = true_counts(keyf)
        tc_err = true_counts(keyf, lambda s: s["err"])
        diffs = {g: abs(est.get(g, 0) - tc_err.get(g, 0) / n) for g, n in tc_all.items()}
        ms = c.timings(lambda: instant(q), TIMING_N)
        error_ratio[label] = {"supported": True, "groups": len(tc_all), "groups_returned": len(est),
                              "max_abs_diff": round(max(diffs.values()), 8), "query_ms": ms, "query": q}
    except Exception as ex:  # noqa: BLE001 - 失敗もそのまま記録する
        error_ratio[label] = {"supported": False, "error": str(ex)[:300], "query": q}
    print(f"  エラー率 {label}: {error_ratio[label].get('max_abs_diff')} {error_ratio[label].get('supported')}")
error_ratio["overall"]["query_ms"] = c.timings(lambda: instant(ratio_q()), TIMING_N)

# ---- 4. compare() で偏りを見つける ----
cq = FILT + " | compare({status = error})"
d, compare_ms_first = instant(cq)
sel, selt, bas, bast = {}, {}, {}, {}
for s in d["series"]:
    lm = c.label_map(s)
    mt = lm.pop("__meta_type")
    (k, v), = lm.items()
    {"selection": sel, "selection_total": selt, "baseline": bas, "baseline_total": bast}[mt][(k, v)] = s["value"]
trivial = {"status", "statusMessage", "span.http.response.status_code"}
rows = []
for (k, v), n in sel.items():
    if v == "nil" or k in trivial or k.startswith("span.lab") or k in {"name", "rootName", "span.http.route", "span.http.request.method"}:
        continue
    bn = bas.get((k, v), 0)
    st = selt.get((k, "nil")) or sum(x for (kk, _), x in sel.items() if kk == k)
    bt = bast.get((k, "nil")) or sum(x for (kk, _), x in bas.items() if kk == k)
    frac_sel = n / st
    frac_base = bn / bt if bt else 0
    rows.append({"attribute": k, "value": v, "selection": n, "baseline": bn,
                 "selection_share": round(frac_sel, 4), "baseline_share": round(frac_base, 4),
                 "ratio": round(frac_sel / frac_base, 3) if frac_base else None})
by_share_diff = sorted(rows, key=lambda r: r["selection_share"] - r["baseline_share"], reverse=True)
by_count = sorted(rows, key=lambda r: r["selection"], reverse=True)
def rank_of(lst, attr, val):
    for i, r in enumerate(lst, 1):
        if r["attribute"] == attr and r["value"] == val:
            return i
    return None
cmp_res = {
    "query": cq,
    "top_by_share_difference": by_share_diff[:6],
    "rank_by_share_difference": {"free": rank_of(by_share_diff, "span.customer_tier", c.BIAS_TIER),
                                 "ap-northeast-3": rank_of(by_share_diff, "span.region", c.BIAS_REGION)},
    "rank_by_selection_count": {"free": rank_of(by_count, "span.customer_tier", c.BIAS_TIER),
                                "ap-northeast-3": rank_of(by_count, "span.region", c.BIAS_REGION)},
    "query_ms": c.timings(lambda: instant(cq), TIMING_N),
    "series_returned": len(d["series"]),
    "note": "status、statusMessage、http.response.status_code は、エラーを選んだ時点で当然偏るので除いて順位を出した",
}
print("  compare 上位:", [(r["attribute"], r["value"], r["selection_share"], r["baseline_share"]) for r in by_share_diff[:4]])

# ---- 5. 窓を変えたときの応答時間 ----
scaling = []
dur_send = last - first
for frac in (0.25, 0.5, 1.0):
    st = last + 30 - dur_send * frac - 30 if frac < 1 else qs
    en = qe
    dq, _ = instant(FILT + " | count_over_time()", st, en)
    n_in = round(sum(s["value"] for s in dq.get("series", [])))
    q_p99 = FILT + " | quantile_over_time(duration, .99)"
    q_by = FILT + " | rate() by (span.customer_tier, span.region)"
    wi = int(at - st) + 1
    scaling.append({
        "fraction": frac, "window_seconds": round(en - st), "spans_in_window": n_in,
        "traceql_quantile_ms": c.timings(lambda: instant(q_p99, st, en), TIMING_N),
        "traceql_rate_by_ms": c.timings(lambda: instant(q_by, st, en), TIMING_N),
        "span_metrics_classic_p99_ms": c.timings(lambda: c.mimir_query(T_MAIN, c.promql_quantile("classic", 0.99, wi), at), TIMING_N),
    })
    print(f"  窓 {frac}: {n_in} 本 TraceQL p99 {scaling[-1]['traceql_quantile_ms']['median']} ms / "
          f"span metrics {scaling[-1]['span_metrics_classic_p99_ms']['median']} ms")

# 同じテナントに残っている過去の実行も含めて、スパンの本数をさらに増やす（run_id で絞らない）
scaling_wide = []
now_w = time.time()
for minutes in (15, 30, 60, 120):
    st, en = now_w - minutes * 60, now_w
    base_q = '{ resource.service.name = "%s" }' % c.SERVICE
    dq, _ = instant(base_q + " | count_over_time()", st, en)
    n_in = round(sum(x.get("value", 0) for x in dq.get("series", [])))
    row = {"window_minutes": minutes, "spans_in_window": n_in}
    for label, q in (("quantile", base_q + " | quantile_over_time(duration, .99)"),
                     ("rate_by", base_q + " | rate() by (span.customer_tier, span.region)")):
        ts = c.timings(lambda: instant(q, st, en), TIMING_N)
        row[f"traceql_{label}_ms"] = ts
    dm, _ = instant(base_q + " | quantile_over_time(duration, .99)", st, en)
    row["tempo_metrics"] = dm.get("metrics")
    scaling_wide.append(row)
    print(f"  過去 {minutes} 分: {n_in} 本 p99 {row['traceql_quantile_ms']['median']} ms rate_by {row['traceql_rate_by_ms']['median']} ms")

# ---- 6. 同じ問いを span metrics で答える（次元を足す） ----
sc_dims = c.series_counts(T_DIMS, at)
dims_series = sum(sc_dims.values())
combos_base = {(s["method"], s["route"], s["err"]) for s in spans}
combos_dims = {(s["method"], s["route"], s["err"], s["tier"], s["region"]) for s in spans}
per_combo = sum(sc_dims.values()) / max(sc_dims.get("traces_spanmetrics_calls_total", 1), 1)
# 次元を足していない classic だけのテナント相当の系列数（同じ e04-traceql の classic 側）
base_classic_series = classic_series
def mq_group(q):
    r, _ = c.mimir_query(T_DIMS, q, at)
    return r
r = mq_group(f'sum by (customer_tier)(increase(traces_spanmetrics_calls_total{{service="{c.SERVICE}"}}[{w}s]))')
est_tier = {x["metric"]["customer_tier"]: float(x["value"][1]) for x in r}
tc = true_counts(lambda s: (s["tier"],))
sm_tier_err = max(abs(est_tier.get(g[0], 0) - n) / n for g, n in tc.items())
r = mq_group(
    f'sum by (customer_tier)(increase(traces_spanmetrics_calls_total{{service="{c.SERVICE}",status_code="STATUS_CODE_ERROR"}}[{w}s]))'
    f' / sum by (customer_tier)(increase(traces_spanmetrics_calls_total{{service="{c.SERVICE}"}}[{w}s]))')
est_er = {x["metric"]["customer_tier"]: float(x["value"][1]) for x in r}
tce = true_counts(lambda s: (s["tier"],), lambda s: s["err"])
sm_err_diff = max(abs(est_er.get(g[0], 0) - tce.get(g, 0) / n) for g, n in tc.items())
q_dims = f'sum by (customer_tier)(increase(traces_spanmetrics_calls_total{{service="{c.SERVICE}"}}[{w}s]))'
dims_ms = c.timings(lambda: c.mimir_query(T_DIMS, q_dims, at), TIMING_N)
with_dims = {
    "series": dims_series, "series_by_name": sc_dims,
    "series_without_extra_dims_classic": base_classic_series,
    "growth_factor": round(dims_series / base_classic_series, 2) if base_classic_series else None,
    "combinations_without": len(combos_base), "combinations_with": len(combos_dims),
    "series_per_combination": round(per_combo, 2),
    "series_estimate": round(len(combos_dims) * per_combo),
    "series_estimate_formula": "次元の組み合わせの数 × 1 組あたりの系列数（calls と size で 2、classic histogram で 17）",
    "rate_by_tier_max_relative_error": round(sm_tier_err, 5),
    "error_ratio_by_tier_max_abs_diff": round(sm_err_diff, 6),
    "query_ms": dims_ms,
    "extra_dimensions_possible_values": {"customer_tier": len(c.TIERS), "region": len(c.REGIONS)},
}
print(f"  次元を足すと系列 {base_classic_series} → {dims_series}（{with_dims['growth_factor']} 倍）")

# ---- 7. 3.1 の with(...) ヒント（時間があれば） ----
hints = {}
for name, q in (
    ("sample_true", FILT + " | quantile_over_time(duration, .99) with(sample=true)"),
    ("sample_0_25", FILT + " | quantile_over_time(duration, .99) with(sample=0.25)"),
    ("exemplars_true", FILT + " | quantile_over_time(duration, .99) with(exemplars=true)"),
    ("extrapolate_true", FILT + " | rate() with(extrapolate=true)"),
):
    try:
        # instant クエリは exemplar を計算しない（Tempo の仕様）ので、exemplars は range クエリ（step 15 秒）で試す
        d, ms = c.tempo_metrics(T_MAIN, q, qs, qe, step=15) if name == "exemplars_true" else instant(q)
        info = {"works": True, "ms": round(ms, 1), "query": q}
        if name.startswith("sample"):
            info["p99_seconds"] = d["series"][0]["value"] if d.get("series") else None
            info["p99_relative_error"] = round(c.rel_err(info["p99_seconds"], truth["all"]["p99"]), 5) if info["p99_seconds"] else None
        if name == "exemplars_true":
            info["exemplars"] = sum(len(x.get("exemplars", [])) for x in d.get("series", []))
            info["note"] = "range クエリ（step 15 秒）。instant クエリでは 0 件"
        hints[name] = info
    except Exception as ex:  # noqa: BLE001
        hints[name] = {"works": False, "error": str(ex)[:200], "query": q}
    print("  hint", name, hints[name].get("works"))

# 件数
d, _ = instant(FILT + " | count_over_time()")
tempo_count = sum(s["value"] for s in d.get("series", []))
chk("TraceQL metrics が数えた件数が送った本数と同じ", round(tempo_count) == total, f"{tempo_count} / {total}")
chk("rate() by の各組の比率が送った件数と一致（実効の分母で換算して最大相対誤差 0.1% 以下）", all(v["max_relative_error"] <= 0.001 for k, v in rate_by.items() if isinstance(v, dict)),
    str({k: v["max_relative_error"] for k, v in rate_by.items() if isinstance(v, dict)}))
chk("集計どうしの割り算でエラー率が出る", error_ratio["overall"]["abs_diff"] <= 0.001, f"差 {error_ratio['overall']['abs_diff']}")
chk("割り算に by を組み合わせられる", error_ratio["by_tier"].get("supported") and error_ratio["by_tier_region"].get("supported"),
    str({k: error_ratio[k].get("supported") for k in ("by_tier", "by_tier_region")}))
chk("compare() の上位に free と ap-northeast-3 が出る（差の大きさで上位 3 以内）",
    all((x or 99) <= 3 for x in cmp_res["rank_by_share_difference"].values()), str(cmp_res["rank_by_share_difference"]))
chk("次元を足した span metrics のほうが系列が多い", dims_series > base_classic_series, f"{dims_series} > {base_classic_series}")
chk("quantile_over_time の誤差が 2 倍幅バケットの理論上の上限（100%）以内",
    max(methods["traceql"]["quantile_error"].values()) <= 1.0, str(methods["traceql"]["quantile_error"]))
chk("2 冪バケット＋対数補間の再現が実測と 1% 以内で合う", max(model_vs_actual.values()) <= 0.01, str(model_vs_actual))

measurements = {
    "spans_sent": total, "send_seconds": SECONDS, "send_rate_per_sec": PER_SEC,
    "tempo_traceql_visible_after_last_send_sec": visible_lag,
    "error_rate": round(sum(s["err"] for s in spans) / total, 4),
    "truth_seconds": {k: {n: round(v, 6) for n, v in d2.items()} for k, d2 in truth.items()},
    "methods": methods,
    "traceql_bucket_model": {"description": "duration を 2 の冪へ切り上げて数え、バケット間を対数補間する計算を送った値から再現した結果",
                             "model_seconds": {n: round(v, 6) for n, v in model.items()},
                             "relative_difference_from_actual": model_vs_actual},
    "rate_by": rate_by,
    "error_ratio": error_ratio,
    "compare": cmp_res,
    "scaling": scaling,
    "scaling_wide": scaling_wide,
    "span_metrics_with_dimensions": with_dims,
    "hints_3_1": hints,
}
result = {
    "experiment": "e04",
    "title": "TraceQL metrics の精度・表現力・応答時間（span metrics との比較）",
    "ran_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "duration_sec": int(time.time() - started),
    "versions": {"tempo": "3.1.2", "mimir": "3.2.7"},
    "params": {"seed": SEED, "spans_per_sec": PER_SEC, "seconds": SECONDS, "run_id": run_id,
               "tenants": [T_MAIN, T_DIMS], "focus_route": c.FOCUS_ROUTE, "increase_window_seconds": w,
               "bias": {"tier": c.BIAS_TIER, "region": c.BIAS_REGION, "error_rate": c.ERR_BIAS, "base_error_rate": c.ERR_BASE}},
    "measurements": measurements,
    "checks": checks,
    "notes": [
        "TraceQL metrics の rate() は件数を（終了 - 開始）秒で割った値。instant クエリの窓がそのまま分母になる",
        "compare() の baseline には selection が含まれない（baseline_total + selection_total が全体）",
        "テナントの上書きは defaults と混ざらない。dimensions は上書きなので、既存の次元も全部書く",
    ],
}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
print("結果:", OUT)
sys.exit(0 if all(x["pass"] for x in checks) else 1)
