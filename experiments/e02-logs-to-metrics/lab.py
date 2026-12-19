#!/usr/bin/env python3
"""E2: ログからメトリクスを作る（unwrap と recording rule）。

run.sh から呼ぶ。標準ライブラリだけで動く。
共有の Loki（テナント e02-logs）へアクセスログ風の JSON を送り、recording rule が Mimir に作る系列と、
LogQL をその場で計算する range query を比べて、results/e02.json に書く。
"""
import bisect
import gzip
import http.client
import json
import math
import os
import random
import re
import shutil
import statistics
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from array import array
from collections import defaultdict

RUN_ID = os.environ["RUN_ID"]
LOKI = os.environ["LOKI"]
MIMIR = os.environ["MIMIR"]
TENANT = os.environ["TENANT"]
RULE_FILE = os.environ["RULE_FILE"]
WORK = os.environ["WORK"]
OUT = os.environ["OUT"]

LIVE_SEC = 360  # 毎秒送る時間（6 分）
BACKFILL_SEC = 840  # 先に過去分として入れる時間（14 分）。範囲を変えた測定に使う
LEAD_SEC = 30  # 過去分の送信にかける時間の余裕（実測 8 秒ほど）
LINES_PER_SEC = 1000
STEP = 15  # rule の評価間隔と、range query の刻み（秒）
REPEATS = 7
RULE_PLACE_AFTER = 20  # 毎秒の送信を始めてから rule を置くまでの秒数
STREAMS = 4

ROUTES = [
    "/api/v1/orders", "/api/v1/orders/{id}", "/api/v1/cart", "/api/v1/cart/items", "/api/v1/login",
    "/api/v1/logout", "/api/v1/search", "/api/v1/items/{id}", "/api/v1/items", "/api/v1/users/me",
    "/api/v1/users/{id}", "/api/v1/payments", "/api/v1/payments/{id}", "/api/v1/shipping", "/api/v1/reviews",
    "/api/v1/recommendations", "/api/v1/notifications", "/api/v1/coupons", "/api/v1/inventory", "/health",
]
HDR = {"X-Scope-OrgID": TENANT}


def log(msg):
    print(msg, flush=True)


# ---------------------------------------------------------------- HTTP


def get(base, path, params=None, timeout=120):
    url = base + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers=HDR)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {url[:200]}\n{e.read().decode(errors='replace')[:500]}")
    return json.loads(body) if body[:1] in (b"{", b"[") else body.decode(), (time.perf_counter() - t0) * 1000


def loki_range(query, start, end, step):
    d, ms = get(LOKI, "/loki/api/v1/query_range", {"query": query, "start": f"{start:.3f}", "end": f"{end:.3f}", "step": str(step)})
    return d, ms


def loki_instant(query, t):
    d, ms = get(LOKI, "/loki/api/v1/query", {"query": query, "time": f"{t:.3f}"})
    return d, ms


def prom_range(query, start, end, step):
    return get(MIMIR, "/prometheus/api/v1/query_range", {"query": query, "start": f"{start:.3f}", "end": f"{end:.3f}", "step": str(step)})


def prom_instant(query, t=None):
    p = {"query": query}
    if t is not None:
        p["time"] = f"{t:.3f}"
    return get(MIMIR, "/prometheus/api/v1/query", p)


def summarize_ms(vals):
    return {"median_ms": round(statistics.median(vals), 1), "min_ms": round(min(vals), 1), "max_ms": round(max(vals), 1),
            "runs": len(vals), "first_ms": round(vals[0], 1)}


def loki_stats(d):
    s = d.get("data", {}).get("stats", {})
    summ = s.get("summary", {})
    store = s.get("querier", {}).get("store", {})
    return {
        "total_bytes_processed": summ.get("totalBytesProcessed"),
        "total_lines_processed": summ.get("totalLinesProcessed"),
        "exec_time_sec": summ.get("execTime"),
        "chunks_ref": store.get("totalChunksRef"),
        "chunks_downloaded": store.get("totalChunksDownloaded"),
    }


