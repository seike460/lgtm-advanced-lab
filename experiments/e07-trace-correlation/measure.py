"""E7 の測定。トレースからログ（Loki）、トレースからプロファイル（Pyroscope）を引けるかを測り、results/e07.json に書く。
標準ライブラリだけ。環境変数: RUN_ID, SEED, MAX_PER_FAULT, REPS, LOAD_RATE, LOAD_DURATION。"""
import json, os, random, statistics, subprocess, sys, time, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(ROOT, "results", "e07.json")
RUN_ID = os.environ["RUN_ID"]
SEED = int(os.environ.get("SEED", "20261220"))
MAXN = int(os.environ.get("MAX_PER_FAULT", "30"))
REPS = int(os.environ.get("REPS", "5"))
LOKI, TEMPO, PYRO = "http://127.0.0.1:13100", "http://127.0.0.1:13200", "http://127.0.0.1:14040"
TENANT = {"X-Scope-OrgID": "team-a"}
PT = "process_cpu:cpu:nanoseconds:cpu:nanoseconds"
SHIFT_START_NS = 300 * 10**9  # Grafana 13.4.0 の画面で実測した範囲: 開始の約 5 分前から
SHIFT_END_NS = 600 * 10**9  # 終了の約 10 分後まで（datasources.yaml の spanEndTimeShift は +5m。画面は +10m だった）
T0 = time.time()


def http(url, body=None, params=None, timeout=60):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    h = dict(TENANT)
    if data:
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=h)
    return json.load(urllib.request.urlopen(r, timeout=timeout))


def timed(fn, *a, **kw):
    t = time.perf_counter()
    res = fn(*a, **kw)
    return res, (time.perf_counter() - t) * 1000


def dist(xs):
    if not xs:
        return None
    s = sorted(xs)
    return {"n": len(s), "median_ms": round(statistics.median(s), 2), "p95_ms": round(s[min(len(s) - 1, int(len(s) * 0.95))], 2),
            "min_ms": round(s[0], 2), "max_ms": round(s[-1], 2)}


