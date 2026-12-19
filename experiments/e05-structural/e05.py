#!/usr/bin/env python3
"""E5: TraceQL の構造演算子で原因を絞る。

トレースを自分で作って Tempo に直接送り、属性だけの検索と構造演算子の検索を、
正解（筋書きごとの不具合トレース）と比べて、適合率・再現率・F1・応答時間を測る。
標準ライブラリだけで動く。使い方は run.sh を参照。
"""
import datetime
import json
import os
import random
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter

ROOT = os.getcwd()
OUT_DIR = os.path.join(ROOT, "experiments/e05-structural/out")
RESULT_PATH = os.path.join(ROOT, "results/e05.json")
STATE_PATH = os.path.join(OUT_DIR, "state.json")

TEMPO = os.environ.get("TEMPO_URL", "http://127.0.0.1:13200")
OTLP = os.environ.get("OTLP_URL", "http://127.0.0.1:13318/v1/traces")
TENANT = os.environ.get("TENANT", "e05-struct")
SEED = int(os.environ.get("E05_SEED", "460"))
LIMIT = 5000  # 検索の上限。全トレース（約 3,000）より大きくして、上限に当たらないようにする
REPEAT = int(os.environ.get("E05_REPEAT", "7"))  # 応答時間の測定回数
TIMELINE_SEC = int(os.environ.get("E05_TIMELINE_SEC", "400"))  # 送信後、この秒数まで「見える件数」の推移を記録
BATCH = 40  # 1 回の送信に入れるトレース数
MS = 1_000_000
KIND_NAME = {1: "internal", 2: "server", 3: "client"}


# ---------------------------------------------------------------- HTTP
def http(method, url, body=None, headers=None, timeout=180):
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("X-Scope-OrgID", TENANT)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    t0 = time.perf_counter()
    try:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
        except urllib.error.URLError as e:
            # Tempo が再起動した直後など。30 秒待って 1 回だけやり直す（検索のみ）
            if method != "GET" or isinstance(e, urllib.error.HTTPError):
                raise
            time.sleep(30)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode()[:300]} <- {url[:400]}") from None
    return json.loads(data) if data else {}, (time.perf_counter() - t0) * 1000


def search(q, start=None, end=None, spss=3):
    """TraceQL 検索。start/end を省くと live-store だけ、付けると backend も引く。"""
    params = {"q": q, "limit": LIMIT, "spss": spss}
    if start is not None:
        params["start"], params["end"] = int(start), int(end)
    data, ms = http("GET", f"{TEMPO}/api/search?{urllib.parse.urlencode(params)}")
    return data, ms


def trace_ids(data):
    # Tempo は先頭の 0 を省いた traceID を返すことがある（16 分の 1 の確率）。32 桁にそろえて比べる
    return {t["traceID"].rjust(32, "0") for t in data.get("traces", [])}


# ---------------------------------------------------------------- トレースの組み立て
class TB:
    """1 本のトレース。スパンを足して、親の終了時刻を子に合わせて伸ばす。"""

    def __init__(self, rng, scenario, variant):
        self.rng = rng
        self.scenario = scenario
        self.variant = variant
        self.tid = f"{rng.getrandbits(128):032x}"
        self.spans = []

    def add(self, parent, name, svc, kind, start, dur, err=False, attrs=None):
        sp = {
            "id": f"{self.rng.getrandbits(64) or 1:016x}",
            "parent": parent["id"] if parent else "",
            "svc": svc, "name": name, "kind": kind,
            "start": start, "end": start + dur, "err": err,
            "attrs": attrs or {}, "_p": parent,
        }
        self.spans.append(sp)
        return sp

    def fit(self):
        for sp in reversed(self.spans):
            p = sp["_p"]
            if p is not None and p["end"] < sp["end"] + MS:
                p["end"] = sp["end"] + MS


def srv(tb, parent, svc, method, route, start, code, err=False, name=None):
    path = route.replace("{id}", str(tb.rng.randint(1000, 99999)))
    attrs = {"http.request.method": method, "http.route": route, "url.path": path,
             "http.response.status_code": code, "network.protocol.version": "1.1"}
    if err:
        attrs["error.type"] = str(code)
    return tb.add(parent, name or f"{method} {route}", svc, 2, start, MS, err, attrs)


def cli(tb, parent, svc, method, target, peer, start, dur, code, err=False, name=None):
    attrs = {"http.request.method": method, "url.full": f"http://{peer}{target}",
             "server.address": peer, "http.response.status_code": code}
    if err:
        attrs["error.type"] = str(code)
    return tb.add(parent, name or f"{method} {target}", svc, 3, start, dur, err, attrs)


def db(tb, parent, svc, op, table, start, dur, err=False, ns="orders"):
    attrs = {"db.system": "postgresql", "db.operation.name": op, "db.collection.name": table,
             "db.namespace": ns, "server.address": f"{ns}-db"}
    if err:
        attrs["error.type"] = "timeout"
    return tb.add(parent, f"{op} {table}", svc, 3, start, dur, err, attrs)


