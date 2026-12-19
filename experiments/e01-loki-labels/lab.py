#!/usr/bin/env python3
"""E1: 入れ替わる値をラベルに置くか、structured metadata に置くか。

run.sh から呼ぶ。標準ライブラリだけで動く。
A（既定）と B（ignore_defaults で降ろす）の Loki に、同じログを OTLP(JSON) で送り、
ストリーム数、メモリ、チャンク、取り込み時間、問い合わせ 3 種を測って results/e01.json に書く。
"""
import http.client
import json
import os
import random
import re
import statistics
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

SERVICES = 20
PODS_PER_SERVICE = 100
LINES_PER_POD = 100
SPAN_SEC = 30 * 60
BATCH_LINES = 2000
BAD_PODS = 10  # エラーを多く出す Pod の数（上位 10 件の問い合わせに差をつけるため）
BAD_POD_ERROR_RATE = 0.5
TOTAL_ERROR_RATE = 0.02
REPEATS = 7  # 問い合わせの繰り返し回数（5 回以上）

RUN_ID = os.environ["RUN_ID"]
URLS = {"A": os.environ["URL_A"], "B": os.environ["URL_B"]}
CONTAINERS = {"A": os.environ["CONTAINER_A"], "B": os.environ["CONTAINER_B"]}
WORK = os.environ["WORK"]
OUT = os.environ["OUT"]

ROUTES = ["/orders", "/orders/{id}", "/cart", "/login", "/search", "/items/{id}", "/health"]


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- HTTP と測定の道具


class QueryRejected(Exception):
    def __init__(self, code, text):
        super().__init__(f"HTTP {code}: {text}")
        self.code, self.text = code, text


def http_get(base, path, params=None, headers=None, timeout=120, soft=False):
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=headers or {})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        if soft:
            raise QueryRejected(e.code, e.read().decode(errors="replace")[:500])
        raise SystemExit(f"HTTP {e.code}: {url[:300]}\n{e.read().decode(errors='replace')[:500]}")
    return body, (time.perf_counter() - t0) * 1000


LIMIT_EVENTS = []  # 上限に当たった事実と、上げた値の記録


def raise_limit(side, key, value, reason):
    """テナント "fake" の上限を overrides に足す（5 秒ごとに再読み込みされる）。"""
    path = os.path.join(WORK, f"overrides-{side.lower()}.yaml")
    text = open(path).read()
    if text.strip().endswith("{}"):
        text = "overrides:\n  fake:\n"
    elif "  fake:\n" not in text:
        raise SystemExit("overrides に fake ブロックがない")
    text = text.rstrip("\n") + f"\n    {key}: {value}\n"
    with open(path, "w") as f:
        f.write(text)
    LIMIT_EVENTS.append({"side": side, "limit": key, "raised_to": value, "reason": reason})
    log(f"{side}: {key} に当たった。{value} に上げて続ける")
    time.sleep(12)


def wait_ready(base, timeout=180):
    end = time.time() + timeout
    while time.time() < end:
        try:
            body, _ = http_get(base, "/ready", timeout=5)
            if b"ready" in body:
                return
        except (Exception, SystemExit):
            pass
        time.sleep(2)
    raise SystemExit(f"{base} が ready にならない")


def parse_metrics(text):
    rows = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{[^}]*\})?\s+(\S+)", line)
        if not m:
            continue
        labels = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2) or ""))
        try:
            rows.append((m.group(1), labels, float(m.group(3))))
        except ValueError:
            pass
    return rows


def metric_total(rows, name, **flt):
    return sum(v for n, lb, v in rows if n == name and all(lb.get(k) == x for k, x in flt.items()))


def get_metrics(base):
    body, _ = http_get(base, "/metrics")
    return parse_metrics(body.decode())


def container_mem(name):
    out = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", name],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    used = out.split("/")[0].strip()
    m = re.match(r"([\d.]+)\s*([KMG]i?B)", used)
    unit = {"KiB": 1024, "MiB": 1024**2, "GiB": 1024**3, "KB": 1000, "MB": 1000**2, "GB": 1000**3}[m.group(2)]
    return int(float(m.group(1)) * unit)


def snapshot(side):
    rows = get_metrics(URLS[side])
    return {
        "container_mem_bytes": container_mem(CONTAINERS[side]),
        "heap_inuse_bytes": int(metric_total(rows, "go_memstats_heap_inuse_bytes")),
        "heap_alloc_bytes": int(metric_total(rows, "go_memstats_heap_alloc_bytes")),
        "memory_streams": int(metric_total(rows, "loki_ingester_memory_streams")),
        "memory_chunks": int(metric_total(rows, "loki_ingester_memory_chunks")),
    }