# ---------- 負荷と選択 ----------
def run_load():
    env = dict(os.environ, RATE=os.environ.get("LOAD_RATE", "20"), DURATION=os.environ.get("LOAD_DURATION", "180s"), RUN_ID=RUN_ID)
    subprocess.run(["docker", "compose", "-p", "lgtm-lab-apps", "-f", "compose/apps.yaml",
                    "--project-directory", ".", "--profile", "load", "run", "--rm", "load"],
                   cwd=ROOT, env=env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def select_traces():
    rows = [json.loads(l) for l in open(os.path.join(ROOT, "load", "out", RUN_ID + ".jsonl")) if l.strip()]
    rng = random.Random(SEED)
    by = {}
    for r in rows:
        by.setdefault(r["fault"], []).append(r)
    picked = {}
    for k in ("", "n_plus_one", "slow_inventory", "inventory_error"):
        c = sorted(by.get(k, []), key=lambda r: r["trace_id"])
        picked[k] = rng.sample(c, min(MAXN, len(c)))
    return picked, {k or "none": len(v) for k, v in by.items()}, len(rows)


def b2h(b64):
    import base64
    return base64.b64decode(b64).hex()


def fetch_trace(tid):
    """Tempo から取る。戻り値: 全スパンの最小開始・最大終了（ns）と、inventory の POST /reserve スパン。"""
    deadline = time.time() + 120
    while True:
        try:
            d = http(f"{TEMPO}/api/v2/traces/{tid}")
            spans = []
            for rs in d["trace"]["resourceSpans"]:
                svc = next(a["value"]["stringValue"] for a in rs["resource"]["attributes"] if a["key"] == "service.name")
                for ss in rs["scopeSpans"]:
                    for sp in ss["spans"]:
                        attrs = {a["key"]: a["value"].get("stringValue") for a in sp.get("attributes", [])}
                        spans.append(dict(svc=svc, name=sp["name"], st=int(sp["startTimeUnixNano"]), en=int(sp["endTimeUnixNano"]), attrs=attrs))
            if spans:
                inv = [s for s in spans if s["svc"] == "inventory" and s["name"] == "POST /reserve" and s["attrs"].get("pyroscope.profile.id")]
                return dict(start=min(s["st"] for s in spans), end=max(s["en"] for s in spans), inv=inv[0] if inv else None, n_spans=len(spans))
        except Exception:
            pass
        if time.time() > deadline:
            return None
        time.sleep(3)


# ---------- A: Loki ----------
def loki(query, start_ns, end_ns):
    d = http(f"{LOKI}/loki/api/v1/query_range", params={"query": query, "start": start_ns, "end": end_ns, "limit": 1000, "direction": "backward"})["data"]
    lines = [(s["stream"], v) for s in d["result"] for v in s["values"]]
    sm = d.get("stats", {}).get("summary", {})
    return lines, int(sm.get("totalBytesProcessed", 0)), int(sm.get("totalLinesProcessed", 0))


def real_form(tid, svc):
    # Grafana 13.4.0 の「Logs for this trace」が実際に作ったクエリ（行の文字列 または structured metadata の OR）
    return (f'{{service_name="{svc}"}} | label_format log_line_contains_trace_id=`{{{{ contains "{tid}" __line__  }}}}` '
            f'| log_line_contains_trace_id="true" or trace_id="{tid}"')


QUERIES = {
    "grafana_real": lambda tid: real_form(tid, "order-api"),
    "structured_metadata": lambda tid: f'{{service_name="order-api"}} | trace_id="{tid}"',
    "line_filter": lambda tid: f'{{service_name="order-api"}} |= "{tid}"',
}
ALL_SVC = lambda tid: f'{{service_name=~"order-api|inventory"}} | trace_id="{tid}"'
INV_SPAN_FORM = lambda tid: real_form(tid, "inventory")


def windows(tr, now_ns):
    return {
        "grafana_window": (tr["start"] - SHIFT_START_NS, tr["end"] + SHIFT_END_NS),
        "last_1h": (now_ns - 3600 * 10**9, now_ns),
        "last_6h": (now_ns - 6 * 3600 * 10**9, now_ns),
    }


def is_cause(st):
    return st.get("service_name") == "inventory" and st.get("severity_text") in ("WARN", "ERROR")


def measure_logs(traces):
    now_ns = time.time_ns()
    cond, per_trace = {}, []

    def add(key, t, qf, s, e, reps):
        times, res = [], None
        for _ in range(reps):
            r, ms = timed(loki, qf, s, e)
            times.append(ms)
            res = res or r
        lines, nbytes, nlines = res
        err = any(st.get("severity_text") == "ERROR" for st, _ in lines)
        c = cond.setdefault(key, dict(times=[], hit=0, n=0, lines=[], bytes=[], plines=[], err_n=0, err_hit=0))
        c["times"] += times
        c["n"] += 1
        c["hit"] += 1 if lines else 0
        c["lines"].append(len(lines))
        c["bytes"].append(nbytes)
        c["plines"].append(nlines)
        if t["fault"] == "inventory_error":
            c["err_n"] += 1
            c["err_hit"] += 1 if err else 0
        return lines

    for t in traces:
        w = windows(t["tr"], now_ns)
        rec = {"trace_id": t["tid"], "fault": t["fault"] or "none", "conds": {}}
        for qn, qf in QUERIES.items():
            for wn, (s, e) in w.items():
                lines = add(f"{qn}/{wn}", t, qf(t["tid"]), s, e, REPS)
                rec["conds"][f"{qn}/{wn}"] = dict(lines=len(lines))
        gs, ge = w["grafana_window"]
        allv = add("all_services_structured_metadata/grafana_window", t, ALL_SVC(t["tid"]), gs, ge, REPS)
        span = add("grafana_real_inventory_span/grafana_window", t, INV_SPAN_FORM(t["tid"]), gs, ge, REPS)
        real = add("grafana_real_again/grafana_window", t, QUERIES["grafana_real"](t["tid"]), gs, ge, 1)
        rec["all_lines"] = len(allv)
        rec["all_by_service"] = {sv: sum(1 for st, _ in allv if st.get("service_name") == sv) for sv in ("order-api", "inventory")}
        rec["lines_inventory_span"] = len(span)
        rec["cause_lines_all"] = sum(1 for st, _ in allv if is_cause(st))
        rec["cause_lines_real"] = sum(1 for st, _ in real if is_cause(st))
        rec["cause_lines_inventory_span"] = sum(1 for st, _ in span if is_cause(st))
        per_trace.append(rec)
    cond.pop("grafana_real_again/grafana_window")
    out = {}
    for key, c in cond.items():
        out[key] = dict(
            traces=c["n"], hit_traces=c["hit"], hit_rate=round(c["hit"] / c["n"], 4) if c["n"] else None,
            hit_of_total=f'{c["hit"]}/{c["n"]}',
            lines_median=statistics.median(c["lines"]), lines_max=max(c["lines"]),
            error_log_included=f'{c["err_hit"]}/{c["err_n"]}', error_log_rate=round(c["err_hit"] / c["err_n"], 4) if c["err_n"] else None,
            bytes_processed_median=int(statistics.median(c["bytes"])), lines_processed_median=int(statistics.median(c["plines"])),
            latency=dist(c["times"]))
    # 原因のログ（inventory の WARN/ERROR）を、Grafana の形がどれだけ拾うか。fault ごと、分母つき
    cause = {}
    for r in per_trace:
        d = cause.setdefault(r["fault"], dict(traces=0, with_cause_log=0, real_found=0, inventory_span_found=0, lines_all=[], lines_entry=[], lines_inventory=[]))
        d["traces"] += 1
        d["lines_all"].append(r["all_lines"])
        d["lines_entry"].append(r["conds"]["grafana_real/grafana_window"]["lines"])
        d["lines_inventory"].append(r["lines_inventory_span"])
        if r["cause_lines_all"]:
            d["with_cause_log"] += 1
            d["real_found"] += 1 if r["cause_lines_real"] else 0
            d["inventory_span_found"] += 1 if r["cause_lines_inventory_span"] else 0
    for d in cause.values():
        d["lines_median_all_services"] = statistics.median(d.pop("lines_all"))
        d["lines_median_entry_form"] = statistics.median(d.pop("lines_entry"))
        d["lines_median_inventory_span_form"] = statistics.median(d.pop("lines_inventory"))
        d["entry_form"] = "{service_name=order-api}（ルートスパンから押した形）"
        d["real_found_of"] = f'{d["real_found"]}/{d["with_cause_log"]}'
        d["inventory_span_found_of"] = f'{d["inventory_span_found"]}/{d["with_cause_log"]}'
    out["_cause_logs_by_fault"] = cause
    return out, per_trace


def diagnose_misses(per_trace, traces, key):
    """引けなかったトレースを 1 件ずつ調べる。広い条件（全サービス・6 時間・行文字列とラベル両方）で探して理由を分類する。"""
    now_ns = time.time_ns()
    by_id = {t["tid"]: t for t in traces}
    out = []
    for rec in per_trace:
        if rec["conds"][key]["lines"]:
            continue
        t = by_id[rec["trace_id"]]
        s, e = now_ns - 6 * 3600 * 10**9, now_ns
        any_sm, _, _ = loki(f'{{service_name=~".+"}} | trace_id="{t["tid"]}"', s, e)
        any_line, _, _ = loki(f'{{service_name=~".+"}} |= "{t["tid"]}"', s, e)
        if any_sm and key.startswith("line_filter"):
            reason = "trace_id は structured metadata にだけある。行の本文には入っていないので、行の文字列では引けない（ログ自体は Loki にある）"
        elif any_sm:
            lo = min(int(v[0]) for _, v in any_sm)
            hi = max(int(v[0]) for _, v in any_sm)
            ws, we = windows(t["tr"], now_ns)["grafana_window"]
            reason = ("ログは Loki にある。ストリームは " + ",".join(sorted({st.get("service_name", "?") for st, _ in any_sm}))
                      + "。範囲内か: " + str(ws <= lo and hi <= we))
        elif any_line:
            reason = "行の文字列にだけ trace_id がある（structured metadata には無い）"
        else:
            reason = "6 時間以内の Loki に、この trace_id のログが無い（ログが出ていない、または取り込み前）"
        out.append(dict(trace_id=t["tid"], fault=t["fault"] or "none", condition=key, reason=reason))
    return out


# ---------- B: Pyroscope ----------
def parse_flame(fg):
    """flamegraph（levels の 4 要素 [offset,total,self,name]）から、関数ごとの self と、原因の関数配下かどうかを求める。"""
    names = fg.get("names") or []
    prev, self_by, cause_self = [], {}, {}
    for lv in fg.get("levels") or []:
        v = [int(x) for x in lv["values"]]
        cur, x = [], 0
        for i in range(0, len(v), 4):
            x += v[i]
            total, slf, ni = v[i + 1], v[i + 2], v[i + 3]
            parent = next((p for p in prev if p[0] <= x and x + total <= p[0] + p[1]), None)
            nm = names[ni]
            under = "recomputeStockChecksum" in nm or (parent is not None and parent[2])
            cur.append((x, total, under))
            self_by[nm] = self_by.get(nm, 0) + slf
            if under:
                cause_self[nm] = True
            x += total
        prev = cur
    return self_by, cause_self


def span_profile(sid, s_ms, e_ms):
    return http(f"{PYRO}/querier.v1.QuerierService/SelectMergeSpanProfile",
                {"profileTypeID": PT, "labelSelector": '{service_name="inventory"}', "spanSelector": [sid], "start": s_ms, "end": e_ms})


def band(ms):
    return "lt_10ms" if ms < 10 else ("10_100ms" if ms < 100 else "ge_100ms")


def measure_profiles(traces):
    rows, times, mism = [], [], 0
    for t in traces:
        sp = t["tr"]["inv"]
        if not sp:
            continue
        dur = (sp["en"] - sp["st"]) / 1e6
        sid = sp["attrs"]["pyroscope.profile.id"]
        s_ms, e_ms = sp["st"] // 10**6, sp["en"] // 10**6
        row = dict(trace_id=t["tid"], fault=t["fault"] or "none", dur_ms=dur)
        for label, (a, b) in {"pm5m": (s_ms - 300000, e_ms + 300000), "exact": (s_ms, e_ms)}.items():
            fg = None
            for i in range(REPS):
                try:
                    r, ms = timed(span_profile, sid, a, b)
                except Exception:
                    r, ms = {}, 0
                if label == "pm5m":
                    times.append(ms)
                fg = fg or r.get("flamegraph")
            total = int((fg or {}).get("total") or 0)
            row[label] = dict(total_ns=total, samples=round(total / 1e7, 1))
            if label == "pm5m" and total:
                self_by, cause = parse_flame(fg)
                top = max(self_by, key=self_by.get)
                row["top_self"], row["top_is_cause"] = top, bool(cause.get(top))
        rows.append(row)
    return rows, times


def summarize_profiles(rows, times):
    out = {"latency_pm5m": dist(times), "by_fault": {}}
    for fault in ("slow_inventory", "none"):
        rs = [r for r in rows if r["fault"] == fault]
        d = {"spans": len(rs), "bands": {}}
        for b in ("lt_10ms", "10_100ms", "ge_100ms"):
            bs = [r for r in rs if band(r["dur_ms"]) == b]
            d["bands"][b] = dict(spans=len(bs),
                                 hit_pm5m=sum(1 for r in bs if r["pm5m"]["total_ns"] > 0),
                                 hit_exact=sum(1 for r in bs if r["exact"]["total_ns"] > 0),
                                 hit_rate_pm5m=round(sum(1 for r in bs if r["pm5m"]["total_ns"] > 0) / len(bs), 4) if bs else None,
                                 median_dur_ms=round(statistics.median([r["dur_ms"] for r in bs]), 2) if bs else None,
                                 median_samples=statistics.median([r["pm5m"]["samples"] for r in bs]) if bs else None,
                                 expected_samples_median=round(statistics.median([r["dur_ms"] / 10 for r in bs]), 2) if bs else None)
        hits = [r for r in rs if r["pm5m"]["total_ns"] > 0]
        d["hit_rate_pm5m"] = round(len(hits) / len(rs), 4) if rs else None
        d["top_self_is_cause"] = sum(1 for r in hits if r.get("top_is_cause"))
        d["top_self_is_cause_rate_of_hits"] = round(d["top_self_is_cause"] / len(hits), 4) if hits else None
        d["top_self_functions"] = {}
        for r in hits:
            d["top_self_functions"][r["top_self"]] = d["top_self_functions"].get(r["top_self"], 0) + 1
        out["by_fault"][fault] = d
    return out


def main():
    run_load()
    picked, counts, total = select_traces()
    print(f"負荷を終えました: {total} 件 {counts}", file=sys.stderr)
    time.sleep(20)  # Loki・Tempo への取り込みを待つ
    traces, lost = [], []
    for fault, rs in picked.items():
        for r in rs:
            tr = fetch_trace(r["trace_id"])
            (traces if tr else lost).append(dict(tid=r["trace_id"], fault=fault, tr=tr) if tr else r["trace_id"])
    print(f"Tempo から取れたトレース: {len(traces)}、取れなかった: {len(lost)}", file=sys.stderr)
    logs, per_trace = measure_logs(traces)
    misses = diagnose_misses(per_trace, traces, "grafana_real/grafana_window")
    misses_1h = diagnose_misses(per_trace, traces, "line_filter/last_6h")
    prof_traces = [t for t in traces if t["fault"] in ("slow_inventory", "")]
    rows, times = measure_profiles(prof_traces)
    prof = summarize_profiles(rows, times)

    gf = logs.get("grafana_real/grafana_window", {})
    lf = logs.get("line_filter/grafana_window", {})
    sl = prof["by_fault"]["slow_inventory"]
    checks = [
        dict(name="Grafana が作る実物のクエリ・同じ時間幅（開始 5 分前から終了 10 分後）で、95% 以上のトレースからログが引ける",
             **{"pass": (gf.get("hit_rate") or 0) >= 0.95}, detail=f'実測 {gf.get("hit_rate")}、期待 0.95 以上（structured metadata の trace_id で絞る）'),
        dict(name="inventory_error のトレースで、Grafana と同じ引き方なら 95% 以上でエラーのログが含まれる",
             **{"pass": (gf.get("error_log_rate") or 0) >= 0.95}, detail=f'実測 {gf.get("error_log_included")}、期待 0.95 以上'),
        dict(name="Grafana と同じ引き方の応答時間の中央値が 1 秒未満（Explore で待てる範囲）",
             **{"pass": (gf.get("latency") or {}).get("median_ms", 1e9) < 1000}, detail=f'実測 {(gf.get("latency") or {}).get("median_ms")} ms'),
        dict(name="slow_inventory のスパンの過半で、self 最大の関数が recomputeStockChecksum かその配下",
             **{"pass": (sl["top_self_is_cause_rate_of_hits"] or 0) > 0.5}, detail=f'実測 {sl["top_self_is_cause"]}/{sl["spans"]}（プロファイルが返ったスパンのうち {sl["top_self_is_cause_rate_of_hits"]}）、期待 0.5 超'),
        dict(name="slow_inventory のスパンの 90% 以上でプロファイルが返る（遅いスパンは標本が十分入る）",
             **{"pass": (sl["hit_rate_pm5m"] or 0) >= 0.9}, detail=f'実測 {sl["hit_rate_pm5m"]}、期待 0.9 以上'),
    ]
    result = dict(
        experiment="e07", title="トレースからログ、トレースからプロファイルへ飛ぶ",
        ran_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), duration_sec=int(time.time() - T0),
        versions=dict(loki="3.7.11", tempo="3.1.2", pyroscope="2.5.1", grafana="13.4.0"),
        params=dict(run_id=RUN_ID, seed=SEED, max_per_fault=MAXN, reps=REPS, load_rps=int(os.environ.get("LOAD_RATE", "20")),
                    load_duration=os.environ.get("LOAD_DURATION", "180s"), requests_total=total, requests_by_fault=counts,
                    grafana_shift="-5m/+10m（画面で実測）", log_selector_service="order-api", profile_type=PT),
        measurements=dict(
            selected_traces={(k or "none"): len(v) for k, v in picked.items()}, traces_found_in_tempo=len(traces), traces_lost=len(lost),
            logs=logs, log_misses_grafana_real_grafana_window=misses, log_misses_line_filter_last_6h=misses_1h, profiles=prof),
        checks=checks, notes=[
            "trace_id は Loki では structured metadata。行の本文には入らないので、行の文字列検索では引けない（line_filter の結果を参照）。",
            "span profile は span_id（pyroscope.profile.id の値）を spanSelector に渡して引く。CPU の標本は 1 秒に 100 回で、10ms 未満のスパンには標本が入らないことが多い。",
        ])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(result, open(OUT, "w"), ensure_ascii=False, indent=2)
    bad = [c["name"] for c in checks if not c["pass"]]
    print(json.dumps({"checks": [(c["name"][:30], c["pass"], c["detail"]) for c in checks]}, ensure_ascii=False, indent=1), file=sys.stderr)
    sys.exit(1 if bad else 0)


main()