def internal(tb, parent, svc, name, start, err=False):
    return tb.add(parent, name, svc, 1, start, MS, err, {})


# ---------------------------------------------------------------- 筋書き
# 各関数は TB にスパンを足す。t は開始時刻（ナノ秒）。
def a1_nplus1(tb, t):  # 不具合: GET /orders/{id} の直下に DB が 20〜40 本
    r = tb.rng
    root = srv(tb, None, "order-api", "GET", "/orders/{id}", t, 200)
    cur = t + MS
    for _ in range(r.randint(20, 40)):
        d = r.randint(1, 3) * MS
        db(tb, root, "order-api", "SELECT", "order_items", cur, d)
        cur += d + 100_000


def a2_bulk(tb, t):  # 紛らわしい: 一括取り込み。DB 50 本以上だが正常
    r = tb.rng
    root = srv(tb, None, "order-api", "POST", "/bulk-import", t, 202)
    cur = t + MS
    for _ in range(r.randint(50, 80)):
        d = r.randint(1, 3) * MS
        db(tb, root, "order-api", "INSERT", "orders", cur, d)
        cur += d + 100_000


def a2b_batch(tb, t):  # 紛らわしい: バッチの下に HTTP 30 本、各 DB 1 本
    r = tb.rng
    root = internal(tb, None, "order-api", "sync-orders", t)
    cur = t + MS
    for _ in range(30):
        c = cli(tb, root, "order-api", "GET", "/orders", "partner-api", cur, 4 * MS, 200, name="GET")
        db(tb, c, "order-api", "SELECT", "orders", cur + MS, 2 * MS)
        cur += 5 * MS


def a3_bff(tb, t):  # 紛らわしい: BFF が 2 つの API を並べて呼ぶ。片方は GET /orders/{id}、片方は一括
    r = tb.rng
    root = srv(tb, None, "bff", "GET", "/dashboard", t, 200)
    c1 = cli(tb, root, "bff", "GET", "/orders/1", "order-api", t + MS, 20 * MS, 200, name="GET")
    s1 = srv(tb, c1, "order-api", "GET", "/orders/{id}", t + 2 * MS, 200)
    cur = t + 3 * MS
    for _ in range(r.randint(1, 3)):
        db(tb, s1, "order-api", "SELECT", "order_items", cur, 2 * MS)
        cur += 3 * MS
    cur = t + 30 * MS
    c2 = cli(tb, root, "bff", "POST", "/bulk-import", "order-api", cur, 150 * MS, 202, name="POST")
    s2 = srv(tb, c2, "order-api", "POST", "/bulk-import", cur + MS, 202)
    cur += 2 * MS
    for _ in range(r.randint(40, 60)):
        db(tb, s2, "order-api", "INSERT", "orders", cur, 2 * MS)
        cur += 2 * MS + 100_000


def a0_normal(tb, t):
    r = tb.rng
    root = srv(tb, None, "order-api", "GET", "/orders/{id}", t, 200)
    cur = t + MS
    for _ in range(r.randint(1, 3)):
        db(tb, root, "order-api", "SELECT", "order_items", cur, 2 * MS)
        cur += 3 * MS


def _stock_call(tb, parent, t, fail):
    """order-api から inventory を呼ぶ。client と inventory の server と DB を作る。"""
    c = cli(tb, parent, "order-api", "GET", "/stock", "inventory", t, 40 * MS, 500 if fail else 200, fail, name="GET /stock")
    s = srv(tb, c, "inventory", "GET", "/stock", t + MS, 500 if fail else 200, fail)
    db(tb, s, "inventory", "SELECT", "stock", t + 2 * MS, 30 * MS, fail, ns="inventory")
    return c, s


def _payment_call(tb, parent, t, fail):
    c = cli(tb, parent, "order-api", "POST", "/payments", "payment", t, 50 * MS, 503 if fail else 200, fail, name="POST /payments")
    s = srv(tb, c, "payment", "POST", "/payments", t + MS, 503 if fail else 200, fail)
    db(tb, s, "payment", "INSERT", "payments", t + 2 * MS, 20 * MS, False, ns="payment")


def b1_cause(tb, t):  # 不具合: inventory のエラーが order-api のエラーになる
    root = srv(tb, None, "order-api", "POST", "/orders", t, 500, True)
    res = internal(tb, root, "order-api", "reserve-stock", t + MS, True)
    _stock_call(tb, res, t + 2 * MS, True)


def b2_fallback(tb, t):  # 紛らわしい: inventory はエラーだが、代わりの処理で成功
    root = srv(tb, None, "order-api", "POST", "/orders", t, 201)
    res = internal(tb, root, "order-api", "reserve-stock", t + MS)
    _stock_call(tb, res, t + 2 * MS, True)
    internal(tb, res, "order-api", "use-cached-stock", t + 50 * MS)
    _payment_call(tb, root, t + 60 * MS, False)


