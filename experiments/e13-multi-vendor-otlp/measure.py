"""E13 delivery の測定。設定ごとに、Collector・Datadog・Grafana Cloud で数えた値を集める。標準ライブラリだけ。

  measure.py collect --variant a --env e13-a --from <epoch秒> --to <epoch秒> --out tmp/e13/delivery
  measure.py summarize --dir tmp/e13/delivery

collect は <out>/<名前>.json を書き、ベンダーの生の応答を <out>/raw/ に残す。
summarize は <dir>/<名前>.json を集めて results/e13.json の delivery を更新する。
接続情報は環境変数から読む（値は表示も保存もしない）。
"""
import argparse, glob, json, os, re, sys, time, urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))

# 実物を見て直す点 1: Grafana Cloud 側の環境ラベル名（先頭から順に試し、空なら次の候補）
GC_ENV_LABELS = ["deployment_environment_name", "deployment_environment"]
# 実物を見て直す点 2: Datadog 側のフィルタ（{env} を目印に置き換える。空なら次の候補）
DD_FILTERS = ["env:{env}", "deployment.environment.name:{env}", "@deployment.environment.name:{env}"]
# Datadog でメトリクスを絞るタグ（同上）
DD_TAGS = ["env:{env}", "deployment.environment.name:{env}"]
# Datadog の問い合わせの区間は [from - DD_LEAD_SEC, to]。
# 設定を続けて流すと、次の設定のデータに前の設定の env のタグも付くので、終わりは延ばさない。
# span_metrics 由来の trace.* の点は集計の区間の始まりの時刻に置かれ、from の数秒前になるので、始まりを 60 秒早める。
DD_LEAD_SEC = 60
DD_HOST = "e13-lab"  # Collector の設定の host.name
# 件数を見るメトリクス（OTel の名前のまま Datadog に入る想定。違えば直す）
DD_COUNT_METRIC = "http.server.request.duration"

EXPORTERS = ["otlp_http/datadog", "otlp_http/grafana"]
SIGNALS = {"spans": "spans", "metric_points": "metric_points", "log_records": "log_records"}
HEAD = 300  # 失敗したときに残す本文の先頭の長さ

URL_RE = re.compile(r"https?://[^\s\"'<>)\]]+")
HOST_RE = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:com|net|eu|io|org|jp)\b(?::\d+)?")


def redact(s):
    """URL とホスト名を伏せる。"""
    return HOST_RE.sub("<host>", URL_RE.sub("<url>", s))


# ---- HTTP ----
def http(method, url, headers=None, body=None, timeout=60):
    """(状態コード, 本文の文字列)。接続できなければ (None, エラーの種類)。"""
    st, text, _ = http_full(method, url, headers, body, timeout)
    return st, text


def http_full(method, url, headers=None, body=None, timeout=60):
    """(状態コード, 本文の文字列, 応答ヘッダーの dict（小文字のキー）)。"""
    data = None if body is None else json.dumps(body).encode()
    h = dict(headers or {})
    if data is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), {k.lower(): v for k, v in r.headers.items()}
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), {k.lower(): v for k, v in e.headers.items()}
    except Exception as e:  # noqa: BLE001
        return None, type(e).__name__, {}


def dg(d, *keys):
    """入れ子の dict を辿る。途中が dict でなければ None。"""
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def lst(x):
    return x if isinstance(x, list) else []


def num(x):
    """数値だけを返す（bool と文字列は None）。"""
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def vec(body):
    """Prometheus / Loki の instant query の応答を [(ラベルの dict, 値)] にする。読めない要素は飛ばす。"""
    out = []
    for x in lst(dg(body, "data", "result")):
        try:
            out.append((x["metric"] if isinstance(x.get("metric"), dict) else {}, float(x["value"][1])))
        except (KeyError, TypeError, ValueError, IndexError, AttributeError):
            continue
    return out


def parse(text):
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        return None


class Reader:
    """1 回の読み取りの結果を作り、生の応答を raw/ に残す。"""

    def __init__(self, out, name):
        self.raw_dir = os.path.join(out, "raw")
        os.makedirs(self.raw_dir, exist_ok=True)
        self.name = name

    def call(self, tag, method, url, headers=None, body=None, retry429=False):
        status, text, hdr = http_full(method, url, headers, body)
        if status == 429 and retry429:
            # 集計 API は 10 秒に 10 回まで。x-ratelimit-reset の秒数（無ければ 10 秒）待って 1 回だけやり直す
            try:
                wait = min(max(float(hdr.get("x-ratelimit-reset", 10)), 1), 60)
            except ValueError:
                wait = 10
            time.sleep(wait + 1)
            status, text, hdr = http_full(method, url, headers, body)
        parsed = parse(text) if status is not None else None
        if parsed is not None and not isinstance(parsed, dict):
            parsed = None  # 想定は JSON のオブジェクト。配列などは読めなかったことにする
        with open(os.path.join(self.raw_dir, f"{self.name}-{tag}.json"), "w") as f:
            json.dump({"status": status, "body": parsed if parsed is not None else redact(text)[:4000]}, f, ensure_ascii=False)
        # 結果に入れるのは状態コードと ok だけ。本文は raw/ にだけ残す
        info = {"status": status, "ok": status == 200 and parsed is not None}
        return info, parsed


