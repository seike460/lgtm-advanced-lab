"""E10 の測定。負荷を送り、3 つの流れのメトリクスを真の値と比べて results/e10.json に書く。標準ライブラリだけ。"""
import json, os, subprocess, sys, threading, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "..", "results", "e10.json")
RPS, SECS, SEED = int(os.environ["RPS"]), int(os.environ["SECONDS_SEND"]), int(os.environ["SEED"])
RUN_ID = time.strftime("%H%M%S", time.gmtime())
MIMIR, TEMPO = "http://127.0.0.1:19009/prometheus/api/v1/query", "http://127.0.0.1:13200"
GW, BE = f"e10-gw-{RUN_ID}", f"e10-be-{RUN_ID}"
SRV = 'span_kind="SPAN_KIND_SERVER"'


def get(url, tenant, params):
    r = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers={"X-Scope-OrgID": tenant})
    return json.load(urllib.request.urlopen(r, timeout=60))


def prom(tenant, q):
    try:
        res = get(MIMIR, tenant, {"query": q})["data"]["result"]
        return float(res[0]["value"][1]) if res else None
    except Exception:
        return None


def tq(tenant, q, start, end):
    try:
        s = get(TEMPO + "/api/metrics/query", tenant, {"q": q, "start": int(start), "end": int(end)})["series"]
        return sum(x.get("value", 0) for x in s)
    except Exception:
        return None


# arm ごとのクエリ。before は OTLP 由来の名前（ラベル service_name、単位 ms）、after と prob は Tempo の名前（ラベル service、単位 s）
ARMS = {
    "before": dict(tenant="e10-before", calls="traces_span_metrics_calls", svc="service_name", lat="traces_span_metrics_duration", scale=1.0),
    "after": dict(tenant="e10-after", calls="traces_spanmetrics_calls_total", svc="service", lat="traces_spanmetrics_latency", scale=1000.0),
    "prob": dict(tenant="e10-prob", calls="traces_spanmetrics_calls_total", svc="service", lat="traces_spanmetrics_latency", scale=1000.0),
}


def arm_total(a, err=False):
    st = ',status_code="STATUS_CODE_ERROR"' if err else ""
    return prom(a["tenant"], f'sum({a["calls"]}{{{a["svc"]}="{GW}",{SRV}{st}}})')


def arm_q(a, p):
    v = prom(a["tenant"], f'histogram_quantile({p}, sum({a["lat"]}{{{a["svc"]}="{GW}",{SRV}}}))')
    return None if v is None else v * a["scale"]


# 最初にメトリクスが見えるまでの時間（送信中に別スレッドで測る）
first_seen, t_start = {}, time.time()


def watch():
    while len(first_seen) < 2 and time.time() - t_start < SECS + 120:
        for n in ("before", "after"):
            if n not in first_seen and (arm_total(ARMS[n]) or 0) > 0:
                first_seen[n] = time.time() - t_start
        time.sleep(1)


th = threading.Thread(target=watch, daemon=True)
th.start()
truth_path = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"e10-truth-{RUN_ID}.json")
subprocess.run([sys.executable, os.path.join(HERE, "gen.py"), RUN_ID, str(RPS), str(SECS), str(SEED), truth_path], check=True)
truth = json.load(open(truth_path))
t_end = truth["send_end"]

# 送信後、値が落ち着くまでの時間
series = {"before": [], "after": []}
while time.time() - t_end < 100:
    for n in series:
        series[n].append((time.time() - t_end, arm_total(ARMS[n])))
    time.sleep(2)
lag = {}
for n, s in series.items():
    final = s[-1][1]
    lag[n] = next((t for t, v in s if v == final), None)
th.join(timeout=1)

dur = truth["send_end"] - truth["send_start"]
t_now = time.time()
q_all = f'{{resource.service.name=~"e10-(gw|be)-{RUN_ID}"}} | count_over_time()'
stored = {
    "after": tq("e10-after", q_all, truth["send_start"] - 30, t_now),
    "prob": tq("e10-prob", q_all, truth["send_start"] - 30, t_now),
}
arms = {}
for n, a in ARMS.items():
    tot, err = arm_total(a), arm_total(a, True) or 0
    arms[n] = {
        "requests": tot, "rate_rps": tot / dur if tot else None, "error_ratio": err / tot if tot else None,
        "p50_ms": arm_q(a, 0.5), "p99_ms": arm_q(a, 0.99),
        "stored_spans": stored.get(n, truth["spans"]),
        # before は Tempo に何も保存しない。間引かない場合の本数を基準として入れる
        "stored_spans_basis": "unsampled_baseline" if n == "before" else "tempo_count_over_time",
    }
    for k, tk in (("rate_rps", "rate_rps"), ("error_ratio", "error_ratio"), ("p50_ms", "p50_ms"), ("p99_ms", "p99_ms")):
        v = arms[n][k]
        arms[n][k + "_ratio_to_truth"] = None if v is None else v / truth[tk]
        arms[n][k + "_rel_error"] = None if v is None else (v - truth[tk]) / truth[tk]

