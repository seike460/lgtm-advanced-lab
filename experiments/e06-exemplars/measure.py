"""E6 の測定。A: 上限 0 と上限ありのテナントの比較、B/C/D: デモアプリの exemplar の到達率と的中率。標準ライブラリだけ。"""
import json, os, re, subprocess, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(ROOT, "results", "e06.json")
RUN_ID = os.environ["RUN_ID"]
RATE, DURATION = os.environ["RATE"], os.environ["DURATION"]
MIMIR, TEMPO = "http://127.0.0.1:19009", "http://127.0.0.1:13200"
APP_TENANT = "team-a"
T0 = time.time()
checks, notes = [], []


def req(url, tenant, params=None, data=None, headers=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    h = {"X-Scope-OrgID": tenant, **(headers or {})}
    r = urllib.request.Request(url, data=data, headers=h)
    for attempt in range(3):  # 接続が切れた場合は少し待って 2 回まで再試行する
        try:
            with urllib.request.urlopen(r, timeout=60) as x:
                return x.status, x.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()
        except (urllib.error.URLError, ConnectionError, OSError):
            time.sleep(2)
    return 0, b""


def jget(url, tenant, params):
    st, body = req(url, tenant, params)
    return json.loads(body) if st == 200 else None


def check(name, ok, detail):
    checks.append({"name": name, "pass": bool(ok), "detail": detail})


def prom_metrics():
    """Mimir の /metrics から exemplar 関連のカウンタを {(名前, ラベル文字列): 値} で返す。"""
    _, body = req(MIMIR + "/metrics", "x")
    d = {}
    for ln in body.decode().splitlines():
        if "exemplar" in ln and not ln.startswith("#"):
            m = re.match(r"(\w+)(\{.*\})?\s+(\S+)$", ln)
            if m:
                d[(m.group(1), m.group(2) or "")] = float(m.group(3))
    return d


def counter(snap, name, tenant):
    return sum(v for (n, l), v in snap.items() if n == name and f'user="{tenant}"' in l)


def query_exemplars(tenant, q, start, end):
    j = jget(MIMIR + "/prometheus/api/v1/query_exemplars", tenant, {"query": q, "start": start, "end": end})
    out = []
    for s in (j or {}).get("data", []):
        for e in s["exemplars"]:
            out.append({"series": s["seriesLabels"], "trace_id": e["labels"].get("trace_id") or e["labels"].get("traceID", ""), "label_keys": sorted(e["labels"]), "value": float(e["value"]), "ts": e["timestamp"]})
    return out


# ---------- A: 上限 0 と上限ありの比較 ----------
def otlp_payload(run_id, n):
    now = time.time_ns()
    dps = []
    for i in range(n):
        t = now - (n - i) * 1_000_000_000
        dps.append({"startTimeUnixNano": str(t - 10**9), "timeUnixNano": str(t), "count": str(i + 1), "sum": 0.1 * (i + 1),
                    "bucketCounts": [str(i + 1), "0"], "explicitBounds": [0.5],
                    "attributes": [{"key": "run_id", "value": {"stringValue": run_id}}],
                    "exemplars": [{"timeUnixNano": str(t), "asDouble": 0.1, "traceId": "%032x" % (int(time.time()) * 1000 + i), "spanId": "%016x" % (i + 1)}]})
    return {"resourceMetrics": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "e06probe"}}]},
            "scopeMetrics": [{"scope": {"name": "e06"}, "metrics": [{"name": "e06_probe", "histogram": {"aggregationTemporality": 2, "dataPoints": dps}}]}]}]}