# ---- Collector 自身のメトリクス ----
PROM_LINE = re.compile(r"^([a-zA-Z_:][\w:]*)(?:\{(.*)\})?\s+([-+0-9.eEInfNa]+)(?:\s+\d+)?$")
LABEL = re.compile(r'(\w+)="((?:[^"\\]|\\.)*)"')


def parse_prom(text):
    """[(名前, ラベルの dict, 値)]。名前の末尾の _total は外す。"""
    rows = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = PROM_LINE.match(line.strip())
        if not m:
            continue
        name = m.group(1)
        if name.endswith("_total"):
            name = name[: -len("_total")]
        try:
            v = float(m.group(3))
        except ValueError:
            continue
        rows.append((name, dict(LABEL.findall(m.group(2) or "")), v))
    return rows


def collector_metrics(path):
    if not os.path.exists(path):
        return {"error": "prom ファイルがありません"}
    rows = parse_prom(open(path).read())
    exp = {e: {} for e in EXPORTERS}
    rcv = {"accepted": {}, "refused": {}}
    for name, lab, v in rows:
        for sig in SIGNALS.values():
            for kind in ("sent", "send_failed", "enqueue_failed"):
                if name == f"otelcol_exporter_{kind}_{sig}":
                    e = lab.get("exporter")
                    if e is not None:
                        d = exp.setdefault(e, {})
                        d[f"{kind}_{sig}"] = d.get(f"{kind}_{sig}", 0) + v
            for kind in ("accepted", "refused"):
                if name == f"otelcol_receiver_{kind}_{sig}":
                    rcv[kind][sig] = rcv[kind].get(sig, 0) + v
    return {"exporters": exp, "receiver": rcv}


# ---- Collector のログ ----
STATUS_RE = re.compile(r"(?:status[ _]?code|StatusCode|HTTP|code)[\s=:\"']*([1-5]\d{2})\b", re.I)
EXP_RE = re.compile(r"otlp_http/(datadog|grafana)")
PREFIX_RE = re.compile(r"^\S+\s+\|\s")  # docker compose logs の「otelcol-1  | 」
NOTABLE_RE = re.compile(r"fail|error|drop|partial|refus|reject|retry|unavailable|timeout", re.I)
MSG_DIGITS = re.compile(r"\d+")


def parse_log_line(line):
    """(level, msg, 詳細の dict) を返す。console 形式（タブ区切り）と JSON 形式に対応。読めなければ None。"""
    line = PREFIX_RE.sub("", line.rstrip("\n"), count=1)
    if line.startswith("{"):
        try:
            d = json.loads(line)
            return str(d.get("level", "")).lower(), str(d.get("msg", "")), d
        except ValueError:
            return None
    parts = line.split("\t")
    if len(parts) < 4:
        return None
    detail = {}
    if len(parts) >= 5 and parts[4].startswith("{"):
        try:
            detail = json.loads(parts[4])
        except ValueError:
            pass
    return parts[1].strip().lower(), parts[3].strip(), detail


