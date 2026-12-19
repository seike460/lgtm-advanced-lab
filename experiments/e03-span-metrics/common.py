"""E3 と E4 で共有する部品（標準ライブラリだけ）。

- 既知の分布のスパンを作る（乱数の種を固定）
- OTLP HTTP（JSON）で Tempo に直接送る
- 送った値から真の分位点・件数を計算する
- Mimir（PromQL）と Tempo（TraceQL metrics）に問い合わせて、応答時間を測る
"""
import http.client
import json
import math
import os
import random
import statistics
import time
import urllib.parse
import urllib.request

TEMPO = os.environ.get("TEMPO_URL", "http://127.0.0.1:13200")
OTLP_HOST = os.environ.get("OTLP_HOST", "127.0.0.1")
OTLP_PORT = int(os.environ.get("OTLP_PORT", "13318"))
MIMIR = os.environ.get("MIMIR_URL", "http://127.0.0.1:19009")

SERVICE = "shop-api"
# ルート 20 種類。リクエスト数は 1/(順位+1) に比例させる（上位に偏る現実的な形）
ROUTES = [
    "/api/orders", "/api/orders/{id}", "/api/cart", "/api/cart/items", "/api/products",
    "/api/products/{id}", "/api/search", "/api/users/{id}", "/api/login", "/api/logout",
    "/api/payments", "/api/payments/{id}", "/api/shipping", "/api/inventory", "/api/reviews",
    "/api/recommendations", "/api/coupons", "/api/notifications", "/api/health", "/api/admin/reports",
]
# 1 つのルートだけを見る実験で使う（5 番目に多いルート）
FOCUS_ROUTE = ROUTES[4]
METHODS = ["GET", "POST", "PUT", "DELETE"]
METHOD_W = [70, 20, 6, 4]
TIERS = ["free", "pro", "enterprise"]
TIER_W = [30, 50, 20]
REGIONS = ["ap-northeast-1", "ap-northeast-3", "us-east-1", "eu-west-1"]
BIAS_TIER, BIAS_REGION = "free", "ap-northeast-3"
# 全体のエラー率が約 5% になる組み合わせ。
# 偏り（free かつ ap-northeast-3）は全体の 7.5%。そこが 40%、他が 2.2% なので 0.075*0.40+0.925*0.022 = 5.0%
ERR_BIAS = 0.40
ERR_BASE = 0.022
QS = [0.5, 0.9, 0.99, 0.999]
QNAMES = ["p50", "p90", "p99", "p99.9"]


def build_spans(seed, total, run_id=""):
    """全スパンの属性と所要時間を先に作る。同じ seed なら同じ分布・同じ順序になる。

    trace ID と span ID だけは run_id にも依存させる。実行をまたいで同じ ID を送ると、
    Tempo が同じスパンとして重複排除し、件数が合わなくなるため。
    """
    rng = random.Random(seed)
    id_rng = random.Random(f"{seed}-{run_id}")
    route_w = [1.0 / (i + 1) for i in range(len(ROUTES))]
    spans = []
    for _ in range(total):
        # 95% は中央値 80ms（sigma 0.5）、5% は中央値 1.2 秒（sigma 0.4）の対数正規
        if rng.random() < 0.95:
            dur = rng.lognormvariate(math.log(0.080), 0.5)
        else:
            dur = rng.lognormvariate(math.log(1.2), 0.4)
        dur_ns = max(1_000_000, int(dur * 1e9))
        route = rng.choices(ROUTES, route_w)[0]
        method = rng.choices(METHODS, METHOD_W)[0]
        tier = rng.choices(TIERS, TIER_W)[0]
        region = rng.choices(REGIONS)[0]
        p_err = ERR_BIAS if (tier == BIAS_TIER and region == BIAS_REGION) else ERR_BASE
        err = rng.random() < p_err
        spans.append({
            "dur_ns": dur_ns, "route": route, "method": method, "tier": tier,
            "region": region, "err": err,
            "trace_id": "%032x" % id_rng.getrandbits(128),
            "span_id": "%016x" % id_rng.getrandbits(64),
        })
    return spans