def wait_ready():
    for base in (LOKI, MIMIR):
        end = time.time() + 60
        while time.time() < end:
            try:
                with urllib.request.urlopen(base + "/ready", timeout=5) as r:
                    if b"ready" in r.read():
                        break
            except Exception:
                pass
            time.sleep(2)
        else:
            raise SystemExit(f"{base} が ready にならない")


# ---------------------------------------------------------------- 送るデータ（真の値を手元に残す）


class Truth:
    """送った全行の (時刻 ms、route 番号、status、duration_ms)。時刻順。"""

    def __init__(self):
        self.ts = array("q")
        self.ri = array("b")
        self.st = array("H")
        self.dur = array("d")

    def add(self, ts_ms, ri, st, dur):
        self.ts.append(ts_ms)
        self.ri.append(ri)
        self.st.append(st)
        self.dur.append(dur)

    def window(self, t_ms, width_ms=60000):
        """(t - width, t] の範囲の添字。LogQL の range と同じ開閉。"""
        return bisect.bisect_right(self.ts, t_ms - width_ms), bisect.bisect_right(self.ts, t_ms)


def route_params(rng):
    # route ごとに所要時間の分布（対数正規）とエラー率を決める
    return [(rng.uniform(2.5, 5.0), rng.uniform(0.3, 0.9), rng.choice([0.005, 0.01, 0.02, 0.05, 0.08])) for _ in ROUTES]


def make_second(rng, params, weights, sec_start_ms, truth):
    """1 秒分の行を作り、(ストリーム番号, 時刻 ns 文字列, 本文) の一覧を返す。時刻は [sec_start, sec_start+1s)。"""
    n = LINES_PER_SEC + rng.randint(-50, 50)
    rows = []
    for i in range(n):
        ts_ms = sec_start_ms + (i * 1000) // n
        ri = rng.choices(range(len(ROUTES)), weights)[0]
        mu, sigma, err = params[ri]
        r = rng.random()
        status = rng.choice([500, 502, 503]) if r < err else (rng.choice([400, 404, 429]) if r < err + 0.02 else rng.choice([200, 200, 200, 201, 204]))
        dur = rng.lognormvariate(mu, sigma)
        if rng.random() < 0.01:
            dur *= rng.uniform(3, 8)  # まれに遅い
        dur = round(dur, 1)
        truth.add(ts_ms, ri, status, dur)
        line = json.dumps({"route": ROUTES[ri], "method": "POST" if status == 201 else "GET", "status": status,
                           "duration_ms": dur, "user": f"u{rng.randrange(5000)}"}, separators=(",", ":"))
        rows.append((i % STREAMS, str(ts_ms * 1000000), line))
    return rows


def build_push(rows):
    streams = [[] for _ in range(STREAMS)]
    for si, ts, line in rows:
        streams[si].append([ts, line])
    return json.dumps({"streams": [
        {"stream": {"service_name": "e02-api", "instance": f"i{si}", "run": RUN_ID}, "values": v}
        for si, v in enumerate(streams) if v
    ]}).encode()


class Pusher:
    def __init__(self):
        host, port = LOKI.replace("http://", "").split(":")
        self.conn = http.client.HTTPConnection(host, int(port), timeout=60)
        self.fail = []
        self.latency_ms = []

    def push(self, body):
        t0 = time.perf_counter()
        self.conn.request("POST", "/loki/api/v1/push", body, {"Content-Type": "application/json", **HDR})
        r = self.conn.getresponse()
        data = r.read().decode(errors="replace")
        self.latency_ms.append((time.perf_counter() - t0) * 1000)
        if r.status not in (200, 204):
            self.fail.append({"http_status": r.status, "body": data[:300]})
        return r.status


# ---------------------------------------------------------------- 比較の道具