def collector_log(path):
    """exporter、level、HTTP の状態、ログの決まった文面（msg）、件数だけを集計する。error の詳細は入れない。"""
    if not os.path.exists(path):
        return {"error": "ログファイルがありません"}
    counts, dropped = {}, {}
    for line in open(path, errors="replace"):
        r = parse_log_line(line)
        if r is None:
            continue
        level, msg, d = r
        level = level.replace("warning", "warn")
        if level not in ("warn", "error") and not NOTABLE_RE.search(msg):
            continue
        comp = d.get("otelcol.component.id") if isinstance(d, dict) else None
        em = EXP_RE.search(str(comp or ""))
        exporter = f"otlp_http/{em.group(1)}" if em else (str(comp)[:40] if comp else "other")
        sm = STATUS_RE.search(str(d.get("error", ""))) if isinstance(d, dict) else None
        status = int(sm.group(1)) if sm else None
        kind = MSG_DIGITS.sub("N", msg)[:120] or "-"
        key = (exporter, level, status, kind)
        counts[key] = counts.get(key, 0) + 1
        # partial success: 落とされた件数（数値の項目だけ）
        if isinstance(d, dict):
            for k, v in d.items():
                if num(v) is not None and re.search(r"dropped|rejected", k):
                    dk = f"{exporter}/{k}"
                    dropped[dk] = dropped.get(dk, 0) + v
    items = [{"exporter": k[0], "level": k[1], "http_status": k[2], "msg": k[3], "count": n}
             for k, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    by_exporter = {}
    for it in items:
        by_exporter[it["exporter"]] = by_exporter.get(it["exporter"], 0) + it["count"]
    return {"by_exporter": by_exporter, "items": items, "dropped_counts": dropped}


# ---- Grafana Cloud ----
# Grafana Cloud の標準の uid。一覧にあればこれを使い、無いときだけ type で選ぶ
GC_STD_UID = {"tempo": "grafanacloud-traces", "prometheus": "grafanacloud-prom", "loki": "grafanacloud-logs"}
APP_HIST = "http_server_request_duration_seconds_count"  # 届いた量を比べる histogram の件数


def pick_uid(ds):
    ds = [d for d in ds if isinstance(d, dict)]
    ids = {d.get("uid") for d in ds}
    out = {}
    for t, std in GC_STD_UID.items():
        if std in ids:
            out[t] = (std, "standard")
        else:
            u = next((d.get("uid") for d in ds if d.get("type") == t and d.get("uid")), None)
            out[t] = (u, "by_type") if u else (None, None)
    return out


def split_names(names):
    """Grafana Cloud が作ったメトリクス（traces_ で始まる）とアプリが送ったものに分ける。"""
    gen = [n for n in names if n.startswith("traces_")]
    return [n for n in names if not n.startswith("traces_")], gen


def gc_read(rd, env, t_from, t_to):
    base = os.environ.get("GC_GRAFANA_URL", "").rstrip("/")
    tok = os.environ.get("GC_GRAFANA_TOKEN", "")
    H = {"Authorization": f"Bearer {tok}"}
    res = {}
    # データソースの uid（一覧の応答は保存しない）
    status, text = http("GET", f"{base}/api/datasources", H, timeout=30)
    ds = parse(text) if status == 200 else None
    res["datasources"] = {"status": status, "ok": isinstance(ds, list)}
    if not isinstance(ds, list):
        return res
    picked = pick_uid(ds)
    uid = {t: p[0] for t, p in picked.items()}
    res["datasources"]["selected_by"] = {t: p[1] for t, p in picked.items()}
    proxy = lambda t, path: f"{base}/api/datasources/proxy/uid/{uid[t]}{path}"  # noqa: E731
    # 問い合わせの時刻は測定の区間に固定する（数える時刻で結果が変わらないようにする）
    W = int(t_to) - int(t_from) + 60
    now = int(t_to)
    loki_time, loki_width = int(t_to) + 60, int(t_to) + 60 - int(t_from)
    t_end = int(t_to) + 60

    # トレース: 検索（見つかったか。limit 1000 で頭打ちになる）と、TraceQL metrics（スパンの数）
    if uid["tempo"]:
        tries = []
        for lab in ["deployment.environment.name", "deployment.environment"]:
            q = f'{{ resource.{lab} = "{env}" }}'
            url = proxy("tempo", "/api/search?" + urllib.parse.urlencode(
                {"q": q, "start": int(t_from), "end": t_end, "limit": 1000, "spss": 1}))
            info, body = rd.call("tempo-" + lab.replace(".", "_"), "GET", url, H)
            if info["ok"]:
                traces = lst(dg(body, "traces"))
                info["traces_found"] = len(traces)
                info["search_limit_hit"] = len(traces) >= 1000
            # スパンの数: TraceQL metrics の count_over_time の合計
            q2 = f'{q} | count_over_time()'
            url2 = proxy("tempo", "/api/metrics/query?" + urllib.parse.urlencode(
                {"q": q2, "start": int(t_from), "end": t_end}))
            i2, b2 = rd.call("tempo-count-" + lab.replace(".", "_"), "GET", url2, H)
            if i2["ok"]:
                tot = 0.0
                for s_ in lst(dg(b2, "series")):
                    if not isinstance(s_, dict):
                        continue
                    if num(s_.get("value")) is not None:
                        tot += s_["value"]
                    else:
                        tot += sum(num(x.get("value")) or 0 for x in lst(s_.get("samples")) if isinstance(x, dict))
                i2["spans"] = int(tot)
            info["count_query"] = i2
            info["spans"] = i2.get("spans")
            info["label"] = lab
            tries.append(info)
            if info.get("spans") or info.get("traces_found"):
                break
        res["traces"] = tries[-1] | {"tried": [t["label"] for t in tries]}
    # メトリクス: 名前ごとの系列の数と、histogram の件数
    if uid["prometheus"]:
        for lab in GC_ENV_LABELS:
            q = f'count by (__name__) (last_over_time({{{lab}="{env}"}}[{W}s]))'
            url = proxy("prometheus", "/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": now}))
            info, body = rd.call("prom-" + lab, "GET", url, H)
            if info["ok"]:
                r = vec(body)
                names = sorted(m.get("__name__", "") for m, _ in r)
                app, gen = split_names(names)
                info["app_metric_names"] = app
                info["generated_metric_names"] = gen
                info["series"] = int(sum(v for _, v in r))
                # histogram の件数（系列が無ければ 0 ではなく null）。2 通りの式で残す:
                #   last_over_time: cumulative なら総数。sum_over_time: delta がそのまま保存されたときの総数
                for key, fn in (("http_server_histogram_count", "last_over_time"),
                                ("http_server_histogram_count_sum_over_time", "sum_over_time")):
                    q3 = f'sum by (service_name) ({fn}({APP_HIST}{{{lab}="{env}"}}[{W}s]))'
                    i3, b3 = rd.call(f"prom-{fn}-{lab}", "GET",
                                     proxy("prometheus", "/api/v1/query?" + urllib.parse.urlencode({"query": q3, "time": now})), H)
                    if i3["ok"]:
                        by = {m.get("service_name", ""): v for m, v in vec(b3)}
                        i3["by_service"] = by or None
                        i3["total"] = sum(by.values()) if by else None
                    i3["function"] = fn
                    info[key] = i3
            info["label"] = lab
            res["metrics"] = info
            if info.get("series"):
                break
    # ログ: Loki の件数
    if uid["loki"]:
        for lab in GC_ENV_LABELS:
            q = f'sum(count_over_time({{{lab}="{env}"}}[{loki_width}s]))'
            url = proxy("loki", "/loki/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": loki_time}))
            info, body = rd.call("loki-" + lab, "GET", url, H)
            if info["ok"]:
                r = vec(body)
                info["count"] = int(r[0][1]) if r else 0
            info["label"] = lab
            res["logs"] = info
            if info.get("count"):
                break
    return res