def stats_summary(resp):
    """応答の data.stats から、走査量とチャンクの数を取り出す。"""
    s = resp.get("data", {}).get("stats", {})
    summ = s.get("summary", {})
    store = s.get("querier", {}).get("store", {})
    ing = s.get("ingester", {})
    return {
        "total_bytes_processed": summ.get("totalBytesProcessed"),
        "total_lines_processed": summ.get("totalLinesProcessed"),
        "exec_time_sec": summ.get("execTime"),
        "total_entries_returned": summ.get("totalEntriesReturned"),
        "chunks_ref": store.get("totalChunksRef"),
        "chunks_downloaded": store.get("totalChunksDownloaded"),
        "chunk_decompressed_bytes": store.get("chunk", {}).get("decompressedBytes"),
        "chunk_decompressed_lines": store.get("chunk", {}).get("decompressedLines"),
        "ingester_chunks_matched": ing.get("totalChunksMatched"),
    }


def summarize_ms(vals):
    return {
        "median_ms": round(statistics.median(vals), 1),
        "min_ms": round(min(vals), 1),
        "max_ms": round(max(vals), 1),
        "runs": len(vals),
        "first_ms": round(vals[0], 1),
    }


# ---------------------------------------------------------------- ログの生成


def generate(t0_ns):
    rng = random.Random(46046)
    services = [f"svc-{i:02d}" for i in range(SERVICES)]
    pods = []  # (service, pod_name, instance_id)
    for si, svc in enumerate(services):
        for pi in range(PODS_PER_SERVICE):
            suffix = "".join(rng.choice("bcdfghjklmnpqrstvwxz2456789") for _ in range(5))
            rs = "".join(rng.choice("0123456789abcdef") for _ in range(9))
            iid = "".join(rng.choice("0123456789abcdef") for _ in range(16))
            pods.append((svc, f"{svc}-{rs}-{suffix}", iid))
    bad = set(rng.sample(range(len(pods)), BAD_PODS))
    n_total = len(pods) * LINES_PER_POD
    n_bad_err = BAD_PODS * LINES_PER_POD * BAD_POD_ERROR_RATE
    other_rate = (TOTAL_ERROR_RATE * n_total - n_bad_err) / (n_total - BAD_PODS * LINES_PER_POD)
    events = []  # (ts_ns, pod_index, is_error, route, status, duration, req_id)
    span_ns = SPAN_SEC * 10**9
    for pi in range(len(pods)):
        rate = BAD_POD_ERROR_RATE if pi in bad else other_rate
        # Pod ごとに時刻を散らす（ストリームごとに時刻順にするため、あとで全体を並べ替える）
        for _ in range(LINES_PER_POD):
            ts = t0_ns - rng.randrange(span_ns)
            is_err = rng.random() < rate
            route = rng.choice(ROUTES)
            status = rng.choice([500, 502, 503]) if is_err else rng.choice([200, 200, 200, 201, 204, 301, 404])
            dur = int(rng.lognormvariate(3.5, 0.8))
            events.append((ts, pi, is_err, route, status, dur, f"{rng.getrandbits(48):012x}"))
    events.sort(key=lambda e: (e[0], e[1]))
    return services, pods, events


def make_line(svc, e):
    ts, pi, is_err, route, status, dur, rid = e
    level = "error" if is_err else "info"
    return f'level={level} route={route} status={status} duration_ms={dur} request_id={rid} msg="{"request failed" if is_err else "request done"}"'


def build_batches(services, pods, events):
    batches = []
    for off in range(0, len(events), BATCH_LINES):
        chunk = events[off : off + BATCH_LINES]
        by_pod = defaultdict(list)
        for e in chunk:
            by_pod[e[1]].append(e)  # chunk は時刻順なので、各 Pod の中も時刻順
        resource_logs = []
        for pi, evs in by_pod.items():
            svc, pod, iid = pods[pi]
            ns = f"ns-{int(svc[-2:]) % 4}"
            resource_logs.append({
                "resource": {"attributes": [
                    {"key": "service.name", "value": {"stringValue": svc}},
                    {"key": "k8s.namespace.name", "value": {"stringValue": ns}},
                    {"key": "deployment.environment.name", "value": {"stringValue": "production"}},
                    {"key": "k8s.pod.name", "value": {"stringValue": pod}},
                    {"key": "service.instance.id", "value": {"stringValue": iid}},
                ]},
                "scopeLogs": [{"logRecords": [{
                    "timeUnixNano": str(e[0]),
                    "severityText": "ERROR" if e[2] else "INFO",
                    "body": {"stringValue": make_line(svc, e)},
                    "attributes": [{"key": "http.route", "value": {"stringValue": e[3]}}],
                } for e in evs]}],
            })
        batches.append(json.dumps({"resourceLogs": resource_logs}).encode())
    return batches