def _sattr(k, v):
    return {"key": k, "value": {"stringValue": v}}


def otlp_body(batch, now_ns, run_id):
    """batch のスパンを、終了時刻が now_ns になるように並べた OTLP JSON にする。"""
    out = []
    for s in batch:
        code = 500 if s["err"] else 200
        out.append({
            "traceId": s["trace_id"], "spanId": s["span_id"],
            "name": f"{s['method']} {s['route']}", "kind": 2,
            "startTimeUnixNano": str(now_ns - s["dur_ns"]),
            "endTimeUnixNano": str(now_ns),
            "status": {"code": 2 if s["err"] else 1},
            "attributes": [
                _sattr("http.route", s["route"]),
                _sattr("http.request.method", s["method"]),
                {"key": "http.response.status_code", "value": {"intValue": str(code)}},
                _sattr("customer_tier", s["tier"]),
                _sattr("region", s["region"]),
                _sattr("lab.run_id", run_id),
            ],
        })
    return json.dumps({"resourceSpans": [{
        "resource": {"attributes": [_sattr("service.name", SERVICE)]},
        "scopeSpans": [{"scope": {"name": "lgtm-lab"}, "spans": out}],
    }]}, separators=(",", ":")).encode()


def send_load(spans, tenants, per_sec, seconds, run_id, log=print):
    """毎秒 per_sec 本を 10 回に分けて、全テナントへ同じ内容で送る。

    戻り値は (最初のバッチの送信時刻[秒], 最後のバッチの送信時刻[秒])。
    """
    per_tick = per_sec // 10
    conns = {t: http.client.HTTPConnection(OTLP_HOST, OTLP_PORT, timeout=30) for t in tenants}
    t_begin = time.time()
    first = last = None
    rejected = 0
    for tick in range(seconds * 10):
        target = t_begin + tick * 0.1
        wait = target - time.time()
        if wait > 0:
            time.sleep(wait)
        batch = spans[tick * per_tick:(tick + 1) * per_tick]
        now = time.time()
        body = otlp_body(batch, int(now * 1e9), run_id)
        for tenant, conn in conns.items():
            for attempt in (1, 2):
                try:
                    conn.request("POST", "/v1/traces", body, {
                        "Content-Type": "application/json", "X-Scope-OrgID": tenant})
                    resp = conn.getresponse()
                    data = resp.read()
                    break
                except (ConnectionError, http.client.HTTPException):
                    # keep-alive の接続が切れていたときだけ、つなぎ直して 1 回やり直す
                    if attempt == 2:
                        raise
                    conn.close()
            if resp.status != 200:
                raise RuntimeError(f"OTLP 送信失敗 tenant={tenant} HTTP {resp.status}: {data[:200]!r}")
            ps = json.loads(data or b"{}").get("partialSuccess") or {}
            rejected += int(ps.get("rejectedSpans") or 0)
        first = first or now
        last = now
        if tick % 100 == 99:
            log(f"  送信 {tick + 1}/{seconds * 10} バッチ")
    for c in conns.values():
        c.close()
    return first, last, rejected


# ---- 真の値 ----
def true_quantile(values, q):
    """線形補間（Prometheus や numpy の既定と同じ）の分位点。"""
    v = sorted(values)
    pos = q * (len(v) - 1)
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def rel_err(est, truth):
    return abs(est - truth) / truth


# ---- 問い合わせ ----
def _get(url, headers):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def mimir_query(tenant, promql, at):
    """Mimir の instant query。戻り値は (結果の配列, 所要ミリ秒)。"""
    qs = urllib.parse.urlencode({"query": promql, "time": f"{at:.3f}"})
    t = time.perf_counter()
    d = _get(f"{MIMIR}/prometheus/api/v1/query?{qs}", {"X-Scope-OrgID": tenant})
    ms = (time.perf_counter() - t) * 1000
    if d.get("status") != "success":
        raise RuntimeError(f"Mimir クエリ失敗: {promql}: {d}")
    return d["data"]["result"], ms