# ---- Datadog ----
# メトリクス名の接頭辞（実物を見て直す）。先に当たったものに数える
DD_PREFIXES = ["traces.span.metrics.", "trace.", "http.", "db.", "otel.", "datadog."]
DD_HIST_EXPRS = ["count:{m}{{{tag}}} by {{service}}.as_count()", "sum:{m}{{{tag}}} by {{service}}.as_count()"]
DD_TRACE_HITS = "sum:trace.http.server.request.hits{{{tag}}} by {{service}}.as_count()"
DD_INGESTED = "sum:datadog.estimated_usage.apm.ingested_spans{{{tag}}}.as_count()"


def dd_count(rd, tag, url, headers, f, t_from_ms, t_to_ms, v3):
    """spans / logs の集計 API で件数を取る。v3 が True なら spans 形式の本文。"""
    out = []
    for flt in DD_FILTERS:
        filt = {"from": str(t_from_ms), "to": str(t_to_ms), "query": flt.format(env=f)}
        comp = [{"aggregation": "count", "type": "total"}]
        body = ({"data": {"type": "aggregate_request", "attributes": {"compute": comp, "filter": filt}}} if v3
                else {"compute": comp, "filter": filt})
        info, resp = rd.call(f"{tag}-{len(out)}", "POST", url, headers, body, retry429=True)
        if info["ok"]:
            # logs は data.buckets[]、spans は data[] の bucket。値は computes.c0 か attributes.compute.c0
            data = dg(resp, "data")
            buckets = data.get("buckets") if isinstance(data, dict) else data
            n = None
            if isinstance(buckets, list):
                if not buckets:
                    n = 0  # list で空のときだけ 0 件
                else:
                    b = buckets[0] if isinstance(buckets[0], dict) else {}
                    c = b.get("computes") or dg(b, "attributes", "compute") or {}
                    n = num(c.get("c0")) if isinstance(c, dict) else None
            info["count"] = n
            if n is None:
                info["parse_error"] = "応答の形が想定と違います（生の応答を raw/ に残しました）"
        info["filter"] = flt
        out.append(info)
        if info.get("count"):
            break
    return out[-1] | {"tried": [o["filter"] for o in out]}


def classify_names(names):
    c = {}
    for n in names:
        k = next((p for p in DD_PREFIXES if n.startswith(p)), "other")
        c[k] = c.get(k, 0) + 1
    return c


def series_service(s):
    """系列のサービス名。scope（"a:b,service:x"）か tag_set（["service:x"]）から読む。読めなければ None。"""
    scope = s.get("scope")
    tags = (scope.split(",") if isinstance(scope, str) else []) + lst(s.get("tag_set"))
    for t in tags:
        if isinstance(t, str) and t.startswith("service:"):
            return t[len("service:"):]
    return None


def pointsum(body):
    """(系列数, 合計, サービスごとの合計 or None)。"""
    series = dg(body, "series")
    if not isinstance(series, list):
        return None, None, None
    series = [x for x in series if isinstance(x, dict)]
    def tot(s):
        v = [p[1] for p in lst(s.get("pointlist")) if isinstance(p, list) and len(p) > 1 and num(p[1]) is not None]
        return sum(v) if v else None
    vals = [tot(s) for s in series]
    total = sum(v for v in vals if v is not None) if any(v is not None for v in vals) else None
    names = [series_service(s) for s in series]
    by = None
    if series and all(n is not None for n in names):
        by = {}
        for n, v in zip(names, vals):
            if v is not None:
                by[n] = by.get(n, 0) + v
        by = by or None
    return len(series), total, by