# ---------------------------------------------------------------- 取り込み


def ingest(side, batches):
    base = URLS[side]
    host, port = base.replace("http://", "").split(":")
    conn = http.client.HTTPConnection(host, int(port), timeout=120)
    rejections = []
    raised = False
    t0 = time.perf_counter()
    for body in batches:
        attempt = 0
        while True:
            conn.request("POST", "/otlp/v1/logs", body, {"Content-Type": "application/json"})
            r = conn.getresponse()
            data = r.read().decode(errors="replace")
            if r.status in (200, 204):
                break
            rejections.append({"http_status": r.status, "body": data[:400]})
            attempt += 1
            if "active stream limit exceeded" in data and not raised:
                # 上限に当たった事実を記録したうえで、上限を上げて続ける
                raised = True
                raise_limit(side, "max_global_streams_per_user", 100000, data[:300])
            elif attempt >= 5:
                raise SystemExit(f"{side}: 取り込みに失敗: HTTP {r.status} {data[:200]}")
            else:
                time.sleep(2)
    return time.perf_counter() - t0, rejections, raised


def flush_and_wait(side):
    base = URLS[side]
    req = urllib.request.Request(base + "/flush", method="POST")
    urllib.request.urlopen(req, timeout=60).read()
    last = None
    stable = 0
    end = time.time() + 180
    while time.time() < end:
        rows = get_metrics(base)
        cur = (metric_total(rows, "loki_ingester_chunks_flushed_total"), metric_total(rows, "loki_ingester_memory_chunks"))
        if cur == last and cur[1] == 0 and cur[0] > 0:
            stable += 1
            if stable >= 3:
                return rows
        else:
            stable = 0
        last = cur
        time.sleep(3)
    return get_metrics(base)


def chunk_metrics(rows):
    flushed = metric_total(rows, "loki_ingester_chunks_flushed_total")
    stored_bytes = metric_total(rows, "loki_ingester_chunk_stored_bytes_total")
    size_cnt = metric_total(rows, "loki_ingester_chunk_size_bytes_count")
    size_sum = metric_total(rows, "loki_ingester_chunk_size_bytes_sum")
    ent_cnt = metric_total(rows, "loki_ingester_chunk_entries_count")
    ent_sum = metric_total(rows, "loki_ingester_chunk_entries_sum")
    return {
        "chunks_flushed": int(flushed),
        "chunks_stored_total": int(metric_total(rows, "loki_ingester_chunks_stored_total")),
        "chunk_stored_bytes": int(stored_bytes),
        "avg_chunk_stored_bytes": round(stored_bytes / flushed) if flushed else None,
        "chunk_size_hist_count": int(size_cnt),
        "avg_chunk_size_bytes_hist": round(size_sum / size_cnt) if size_cnt else None,
        "avg_entries_per_chunk": round(ent_sum / ent_cnt, 1) if ent_cnt else None,
        "chunks_created_total": int(metric_total(rows, "loki_ingester_chunks_created_total")),
    }


# ---------------------------------------------------------------- 問い合わせ


def run_query(side, kind, query, t_start_s, t_end_s, step=None, instant_time=None, limit=None):
    base = URLS[side]
    times = []
    last = None
    for _ in range(REPEATS):
        if kind == "range":
            params = {"query": query, "start": str(t_start_s), "end": str(t_end_s)}
            if step:
                params["step"] = str(step)
            if limit:
                params["limit"] = str(limit)
            body, ms = http_get(base, "/loki/api/v1/query_range", params)
        else:
            params = {"query": query, "time": str(instant_time)}
            body, ms = http_get(base, "/loki/api/v1/query", params, soft=True)
        times.append(ms)
        last = json.loads(body)
    assert last["status"] == "success", last
    return times, last