def mimir_scalar(tenant, promql, at):
    r, ms = mimir_query(tenant, promql, at)
    return (float(r[0]["value"][1]) if r else None), ms


def tempo_metrics(tenant, traceql, start, end, step=None):
    """TraceQL metrics の instant クエリ。戻り値は (JSON, 所要ミリ秒)。

    step を渡すと range クエリ（/api/metrics/query_range）になる。
    """
    params = {"q": traceql, "start": int(start), "end": int(end)}
    path = "/api/metrics/query"
    if step:
        params["step"] = step
        path = "/api/metrics/query_range"
    t = time.perf_counter()
    d = _get(f"{TEMPO}{path}?{urllib.parse.urlencode(params)}", {"X-Scope-OrgID": tenant})
    return d, (time.perf_counter() - t) * 1000


def label_map(series):
    """TraceQL metrics の labels（key/value の配列）を dict にする。"""
    out = {}
    for l in series.get("labels", []):
        v = l.get("value", {})
        out[l["key"]] = next(iter(v.values())) if v else None
    return out


def timings(fn, n=7):
    """fn を n 回呼び、所要ミリ秒の中央値・最小・最大を返す（fn は (結果, ms) を返す）。"""
    ms = [fn()[1] for _ in range(n)]
    return {"median": round(statistics.median(ms), 1), "min": round(min(ms), 1),
            "max": round(max(ms), 1), "runs": n}


# ---- 3 方式の比較（E3 と E4 で共有） ----
LAT = "traces_spanmetrics_latency"
CLASSIC_NAMES = {f"{LAT}_bucket", f"{LAT}_count", f"{LAT}_sum"}
NATIVE_NAMES = {LAT}


def window_selector(route=None, classic=True):
    sel = f'service="{SERVICE}"'
    if route:
        sel += f',http_route="{route}"'
    return sel


def promql_quantile(method, q, w, route=None):
    sel = window_selector(route)
    if method == "classic":
        return (f"histogram_quantile({q}, sum by (le) "
                f"(increase({LAT}_bucket{{{sel}}}[{w}s])))")
    return f"histogram_quantile({q}, sum(increase({LAT}{{{sel}}}[{w}s])))"


def traceql_filter(run_id, route=None):
    f = f'resource.service.name = "{SERVICE}" && span.lab.run_id = "{run_id}"'
    if route:
        f += f' && span.http.route = "{route}"'
    return "{ " + f + " }"


def traceql_quantiles(tenant, run_id, start, end, route=None):
    """quantile_over_time の 4 分位点を 1 回の問い合わせで取る。戻り値は ({p: 値}, ms)。"""
    q = traceql_filter(run_id, route) + " | quantile_over_time(duration, .5, .9, .99, .999)"
    d, ms = tempo_metrics(tenant, q, start, end)
    out = {}
    for s in d.get("series", []):
        out[label_map(s)["p"]] = s["value"]
    return out, ms


def series_counts(tenant, at):
    """テナントの traces_spanmetrics_* の系列数を、メトリクス名ごとに返す。"""
    r, _ = mimir_query(tenant, 'count by (__name__) ({__name__=~"traces_spanmetrics.*"})', at)
    return {x["metric"]["__name__"]: int(float(x["value"][1])) for x in r}


def native_bucket_stats(tenant, at):
    """native histogram の実際のバケット数（系列ごとの最大と、全系列を足したときの数）。"""
    r, _ = mimir_query(tenant, f'{LAT}{{service="{SERVICE}"}}', at)
    per_series = [len(x["histogram"][1]["buckets"]) for x in r if "histogram" in x]
    r2, _ = mimir_query(tenant, f'sum({LAT}{{service="{SERVICE}"}})', at)
    merged = len(r2[0]["histogram"][1]["buckets"]) if r2 else None
    return {"series": len(per_series), "per_series_max": max(per_series) if per_series else None,
            "per_series_median": statistics.median(per_series) if per_series else None,
            "merged": merged}