def dd_query(rd, tagname, base, H, expr, t_from, t_to):
    url = f"{base}/api/v1/query?" + urllib.parse.urlencode({"from": int(t_from) - DD_LEAD_SEC, "to": int(t_to), "query": expr})
    info, body = rd.call(tagname, "GET", url, H)
    if info["ok"]:
        n, total, by = pointsum(body)
        if n is None:
            info["parse_error"] = "応答の形が想定と違います"
        info["series"], info["count"], info["total"], info["by_service"] = n, total, total, by
    info["expr"] = expr
    return info


def dd_read(rd, env, t_from, t_to):
    site = os.environ.get("DD_SITE", "")
    base = f"https://api.{site}"
    H = {"DD-API-KEY": os.environ.get("DD_API_KEY", ""), "DD-APPLICATION-KEY": os.environ.get("DD_APP_KEY", "")}
    f_ms, t_ms = (int(t_from) - DD_LEAD_SEC) * 1000, int(t_to) * 1000
    res = {"window": {"from": int(t_from) - DD_LEAD_SEC, "to": int(t_to)}}
    res["spans"] = dd_count(rd, "dd-spans", f"{base}/api/v2/spans/analytics/aggregate", H, env, f_ms, t_ms, True)
    res["logs"] = dd_count(rd, "dd-logs", f"{base}/api/v2/logs/analytics/aggregate", H, env, f_ms, t_ms, False)
    # メトリクスの名前の一覧（v1 → 空なら v2）。接頭辞ごとの数も残す
    names_info = None
    for i, tg in enumerate(DD_TAGS):
        url = f"{base}/api/v1/metrics?" + urllib.parse.urlencode({"from": int(t_from), "tag_filter": tg.format(env=env)})
        info, body = rd.call(f"dd-metrics-{i}", "GET", url, H)
        if info["ok"]:
            names = dg(body, "metrics")
            info["metric_names"] = sorted(n for n in names if isinstance(n, str)) if isinstance(names, list) else None
            if info["metric_names"] is None:
                info["parse_error"] = "応答の形が想定と違います"
        info["tag"] = tg
        info["api"] = "v1"
        names_info = info
        if info.get("metric_names"):
            break
    if not (names_info or {}).get("metric_names"):
        for i, tg in enumerate(DD_TAGS):
            qs = urllib.parse.urlencode({"filter[tags]": tg.format(env=env), "window[seconds]": max(3600, int(time.time()) - int(t_from) + 60)})
            info, body = rd.call(f"dd-metrics-v2-{i}", "GET", f"{base}/api/v2/metrics?{qs}", H)
            if info["ok"]:
                data = dg(body, "data")
                info["metric_names"] = (sorted(str(d.get("id", "")) for d in data if isinstance(d, dict))
                                        if isinstance(data, list) else None)
                if info["metric_names"] is None:
                    info["parse_error"] = "応答の形が想定と違います"
            info["tag"] = tg
            info["api"] = "v2"
            if info.get("metric_names") or names_info is None:
                names_info = info
            if info.get("metric_names"):
                break
    if names_info is not None and names_info.get("metric_names"):
        names_info["prefix_counts"] = classify_names(names_info["metric_names"])
    res["metrics"] = names_info
    # histogram の件数（候補の式を順に試し、値が出たものを採る）
    hist = []
    for tg in DD_TAGS:
        for ex in DD_HIST_EXPRS:
            expr = ex.format(m=DD_COUNT_METRIC, tag=tg.format(env=env))
            h = dd_query(rd, f"dd-query-{len(hist)}", base, H, expr, t_from, t_to)
            hist.append(h)
            if h.get("count"):
                break
        if hist[-1].get("count"):
            break
    res["metric_count"] = hist[-1] | {"tried": [h["expr"] for h in hist]}
    # span_metrics 由来の trace.* の件数（histogram と同じ試し方）
    th = []
    for tg in DD_TAGS:
        expr = DD_TRACE_HITS.format(tag=tg.format(env=env))
        th.append(dd_query(rd, f"dd-trace-hits-{len(th)}", base, H, expr, t_from, t_to))
        if th[-1].get("count"):
            break
    res["trace_hits"] = th[-1] | {"tried": [h["expr"] for h in th]}
    # ホストの情報（識別子は入れない）
    info, body = rd.call("dd-host", "GET", f"{base}/api/v1/hosts?" + urllib.parse.urlencode({"filter": DD_HOST}), H)
    if info["ok"]:
        hosts = [h for h in lst(dg(body, "host_list")) if isinstance(h, dict)]
        h = next((x for x in hosts if x.get("name") == DD_HOST), hosts[0] if hosts else None)
        info["host"] = ({"name": h.get("name"), "sources": h.get("sources"), "tags_by_source": h.get("tags_by_source"),
                         "status": h.get("status", h.get("up"))} if h else None)
    res["host"] = info
    # 取り込んだスパンの数（利用量のメトリクス。無い・空なら null）
    ing = []
    for tg in DD_TAGS:
        ing.append(dd_query(rd, f"dd-ingested-{len(ing)}", base, H, DD_INGESTED.format(tag=tg.format(env=env)), t_from, t_to))
        if ing[-1].get("count"):
            break
    res["ingested_spans"] = ing[-1] | {"tried": [h["expr"] for h in ing]}
    return res