def expr_templates():
    """rules.yaml の `record:` と `expr:` を読む（1 行 1 式）。"""
    text = open(RULE_FILE).read()
    pairs = re.findall(r"record:\s*(\S+)\s*\n\s*expr:\s*(.+)", text)
    return {name: expr.strip() for name, expr in pairs}


def with_run(expr):
    return expr.replace('{service_name="e02-api"}', f'{{service_name="e02-api", run="{RUN_ID}"}}')


def matrix_to_map(d, ts_round=3):
    out = {}
    for s in d["data"]["result"]:
        route = s["metric"].get("route")
        for t, v in s["values"]:
            if v in ("NaN", "+Inf", "-Inf"):
                continue
            out[(route, round(float(t), ts_round))] = float(v)
    return out


def diff_stats(a, b):
    """二つの {(route, 時刻): 値} の、共通の点の差。"""
    common = sorted(set(a) & set(b))
    diffs = [abs(a[k] - b[k]) for k in common]
    rel = [abs(a[k] - b[k]) / abs(b[k]) for k in common if b[k]]
    return {
        "points_a": len(a), "points_b": len(b), "common_points": len(common),
        "only_in_a": len(set(a) - set(b)), "only_in_b": len(set(b) - set(a)),
        "max_abs_diff": round(max(diffs), 6) if diffs else None,
        "mean_abs_diff": round(sum(diffs) / len(diffs), 6) if diffs else None,
        "max_rel_diff": round(max(rel), 6) if rel else None,
        "mean_rel_diff": round(sum(rel) / len(rel), 6) if rel else None,
    }


def quantile_interp(sorted_vals, q):
    # Prometheus の quantile と同じ（rank = q * (n - 1) の線形補間）
    n = len(sorted_vals)
    if n == 0:
        return None
    rank = q * (n - 1)
    lo = int(math.floor(rank))
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)


def quantile_nearest(sorted_vals, q):
    n = len(sorted_vals)
    if n == 0:
        return None
    return sorted_vals[max(0, math.ceil(q * n) - 1)]


def time_repeated(fn):
    times, last = [], None
    for _ in range(REPEATS):
        d, ms = fn()
        times.append(ms)
        last = d
    return times, last


# ---------------------------------------------------------------- 本体