# 流れ 3: extrapolate の有無
s0, s1 = truth["send_start"] - 30, time.time()
base = f'{{resource.service.name="{GW}" && kind=server}}'
errb = f'{{resource.service.name="{GW}" && kind=server && status=error}}'
prob = {}
for label, hint in (("without_extrapolate", ""), ("with_extrapolate", " with(extrapolate=true)")):
    prob[label] = {"requests": tq("e10-prob", base + " | count_over_time()" + hint, s0, s1),
                   "errors": tq("e10-prob", errb + " | count_over_time()" + hint, s0, s1)}
    prob[label]["requests_rel_error"] = (prob[label]["requests"] - truth["requests"]) / truth["requests"] if prob[label]["requests"] else None
ts = get(TEMPO + "/api/search", "e10-prob", {"q": base, "limit": 1}).get("traces", [])
prob["note"] = "確率サンプリング 10%。tracestate の確率を使って Tempo が件数を補正する"

m = {"truth": {"requests": truth["requests"], "rate_rps": truth["rate_rps"], "error_ratio": truth["error_ratio"],
               "p50_ms": truth["p50_ms"], "p99_ms": truth["p99_ms"], "slow_ratio": truth["slow_ratio"], "spans": truth["spans"],
               "stored_spans_unsampled": truth["spans"]},
     "arms": arms, "extrapolate": prob,
     "span_reduction_after": 1 - (stored["after"] or 0) / truth["spans"] if stored["after"] else None,
     "timing": {"tail_decision_wait_sec": 10, "spanmetrics_flush_sec": 15, "tempo_generator_collection_sec": 15,
                "first_metric_seen_sec_from_send_start": first_seen, "settle_sec_after_send_end": lag}}

A, B, P = arms["before"], arms["after"], arms["prob"]
chk = lambda name, ok, detail: {"name": name, "pass": bool(ok), "detail": detail}
checks = [
    chk("間引く前の集計は、リクエスト数が真の値と 1% 以内で合う", A["requests"] and abs(A["rate_rps_rel_error"]) < 0.01, f"相対誤差 {A['rate_rps_rel_error']}"),
    chk("間引く前の集計は、エラー率が真の値と 0.3 ポイント以内で合う", A["error_ratio"] is not None and abs(A["error_ratio"] - truth["error_ratio"]) < 0.003, f"{A['error_ratio']} と {truth['error_ratio']}"),
    chk("間引く前の集計は、p99 が真の値と 10% 以内で合う", A["p99_ms"] and abs(A["p99_ms_rel_error"]) < 0.10, f"相対誤差 {A['p99_ms_rel_error']}"),
    chk("間引いてからの集計は、リクエスト数が真の値の半分未満になる", B["requests"] and B["rate_rps_ratio_to_truth"] < 0.5, f"倍率 {B['rate_rps_ratio_to_truth']}"),
    chk("間引いてからの集計は、エラー率が真の値より高く出る", B["error_ratio"] and B["error_ratio"] > truth["error_ratio"] * 1.5, f"{B['error_ratio']} と {truth['error_ratio']}"),
    chk("Tempo に残ったスパンが、間引かない場合より少ない", stored["after"] and stored["after"] < truth["spans"], f"{stored['after']} と {truth['spans']}"),
    chk("extrapolate ありの件数が、なしより真の値に近い", prob["with_extrapolate"]["requests"] and abs(prob["with_extrapolate"]["requests"] - truth["requests"]) < abs((prob["without_extrapolate"]["requests"] or 0) - truth["requests"]),
        f"あり {prob['with_extrapolate']['requests']}、なし {prob['without_extrapolate']['requests']}、真 {truth['requests']}"),
]
res = {"experiment": "e10", "title": "tail sampling と span metrics の順序", "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
       "duration_sec": int(time.time() - t_start),
       "versions": {"alloy": "1.23.0", "tempo": "3.1.2", "mimir": "3.2.7"},
       "params": {"run_id": RUN_ID, "rps": RPS, "send_seconds": SECS, "seed": SEED, "error_ratio_target": 0.02, "slow_ratio_target": 0.03,
                  "tail_policies": "error 全部、500ms 超 全部、残り 10%", "prob_sampling_percent": 10},
       "measurements": m, "checks": checks,
       "notes": ["rate_rps は、メトリクスの累積カウンタの最終値を送信時間で割った値", "p50 と p99 は、実行全体の累積ネイティブヒストグラムから histogram_quantile で求めた値"]}
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=2)
print(json.dumps({k: v for k, v in m.items() if k != "timing"}, ensure_ascii=False, indent=1)[:3000])
bad = [c for c in checks if not c["pass"]]
for c in checks:
    print("PASS" if c["pass"] else "FAIL", c["name"], c["detail"])
sys.exit(1 if bad else 0)