def measure_methods(spans, run_id, tenants, t0, t1, at, w, timing_n=7, log=print):
    """3 方式で分位点を求め、真の値との相対誤差と応答時間を返す。

    tenants は {"classic": テナント, "native": テナント, "traceql": テナント}。
    t0 と t1 は送信の最初と最後の時刻、at は Mimir の評価時刻、w は increase の窓（秒）。
    """
    durs = [s["dur_ns"] / 1e9 for s in spans]
    durs_route = [s["dur_ns"] / 1e9 for s in spans if s["route"] == FOCUS_ROUTE]
    truth = {"all": {n: true_quantile(durs, q) for n, q in zip(QNAMES, QS)},
             "route": {n: true_quantile(durs_route, q) for n, q in zip(QNAMES, QS)}}
    tq_start, tq_end = t0 - 30, t1 + 30
    methods = {}
    for m in ("classic", "native", "traceql"):
        tenant = tenants[m]
        est = {"all": {}, "route": {}}
        if m == "traceql":
            for scope, route in (("all", None), ("route", FOCUS_ROUTE)):
                vals, _ = traceql_quantiles(tenant, run_id, tq_start, tq_end, route)
                est[scope] = {n: vals[q] for n, q in zip(QNAMES, QS)}
        else:
            for scope, route in (("all", None), ("route", FOCUS_ROUTE)):
                for n, q in zip(QNAMES, QS):
                    v, _ = mimir_scalar(tenant, promql_quantile(m, q, w, route), at)
                    est[scope][n] = v
        err = {s: {n: rel_err(est[s][n], truth[s][n]) for n in QNAMES} for s in est}
        signed = {s: {n: (est[s][n] - truth[s][n]) / truth[s][n] for n in QNAMES} for s in est}
        # 応答時間: サービス全体の p99 を timing_n 回
        if m == "traceql":
            q99 = traceql_filter(run_id) + " | quantile_over_time(duration, .99)"
            qms = timings(lambda: tempo_metrics(tenant, q99, tq_start, tq_end), timing_n)
            q4 = timings(lambda: traceql_quantiles(tenant, run_id, tq_start, tq_end), timing_n)
        else:
            qms = timings(lambda: mimir_query(tenant, promql_quantile(m, 0.99, w), at), timing_n)
            q4 = None
        methods[m] = {
            "quantile_error": {n: round(err["all"][n], 5) for n in QNAMES},
            "quantile_error_route": {n: round(err["route"][n], 5) for n in QNAMES},
            "quantile_error_signed": {n: round(signed["all"][n], 5) for n in QNAMES},
            "quantile_error_route_signed": {n: round(signed["route"][n], 5) for n in QNAMES},
            "quantile_seconds": {n: round(est["all"][n], 6) for n in QNAMES},
            "quantile_seconds_route": {n: round(est["route"][n], 6) for n in QNAMES},
            "query_ms": qms,
        }
        if q4:
            methods[m]["query_ms_4_quantiles"] = q4
        log(f"  {m}: p99 誤差 {err['all']['p99']:.3%}（全体）、{err['route']['p99']:.3%}（1 ルート）、"
            f"応答 {qms['median']} ms")
    return methods, truth


def wait_tempo_count(tenant, run_id, start, end, total, since, timeout=240, log=print):
    """TraceQL metrics が全スパンを数えるまで待つ。戻り値は (最後の送信からの秒数, 数えた件数)。

    Mimir に届いたあとでも、直近のスパンが TraceQL metrics にまだ全部は見えないことがある。
    精度を測る前に、全件が見えるのを待つ。
    """
    cnt = 0
    deadline = time.time() + timeout
    while True:
        d, _ = tempo_metrics(tenant, traceql_filter(run_id) + " | count_over_time()", start, end)
        cnt = round(sum(s["value"] for s in d.get("series", [])))
        if cnt >= total or time.time() > deadline:
            return round(time.time() - since, 1), cnt
        log(f"  TraceQL metrics が数えた件数 {cnt}/{total}。待つ")
        time.sleep(5)