def b3_validation(tb, t):  # 紛らわしい: 入力不正で order-api がエラー。inventory は呼ばれない
    root = srv(tb, None, "order-api", "POST", "/orders", t, 400, True)
    internal(tb, root, "order-api", "validate-request", t + MS, True)


def b4_payment(tb, t):  # 紛らわしい: inventory はエラーを握りつぶして成功。決済の障害で order-api が失敗
    root = srv(tb, None, "order-api", "POST", "/orders", t, 500, True)
    res = internal(tb, root, "order-api", "reserve-stock", t + MS)
    _stock_call(tb, res, t + 2 * MS, True)
    internal(tb, res, "order-api", "use-cached-stock", t + 50 * MS)
    _payment_call(tb, root, t + 60 * MS, True)


def b0_normal(tb, t):
    root = srv(tb, None, "order-api", "POST", "/orders", t, 201)
    res = internal(tb, root, "order-api", "reserve-stock", t + MS)
    _stock_call(tb, res, t + 2 * MS, False)
    _payment_call(tb, root, t + 50 * MS, False)


def _charge(tb, parent, t, dur, fail):
    c = cli(tb, parent, "order-api", "POST", "/charge", "payment", t, dur, 503 if fail else 200, fail, name="POST /charge")
    s = srv(tb, c, "payment", "POST", "/charge", t + MS, 503 if fail else 200, fail)
    return c, s


def c1_retry(tb, t):  # 不具合: 同じ親の下に POST /charge が 3 回以上、最後以外がエラー
    r = tb.rng
    root = srv(tb, None, "order-api", "POST", "/checkout", t, 200)
    par = internal(tb, root, "order-api", "charge-payment", t + MS)
    n = r.randint(3, 5)
    cur = t + 2 * MS
    for i in range(n):
        _charge(tb, par, cur, 30 * MS, i < n - 1)
        cur += 30 * MS + (i + 1) * 50 * MS  # バックオフ


def c2_parallel(tb, t):  # 紛らわしい: 並列呼び出し。全部成功
    r = tb.rng
    root = srv(tb, None, "order-api", "POST", "/checkout", t, 200)
    par = internal(tb, root, "order-api", "charge-payment", t + MS)
    for i in range(r.randint(3, 6)):
        _charge(tb, par, t + 2 * MS + i * 100_000, 40 * MS, False)


def c3_separate(tb, t):  # 紛らわしい: 別々の親の下で 1 回ずつ呼び、2 件が失敗（再試行ではない）
    root = srv(tb, None, "order-api", "POST", "/checkout", t, 500, True)
    cur = t + MS
    for i in range(3):
        par = internal(tb, root, "order-api", "charge-item", cur, i < 2)
        _charge(tb, par, cur + MS, 30 * MS, i < 2)
        cur += 40 * MS


def c4_two(tb, t):  # 紛らわしい: 1 回失敗して 2 回目で成功（3 回未満）
    root = srv(tb, None, "order-api", "POST", "/checkout", t, 200)
    par = internal(tb, root, "order-api", "charge-payment", t + MS)
    _charge(tb, par, t + 2 * MS, 30 * MS, True)
    _charge(tb, par, t + 100 * MS, 30 * MS, False)


def c0_normal(tb, t):
    root = srv(tb, None, "order-api", "POST", "/checkout", t, 200)
    par = internal(tb, root, "order-api", "charge-payment", t + MS)
    _charge(tb, par, t + 2 * MS, 30 * MS, False)


def n_noise(tb, t):  # ほかの通常トレース。1 割は order-api 自身の DB エラーで失敗
    r = tb.rng
    bad = r.random() < 0.1
    root = srv(tb, None, "order-api", "GET", "/products", t, 500 if bad else 200, bad)
    cur = t + MS
    for i in range(r.randint(1, 2)):
        db(tb, root, "order-api", "SELECT", "products", cur, 2 * MS, bad and i == 0)
        cur += 3 * MS


# (筋書き, 種類, 関数, 本数, 役割)
PLAN = [
    ("A", "A1", a1_nplus1, 150, "bug"),
    ("A", "A2", a2_bulk, 200, "decoy"),
    ("A", "A2b", a2b_batch, 150, "decoy"),
    ("A", "A3", a3_bff, 100, "decoy"),
    ("A", "A0", a0_normal, 400, "normal"),
    ("B", "B1", b1_cause, 200, "bug"),
    ("B", "B2", b2_fallback, 150, "decoy"),
    ("B", "B3", b3_validation, 150, "decoy"),
    ("B", "B4", b4_payment, 150, "decoy"),
    ("B", "B0", b0_normal, 250, "normal"),
    ("C", "C1", c1_retry, 150, "bug"),
    ("C", "C2", c2_parallel, 150, "decoy"),
    ("C", "C3", c3_separate, 100, "decoy"),
    ("C", "C4", c4_two, 100, "decoy"),
    ("C", "C0", c0_normal, 300, "normal"),
    ("N", "N0", n_noise, 400, "normal"),
]
POSITIVE = {"A": "A1", "B": "B1", "C": "C1", "B_fallback": "B2", "B_unrelated": "B3"}