# ---- 負荷の記録 ----
def load_record(path):
    """負荷の道具が書いた jsonl から、送ったリクエストの数だけを取る（trace_id などは入れない）。"""
    if not path or not os.path.exists(path):
        return None
    by_route, by_status, n = {}, {}, 0
    for line in open(path, errors="replace"):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        n += 1
        k = f'{d.get("method", "?")} {d.get("route", "?")}'
        by_route[k] = by_route.get(k, 0) + 1
        st = str(d.get("status"))
        by_status[st] = by_status.get(st, 0) + 1
    return {"requests": n, "by_route": by_route, "by_status": by_status}


# ---- collect ----
def safe(fn, *args):
    """想定外の応答で例外になっても止めない。例外の種類だけ残す。"""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001
        return {"exception": type(e).__name__}


def do_collect(out, variant, env, t_from, t_to, load_path):
    os.makedirs(out, exist_ok=True)
    rd = Reader(out, variant)
    r = {"variant": variant, "env": env, "from": int(t_from), "to": int(t_to), "skipped": [],
         "load_record": load_path}
    r["load"] = load_record(load_path)
    r["collector"] = collector_metrics(os.path.join(out, f"{variant}-collector.prom"))
    r["collector_log"] = collector_log(os.path.join(out, f"{variant}-collector.log"))
    if os.environ.get("E13_GC_READ") == "1":
        r["grafana"] = safe(gc_read, rd, env, r["from"], r["to"])
    else:
        r["skipped"].append("grafana")
    if os.environ.get("E13_DD_READ") == "1":
        r["datadog"] = safe(dd_read, rd, env, r["from"], r["to"])
    else:
        r["skipped"].append("datadog")
    r["read_at"] = int(time.time())
    r["read_delay_sec"] = r["read_at"] - r["to"]
    with open(os.path.join(out, f"{variant}.json"), "w") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    print(f"[{variant}] 保存しました（read_delay_sec={r['read_delay_sec']}）: {os.path.join(out, variant + '.json')}")


def collect(a):
    do_collect(a.out, a.variant, a.env, a.__dict__["from"], a.to, getattr(a, "load_record", None))


def recollect(a):
    """記録済みの variant・env・from・to・load-record で collect をやり直す。前の読みは <v>.read-<read_at>.json に残す。"""
    n = 0
    for v in VARIANT_NAMES:
        path = os.path.join(a.dir, f"{v}.json")
        if not os.path.exists(path):
            continue
        old = json.load(open(path))
        os.replace(path, os.path.join(a.dir, f"{v}.read-{old.get('read_at', 'unknown')}.json"))
        do_collect(a.dir, old["variant"], old["env"], old["from"], old["to"], old.get("load_record"))
        n += 1
    if n == 0:
        print("やり直す <名前>.json がありません", file=sys.stderr)
        return 1
    if os.environ.get("E13_DD_READ") == "1":
        add_previous_env_logs(a.dir)
    return 0


def add_previous_env_logs(d):
    """2 番目以降の設定について、前の設定の env のタグも付いたログの件数を数えて JSON に足す。"""
    runs = []
    for v in VARIANT_NAMES:
        path = os.path.join(d, f"{v}.json")
        if os.path.exists(path):
            runs.append((path, json.load(open(path))))
    runs.sort(key=lambda x: x[1]["from"])
    base = f"https://api.{os.environ.get('DD_SITE', '')}"
    H = {"DD-API-KEY": os.environ.get("DD_API_KEY", ""), "DD-APPLICATION-KEY": os.environ.get("DD_APP_KEY", "")}
    for (_, prev), (path, cur) in zip(runs, runs[1:]):
        def one():
            rd = Reader(d, cur["variant"])
            filt = {"from": str((cur["from"] - DD_LEAD_SEC) * 1000), "to": str(cur["to"] * 1000),
                    "query": f"env:{prev['env']} env:{cur['env']}"}
            body = {"compute": [{"aggregation": "count", "type": "total"}], "filter": filt}
            info, resp = rd.call("dd-logs-prev-env", "POST", f"{base}/api/v2/logs/analytics/aggregate", H, body, retry429=True)
            n = None
            if info["ok"]:
                bk = dg(resp, "data", "buckets")
                if isinstance(bk, list):
                    n = 0 if not bk else num((dg(bk[0], "computes") or {}).get("c0"))
            return {"previous_env": prev["env"], "count": n, "status": info["status"], "ok": info["ok"]}
        r = safe(one)
        cur.setdefault("datadog", {})
        if isinstance(cur["datadog"], dict):
            cur["datadog"]["logs_with_previous_env"] = r
        with open(path, "w") as f:
            json.dump(cur, f, ensure_ascii=False, indent=1)