def part_a():
    N = 50
    res = {}
    for tenant in ("e06-off", "e06-on"):
        before = prom_metrics()
        st, body = req(MIMIR + "/otlp/v1/metrics", tenant, data=json.dumps(otlp_payload(RUN_ID, N)).encode(), headers={"content-type": "application/json"})
        time.sleep(4)
        after = prom_metrics()
        now = int(time.time())
        ex = query_exemplars(tenant, f'e06_probe_bucket{{run_id="{RUN_ID}"}}', now - 600, now + 60)
        j = jget(MIMIR + "/prometheus/api/v1/query", tenant, {"query": f'count(e06_probe_bucket{{run_id="{RUN_ID}"}})'})
        series = int(float(j["data"]["result"][0]["value"][1])) if j and j["data"]["result"] else 0
        d = {k: counter(after, k, tenant) - counter(before, k, tenant) for k in
             sorted({n for (n, _) in after if n in ("cortex_distributor_exemplars_in_total", "cortex_discarded_exemplars_total", "cortex_ingester_ingested_exemplars_total",
                                                    "cortex_ingester_tsdb_exemplar_exemplars_appended_total", "cortex_ingester_tsdb_exemplar_exemplars_in_storage")})}
        # 理由別の discard
        reasons = {}
        for (n, l), v in after.items():
            if n == "cortex_discarded_exemplars_total" and f'user="{tenant}"' in l:
                reasons[re.search(r'reason="([^"]*)"', l).group(1)] = v - before.get((n, l), 0)
        logs = subprocess.run(["docker", "logs", "--since", "30s", "lgtm-lab-mimir-mimir-1"], capture_output=True, text=True)
        log_lines = [ln for ln in (logs.stdout + logs.stderr).splitlines() if tenant in ln and ("exemplar" in ln.lower() or "warn" in ln.lower() or "err" in ln.lower())]
        res[tenant] = {"sent_datapoints_with_exemplar": N, "http_status": st, "http_body": body.decode()[:200], "query_exemplars_count": len(ex),
                       "series_count_of_samples": series, "metric_deltas": d, "discarded_by_reason": reasons, "log_lines_mentioning_tenant": len(log_lines),
                       "log_sample": log_lines[:3]}
    off, on = res["e06-off"], res["e06-on"]
    check("上限 0 のテナントでは exemplar が 0 件", off["query_exemplars_count"] == 0, f"e06-off: {off['query_exemplars_count']} 件（送信 {N} 件）")
    check("上限を上げたテナントでは exemplar が 1 件以上", on["query_exemplars_count"] >= 1, f"e06-on: {on['query_exemplars_count']} 件（送信 {N} 件）")
    check("上限 0 でもサンプル（本体の値）は入る", off["series_count_of_samples"] >= 1, f"e06-off の系列数: {off['series_count_of_samples']}")
    return res


# ---------- B/C/D ----------
def load_truth(path):
    rows = [json.loads(l) for l in open(path) if l.strip()]
    return rows


def pct(vals, p):
    v = sorted(vals)
    return v[min(len(v) - 1, int(round(p * (len(v) - 1))))]


def has_spans(st, body):
    """本文にスパンが 1 つ以上あるか。v1（batches）と v2（trace.resourceSpans）の両方の形を見る。"""
    if st != 200:
        return False
    try:
        j = json.loads(body)
    except ValueError:
        return False
    rs = j.get("batches") or (j.get("trace") or {}).get("resourceSpans") or []
    return any(sp for r in rs for sc in (r.get("scopeSpans") or r.get("instrumentationLibrarySpans") or []) for sp in (sc.get("spans") or []))