def main():
    t_begin = time.time()
    wait_ready()
    templates = expr_templates()
    need = ["e02:http_requests:count1m", "e02:http_errors:count1m", "e02:http_error_ratio:1m", "e02:http_duration_ms:p95_1m"]
    for n in need:
        if n not in templates:
            raise SystemExit(f"rules.yaml に {n} がない")
    os.makedirs(WORK, exist_ok=True)
    rule_backup = os.path.join(WORK, "rules.yaml.bak")
    shutil.copyfile(RULE_FILE, rule_backup)
    notes = []
    checks = []

    def chk(name, ok, detail):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    def ruler_lists():
        try:
            d, _ = get(LOKI, "/loki/api/v1/rules")
        except RuntimeError:
            return False  # rule が 1 つもないと 404 が返る
        return "e02-access" in (d if isinstance(d, str) else json.dumps(d))

    try:
        # 1. rule を外して、ruler が手放すのを待つ（前の実行の rule が残っていると、反映時間を測れない）
        os.remove(RULE_FILE)
        t_rm = time.time()
        while ruler_lists() and time.time() - t_rm < 90:
            time.sleep(1)
        rule_remove_sec = round(time.time() - t_rm, 1)
        log(f"rule を外した。ruler が手放すまで {rule_remove_sec} 秒")

        # 2. 過去分を先に入れる。時刻は [S_live - 840 秒, S_live)。S_live は少し先
        rng = random.Random(20260920)
        params = route_params(rng)
        weights = [1.0 / (i + 1) ** 0.7 for i in range(len(ROUTES))]
        truth = Truth()
        pusher = Pusher()
        s_live = int(time.time()) + LEAD_SEC
        t_bf = time.time()
        for k in range(BACKFILL_SEC):
            rows = make_second(rng, params, weights, (s_live - BACKFILL_SEC + k) * 1000, truth)
            pusher.push(build_push(rows))
        backfill_sec = time.time() - t_bf
        log(f"過去分 {len(truth.ts)} 行を {backfill_sec:.0f} 秒で送った（予定の余裕 {LEAD_SEC} 秒）")
        if time.time() >= s_live:
            raise SystemExit("過去分の送信が間に合わなかった。LEAD_SEC を増やす")

        # 3. 毎秒の送信（別スレッド）。第 k 秒の行は [S+k-1, S+k) の時刻を持ち、S+k に送る（送信の遅れが平均 0.5 秒つく）
        live_info = {"pushed": 0, "late_ms": []}

        def sender():
            for k in range(1, LIVE_SEC + 1):
                target = s_live + k
                rows = make_second(rng, params, weights, (target - 1) * 1000, truth)
                body = build_push(rows)
                wait = target - time.time()
                if wait > 0:
                    time.sleep(wait)
                live_info["late_ms"].append(max(0.0, (time.time() - target) * 1000))
                pusher.push(body)
                live_info["pushed"] += len(rows)

        th = threading.Thread(target=sender)
        wait = s_live - time.time()
        if wait > 0:
            time.sleep(wait)
        th.start()
        t_live_start = time.time()

        # 4. 送信を始めて RULE_PLACE_AFTER 秒後に rule を置き、反映の時間を測る
        time.sleep(max(0, s_live + RULE_PLACE_AFTER - time.time()))
        shutil.copyfile(rule_backup, RULE_FILE)
        t_place = time.time()
        t_listed = t_sample = first_sample_ts = None
        while time.time() - t_place < 180:
            if t_listed is None and ruler_lists():
                t_listed = time.time()
            if t_listed is not None:
                d, _ = prom_instant(f'e02:http_requests:count1m{{run="{RUN_ID}"}}')
                if d["data"]["result"]:
                    t_sample = time.time()
                    first_sample_ts = max(float(s["value"][0]) for s in d["data"]["result"])
                    break
            time.sleep(1)
        rule_listed_sec = round(t_listed - t_place, 1) if t_listed else None
        rule_first_sample_sec = round(t_sample - t_place, 1) if t_sample else None
        log(f"rule を置いてから ruler に出るまで {rule_listed_sec} 秒、Mimir に最初の点が出るまで {rule_first_sample_sec} 秒")
        chk("rule が ruler に反映され、Mimir に系列が届いた", t_sample is not None, f"反映 {rule_listed_sec} 秒、最初の点 {rule_first_sample_sec} 秒")
        if t_sample is None:
            raise SystemExit("rule が反映されない")

        th.join()
        s_end = s_live + LIVE_SEC
        # 評価の遅れ: 送信が終わった直後の、Mimir の最新の「記録された点」の古さ（instant query の時刻ではなく、点自身の時刻）
        d, _ = prom_instant(f'e02:http_requests:count1m{{run="{RUN_ID}"}}[1m]')
        newest = max(float(v[0]) for s in d["data"]["result"] for v in s["values"])
        newest_age_sec = round(time.time() - newest, 1)
        # 最後の評価と remote write が済むまで待つ
        time.sleep(25)

        sent_lines = len(truth.ts)
        live_lines = live_info["pushed"]
        chk("毎秒 1,000 行前後を 6 分間送れた", not pusher.fail and 950 <= live_lines / LIVE_SEC <= 1050,
            f"{live_lines / LIVE_SEC:.0f} 行/秒、{LIVE_SEC} 秒、push の失敗 {len(pusher.fail)} 件")

        # 5. 比べる区間（刻みの格子にそろえる）
        w_start = math.ceil(first_sample_ts / STEP) * STEP
        w_end = (s_end // STEP) * STEP - STEP
        window_sec = w_end - w_start

        metrics = {
            "requests": "e02:http_requests:count1m",
            "p95": "e02:http_duration_ms:p95_1m",
            "error_ratio": "e02:http_error_ratio:1m",
        }
        comparison = {}
        for key, rec in metrics.items():
            logql = with_run(templates[rec])
            promql = f'{rec}{{run="{RUN_ID}"}}'
            ta, da = time_repeated(lambda: loki_range(logql, w_start, w_end, STEP))
            tb, db = time_repeated(lambda: prom_range(promql, w_start, w_end, STEP))
            ma, mb = matrix_to_map(da, 0), matrix_to_map(db, 0)
            comparison[key] = {
                "logql": logql, "promql": promql,
                "logql_range": summarize_ms(ta), "promql_range": summarize_ms(tb),
                "logql_stats": loki_stats(da),
                "same_grid_diff": diff_stats(ma, mb),
                "speedup_median": round(statistics.median(ta) / statistics.median(tb), 1),
            }

        # 5b. 時刻をそろえた比較: Mimir に記録された点の時刻ちょうどで、LogQL を instant で計算する
        aligned = {}
        truth_cmp = {}
        model_rows = []
        bucket_cache = {}

        def bucket(t):
            """時刻 t の 1 分窓にある送信済みの値を、route ごとに分ける。"""
            if t not in bucket_cache:
                lo, hi = truth.window(int(round(t * 1000)))
                b = [[] for _ in ROUTES]
                bt = [[] for _ in ROUTES]
                for j in range(lo, hi):
                    b[truth.ri[j]].append(truth.dur[j])
                    bt[truth.ri[j]].append(truth.ts[j])
                bucket_cache[t] = (b, bt)
            return bucket_cache[t]

        for key in ("requests", "p95"):
            rec = metrics[key]
            d, _ = prom_instant(f'{rec}{{run="{RUN_ID}"}}[{int(window_sec + 120)}s]', w_end + 1)
            rec_map = {}
            for s in d["data"]["result"]:
                route = s["metric"]["route"]
                for t, v in s["values"]:
                    if w_start <= float(t) <= w_end:
                        rec_map[(route, round(float(t), 3))] = float(v)
            ts_list = sorted({t for _, t in rec_map})
            logql_map = {}
            expr = with_run(templates[rec])
            for t in ts_list:
                dd, _ = loki_instant(expr, t)
                for s in dd["data"]["result"]:
                    logql_map[(s["metric"].get("route"), t)] = float(s["value"][1])
            aligned[key] = {"samples_compared_ts": len(ts_list), **diff_stats(logql_map, rec_map)}
            aligned[key]["sample_time_offsets_sec"] = sorted({round(t % STEP, 1) for t in ts_list})[:5]
            # 送った値から出した真の値（p95 のみ。requests は送った行数から数える）
            rows = []
            for (route, t), v_rec in rec_map.items():
                ri = ROUTES.index(route)
                bd, bt = bucket(t)
                vals = bd[ri]
                if key == "requests":
                    # 評価の時刻 t の秒の頭より後の行は、まだ送っていない（行は [k-1, k) の時刻で、k 秒に送る）
                    pushed = bisect.bisect_left(bt[ri], int(math.floor(t)) * 1000)
                    model_rows.append(v_rec == pushed)
                    rows.append((route, t, v_rec, logql_map.get((route, t)), len(vals), len(vals)))
                else:
                    sv = sorted(vals)
                    rows.append((route, t, v_rec, logql_map.get((route, t)), quantile_interp(sv, 0.95), quantile_nearest(sv, 0.95)))
            def stat(idx_val, idx_truth):
                ds = [abs(r[idx_val] - r[idx_truth]) for r in rows if r[idx_val] is not None and r[idx_truth] is not None]
                rl = [abs(r[idx_val] - r[idx_truth]) / r[idx_truth] for r in rows if r[idx_val] is not None and r[idx_truth]]
                return {"n": len(ds), "max_abs": round(max(ds), 4) if ds else None, "mean_abs": round(sum(ds) / len(ds), 4) if ds else None,
                        "max_rel": round(max(rl), 5) if rl else None, "mean_rel": round(sum(rl) / len(rl), 5) if rl else None}
            if key == "requests":
                aligned["requests"]["recorded_equals_pushed_by_eval_ratio"] = round(sum(model_rows) / len(model_rows), 4)
            truth_cmp[key] = {
                "recorded_vs_truth_interpolated": stat(2, 4),
                "logql_instant_vs_truth_interpolated": stat(3, 4),
                "logql_instant_vs_truth_nearest_rank": stat(3, 5),
                "recorded_vs_truth_nearest_rank": stat(2, 5),
            }

        # 6. 期間を変えたときの LogQL の伸び方（送った 20 分の範囲で、末尾をそろえる）
        scaling = []
        e_end = (s_end // STEP) * STEP
        for minutes in (1, 2, 5, 10, 15, 19):
            row = {"minutes": minutes, "points": minutes * 60 // STEP + 1}
            for key in ("requests", "p95"):
                expr = with_run(templates[metrics[key]])
                ts_, dd = time_repeated(lambda: loki_range(expr, e_end - minutes * 60, e_end, STEP))
                row[key] = {**summarize_ms(ts_), "stats": loki_stats(dd)}
            promql = f'e02:http_requests:count1m{{run="{RUN_ID}"}}'
            tp, _ = time_repeated(lambda: prom_range(promql, max(e_end - minutes * 60, w_start), e_end, STEP))
            row["promql_requests"] = summarize_ms(tp)
            scaling.append(row)
            log(f"{minutes} 分: requests {row['requests']['median_ms']} ms、p95 {row['p95']['median_ms']} ms、Mimir {row['promql_requests']['median_ms']} ms")

        # 7. Mimir にできた系列の数
        series = {}
        d, _ = get(MIMIR, "/prometheus/api/v1/series", {"match[]": f'{{__name__=~"e02:.+", run="{RUN_ID}"}}', "start": str(int(w_start - 60)), "end": str(int(w_end + 60))})
        for s in d["data"]:
            series[s["__name__"]] = series.get(s["__name__"], 0) + 1
        total_series = sum(series.values())

        # 8. 検証（期待は実行前に決めたもの）
        chk("Mimir の系列数が route 数（20）× rule の数と一致", all(series.get(n) == len(ROUTES) for n in ("e02:http_requests:count1m", "e02:http_duration_ms:p95_1m"))
            and series.get("e02:http_error_ratio:1m", 0) <= len(ROUTES),
            f"系列数 {series}（error_ratio は誤りのない route の系列が出ないため 20 以下）")
        ar = aligned["requests"]
        tr = truth_cmp["requests"]["logql_instant_vs_truth_interpolated"]
        chk("送信後に計算した LogQL の件数が、送った行数と全点で一致", tr["n"] > 0 and tr["max_abs"] == 0,
            f"n={tr['n']}、最大の差 {tr['max_abs']}")
        chk("Mimir に記録された件数が、評価の時点で未送信の行（直近 1 秒未満）を除いた値と 90% 以上の点で一致",
            ar["recorded_equals_pushed_by_eval_ratio"] >= 0.9,
            f"一致 {ar['recorded_equals_pushed_by_eval_ratio']}。記録値と LogQL の件数の差は平均 {ar['mean_rel_diff']}、最大 {ar['max_rel_diff']}（相対）")
        ap = aligned["p95"]
        chk("時刻をそろえた p95 の差の平均が、値の 1% 以内", ap["mean_rel_diff"] is not None and ap["mean_rel_diff"] <= 0.01,
            f"平均の相対差 {ap['mean_rel_diff']}、最大の絶対差 {ap['max_abs_diff']} ms")
        tp95 = truth_cmp["p95"]["logql_instant_vs_truth_interpolated"]
        chk("LogQL の p95 が、送った値の p95（線形補間）と 1% 以内で一致", tp95["mean_rel"] is not None and tp95["mean_rel"] <= 0.01,
            f"平均の相対差 {tp95['mean_rel']}、最大の絶対差 {tp95['max_abs']} ms（n={tp95['n']}）")
        chk("(a) と (b) の比較に使った点が十分にある", comparison["requests"]["same_grid_diff"]["common_points"] >= len(ROUTES) * 15,
            f"共通の点 {comparison['requests']['same_grid_diff']['common_points']}")

        # 落とし穴の記録（実測）
        notes.append(f"rule を置いてから ruler の API に出るまで {rule_listed_sec} 秒（API は保存先のファイルを読むだけで、評価の開始を意味しない）、Mimir に最初の点が出るまで {rule_first_sample_sec} 秒かかった。ruler の poll_interval は 10 秒、group の interval は 15 秒。")
        notes.append(f"rule を外してから ruler が手放すまで {rule_remove_sec} 秒かかった。")
        notes.append(f"送信が終わった直後の時点で、Mimir の最新の点は {newest_age_sec} 秒前のものだった（評価の間隔は {STEP} 秒）。")
        sf = comparison["requests"]["same_grid_diff"]
        notes.append(f"同じ格子（{STEP} 秒刻み）で range query を比べると、Mimir 側は直前の評価の値を拾うため、件数は平均 {sf['mean_rel_diff']} の相対差（最大 {sf['max_rel_diff']}）でずれた。")
        notes.append(f"error_ratio の系列は {series.get('e02:http_error_ratio:1m')} 本。エラーが 0 件の route は、分子の系列が無く割り算の結果から消える。")

        # 送った値を手元に残す
        with gzip.open(os.path.join(WORK, f"sent-{RUN_ID}.csv.gz"), "wt") as f:
            f.write("ts_ms,route,status,duration_ms\n")
            for j in range(len(truth.ts)):
                f.write(f"{truth.ts[j]},{ROUTES[truth.ri[j]]},{truth.st[j]},{truth.dur[j]}\n")

        result = {
            "experiment": "e02",
            "title": "ログからメトリクスを作る（LogQL のその場計算と recording rule）",
            "ran_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "duration_sec": round(time.time() - t_begin),
            "versions": {"loki": "3.7.11", "mimir": "3.2.7"},
            "params": {
                "run_id": RUN_ID, "tenant": TENANT, "routes": len(ROUTES), "lines_per_sec": LINES_PER_SEC, "live_sec": LIVE_SEC,
                "backfill_sec": BACKFILL_SEC, "streams": STREAMS, "sent_lines": sent_lines, "live_lines": live_lines,
                "rule_interval_sec": STEP, "query_step_sec": STEP, "repeats": REPEATS,
                "compare_window_sec": window_sec, "compare_window_start": w_start, "compare_window_end": w_end,
            },
            "measurements": {
                "rule_remove_sec": rule_remove_sec, "rule_listed_sec": rule_listed_sec, "rule_first_sample_sec": rule_first_sample_sec,
                "newest_sample_age_after_send_sec": newest_age_sec,
                "push_latency_ms": {"median": round(statistics.median(pusher.latency_ms), 1), "max": round(max(pusher.latency_ms), 1)},
                "push_failures": pusher.fail[:3],
                "comparison": comparison,
                "aligned_instant_vs_recorded": aligned,
                "vs_truth": truth_cmp,
                "logql_scaling": scaling,
                "mimir_series": series, "mimir_series_total": total_series,
            },
            "checks": checks,
            "notes": notes,
        }
        with open(OUT, "w") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write("\n")
        for c in checks:
            log(("OK " if c["pass"] else "NG ") + c["name"] + "  " + c["detail"])
        sys.exit(1 if any(not c["pass"] for c in checks) else 0)
    finally:
        # rule は常にリポジトリの状態（置いてある）に戻す
        if not os.path.exists(RULE_FILE):
            shutil.copyfile(rule_backup, RULE_FILE)


if __name__ == "__main__":
    main()