# ---------------------------------------------------------------- OTLP
def attr_val(v):
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    return {"stringValue": str(v)}


def otlp_span(tb, sp):
    d = {
        "traceId": tb.tid, "spanId": sp["id"], "name": sp["name"], "kind": sp["kind"],
        "startTimeUnixNano": str(sp["start"]), "endTimeUnixNano": str(sp["end"]),
        "attributes": [{"key": k, "value": attr_val(v)} for k, v in sp["attrs"].items()],
    }
    if sp["parent"]:
        d["parentSpanId"] = sp["parent"]
    if sp["err"]:
        d["status"] = {"code": 2, "message": sp["attrs"].get("error.type", "error")}
    return d


def otlp_body(traces, run_id):
    by_svc = {}
    for tb in traces:
        for sp in tb.spans:
            by_svc.setdefault(sp["svc"], []).append(otlp_span(tb, sp))
    return json.dumps({"resourceSpans": [{
        "resource": {"attributes": [
            {"key": "service.name", "value": {"stringValue": svc}},
            {"key": "service.version", "value": {"stringValue": "1.0.0"}},
            {"key": "deployment.environment.name", "value": {"stringValue": "lab"}},
            {"key": "lab.run_id", "value": {"stringValue": run_id}}]},
        "scopeSpans": [{"scope": {"name": "e05"}, "spans": spans}],
    } for svc, spans in sorted(by_svc.items())]}).encode()


