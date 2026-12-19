"""E8 の測定。発火と解除の時刻を 2 秒ごとに取り、理論値と比べて results/e08.json に書く。標準ライブラリだけ。"""
import json, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timezone

M = os.environ.get("MIMIR_URL", "http://127.0.0.1:19009")
TENANT = "e08-slo"
RUN_ID = os.environ["RUN_ID"]
GEN = "http://127.0.0.1:13808"
ALERTS = ["BurnMultiWindow", "BurnLongOnly", "NaiveThreshold"]
SLO_BUDGET = 0.001
THRESH_BURN = 14.4
W_LONG, W_SHORT, W_NAIVE, FOR_NAIVE, T_NAIVE = 300.0, 25.0, 60.0, 120.0, 0.01


def get(url, hdr=True):
    req = urllib.request.Request(url, headers={"X-Scope-OrgID": TENANT} if hdr else {})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def parse_schedule():
    sc = get(GEN + "/schedule", hdr=False)
    t0 = time.time() - sc["elapsed"]  # 発生器の開始時刻をホスト時計で表す（VM との時計ずれを避ける）
    ph = sc["phases"]
    return t0, ph


t0, phases = parse_schedule()
names = [p[0] for p in phases]
durs = [p[1] for p in phases]
rates = [p[2] for p in phases]
total = sum(durs)
out_start = durs[0]
out_end = durs[0] + durs[1]
base_rate, out_rate = rates[0], rates[1]
B = out_rate / SLO_BUDGET  # 実際のバーンレート


def rel(t):
    return t - t0


# ---- 理論値 ----
def closed_form():
    T_ratio = THRESH_BURN * SLO_BUDGET
    return {
        "BurnMultiWindow": {"fire": W_LONG * T_ratio / out_rate, "resolve": W_SHORT * (1 - T_ratio / out_rate)},
        "BurnLongOnly": {"fire": W_LONG * T_ratio / out_rate, "resolve": W_LONG * (1 - T_ratio / out_rate)},
        "NaiveThreshold": {"fire": FOR_NAIVE + W_NAIVE * T_NAIVE / out_rate, "resolve": W_NAIVE * (1 - T_NAIVE / out_rate)},
    }


def simulate():
    """遅れのない理想の窓で、条件が成り立つ最初の時刻を 0.1 秒刻みで求める（平常の底のエラー率も含める）。"""
    dt = 0.1
    n = int((total + 30) / dt)
    cum_e, cum_t = [0.0], [0.0]
    for i in range(n):
        t = i * dt
        k = 0
        acc = 0.0
        for j, d in enumerate(durs):
            if t < acc + d or j == len(durs) - 1:
                k = j
                break
            acc += d
        cum_e.append(cum_e[-1] + 10 * rates[k])
        cum_t.append(cum_t[-1] + 10)

    def ratio(i, w):
        j = max(0, i - int(w / dt))
        de, dtot = cum_e[i] - cum_e[j], cum_t[i] - cum_t[j]
        return de / dtot if dtot else 0.0

    thr = THRESH_BURN * SLO_BUDGET
    cond = {
        "BurnMultiWindow": lambda i: ratio(i, W_LONG) > thr and ratio(i, W_SHORT) > thr,
        "BurnLongOnly": lambda i: ratio(i, W_LONG) > thr,
        "NaiveThreshold": lambda i: ratio(i, W_NAIVE) > T_NAIVE,
    }
    res = {}
    for a, f in cond.items():
        hold = FOR_NAIVE if a == "NaiveThreshold" else 0.0
        fire = resolve = None
        run_start = None
        for i in range(int(out_start / dt), n + 1):
            c = f(i)
            t = i * dt
            if c and run_start is None:
                run_start = t
            if not c:
                run_start = None
            if fire is None and c and run_start is not None and t - run_start >= hold:
                fire = t
            if fire is not None and not c:
                resolve = t
                break
        res[a] = {"fire": fire - out_start if fire is not None else None,
                  "resolve": resolve - out_end if resolve is not None else None}
    return res


# ---- 観測 ----
poll_log = []  # (障害の開始を 0 としない、予定表の開始からの秒, {alertname: state})
am_log = []    # (秒, active なアラート名の一覧)
last_eval = set()
eval_times = []
end_t = t0 + total + 90
print(f"予定表 {list(zip(names, durs, rates))} / 終了まで約 {int(end_t - time.time())} 秒", flush=True)
while time.time() < end_t:
    loop_start = time.time()
    try:
        al = get(M + "/prometheus/api/v1/alerts")["data"]["alerts"]
        cur = {a["labels"]["alertname"]: a["state"] for a in al}
        poll_log.append((rel(time.time()), cur))
        grp = get(M + "/prometheus/api/v1/rules")["data"]["groups"]
        for g in grp:
            if g["name"] == "e08-slo-burn":
                le = g["rules"][0].get("lastEvaluation")
                if le and not le.startswith("0001") and le not in last_eval:  # 初回の未評価は 0001 年で返る
                    last_eval.add(le)
                    eval_times.append(datetime.fromisoformat(le.replace("Z", "+00:00")).timestamp())
        amal = get(M + "/alertmanager/api/v2/alerts")
        am_log.append((rel(time.time()), sorted({x["labels"]["alertname"] for x in amal if x["status"]["state"] == "active"})))
    except Exception as e:  # 一時的な失敗は次の周回で取り直す
        print("poll error", e, file=sys.stderr)
    time.sleep(max(0, 2 - (time.time() - loop_start)))