def analyze(name, exs, truth, scale_to_ms, thr_ms):
    by = {}
    for e in exs:
        t = e["trace_id"]
        if t and (t not in by or e["value"] > by[t]["value"]):
            by[t] = e
    mine = {t: e for t, e in by.items() if t in truth}
    foreign = len(by) - len(mine)
    reach_ok = 0
    for t in mine:
        st, body = req(f"{TEMPO}/api/traces/{t}", APP_TENANT)
        reach_ok += has_spans(st, body)
    slow = [t for t, e in mine.items() if e["value"] * scale_to_ms >= thr_ms]
    hit = [t for t in slow if truth[t]["fault"]]
    faults = {}
    for f in ("n_plus_one", "slow_inventory", "inventory_error"):
        ids = [t for t, r in truth.items() if r["fault"] == f]
        faults[f] = {"requests": len(ids), "with_exemplar": sum(t in mine for t in ids), "coverage": round(sum(t in mine for t in ids) / len(ids), 4) if ids else None}
    ok_ids = [t for t, r in truth.items() if not r["fault"]]
    faults["none"] = {"requests": len(ok_ids), "with_exemplar": sum(t in mine for t in ok_ids), "coverage": round(sum(t in mine for t in ok_ids) / len(ok_ids), 4)}
    n_fault_in = sum(1 for t in mine if truth[t]["fault"])
    return {
        "exemplar_points_total": len(exs), "unique_trace_ids": len(by), "unique_trace_ids_mine": len(mine), "unique_trace_ids_foreign": foreign,
        "requests": len(truth), "request_share_with_exemplar": round(len(mine) / len(truth), 4),
        "reach_tempo_200": reach_ok, "reach_rate": round(reach_ok / len(mine), 4) if mine else None,
        "slow_threshold_ms": round(thr_ms, 1), "slow_exemplars": len(slow), "slow_exemplars_with_fault": len(hit),
        "hit_rate": round(len(hit) / len(slow), 4) if slow else None,
        "fault_share_among_all_my_exemplars": round(n_fault_in / len(mine), 4) if mine else None,
        "fault_share_among_all_requests": round(sum(1 for r in truth.values() if r["fault"]) / len(truth), 4),
        "coverage_by_fault": faults}


def count_unique(tenant, q, start):
    now = int(time.time())
    return len({e["trace_id"] for e in query_exemplars(tenant, q, start, now + 120)}), query_exemplars(tenant, q, start, now + 120)


def part_bcd():
    t_load0 = time.time()
    cmd = ["docker", "compose", "-p", "lgtm-lab-apps", "-f", "compose/apps.yaml", "--project-directory", ".", "--profile", "load", "run", "--rm", "load"]
    p = subprocess.run(cmd, cwd=ROOT, env={**os.environ, "RATE": RATE, "DURATION": DURATION, "RUN_ID": RUN_ID}, capture_output=True, text=True)
    t_load1 = time.time()
    if p.returncode != 0:
        print(p.stderr[-2000:], file=sys.stderr)
        raise SystemExit("負荷の実行に失敗しました")
    rows = load_truth(os.path.join(ROOT, "load", "out", RUN_ID + ".jsonl"))
    truth = {r["trace_id"]: r for r in rows}
    start = int(t_load0) - 15
    q_app = 'http_server_request_duration_bucket{job="shop/order-api"}'
    q_tempo = 'traces_spanmetrics_latency_bucket{service="order-api",span_kind="SPAN_KIND_SERVER"}'
    # 負荷が終わってから件数が増えなくなるまで（5 秒ごと。連続 4 回変化なしで安定とみなす。最長 240 秒）
    hist, last_change, stable = [], 0.0, 0
    prev = (-1, -1)
    while time.time() - t_load1 < 240:
        a = len({e["trace_id"] for e in query_exemplars(APP_TENANT, q_app, start, int(time.time()) + 120)} & set(truth))
        b = len({e["trace_id"] for e in query_exemplars(APP_TENANT, q_tempo, start, int(time.time()) + 120)} & set(truth))
        hist.append([round(time.time() - t_load1, 1), a, b])
        if (a, b) != prev:
            last_change, stable, prev = time.time() - t_load1, 0, (a, b)
        else:
            stable += 1
            if stable >= 4:
                break
        time.sleep(5)
    end = int(time.time()) + 120
    ex_app = query_exemplars(APP_TENANT, q_app, start, end)
    ex_tempo = query_exemplars(APP_TENANT, q_tempo, start, end)
    durs = [r["duration_ms"] for r in rows]
    p99, p95 = pct(durs, 0.99), pct(durs, 0.95)
    app = analyze("app", ex_app, truth, 1000.0, p99)
    tempo = analyze("tempo", ex_tempo, truth, 1000.0, p99)
    app95 = analyze("app95", ex_app, truth, 1000.0, p95)
    tempo95 = analyze("tempo95", ex_tempo, truth, 1000.0, p95)
    keys = lambda xs: sorted({k for e in xs for k in e["label_keys"]})
    return {"exemplar_label_keys": {"app": keys(ex_app), "tempo": keys(ex_tempo)}, "load_sec": round(t_load1 - t_load0, 1), "truth_p95_ms": p95, "truth_p99_ms": p99,
            "settle_seconds_app": next((h[0] for h in hist if h[1] == hist[-1][1]), None),
            "settle_seconds_tempo": next((h[0] for h in hist if h[2] == hist[-1][2]), None),
            "settle_seconds_last_change": round(last_change, 1), "settle_history": hist[-6:],
            "app": app, "tempo": tempo, "app_at_p95": {k: app95[k] for k in ("slow_threshold_ms", "slow_exemplars", "slow_exemplars_with_fault", "hit_rate")},
            "tempo_at_p95": {k: tempo95[k] for k in ("slow_threshold_ms", "slow_exemplars", "slow_exemplars_with_fault", "hit_rate")}}