def build(run_id, base_ns, window_ns):
    rng = random.Random(SEED)
    items = [(s, v, f, role) for s, v, f, n, role in PLAN for _ in range(n)]
    rng.shuffle(items)
    traces = []
    for i, (scen, var, fn, role) in enumerate(items):
        tb = TB(rng, scen, var)
        tb.role = role
        fn(tb, base_ns + i * window_ns // len(items))
        tb.fit()
        traces.append(tb)
    return traces


# ---------------------------------------------------------------- クエリ
def queries(run_id):
    R = f'resource.lab.run_id = "{run_id}"'
    oa = 'resource.service.name = "order-api"'
    inv = 'resource.service.name = "inventory"'
    db_ = 'span.db.system = "postgresql"'
    route_a = 'span.http.route = "/orders/{id}"'
    order_err = f'{R} && {oa} && kind = server && span.http.route = "/orders" && status = error'
    inv_err = f'{R} && {inv} && kind = server && status = error'
    charge = 'kind = client && name = "POST /charge"'
    q = []

    def add(qid, scen, tier, text, ops, pos, ja):
        q.append({"id": qid, "scenario": scen, "tier": tier, "traceql": text, "operators": ops, "positive": pos, "desc": ja})

    add("a_naive", "A", "naive", f'{{ {R} && {oa} && {db_} }} | count() > 15', [], "A",
        "order-api の DB スパンが 1 トレースに 16 本以上")
    add("a_attr", "A", "attr_strong", f'({{ {R} && {route_a} }} && {{ {R} && {db_} }}) | count() > 15', ["&&（スパンセット）"], "A",
        "ルートを指定して、同じトレースに DB スパンが多い（親子は見ない）")
    add("a_childcount", "A", "intrinsic", f'{{ {R} && {route_a} && span:childCount > 15 }}', [], "A",
        "ルートのサーバースパンの直接の子が 16 本以上（演算子ではなく組み込み属性）")
    add("a_struct", "A", "structural", f'{{ {R} && kind = server && {route_a} }} > {{ {R} && {db_} }} | count() > 15', [">"], "A",
        "そのルートのサーバースパンの直接の子の DB スパンが 16 本以上")

    add("b_naive", "B", "naive", f'{{ {R} && {oa} && status = error }}', [], "B",
        "order-api にエラーのスパンがある")
    add("b_attr", "B", "attr_strong", f'{{ {order_err} }} && {{ {inv_err} }}', ["&&（スパンセット）"], "B",
        "order-api のサーバースパンと inventory のサーバースパンが、同じトレースでどちらもエラー")
    add("b_desc", "B", "structural", f'{{ {order_err} }} >> {{ {inv_err} }}', [">>"], "B",
        "エラーの order-api サーバースパンの子孫に、エラーの inventory サーバースパン")
    add("b_chain", "B", "structural", f'{{ {order_err} }} > {{ {R} && status = error }} > {{ {R} && kind = client && status = error }} > {{ {inv_err} }}', [">"], "B",
        "エラーが途切れず、親から子へ 4 段つながっている")
    add("b_neg_a", "B", "negation", f'{{ {order_err} }} !>> {{ {inv_err} }}', ["!>>"], "B_fallback",
        "（否定を試す）エラーの order-api の子孫ではない、エラーの inventory サーバースパン")
    add("b_neg_b", "B", "negation", f'{{ {inv_err} }} !<< {{ {order_err} }}', ["!<<"], "B_unrelated",
        "（否定を試す）エラーの inventory の祖先ではない、エラーの order-api サーバースパン（inventory 以外が原因の失敗を探す）")
    add("b_pos_ok", "B", "structural", f'{{ {R} && {oa} && kind = server && span.http.route = "/orders" && status != error }} >> {{ {inv_err} }}', [">>"], "B_fallback",
        "（否定の代わり）成功した order-api の子孫に、エラーの inventory")
    add("b_union", "B", "union", f'{{ {order_err} }} &>> {{ {R} && status = error }}', ["&>>"], "B",
        "（和集合）エラーの order-api サーバースパンと、その子孫のエラースパンをまとめて返す")

    ce = f'{R} && {charge} && status = error'
    add("c_naive", "C", "naive", f'{{ {R} && {charge} }} | count() > 2', [], "C",
        "POST /charge の client スパンが 1 トレースに 3 本以上")
    add("c_attr", "C", "attr_strong", f'{{ {ce} }} | count() >= 2', [], "C",
        "POST /charge の client スパンのエラーが 1 トレースに 2 本以上")
    add("c_struct", "C", "structural", f'{{ {ce} }} ~ {{ {ce} }}', ["~"], "C",
        "同じ親の下に、エラーの POST /charge が 2 本以上（兄弟）")
    add("c_struct_last", "C", "structural", f'{{ {ce} }} ~ {{ {ce} }} ~ {{ {R} && {charge} && status != error }}', ["~"], "C",
        "兄弟のエラーが 2 本以上あり、さらに同じ親に成功の呼び出しがある（再試行の成功で終わる形）")
    add("c_union", "C", "union", f'{{ {ce} }} &~ {{ {R} && {charge} }}', ["&~"], "C",
        "（和集合）兄弟のエラーと、その兄弟の呼び出しをまとめて返す")
    return q


OPERATORS = [
    {"op": ">>", "meaning": "右の条件に合うスパンのうち、左の条件に合うスパンの子孫であるもの", "used_in": ["b_desc"]},
    {"op": ">", "meaning": "右の条件に合うスパンのうち、左の条件に合うスパンの直接の子であるもの（連結できる）", "used_in": ["a_struct", "b_chain"]},
    {"op": "~", "meaning": "右の条件に合うスパンのうち、左の条件に合うスパンと同じ親を持つ兄弟であるもの", "used_in": ["c_struct", "c_struct_last"]},
    {"op": "!>>", "meaning": "（実験的）右の条件に合うスパンのうち、左の子孫ではないもの", "used_in": ["b_neg_a"]},
    {"op": "!<<", "meaning": "（実験的）右の条件に合うスパンのうち、左の祖先ではないもの", "used_in": ["b_neg_b"]},
    {"op": "&>>", "meaning": "子孫の関係にある左右のスパンを両方返す（和集合）", "used_in": ["b_union"]},
    {"op": "&~", "meaning": "兄弟の関係にある左右のスパンを両方返す（和集合）", "used_in": ["c_union"]},
    {"op": "<<  <  &>  &<  &<<  !>  !<  !~", "meaning": "この実験では使っていない。残りの演算子（全 17 種類）", "used_in": []},
]


NOTES = [
    "検索結果の traceID は先頭の 0 を省くことがある（16 本に 1 本）。32 桁にそろえて正解と比べる",
    "span:childCount と書く。childCount だけでは構文エラー",
    "スパンセットの && のあとに集計を付けるときは括弧が要る: ({a} && {b}) | count() > 15",
    "構造演算子の結果は右側のスパン。{a} > {b} | count() は、トレース全体で右に合ったスパンの数であり、親ごとの数ではない",
    "limit の既定は 20、spss の既定は 3。start/end を付けると backend も引く。付けないと直近 15 分の live-store だけ",
    "過去の時刻（送信の 5 分前から 4 分間）に散らして送ると、時間がたつにつれ検索で見えるトレースが減った（原因は未特定）。時刻は現在にした",
    "属性だけの最良の検索でも、BFF（A3）、決済の障害（B4）、別々の親（C3）は外せなかった。構造演算子で外せた",
    "A は span:childCount でも構造演算子と同じ結果（適合率 1.0）。この問いでは構造演算子が必須ではない",
    "否定演算子（!>> !<<）は公式に実験的。この範囲では正解と一致した。「祖先ではない」は「原因ではない」ではない",
]


# ---------------------------------------------------------------- 評価
def score(hits, positives, truth):
    tp = len(hits & positives)
    fp = len(hits - positives)
    fn = len(positives - hits)
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p and r else 0.0
    rd = lambda x: None if x is None else round(x, 4)
    return {
        "hits": len(hits), "tp": tp, "fp": fp, "fn": fn,
        "precision": rd(p), "recall": rd(r), "f1": rd(f1),
        "fp_by_variant": dict(sorted(Counter(truth.get(t, {"variant": "?"})["variant"] for t in hits - positives).items())),
        "fn_by_variant": dict(sorted(Counter(truth.get(t, {"variant": "?"})["variant"] for t in positives - hits).items())),
    }


def lat(ms):
    s = sorted(ms)
    return {"median": round(statistics.median(s), 1), "min": round(s[0], 1), "max": round(s[-1], 1), "runs": len(s)}


def tree(tb, hits):
    return {
        "trace_id": tb.tid, "scenario": tb.scenario, "variant": tb.variant, "role": tb.role,
        "span_count": len(tb.spans),
        "spans": [{
            "id": s["id"], "parent": s["parent"] or None, "name": s["name"], "service": s["svc"],
            "kind": KIND_NAME[s["kind"]], "status": "error" if s["err"] else "unset",
            "start_ms": round((s["start"] - tb.spans[0]["start"]) / MS, 1),
            "duration_ms": round((s["end"] - s["start"]) / MS, 1),
        } for s in tb.spans],
        "hits": {qid: (tb.tid in ids) for qid, ids in hits.items()},
    }


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_result(res):
    os.makedirs(os.path.dirname(RESULT_PATH), exist_ok=True)
    with open(RESULT_PATH, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
        f.write("\n")


def visibility_point(run_id, s_start, sent_at):
    """いま検索で見えるトレース数と、見えている最古・最新トレースの年齢（秒）。"""
    now = time.time()
    data, _ = search(f'{{ resource.lab.run_id = "{run_id}" }}', s_start, now + 60)
    ts = sorted(int(t["startTimeUnixNano"]) / 1e9 for t in data.get("traces", []))
    return {"age_sec": round(now - sent_at), "visible": len(ts),
            "oldest_visible_age_sec": round(now - ts[0]) if ts else None,
            "newest_visible_age_sec": round(now - ts[-1]) if ts else None}


# ---------------------------------------------------------------- 本体
def run():
    t_begin = time.time()
    os.makedirs(OUT_DIR, exist_ok=True)
    urllib.request.urlopen(f"{TEMPO}/ready", timeout=5).read()
    run_id = f"e05-{int(t_begin)}"
    # 時刻は現在にする。Tempo の検索は、古いスパン（約 5 分より前）を見落とす時間帯があるため、
    # 送信の 20 秒前から 15 秒の間に散らす（落とし穴は README に書いた）
    base_ns = int((t_begin - 20) * 1e9)
    window_ns = 15 * 10**9
    traces = build(run_id, base_ns, window_ns)
    total_spans = sum(len(t.spans) for t in traces)
    truth = {t.tid: {"scenario": t.scenario, "variant": t.variant, "role": t.role, "spans": len(t.spans)} for t in traces}
    positives = {k: {tid for tid, v in truth.items() if v["variant"] == var} for k, var in POSITIVE.items()}
    with open(os.path.join(OUT_DIR, "truth.json"), "w", encoding="utf-8") as f:
        json.dump({"run_id": run_id, "seed": SEED, "traces": truth}, f, ensure_ascii=False)
    checks = []

    # 送信
    t_send = time.time()
    for i in range(0, len(traces), BATCH):
        body = otlp_body(traces[i:i + BATCH], run_id)
        http("POST", OTLP, body, {"Content-Type": "application/json"})
    send_sec = time.time() - t_send
    print(f"送信: {len(traces)} トレース、{total_spans} スパン、{send_sec:.1f} 秒")

    # live-store に見えるまで待つ（start/end なし）
    t_vis = time.time()
    seen, visible_sec = set(), None
    while time.time() - t_vis < 180:
        data, _ = search(f"{{ resource.lab.run_id = \"{run_id}\" }}")
        seen = trace_ids(data)
        if len(seen) >= len(traces):
            visible_sec = time.time() - t_vis
            break
        time.sleep(2)
    print(f"live-store に見えたトレース: {len(seen)} / {len(traces)}（{visible_sec} 秒）")
    checks.append({"name": "送った全トレースが送信直後に検索で見える", "pass": len(seen) == len(traces),
                   "detail": f"見えた {len(seen)} / 送信 {len(traces)}、待ち時間 {None if visible_sec is None else round(visible_sec, 1)} 秒"})

    qs = queries(run_id)
    s_start, s_end = t_begin - 120, time.time() + 60

    # (1) live-store だけ（start/end なし）
    live = {}
    for q in qs:
        data, _ = search(q["traceql"])
        live[q["id"]] = trace_ids(data)

    # (2) 範囲つき（live-store と backend の両方を引く）。応答時間を REPEAT 回測る
    rng_hits, lats, spans_example = {}, {}, {}
    for q in qs:
        ms_list = []
        for i in range(REPEAT):
            data, ms = search(q["traceql"], s_start, s_end, spss=20 if q["tier"] == "union" else 3)
            ms_list.append(ms)
            if i == 0:
                rng_hits[q["id"]] = trace_ids(data)
                spans_example[q["id"]] = data
            elif trace_ids(data) != rng_hits[q["id"]]:
                rng_hits[q["id"]] = trace_ids(data)  # 実行ごとに違う場合は最後を採るが記録する
                q["unstable"] = True
        lats[q["id"]] = lat(ms_list)
        print(f"  {q['id']:14s} {len(rng_hits[q['id']]):5d} 件  中央値 {lats[q['id']]['median']} ms")

    # 送信からの経過で、検索で見えるトレース数がどう変わるか
    timeline = [visibility_point(run_id, s_start, t_begin)]
    while time.time() - t_begin < TIMELINE_SEC:
        time.sleep(20)
        timeline.append(visibility_point(run_id, s_start, t_begin))
        print("  経過", timeline[-1])

    # 結果の組み立て
    qres = []
    for q in qs:
        pos = positives[q["positive"]]
        sc = score(rng_hits[q["id"]], pos, truth)
        item = {k: q[k] for k in ("id", "scenario", "tier", "desc", "operators")}
        item["traceql"] = q["traceql"].replace(run_id, "<RUN_ID>")
        item["positive_set"] = POSITIVE[q["positive"]] if q["positive"] in POSITIVE else q["positive"]
        item.update(accuracy=sc, latency_ms=lats[q["id"]], unstable=q.get("unstable", False),
                    live_only={"hits": len(live[q["id"]]), "same_as_with_range": live[q["id"]] == rng_hits[q["id"]]})
        qres.append(item)
        if q["tier"] in ("structural", "naive", "attr_strong", "intrinsic"):
            pass
    by_id = {q["id"]: q for q in qres}

    # 和集合のクエリが返したスパン数（不具合トレース 1 本あたり）
    def union_spans(qid, scen):
        data = spans_example[qid]
        counts = []
        for t in data.get("traces", []):
            if truth.get(t["traceID"].rjust(32, "0"), {}).get("variant") == POSITIVE[scen]:
                counts.append(sum(len(ss.get("spans", [])) for ss in t.get("spanSets", [])) or len(t.get("spanSet", {}).get("spans", [])))
        return {"traces": len(counts), "spans_returned_per_trace_min": min(counts) if counts else None,
                "spans_returned_per_trace_max": max(counts) if counts else None}
    union_info = {"b_union": union_spans("b_union", "B"), "c_union": union_spans("c_union", "C")}

    # 例: 筋書きごとに不具合 1 本と紛らわしい 1 本（スパン数が最小のもの）
    def pick(var):
        c = [t for t in traces if t.variant == var]
        return min(c, key=lambda t: (len(t.spans), t.tid))
    examples = [tree(pick(v), rng_hits) for v in ("A1", "A3", "B1", "B4", "C1", "C3")]
    examples_other = [tree(pick(v), rng_hits) for v in ("A2", "A2b", "B2", "B3", "C2", "C4")]

    # 確認項目
    for scen, struct_ids, base_ids in (("A", ["a_struct"], ["a_naive", "a_attr", "a_childcount"]),
                                       ("B", ["b_chain"], ["b_naive", "b_attr", "b_desc"]),
                                       ("C", ["c_struct"], ["c_naive", "c_attr"])):
        for sid in struct_ids:
            a = by_id[sid]["accuracy"]
            checks.append({"name": f"筋書き {scen}: 構造演算子の検索（{sid}）が不具合のトレースを漏れなく返す",
                           "pass": a["recall"] == 1.0, "detail": f"再現率 {a['recall']}、適合率 {a['precision']}、F1 {a['f1']}"})
            best = max(by_id[b]["accuracy"]["f1"] for b in base_ids)
            checks.append({"name": f"筋書き {scen}: 構造演算子の F1（{sid}）が、属性だけの検索の最良以上",
                           "pass": a["f1"] >= best, "detail": f"構造 {a['f1']}、属性だけの最良 {best}"})
    for nid, what in (("b_neg_a", "成功した order-api の下の inventory エラー（握りつぶされた失敗）"),
                      ("b_neg_b", "inventory 以外が原因で失敗した order-api（入力不正）")):
        a = by_id[nid]["accuracy"]
        checks.append({"name": f"否定演算子（{nid}）が、{what}を返す",
                       "pass": a["recall"] == 1.0 and a["precision"] == 1.0, "detail": f"再現率 {a['recall']}、適合率 {a['precision']}"})
    checks.append({"name": "検索の件数が上限（limit）に当たっていない",
                   "pass": all(q["accuracy"]["hits"] < LIMIT for q in qres) and len(seen) < LIMIT,
                   "detail": f"limit={LIMIT}、最大件数 {max(q['accuracy']['hits'] for q in qres)}"})
    checks.append({"name": "同じクエリの繰り返しで結果が変わらない", "pass": not any(q["unstable"] for q in qres),
                   "detail": f"{REPEAT} 回ずつ実行"})
    checks.append({"name": "送信直後（live-store だけ）と範囲つき検索で結果の集合が同じ",
                   "pass": all(q["live_only"]["same_as_with_range"] for q in qres),
                   "detail": "違うクエリ: " + (", ".join(q["id"] for q in qres if not q["live_only"]["same_as_with_range"]) or "なし")})

    summary = {}
    for q in qres:
        if q["tier"] == "negation" or q["tier"] == "union":
            continue
        summary.setdefault(q["scenario"], {})[q["id"]] = {
            "tier": q["tier"], "precision": q["accuracy"]["precision"], "recall": q["accuracy"]["recall"],
            "f1": q["accuracy"]["f1"], "hits": q["accuracy"]["hits"], "median_ms": q["latency_ms"]["median"]}

    ver = {"tempo": "3.1.2", "block_format": "vParquet5（3.1 の既定）"}
    try:
        info, _ = http("GET", f"{TEMPO}/api/status/buildinfo", timeout=5)
        ver["tempo"] = info.get("version", ver["tempo"])
    except Exception:
        pass
    res = {
        "experiment": "e05", "title": "TraceQL の構造演算子で原因を絞る",
        "ran_at": now_iso(), "duration_sec": int(time.time() - t_begin), "versions": ver,
        "params": {"tenant": TENANT, "seed": SEED, "run_id": run_id, "traces": len(traces), "spans": total_spans,
                   "search_limit": LIMIT, "latency_repeat": REPEAT,
                   "plan": [{"scenario": s, "variant": v, "traces": n, "role": role} for s, v, _, n, role in PLAN]},
        "measurements": {
            "ingest": {"send_sec": round(send_sec, 1), "visible_in_live_store_sec": None if visible_sec is None else round(visible_sec, 1)},
            "summary_by_scenario": summary,
            "queries": qres,
            "union_spans": union_info,
            "operators": OPERATORS,
            "examples": examples,
            "examples_other_decoys": examples_other,
            "visibility_timeline": timeline,
            "backend_check": {"status": "未確認", "note": "ブロックが backend に書かれ、live-store の保持期間を過ぎたあとの確認は verify-backend で行う"},
        },
        "checks": checks,
        "notes": NOTES,
    }
    write_result(res)
    state = {"run_id": run_id, "s_start": s_start, "s_end": s_end,
             "queries": [{"id": q["id"], "traceql": q["traceql"], "positive": q["positive"], "tier": q["tier"]} for q in qs],
             "hits": {k: sorted(v) for k, v in rng_hits.items()}, "sent_at": t_begin}
    with open(STATE_PATH, "w", encoding="utf-8") as f:
        json.dump(state, f)
    bad = [c for c in checks if not c["pass"]]
    for c in checks:
        print(("OK " if c["pass"] else "NG ") + c["name"] + " | " + c["detail"])
    return 1 if bad else 0


# ---------------------------------------------------------------- backend の確認（後から）
def blocks_listing():
    """local backend の自分のテナントのブロック数。ボリュームを root で読む。"""
    cmd = ["docker", "run", "--rm", "--user", "0", "--entrypoint", "sh",
           "-v", "lgtm-lab-tempo-data:/v:ro", "curlimages/curl:8.14.1", "-c",
           f"ls /v/blocks/{TENANT} 2>/dev/null | wc -l"]
    try:
        return int(subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout.strip() or 0)
    except Exception:
        return None


def verify_backend():
    with open(STATE_PATH, encoding="utf-8") as f:
        st = json.load(f)
    with open(RESULT_PATH, encoding="utf-8") as f:
        res = json.load(f)
    age_min = (time.time() - st["sent_at"]) / 60
    nblocks = blocks_listing()
    s_end = int(time.time()) + 60
    diffs, per_q = [], []
    for q in st["queries"]:
        data, _ = search(q["traceql"], st["s_start"], s_end)
        now = trace_ids(data)
        before = set(st["hits"][q["id"]])
        per_q.append({"id": q["id"], "hits_before": len(before), "hits_now": len(now), "same": now == before})
        if now != before:
            diffs.append(q["id"])
    # live-store だけ（start/end なし）が、まだデータを持っているか
    live_data, _ = search(f'{{ resource.lab.run_id = "{st["run_id"]}" }}')
    prev = res["measurements"].get("backend_check", {})
    history = prev.get("history", []) + ([{k: v for k, v in prev.items() if k not in ("history", "per_query")}] if prev.get("status") == "確認済み" else [])
    res["measurements"]["backend_check"] = {
        "history": history,
        "status": "確認済み", "checked_at": now_iso(), "age_min_since_send": round(age_min, 1),
        "backend_blocks_for_tenant": nblocks, "live_store_trace_count_now": len(trace_ids(live_data)),
        "queries_same_as_right_after_send": not diffs, "queries_changed": diffs, "per_query": per_q,
        "note": "start/end を付けた検索は backend も引く。送信から経過した時間と、ブロック数を併記する",
    }
    write_result(res)
    print(json.dumps({k: v for k, v in res["measurements"]["backend_check"].items() if k != "per_query"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "run"
    sys.exit(verify_backend() if mode == "verify-backend" else run())