def first_time(pred, after):
    for t, st in poll_log:
        if t >= after and pred(st):
            return t
    return None


# 障害の開始以降だけを見る。起動直後は窓にサンプルが少なく、誤って発火することがある（warmup_false_alerts に残す）
obs = {}
for a in ALERTS:
    pend = first_time(lambda st: st.get(a) in ("pending", "firing"), out_start)
    fire = first_time(lambda st: st.get(a) == "firing", out_start)
    res = None if fire is None else first_time(lambda st: a not in st, max(fire, out_end))
    obs[a] = {"pending_at": pend, "firing_at": fire, "resolved_at": res}
warmup_false_alerts = sorted({a for t, st in poll_log if t < out_start for a, s in st.items() if s == "firing"})
am_hits = [(t, n) for t, n in am_log if t >= out_start and n]
am_first = am_hits[0][0] if am_hits else None
am_last = am_hits[-1][0] if am_hits else None
am_seen = sorted({x for _, n in am_hits for x in n})
# 解除後に alertmanager から消えた時刻
am_gone = next((t for t, n in am_log if am_first is not None and t >= max(am_last or 0, out_end) and not n), None)

# ---- 時系列（5 秒刻み） ----
def qr(expr):
    qs = urllib.parse.urlencode({"query": expr, "start": t0 - 5, "end": t0 + total + 60, "step": 5})
    return get(M + "/prometheus/api/v1/query_range?" + qs)["data"]["result"]


def series_map(expr):
    r = qr(expr)
    m = {}
    if r:
        for ts, v in r[0]["values"]:
            m[round(ts - t0)] = float(v)
    return m


s25 = series_map("slo:error_ratio:rate25s")
s5m = series_map("slo:error_ratio:rate5m")
al_state = {a: {} for a in ALERTS}
for r in qr(f'ALERTS{{alertname=~"{"|".join(ALERTS)}"}}'):
    a = r["metric"]["alertname"]
    st = r["metric"]["alertstate"]
    for ts, v in r["values"]:
        k = round(ts - t0)
        if float(v) == 1:
            al_state[a][k] = "firing" if st == "firing" else al_state[a].get(k, "pending")
tseries = []
for t in sorted(set(s25) | set(s5m)):
    if t < 0:
        continue
    row = {"t": t, "error_ratio_short": s25.get(t), "error_ratio_long": s5m.get(t),
           "burn_short": s25.get(t, 0) / SLO_BUDGET if t in s25 else None,
           "burn_long": s5m.get(t, 0) / SLO_BUDGET if t in s5m else None}
    for a in ALERTS:
        row["state_" + a] = al_state[a].get(t, "inactive")
    tseries.append(row)

# ---- 集計 ----
theory = closed_form()
sim = simulate()
alert_res = {}
for a in ALERTS:
    o = obs[a]
    fire = o["firing_at"] - out_start if o["firing_at"] is not None else None
    res = o["resolved_at"] - out_end if o["resolved_at"] is not None else None
    alert_res[a] = {
        "fire_after_outage_start_sec": fire, "resolve_after_recovery_sec": res,
        "pending_after_outage_start_sec": o["pending_at"] - out_start if o["pending_at"] is not None else None,
        "theory_fire_sec": theory[a]["fire"], "theory_resolve_sec": theory[a]["resolve"],
        "ideal_sim_fire_sec": sim[a]["fire"], "ideal_sim_resolve_sec": sim[a]["resolve"],
        "diff_fire_sec": None if fire is None else fire - theory[a]["fire"],
        "diff_resolve_sec": None if res is None else res - theory[a]["resolve"],
    }
ev_int = [round(b - a, 2) for a, b in zip(eval_times, eval_times[1:])]
ev_int_sorted = sorted(ev_int)