def negative_control():
    bad = "%032x" % int.from_bytes(os.urandom(16), "big")
    out = {"trace_id": bad}
    for k, path in (("v1", "api/traces"), ("v2", "api/v2/traces")):
        st, body = req(f"{TEMPO}/{path}/{bad}", APP_TENANT)
        out[k] = {"status": st, "body_head": body.decode(errors="replace")[:80], "has_spans": has_spans(st, body)}
    return out


neg = negative_control()
a = part_a()
bcd = part_bcd()
app, tempo = bcd["app"], bcd["tempo"]
check("アプリの exemplar の到達率が 95% 以上（Tempo が 200 を返す）", (app["reach_rate"] or 0) >= 0.95, f"{app['reach_tempo_200']}/{app['unique_trace_ids_mine']} = {app['reach_rate']}（しきい値 95%。Tempo の取り込み遅延は数秒なので 95% を許容）")
check("Tempo 由来の exemplar の到達率が 95% 以上", (tempo["reach_rate"] or 0) >= 0.95, f"{tempo['reach_tempo_200']}/{tempo['unique_trace_ids_mine']} = {tempo['reach_rate']}")
check("陰性対照: 存在しない trace_id は「開けない」と判定される（v1・v2 とも）", not neg["v1"]["has_spans"] and not neg["v2"]["has_spans"],
      f"v1 {neg['v1']['status']} {neg['v1']['body_head']!r} / v2 {neg['v2']['status']} {neg['v2']['body_head']!r}")
check("自分の実行の exemplar が 1 件以上ある", app["unique_trace_ids_mine"] >= 1, f"アプリ {app['unique_trace_ids_mine']} 件、Tempo {tempo['unique_trace_ids_mine']} 件")
dur = int(time.time() - T0)
m = {"negative_control": neg, "reach_criterion": "v1 /api/traces/<id> の本文に spans が 1 つ以上", "part_a_tenants": a, "run_id": RUN_ID, **bcd}
res = {"experiment": "e06", "title": "exemplar でメトリクスからトレースへ飛ぶ", "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "duration_sec": dur,
       "versions": {"mimir": "3.2.7", "tempo": "3.1.2", "grafana": "13.4.0"},
       "params": {"rate_rps": int(RATE), "duration": DURATION, "run_id": RUN_ID, "app_tenant": APP_TENANT, "part_a_datapoints": 50, "slow_threshold": "正解ファイルの duration_ms の p99"},
       "measurements": m, "checks": checks, "notes": notes}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=2)
print(json.dumps({"part_a": {k: {x: v[x] for x in ("http_status", "query_exemplars_count", "discarded_by_reason", "metric_deltas", "log_lines_mentioning_tenant")} for k, v in a.items()},
                  "app": {k: v for k, v in app.items() if k != "coverage_by_fault"}, "tempo": {k: v for k, v in tempo.items() if k != "coverage_by_fault"},
                  "cov_app": app["coverage_by_fault"], "cov_tempo": tempo["coverage_by_fault"],
                  "settle": [bcd["settle_seconds_app"], bcd["settle_seconds_tempo"], bcd["settle_seconds_last_change"]], "p95/p99": [bcd["truth_p95_ms"], bcd["truth_p99_ms"]]},
                 ensure_ascii=False, indent=1))
bad = [c for c in checks if not c["pass"]]
for c in bad:
    print("失敗:", c["name"], c["detail"], file=sys.stderr)
sys.exit(1 if bad else 0)