# ---- summarize ----
VARIANT_NAMES = ["a", "b", "c"]
FIXED_NOTES = [
    "Datadog の問い合わせの区間は、負荷の開始の 60 秒前から、数えはじめた時刻まで（datadog.window）。Grafana Cloud は、ログとスパンが負荷の開始から数えはじめた時刻の 60 秒後まで、メトリクスが負荷の開始の 60 秒前から数えはじめた時刻まで。",
    "datadog.spans.count は、検索用に保持されたスパンの数。取り込んだスパンの全部ではない。datadog.ingested_spans は Datadog の見積もりのメトリクス。",
    "datadog.metric_count は http.server.request.duration の件数。datadog.trace_hits は、span_metrics から作られた trace.http.server.request.hits。",
    "3 つの設定は、同じ host.name で続けて流した。datadog.logs_with_previous_env は、前の設定の env のタグも付いたログの数。datadog.host は読んだ時点のホストのタグで、3 つの設定とも最後の設定の env になっている。",
    "datadog.metrics.metric_names は直近のメトリクス名の一覧で、あとの設定のデータに前の env のタグが付いた分を含む。",
    "grafana.metrics.generated_metric_names は、こちらから送っていないメトリクス。",
    "値は読み直した時点のもの（read_delay_sec）。読むたびの控えは tmp/e13/delivery/<設定>.read-<時刻>.json に残る（Git の対象外）。",
]
CONFIGS = {
    "a": {"collector_config": "no-convert", "env": "e13-a", "sdk_temporality": "cumulative"},
    "b": {"collector_config": "datadog-delta", "env": "e13-b", "sdk_temporality": "cumulative"},
    "c": {"collector_config": "no-convert", "env": "e13-c", "sdk_temporality": "delta"},
}


def read_versions():
    v = {}
    try:
        for line in open(os.path.join(ROOT, "compose", "e13.yaml")):
            m = re.search(r"image:\s*\S*collector\S*:([\w.\-]+)", line)
            if m:
                v["otel_collector_contrib"] = m.group(1)
                break
    except OSError:
        pass
    try:
        m = re.search(r"go\.opentelemetry\.io/otel\s+(v[\w.\-]+)", open(os.path.join(ROOT, "apps", "go.mod")).read())
        if m:
            v["otel_go_sdk"] = m.group(1)
    except OSError:
        pass
    return v or None