checks = []
for a in ALERTS:
    r = alert_res[a]
    checks.append({"name": f"{a} が発火し、解除された",
                   "pass": r["fire_after_outage_start_sec"] is not None and r["resolve_after_recovery_sec"] is not None,
                   "detail": f"発火 {r['fire_after_outage_start_sec']} 秒、解除 {r['resolve_after_recovery_sec']} 秒"})
    if r["diff_fire_sec"] is not None and r["diff_resolve_sec"] is not None:
        # 収集 5 秒＋評価 5 秒＋remote write の遅れで、理論から 20 秒以内に収まる想定
        checks.append({"name": f"{a} の発火・解除が理論値の 20 秒以内",
                       "pass": abs(r["diff_fire_sec"]) <= 20 and abs(r["diff_resolve_sec"]) <= 20,
                       "detail": f"差 発火 {r['diff_fire_sec']:.1f} 秒、解除 {r['diff_resolve_sec']:.1f} 秒"})
checks.append({"name": "複数ウィンドウは長い窓だけより早く解除される",
               "pass": (alert_res["BurnMultiWindow"]["resolve_after_recovery_sec"] or 1e9) < (alert_res["BurnLongOnly"]["resolve_after_recovery_sec"] or 0),
               "detail": f"{alert_res['BurnMultiWindow']['resolve_after_recovery_sec']} 秒 対 {alert_res['BurnLongOnly']['resolve_after_recovery_sec']} 秒"})
checks.append({"name": "Mimir の alertmanager でアラートが active になった",
               "pass": am_first is not None,
               "detail": f"初めて見えたのは障害開始から {None if am_first is None else round(am_first - out_start, 1)} 秒後"})
checks.append({"name": "ルールの評価間隔が 5 秒前後",
               "pass": bool(ev_int) and 4 <= ev_int_sorted[len(ev_int) // 2] <= 6,
               "detail": f"中央値 {ev_int_sorted[len(ev_int)//2] if ev_int else None} 秒（{len(ev_int)} 回）"})

out = {
    "experiment": "e08",
    "title": "SLO の複数ウィンドウ・バーンレートアラート",
    "ran_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "duration_sec": int(time.time() - t0),
    "versions": {"mimir": "3.2.7", "prometheus": "3.17.0"},
    "params": {"slo": 0.999, "threshold_burn_rate": THRESH_BURN, "window_long_sec": W_LONG, "window_short_sec": W_SHORT,
               "naive_window_sec": W_NAIVE, "naive_threshold_error_ratio": T_NAIVE, "naive_for_sec": FOR_NAIVE,
               "scale": "1/12（1h→5m、5m→25s）", "tenant": TENANT, "run_id": RUN_ID,
               "rule_interval_sec": 5, "scrape_interval_sec": 5, "requests_per_sec": 100},
    "measurements": {
        "schedule": {"phases": [{"name": n, "duration_sec": d, "error_ratio": r} for n, d, r in zip(names, durs, rates)],
                     "outage_start_sec": out_start, "outage_end_sec": out_end, "total_sec": total, "burn_rate_in_outage": B},
        "alerts": alert_res,
        "rule_evaluation": {"configured_interval_sec": 5, "observed_count": len(ev_int),
                            "observed_median_sec": ev_int_sorted[len(ev_int) // 2] if ev_int else None,
                            "observed_min_sec": ev_int_sorted[0] if ev_int else None,
                            "observed_max_sec": ev_int_sorted[-1] if ev_int else None},
        "alertmanager": {"first_active_after_outage_start_sec": None if am_first is None else am_first - out_start,
                         "last_active_after_outage_start_sec": None if am_last is None else am_last - out_start,
                         "gone_after_recovery_sec": None if am_gone is None else am_gone - out_end,
                         "alert_names": am_seen},
        "warmup_false_alerts": warmup_false_alerts,
        "timeseries": tseries,
    },
    "checks": checks,
    "notes": [
        "理論値は 発火=W×T/B、解除=短い窓×(1−T/B)（短い窓なし: W×(1−T/B)）。ideal_sim は遅れのない理想の窓で 0.1 秒刻みに求めた値",
        "発火・解除は ruler の alerts API を 2 秒ごとに見た時刻で、2 秒の粒度を持つ。障害の開始以降の最初の遷移だけを採る",
        "起動直後（最初の約 15 秒）は窓にサンプルが少なく、長い窓のルールが誤って発火することがある（warmup_false_alerts）。平常 300 秒を置いて、窓が満ちてから障害を起こす",
        "Mimir の ruler は評価の遅延の既定が 1 分。テナント e08-slo だけ ruler_evaluation_delay_duration: 0s にした（config/mimir/runtime.yaml）",
    ],
}
path = os.environ.get("E08_OUT", "results/e08.json")
os.makedirs(os.path.dirname(path), exist_ok=True)
with open(path, "w") as f:
    json.dump(out, f, ensure_ascii=False, indent=2)
failed = [c for c in checks if not c["pass"]]
for c in checks:
    print(("PASS" if c["pass"] else "FAIL"), c["name"], "-", c["detail"])
sys.exit(1 if failed else 0)
