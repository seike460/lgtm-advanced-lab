"""E10 の負荷生成。OTLP HTTP(JSON) でトレースを送り、真の値を JSON に書く。標準ライブラリだけ。"""
import http.client, json, math, os, random, sys, time

run_id, rps, seconds, seed, out = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
host, port = "127.0.0.1", 34328
rng = random.Random(seed)  # 乱数の種を固定
SLOW_RATIO, ERR_RATIO = 0.03, 0.02
gw, be = f"e10-gw-{run_id}", f"e10-be-{run_id}"


def hexid(n):
    return "%0*x" % (n, rng.getrandbits(n * 4))


def attrs(d):
    return [{"key": k, "value": ({"intValue": str(v)} if isinstance(v, int) else {"stringValue": v})} for k, v in d.items()]


def span(tid, sid, parent, name, kind, start, dur_ms, err, a):
    s = {"traceId": tid, "spanId": sid, "name": name, "kind": kind,
         "startTimeUnixNano": str(int(start * 1e9)), "endTimeUnixNano": str(int((start + dur_ms / 1000) * 1e9)),
         "attributes": attrs(a), "status": {"code": 2} if err else {"code": 1}}
    if parent:
        s["parentSpanId"] = parent
    return s


def trace(start):
    """1 リクエスト = 3〜5 スパン。根スパンの所要時間と成否を返す。"""
    slow = rng.random() < SLOW_RATIO
    d = rng.uniform(600, 2000) if slow else min(450.0, rng.lognormvariate(math.log(80), 0.45))
    err = rng.random() < ERR_RATIO
    tid, root = hexid(32), hexid(16)
    http_a = {"http.route": "/checkout", "http.request.method": "GET", "http.response.status_code": 500 if err else 200}
    gws = [span(tid, root, None, "GET /checkout", 2, start, d, err, http_a)]
    cli, srv = hexid(16), hexid(16)
    gws.append(span(tid, cli, root, "call backend", 3, start + 0.002, d * 0.9, err, {"peer.service": "backend"}))
    bes = [span(tid, srv, cli, "POST /charge", 2, start + 0.004, d * 0.85, err,
                {"http.route": "/charge", "http.request.method": "POST", "http.response.status_code": 500 if err else 200})]
    if rng.random() < 0.8:
        bes.append(span(tid, hexid(16), srv, "SELECT orders", 3, start + 0.006, d * 0.5, False, {"db.system": "postgresql"}))
    if rng.random() < 0.4:
        bes.append(span(tid, hexid(16), srv, "GET cache", 3, start + 0.005, d * 0.05, False, {"db.system": "redis"}))
    return d, err, gws, bes


def post(gws, bes):
    body = {"resourceSpans": [
        {"resource": {"attributes": attrs({"service.name": gw})}, "scopeSpans": [{"scope": {"name": "e10"}, "spans": gws}]},
        {"resource": {"attributes": attrs({"service.name": be})}, "scopeSpans": [{"scope": {"name": "e10"}, "spans": bes}]}]}
    c = http.client.HTTPConnection(host, port, timeout=20)
    c.request("POST", "/v1/traces", json.dumps(body), {"content-type": "application/json"})
    r = c.getresponse(); r.read(); c.close()
    if r.status != 200:
        raise SystemExit(f"送信失敗 {r.status}")


durs, errs, spans, slows = [], 0, 0, 0
t0 = time.time()
for sec in range(seconds):
    base = t0 + sec
    gws, bes = [], []
    for i in range(rps):
        d, err, g, b = trace(base + i / rps)
        durs.append(d); errs += err; slows += d > 500; spans += len(g) + len(b)
        gws += g; bes += b
    post(gws, bes)
    time.sleep(max(0, t0 + sec + 1 - time.time()))
t1 = time.time()
durs.sort()
q = lambda p: durs[min(len(durs) - 1, int(p * len(durs)))]
json.dump({"run_id": run_id, "send_start": t0, "send_end": t1, "requests": len(durs), "spans": spans,
           "rate_rps": len(durs) / (t1 - t0), "error_ratio": errs / len(durs), "slow_ratio": slows / len(durs),
           "p50_ms": q(0.5), "p99_ms": q(0.99), "gw": gw, "be": be}, open(out, "w"))