def cell(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def sent_row(r):
    e = cell(r, "collector", "exporters") or {}
    out = []
    for x in EXPORTERS:
        d = e.get(x) or {}
        out += [d.get("sent_spans"), d.get("sent_metric_points"), d.get("sent_log_records")]
    return out


def arrived_row(r):
    g, d = r.get("grafana"), r.get("datadog")
    # order-api の列は、order-api の値が無ければ - にする（合計は別の列）
    return [r.get("read_delay_sec"), cell(r, "load", "requests"),
            cell(d, "spans", "count"), cell(d, "ingested_spans", "count"),
            cell(d, "metric_count", "by_service", "order-api"), cell(d, "metric_count", "total"), cell(d, "logs", "count"),
            cell(d, "trace_hits", "by_service", "order-api"), cell(d, "logs_with_previous_env", "count"),
            cell(g, "traces", "spans"), cell(g, "metrics", "http_server_histogram_count", "by_service", "order-api"),
            cell(g, "metrics", "http_server_histogram_count", "total"), cell(g, "logs", "count")]


def print_table(head, rows):
    rows = [[v] + ["-" if x is None else (str(int(x)) if isinstance(x, float) and x == int(x) else str(x)) for x in row] for v, row in rows]
    w = [max(len(x[i]) for x in [head] + rows) for i in range(len(head))]
    for line in [head] + rows:
        print("  ".join(c.ljust(w[i]) for i, c in enumerate(line)))


def summarize(a):
    runs = {}
    for v in VARIANT_NAMES:  # a.json b.json c.json だけを読む（*.read-*.json は読まない）
        f = os.path.join(a.dir, f"{v}.json")
        if os.path.exists(f):
            d = json.load(open(f))
            if isinstance(d, dict) and d.get("variant") == v:
                runs[v] = d
    if not runs:
        print("集計する <名前>.json がありません", file=sys.stderr)
        return 1
    sys.path.insert(0, HERE)
    import results  # noqa: E402

    load_secs = int(os.environ.get("E13_LOAD_SECONDS", "120"))
    notes, measurements, api_ok = [], {}, {}
    for v, r in sorted(runs.items()):
        iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
        measurements[v] = {k: r[k] for k in ("env", "load", "collector", "collector_log", "grafana", "datadog") if k in r}
        measurements[v].update({"measured_from": iso(r["from"]), "measured_to": iso(r["to"]),
                                "read_delay_sec": r.get("read_delay_sec")})
        for side in r["skipped"]:
            notes.append(f"{v}: {side} の読み取りを飛ばした")
        for side in ("grafana", "datadog"):
            for name, info in (r.get(side) or {}).items():
                if isinstance(info, dict) and info.get("ok") is False:
                    notes.append(f"{v}: {side}.{name} が読めなかった（HTTP {info.get('status')}）")
                elif isinstance(info, dict) and info.get("exception"):
                    notes.append(f"{v}: {side} の読み取りが例外で止まった（{info['exception']}）")
                elif isinstance(info, dict) and info.get("parse_error"):
                    notes.append(f"{v}: {side}.{name} の応答の形が想定と違った")
                if isinstance(info, dict) and "ok" in info:
                    api_ok.setdefault(side, []).append(info["ok"])
    checks = {
        "variants_collected": sorted(runs),
        "collector_metrics_read": {v: "exporters" in (r.get("collector") or {}) for v, r in sorted(runs.items())},
        "grafana_api_responded": (all(api_ok["grafana"]) if "grafana" in api_ok else None),
        "datadog_api_responded": (all(api_ok["datadog"]) if "datadog" in api_ok else None),
    }
    # 測った値から計算した真偽（値が無いときは false）
    eq = lambda x, y: x is not None and y is not None and x == y  # noqa: E731
    sent = lambda r, e, k: cell(r, "collector", "exporters", e, k)  # noqa: E731
    checks.update({
        "datadog_histogram_equals_requests": {v: eq(cell(r, "datadog", "metric_count", "by_service", "order-api"), cell(r, "load", "requests")) for v, r in sorted(runs.items())},
        "grafana_histogram_equals_requests": {v: eq(cell(r, "grafana", "metrics", "http_server_histogram_count", "by_service", "order-api"), cell(r, "load", "requests")) for v, r in sorted(runs.items())},
        "datadog_trace_hits_equal_requests": {v: eq(cell(r, "datadog", "trace_hits", "by_service", "order-api"), cell(r, "load", "requests")) for v, r in sorted(runs.items())},
        "datadog_logs_equal_collector_sent": {v: eq(cell(r, "datadog", "logs", "count"), sent(r, "otlp_http/datadog", "sent_log_records")) for v, r in sorted(runs.items())},
        "grafana_logs_equal_collector_sent": {v: eq(cell(r, "grafana", "logs", "count"), sent(r, "otlp_http/grafana", "sent_log_records")) for v, r in sorted(runs.items())},
        "grafana_spans_equal_collector_sent": {v: eq(cell(r, "grafana", "traces", "spans"), sent(r, "otlp_http/grafana", "sent_spans")) for v, r in sorted(runs.items())},
    })
    notes = FIXED_NOTES + notes
    t0 = min(r["from"] for r in runs.values())
    t1 = max(r["to"] for r in runs.values())
    params = {
        "rate_rps": int(os.environ.get("E13_RATE", "20")),
        "load_seconds": load_secs,
        "settle_seconds": int(os.environ.get("E13_SETTLE", "120")),
        "variants": {v: CONFIGS[v] for v in sorted(runs) if v in CONFIGS},
    }
    # 前の版が書いた古い名前のキーを、結果に残さない（results.update は versions を足し込むため）
    if os.path.exists(results.PATH):
        doc = json.load(open(results.PATH, encoding="utf-8"))
        for k in ("collector_image_tag", "otel_sdk_go"):
            (doc.get("versions") or {}).pop(k, None)
        json.dump(doc, open(results.PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    results.update(
        "delivery",
        ran_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t0)),
        duration_sec=float(t1 - t0),
        params=params, measurements=measurements, checks=checks, notes=notes,
        versions=read_versions(),
    )
    # 表 1: Collector が送った数。表 2: 届いた数（- は読み取りを飛ばした、読めなかった、または系列が無い）
    items = sorted(runs.items())
    print_table(["設定", "DD spans", "DD points", "DD logs", "GC spans", "GC points", "GC logs"],
                [(v, sent_row(r)) for v, r in items])
    print()
    print_table(["設定", "read_delay_sec", "送ったリクエスト", "DD スパン(検索)", "DD 取り込みスパン", "DD histogram(order-api)", "DD histogram(合計)", "DD ログ", "DD trace hits(order-api)", "DD 前の env も付いたログ", "GC スパン", "GC histogram(order-api)", "GC histogram(合計)", "GC ログ"],
                [(v, arrived_row(r)) for v, r in items])
    return 0


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    rc = sub.add_parser("recollect")
    rc.add_argument("--dir", required=True)
    c = sub.add_parser("collect")
    c.add_argument("--variant", required=True)
    c.add_argument("--env", required=True)
    c.add_argument("--from", dest="from", required=True)
    c.add_argument("--to", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--load-record", dest="load_record", default=None)
    s = sub.add_parser("summarize")
    s.add_argument("--dir", required=True)
    a = p.parse_args()
    if a.cmd == "collect":
        collect(a)
        return 0
    if a.cmd == "recollect":
        return recollect(a)
    return summarize(a)


if __name__ == "__main__":
    sys.exit(main())