def main():
    t_begin = time.time()
    for s in "AB":
        wait_ready(URLS[s])
    time.sleep(20)  # ingester の起動待ち（/ready のあとも数秒は書き込みを断ることがある）

    t0_ns = int(time.time()) * 10**9
    log("ログを生成中")
    services, pods, events = generate(t0_ns)
    batches = build_batches(services, pods, events)
    n_lines = len(events)
    n_err = sum(1 for e in events if e[2])
    payload_mb = sum(len(b) for b in batches) / 1e6
    log(f"{n_lines} 行、エラー {n_err} 行、{len(batches)} リクエスト、{payload_mb:.0f} MB")

    # 真の値
    err_by_pod = Counter(e[1] for e in events if e[2])
    top10 = [pods[p][1] for p, _ in sorted(err_by_pod.items(), key=lambda x: (-x[1], x[0]))[:10]]
    top10_counts = sorted(err_by_pod.values(), reverse=True)[:11]
    target_svc = "svc-05"
    err_svc = sum(1 for e in events if e[2] and pods[e[1]][0] == target_svc)
    target_pod_idx = next(i for i, p in enumerate(pods) if p[0] == target_svc)
    target_pod = pods[target_pod_idx][1]
    target_pod_lines = sum(1 for e in events if e[1] == target_pod_idx)

    m = {"ingest": {}, "before": {}, "after_ingest": {}, "after_flush": {}, "streams": {}, "chunks": {}, "queries": {}}
    rejections_all = {}

    for side in "AB":
        m["before"][side] = snapshot(side)

    for side in "AB":
        log(f"{side}: 取り込み開始")
        sec, rej, raised = ingest(side, batches)
        rejections_all[side] = {"count": len(rej), "first": rej[0] if rej else None, "limit_raised": raised}
        m["ingest"][side] = {"seconds": round(sec, 2), "lines_per_sec": round(n_lines / sec)}
        log(f"{side}: {sec:.1f} 秒")
        time.sleep(5)
        m["after_ingest"][side] = snapshot(side)

    lo = t0_ns // 10**9 - SPAN_SEC - 300
    hi = t0_ns // 10**9 + 120
    for side in "AB":
        body, _ = http_get(URLS[side], "/loki/api/v1/series", {"match[]": '{service_name=~".+"}', "start": str(lo), "end": str(hi)})
        series = json.loads(body)["data"]
        m["streams"][side] = {
            "series_api": len(series),
            "metric_memory_streams": m["after_ingest"][side]["memory_streams"],
            "label_names": sorted({k for s in series for k in s.keys()}),
        }

    for side in "AB":
        log(f"{side}: flush")
        rows = flush_and_wait(side)
        m["chunks"][side] = chunk_metrics(rows)
        m["after_flush"][side] = snapshot(side)

    # 問い合わせ
    start_s = t0_ns // 10**9 - SPAN_SEC - 300
    end_s = t0_ns // 10**9 + 120
    start_s -= start_s % 300  # 5 分の格子にそろえる
    end_s += 300 - end_s % 300
    inst_t = end_s
    rng_s = end_s - start_s
    queries = {
        "q1_one_pod": {
            "A": f'{{service_name="{target_svc}", k8s_pod_name="{target_pod}"}}',
            "B": f'{{service_name="{target_svc}"}} | k8s_pod_name="{target_pod}"',
            "kind": "range", "limit": 1000,
        },
        "q2_service_errors_5m": {
            "A": f'sum(count_over_time({{service_name="{target_svc}"}} |= "level=error" [5m]))',
            "B": f'sum(count_over_time({{service_name="{target_svc}"}} |= "level=error" [5m]))',
            "kind": "range", "step": 300,
        },
        "q3_top10_pods_errors": {
            "A": f'topk(10, sum by (k8s_pod_name) (count_over_time({{service_name=~".+"}} |= "level=error" [{rng_s}s])))',
            "B": f'topk(10, sum by (k8s_pod_name) (count_over_time({{service_name=~".+"}} |= "level=error" [{rng_s}s])))',
            "kind": "instant",
        },
    }
    results = {}
    for qn, q in queries.items():
        results[qn] = {"query_A": q["A"], "query_B": q["B"]}
        for side in "AB":
            args = dict(step=q.get("step"), instant_time=inst_t, limit=q.get("limit"))
            try:
                times, resp = run_query(side, q["kind"], q[side], start_s, end_s, **args)
                rejected = None
            except QueryRejected as e:
                rejected = {"http_status": e.code, "body": e.text}
                if "maximum number of series" not in e.text:
                    raise
                raise_limit(side, "max_query_series", 5000, e.text[:300])
                times, resp = run_query(side, q["kind"], q[side], start_s, end_s, **args)
            r = summarize_ms(times)
            r["stats"] = stats_summary(resp)
            r["rejected_with_default_limit"] = rejected
            r["raw_stats"] = resp["data"]["stats"]
            res = resp["data"]["result"]
            if qn == "q1_one_pod":
                r["returned_lines"] = sum(len(s["values"]) for s in res)
            elif qn == "q2_service_errors_5m":
                r["sum_of_buckets"] = int(sum(float(v[1]) for s in res for v in s["values"]))
            else:
                r["top10_pods"] = [s["metric"].get("k8s_pod_name") for s in sorted(res, key=lambda s: -float(s["value"][1]))]
                r["top10_values"] = sorted((int(float(s["value"][1])) for s in res), reverse=True)
            results[qn][side] = r
    m["queries"] = results

    # 全行が届いたか（走査量の測定とは別の、件数の確認）
    totals = {}
    for side in "AB":
        body, _ = http_get(URLS[side], "/loki/api/v1/query", {"query": f'sum(count_over_time({{service_name=~".+"}}[{rng_s}s]))', "time": str(inst_t)})
        totals[side] = int(float(json.loads(body)["data"]["result"][0]["value"][1]))

    # 検証
    checks = []

    def chk(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    chk("A に拒否（429 など）が出ていない、または出た事実を記録した", True,
        f"A の拒否 {rejections_all['A']['count']} 件、B の拒否 {rejections_all['B']['count']} 件。既定の上限は 5000、A のストリームは {m['streams']['A']['series_api']}")
    chk("A のストリーム数が Pod 数（2,000）と一致", m["streams"]["A"]["series_api"] == len(pods), f"実測 {m['streams']['A']['series_api']}、期待 {len(pods)}")
    chk("B のストリーム数がサービス数（20）と一致", m["streams"]["B"]["series_api"] == SERVICES, f"実測 {m['streams']['B']['series_api']}、期待 {SERVICES}")
    chk("A と B に全行が届いた", totals["A"] == n_lines and totals["B"] == n_lines, f"A={totals['A']} B={totals['B']} 期待 {n_lines}")
    chk("問い合わせ 1 が Pod の全行を返す（A、B とも）", results["q1_one_pod"]["A"]["returned_lines"] == target_pod_lines and results["q1_one_pod"]["B"]["returned_lines"] == target_pod_lines,
        f"A={results['q1_one_pod']['A']['returned_lines']} B={results['q1_one_pod']['B']['returned_lines']} 期待 {target_pod_lines}")
    chk("問い合わせ 2 のエラー数が送った数と一致", results["q2_service_errors_5m"]["A"]["sum_of_buckets"] == err_svc and results["q2_service_errors_5m"]["B"]["sum_of_buckets"] == err_svc,
        f"A={results['q2_service_errors_5m']['A']['sum_of_buckets']} B={results['q2_service_errors_5m']['B']['sum_of_buckets']} 期待 {err_svc}")
    chk("問い合わせ 3 の上位 10 件が送った分の上位 10 件と一致", set(results["q3_top10_pods_errors"]["A"]["top10_pods"]) == set(top10) and set(results["q3_top10_pods_errors"]["B"]["top10_pods"]) == set(top10),
        f"A={len(results['q3_top10_pods_errors']['A']['top10_pods'])} 件、B={len(results['q3_top10_pods_errors']['B']['top10_pods'])} 件、期待 {top10_counts[:10]}（11 位は {top10_counts[10]}）")
    for side in "AB":
        chk(f"{side} の flush 後にチャンクが取れた", m["chunks"][side]["chunks_flushed"] > 0, f"chunks_flushed={m['chunks'][side]['chunks_flushed']}")

    result = {
        "experiment": "e01",
        "title": "入れ替わる値（Pod 名）をラベルに置くか、structured metadata に降ろすか",
        "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "duration_sec": round(time.time() - t_begin),
        "versions": {"loki": "3.7.11"},
        "params": {
            "services": SERVICES, "pods_per_service": PODS_PER_SERVICE, "lines_per_pod": LINES_PER_POD,
            "lines": n_lines, "error_lines": n_err, "span_minutes": SPAN_SEC // 60, "batch_lines": BATCH_LINES,
            "otlp_payload_mb": round(payload_mb), "bad_pods": BAD_PODS, "bad_pod_error_rate": BAD_POD_ERROR_RATE,
            "repeats": REPEATS, "mem_limit": "1g", "max_global_streams_per_user": 5000,
            "target_service": target_svc, "target_pod": target_pod, "target_pod_lines": target_pod_lines,
        },
        "measurements": {**m, "rejections": rejections_all, "limit_events": LIMIT_EVENTS, "total_lines_by_query": totals},
        "checks": checks,
        "notes": [],
    }
    with open(OUT, "w") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
        f.write("\n")
    failed = [c for c in checks if not c["pass"]]
    for c in checks:
        log(("OK " if c["pass"] else "NG ") + c["name"] + "  " + c["detail"])
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
