#!/usr/bin/env python3
"""E9: テナントの上限。超えたとき何が返るか、暴走テナントを隔離できるか。

標準ライブラリだけで動く。run.sh から呼ぶ。
  A: 部品とプロトコルごとに上限を超えさせ、HTTP の状態・本文・拒否の見え方を記録する
  B: Mimir で暴走テナントが 10 万系列まで増やしたとき、巻き添え役の書き込みと問い合わせが保たれるか
"""
import http.client
import json
import os
import re
import statistics
import struct
import subprocess
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone

ROOT = os.environ.get("LAB_ROOT", os.getcwd())
MIMIR = os.environ.get("MIMIR_URL", "http://127.0.0.1:19009")
LOKI = os.environ.get("LOKI_URL", "http://127.0.0.1:13100")
TEMPO = os.environ.get("TEMPO_URL", "http://127.0.0.1:13200")
TEMPO_OTLP = os.environ.get("TEMPO_OTLP_URL", "http://127.0.0.1:13318")
MIMIR_CONTAINER = os.environ.get("MIMIR_CONTAINER", "lgtm-lab-mimir-mimir-1")
RUN_ID = os.environ.get("RUN_ID", datetime.now(timezone.utc).strftime("%H%M%S"))

# 巻き添えを測る段階の設定
STEP = int(os.environ.get("E09_STEP", "10000"))
STEPS = int(os.environ.get("E09_STEPS", "10"))  # 10 段階 x 1 万 = 10 万系列
DWELL_MIN_QUERIES = 20
MEM_STOP_MIB = 800  # docker inspect で上限が読めたときは、上限の 80% に置き換える
MEM_PROJ_MIB = 950  # 次の段階の増分を見込む線。上限が読めたときは上限の 95%
MEM_LIMIT_MIB = None
# 実行する範囲。a=A だけ、b=B だけ、all=両方（既定）
PART = os.environ.get("E09_PART", "all")
# B を小さく試すとき（E09_B_TEST=1）は専用のテナントを使う。1 段階の系列数と段階数は E09_STEP、E09_STEPS で決める
B_TEST = os.environ.get("E09_B_TEST") == "1"
B_CAPPED = "e09-capped-test" if B_TEST else "e09-capped"
B_LOOSE = "e09-loose-test" if B_TEST else "e09-loose"
B_CAP = 700 if B_TEST else 5000
GEN_SLOTS = 6
LOKI_SLOTS = 4

results = {"responses": [], "isolation": []}
checks = []
notes = []
t_start = time.time()


def log(msg):
    print(msg, flush=True)


def check(name, ok, detail):
    checks.append({"name": name, "pass": bool(ok), "detail": detail})
    log(("PASS" if ok else "FAIL") + f": {name} ({detail})")


# ---------------------------------------------------------------- HTTP
def hreq(method, url, headers=None, body=None, timeout=60):
    """(状態, 本文の文字列, 応答ヘッダー) を返す。4xx/5xx でも例外にしない。"""
    u = urllib.parse.urlsplit(url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=timeout)
    path = u.path + (("?" + u.query) if u.query else "")
    try:
        conn.request(method, path, body=body, headers=headers or {})
        r = conn.getresponse()
        data = r.read().decode("utf-8", "replace")
        return r.status, data, {k.lower(): v for k, v in r.getheaders()}
    finally:
        conn.close()


def excerpt(text, limit=200):
    """本文の抜粋。長いときは前半と後半を残す（エラー ID は末尾にあることが多い）。"""
    t = re.sub(r"[\x00-\x08\x0b-\x1f\ufffd]", "", text)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) <= limit:
        return t
    head = (limit - 1) // 2
    return t[:head] + "…" + t[-(limit - 1 - head):]


def record(component, protocol, limit, status, body, visible_in, retry_hint):
    results["responses"].append({
        "component": component, "protocol": protocol, "limit": limit,
        "http_status": status, "body_excerpt": excerpt(body),
        "visible_in": visible_in, "retry_hint": retry_hint,
    })
    log(f"  -> {component}/{protocol}/{limit}: HTTP {status}: {excerpt(body, 160)}")


# ---------------------------------------------------------------- 設定の差し込み
def upsert_block(path, begin, end, block):
    """begin/end の目印の間だけを置き換える。目印が無ければ末尾に足す。ファイル全体は書き直さない。"""
    with open(path) as f:
        text = f.read()
    new = f"{begin}\n{block.rstrip()}\n{end}\n"
    if begin in text and end in text:
        pre, rest = text.split(begin, 1)
        _, post = rest.split(end, 1)
        text = pre + new.rstrip("\n") + post
    else:
        if not text.endswith("\n"):
            text += "\n"
        text += new
    with open(path, "r+") as f:  # inode を変えない
        f.seek(0)
        f.write(text)
        f.truncate()


MIMIR_BLOCK = """\
  # E9: 系列数の上限だけを試すテナント（取り込みレートは既定のまま）
  e09-series:
    max_global_series_per_user: 1000
  # E9: 巻き添え実験の暴走役。上限あり（5,000 系列）
  e09-capped:
    max_global_series_per_user: 5000
  # E9: 巻き添え実験の暴走役。上限を緩めた（100 万系列）
  e09-loose:
    max_global_series_per_user: 1000000
  # E9: B を小さく試すとき用（E09_B_TEST=1）
  e09-capped-test:
    max_global_series_per_user: 700
  e09-loose-test:
    max_global_series_per_user: 1000000
  # E9: 巻き添えを測る役は既定の上限（mimir.yaml の limits）のまま。ここには書かない"""

LOKI_BLOCK = ""
for _i in range(1, LOKI_SLOTS + 1):
    LOKI_BLOCK += f"""
  # E9: ストリーム数の上限（push API 用と OTLP 用を分ける）。ストリームは約 30 分アクティブのまま残るので、
  # 繰り返し実行できるようにスロットを用意し、空いているものを使う
  e09-lstream-push-{_i}:
    max_global_streams_per_user: 100
  e09-lstream-otlp-{_i}:
    max_global_streams_per_user: 100"""
LOKI_BLOCK += """
  # E9: 取り込みレートの上限（約 10KB/秒、バースト 10KB）
  e09-lrate-push:
    ingestion_rate_mb: 0.01
    ingestion_burst_size_mb: 0.01
  e09-lrate-otlp:
    ingestion_rate_mb: 0.01
    ingestion_burst_size_mb: 0.01"""
LOKI_BLOCK = LOKI_BLOCK.lstrip("\n")

TEMPO_BLOCK = """\
  # E9: 取り込みレートの上限（1KB/秒、バースト 2KB）。
  # テナントのブロックは defaults と混ざらない。書かない項目は 0 になる（下の e09-tsize で実測した落とし穴）
  "e09-trate":
    ingestion:
      rate_limit_bytes: 1000
      burst_size_bytes: 2000
      max_traces_per_user: 10000
    metrics_generator:
      processors: ["span-metrics", "service-graphs"]
  # E9: 1 トレースの大きさの上限（2KB）。レートは十分に大きくして、この上限だけを試す
  "e09-tsize":
    ingestion:
      rate_limit_bytes: 15000000
      burst_size_bytes: 20000000
      max_traces_per_user: 10000
    global:
      max_bytes_per_trace: 2000
    metrics_generator:
      processors: ["span-metrics", "service-graphs"]
"""
for _i in range(1, GEN_SLOTS + 1):
    TEMPO_BLOCK += f"""
  # E9: metrics-generator の系列数の上限（200 系列）。processors などは全部書く。
  # 系列は約 15 分は枠を使い続けるので、繰り返し実行できるように 6 つ用意し、空いているものを使う
  "e09-tgen-{_i}":
    ingestion:
      rate_limit_bytes: 15000000
      burst_size_bytes: 20000000
      max_traces_per_user: 10000
    metrics_generator:
      processors: ["span-metrics"]
      generate_native_histograms: classic
      max_active_series: 200
      collection_interval: 15s"""


def install_overrides():
    upsert_block(f"{ROOT}/config/mimir/runtime.yaml", "  # e09-begin", "  # e09-end", MIMIR_BLOCK)
    upsert_block(f"{ROOT}/config/loki/overrides.yaml", "  # e09-begin", "  # e09-end", LOKI_BLOCK)
    # Tempo は先頭の `overrides: {}` を、ブロック付きの map に直す必要がある
    p = f"{ROOT}/config/tempo/overrides.yaml"
    with open(p) as f:
        text = f.read()
    if re.search(r"^overrides:\s*\{\}\s*$", text, re.M):
        text = re.sub(r"^overrides:\s*\{\}\s*$", "overrides:", text, flags=re.M)
        with open(p, "r+") as f:
            f.seek(0)
            f.write(text)
            f.truncate()
    upsert_block(p, "  # e09-begin", "  # e09-end", TEMPO_BLOCK)


def wait_overrides():
    """再読み込みを待つ。Mimir は API で確かめる。Loki と Tempo は 10 秒周期なので少し長く待つ。"""
    for _ in range(30):
        _, body, _ = hreq("GET", f"{MIMIR}/runtime_config?mode=diff")
        if "e09-loose" in body and "e09-series" in body:
            break
        time.sleep(1)
    else:
        raise SystemExit("Mimir の runtime.yaml が再読み込みされない")
    # 設定の再読み込み（10 秒周期）のあと、取り込みレートの limiter が上限を取り直す（再確認の周期 10 秒）まで待つ
    time.sleep(28)


# ---------------------------------------------------------------- メトリクス
def metrics_text(base):
    return hreq("GET", base + "/metrics", timeout=30)[1]


def metric_sum(text, name, **labels):
    """text の中から name{labels...} に一致する行の値を足す。"""
    total, found = 0.0, False
    for line in text.splitlines():
        if not line.startswith(name + "{") and not line.startswith(name + " "):
            continue
        if any(f'{k}="{v}"' not in line for k, v in labels.items()):
            continue
        try:
            total += float(line.rsplit(" ", 1)[1])
            found = True
        except ValueError:
            pass
    return total if found else None


def metric_lines(text, name, **labels):
    out = []
    for line in text.splitlines():
        if line.startswith(name + "{") and all(f'{k}="{v}"' in line for k, v in labels.items()):
            out.append(line)
    return out


def mimir_query(tenant, q):
    s, b, _ = hreq("GET", f"{MIMIR}/prometheus/api/v1/query?" + urllib.parse.urlencode({"query": q}),
                   {"X-Scope-OrgID": tenant})
    try:
        return json.loads(b)["data"]["result"]
    except Exception:
        return []


def mimir_count(tenant, q):
    r = mimir_query(tenant, q)
    return int(float(r[0]["value"][1])) if r else 0


# ---------------------------------------------------------------- Mimir: remote write / OTLP の送り手
def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def pb_bytes(field, data):
    return varint((field << 3) | 2) + varint(len(data)) + data


def write_request(series):
    """series = [(labels の dict, 値, ミリ秒)]。Prometheus remote write 1.0 の WriteRequest を作る。"""
    out = bytearray()
    for labels, value, ts_ms in series:
        lbl = b"".join(pb_bytes(1, pb_bytes(1, k.encode()) + pb_bytes(2, v.encode())) for k, v in sorted(labels.items()))
        sample = varint((1 << 3) | 1) + struct.pack("<d", value) + varint(2 << 3) + varint(ts_ms)
        out += pb_bytes(1, lbl + pb_bytes(2, sample))
    return bytes(out)


def snappy_literal(data):
    """圧縮せず、リテラルだけで snappy の形式にする（受け手は普通に解凍できる）。"""
    out = bytearray(varint(len(data)))
    i = 0
    while i < len(data):
        chunk = data[i:i + 60000]
        n = len(chunk) - 1
        if n < 60:
            out.append(n << 2)
        elif n < 256:
            out += bytes([60 << 2, n])
        else:
            out += bytes([61 << 2]) + struct.pack("<H", n)
        out += chunk
        i += len(chunk)
    return bytes(out)


def rw_push(tenant, name, start, count, extra=None):
    """系列 name{id=start..start+count-1} を 1 リクエストで書く。(状態, 本文, ヘッダー) を返す。"""
    ts = int(time.time() * 1000)
    series = []
    for i in range(start, start + count):
        lb = {"__name__": name, "id": str(i)}
        if extra:
            lb.update(extra)
        series.append((lb, 1.0, ts))
    body = snappy_literal(write_request(series))
    return hreq("POST", f"{MIMIR}/api/v1/push", {
        "X-Scope-OrgID": tenant, "Content-Type": "application/x-protobuf",
        "Content-Encoding": "snappy", "X-Prometheus-Remote-Write-Version": "0.1.0"}, body, timeout=120)


def otlp_gauges(start, count, name):
    ts = str(time.time_ns())
    pts = [{"timeUnixNano": ts, "asDouble": 1,
            "attributes": [{"key": "id", "value": {"stringValue": str(i)}}]} for i in range(start, start + count)]
    return json.dumps({"resourceMetrics": [{"resource": {"attributes": [
        {"key": "service.name", "value": {"stringValue": "e09"}}]},
        "scopeMetrics": [{"metrics": [{"name": name, "gauge": {"dataPoints": pts}}]}]}]})


def mimir_otlp(tenant, start, count, name):
    return hreq("POST", f"{MIMIR}/otlp/v1/metrics",
                {"X-Scope-OrgID": tenant, "Content-Type": "application/json"}, otlp_gauges(start, count, name), timeout=120)


# ---------------------------------------------------------------- A: Mimir
def part_a_mimir():
    log("== A-1. Mimir の上限超過")
    before = metrics_text(MIMIR)
    # 系列数: e09-series は 1,000 系列まで。先に 1,000 系列を書き、次に新しい 100 系列を足す
    s0, b0, _ = rw_push("e09-series", f"e09_rw_{RUN_ID}", 0, 1000)
    log(f"  下準備（1,000 系列, remote write）: HTTP {s0}")
    s, b, h = rw_push("e09-series", f"e09_rw_{RUN_ID}", 1000, 100)
    after = metrics_text(MIMIR)
    d_rw = (metric_sum(after, "cortex_discarded_samples_total", user="e09-series", reason="per_user_series_limit") or 0) - \
           (metric_sum(before, "cortex_discarded_samples_total", user="e09-series", reason="per_user_series_limit") or 0)
    record("mimir", "remote_write", "series", s, b,
           'cortex_discarded_samples_total{reason="per_user_series_limit",user="e09-series"}',
           "再試行しても無駄（400）。系列を減らすか上限を上げる。Prometheus は 400 を捨てて次へ進む")
    check("Mimir remote write: 系列数の超過は 400", s == 400, f"HTTP {s}、discarded の増分={d_rw}")
    check("Mimir remote write: 拒否が cortex_discarded_samples_total に出る", d_rw >= 100, f"増分={d_rw}（送った新規系列は 100）")
    log_rw_series = mimir_count("e09-series", f'count({{__name__="e09_rw_{RUN_ID}"}})')

    # OTLP の系列数: 同じテナントに、別の metric 名で新しい 100 系列を足す（既に上限に達している）
    before = metrics_text(MIMIR)
    s, b, h = mimir_otlp("e09-series", 0, 100, f"e09_otlp_{RUN_ID}")
    after = metrics_text(MIMIR)
    d_otlp = (metric_sum(after, "cortex_discarded_samples_total", user="e09-series", reason="per_user_series_limit") or 0) - \
             (metric_sum(before, "cortex_discarded_samples_total", user="e09-series", reason="per_user_series_limit") or 0)
    try:
        rej = json.loads(b).get("partialSuccess", json.loads(b).get("partial_success", {}))
    except Exception:
        rej = {}
    rejected = int(rej.get("rejectedDataPoints", rej.get("rejected_data_points", 0)) or 0)
    record("mimir", "otlp", "series", s, b,
           '応答本文の partial_success.rejected_data_points と cortex_discarded_samples_total{reason="per_user_series_limit"}',
           "HTTP 200 のまま。本文の partial_success を見ないと失敗に気づけない。再試行しても無駄")
    check("Mimir OTLP: 系列数の超過は HTTP 200 で、本文に拒否数が入る", s == 200 and rejected > 0,
          f"HTTP {s}、rejected_data_points={rejected}、discarded の増分={d_otlp}")
    notes.append(f"Mimir OTLP は系列上限を超えても HTTP {s}。拒否は本文の partial_success（{rejected} 点）に入る。本文を読まないクライアントは失敗に気づけない")

    # 取り込みレート: e09-noisy は 500 件/秒、バースト 2,000。3,000 点を 1 回で送る
    for proto in ("remote_write", "otlp"):
        before = metrics_text(MIMIR)
        if proto == "remote_write":
            s, b, h = rw_push("e09-noisy", f"e09_rate_{RUN_ID}", 0, 3000)
        else:
            s, b, h = mimir_otlp("e09-noisy", 0, 3000, f"e09_rate_otlp_{RUN_ID}")
        after = metrics_text(MIMIR)
        d = (metric_sum(after, "cortex_discarded_samples_total", user="e09-noisy", reason="rate_limited") or 0) - \
            (metric_sum(before, "cortex_discarded_samples_total", user="e09-noisy", reason="rate_limited") or 0)
        ra = h.get("retry-after")
        record("mimir", proto, "ingestion_rate", s, b,
               'cortex_discarded_samples_total{reason="rate_limited",user="e09-noisy"}',
               "再試行する（429）。Mimir は一時的な上限として扱う" + (f"。Retry-After: {ra}" if ra else "。Retry-After ヘッダーは付かない"))
        check(f"Mimir {proto}: 取り込みレートの超過は 429", s == 429, f"HTTP {s}、discarded の増分={d}、Retry-After={ra}")
        time.sleep(1)


# ---------------------------------------------------------------- A: Loki
def loki_push_body(n, prefix, line="x"):
    now = str(time.time_ns())
    return json.dumps({"streams": [{"stream": {"service_name": "e09", "run": RUN_ID, "id": f"{prefix}{i}"},
                                    "values": [[now, line]]} for i in range(n)]})


def loki_otlp_body(n, line="x"):
    now = str(time.time_ns())
    rl = [{"resource": {"attributes": [
        {"key": "service.name", "value": {"stringValue": "e09"}},
        {"key": "service.instance.id", "value": {"stringValue": f"{RUN_ID}-{i}"}}]},
        "scopeLogs": [{"logRecords": [{"timeUnixNano": now, "severityText": "INFO", "body": {"stringValue": line}}]}]}
        for i in range(n)]
    return json.dumps({"resourceLogs": rl})


def loki_streams(tenant):
    now = int(time.time())
    q = urllib.parse.urlencode({"match[]": '{service_name="e09"}', "start": now - 600, "end": now + 60})
    s, b, _ = hreq("GET", f"{LOKI}/loki/api/v1/series?{q}", {"X-Scope-OrgID": tenant})
    try:
        return len(json.loads(b)["data"])
    except Exception:
        return -1


def part_a_loki():
    log("== A-2. Loki の上限超過")
    # ストリーム数（上限 100 に対して 150 本を 1 リクエストで送る）
    slot = None
    mt0 = metrics_text(LOKI)
    for i in range(1, LOKI_SLOTS + 1):
        busy = [metric_sum(mt0, "loki_ingester_memory_streams", tenant=f"e09-lstream-{k}-{i}") or 0 for k in ("push", "otlp")]
        if max(busy) == 0:
            slot = i
            break
    if slot is None:
        raise SystemExit("e09-lstream-* がすべて使用中。約 30 分待ってやり直す")
    log(f"  ストリーム数のテナント: スロット {slot}")
    for proto, tenant in (("push", f"e09-lstream-push-{slot}"), ("otlp", f"e09-lstream-otlp-{slot}")):
        before = metrics_text(LOKI)
        if proto == "push":
            s, b, h = hreq("POST", f"{LOKI}/loki/api/v1/push", {"X-Scope-OrgID": tenant, "Content-Type": "application/json"},
                           loki_push_body(150, "s"))
        else:
            s, b, h = hreq("POST", f"{LOKI}/otlp/v1/logs", {"X-Scope-OrgID": tenant, "Content-Type": "application/json"},
                           loki_otlp_body(150))
        time.sleep(2)
        after = metrics_text(LOKI)
        disc = {}
        for line in metric_lines(after, "loki_discarded_samples_total", tenant=tenant):
            disc[line.split("{")[1].split("}")[0]] = line.rsplit(" ", 1)[1]
        accepted = loki_streams(tenant)
        log(f"  loki {proto} streams: 保存されたストリーム={accepted}、discarded={disc}")
        record("loki", proto if proto == "otlp" else "push_api", "streams", s, b,
               'loki_discarded_samples_total{reason="stream_limit",tenant="<テナント>"} と応答本文の 429',
               "429 だが、待っても直らない。アクティブなストリームが減るまで（アイドル後）通らない。ラベルを減らす")
        check(f"Loki {proto}: ストリーム数の超過は 429", s == 429, f"HTTP {s}、保存されたストリーム={accepted}（送信 150、上限 100）")
        results.setdefault("loki_stream_detail", {})[proto] = {"accepted_streams": accepted, "discarded_metrics": disc}
        notes.append(f"Loki {proto}: 150 ストリームを送り、保存されたのは {accepted}。discarded メトリクス={disc or 'なし'}")
    # 取り込みレート（約 10KB/秒、バースト 10KB に対して 100KB）
    big = "y" * 1000
    for proto, tenant in (("push", "e09-lrate-push"), ("otlp", "e09-lrate-otlp")):
        before = metrics_text(LOKI)
        if proto == "push":
            body = json.dumps({"streams": [{"stream": {"service_name": "e09", "run": RUN_ID},
                                            "values": [[str(time.time_ns() + i), big] for i in range(100)]}]})
            s, b, h = hreq("POST", f"{LOKI}/loki/api/v1/push", {"X-Scope-OrgID": tenant, "Content-Type": "application/json"}, body)
        else:
            now = time.time_ns()
            recs = [{"timeUnixNano": str(now + i), "severityText": "INFO", "body": {"stringValue": big}} for i in range(100)]
            body = json.dumps({"resourceLogs": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "e09"}}]},
                                                 "scopeLogs": [{"logRecords": recs}]}]})
            s, b, h = hreq("POST", f"{LOKI}/otlp/v1/logs", {"X-Scope-OrgID": tenant, "Content-Type": "application/json"}, body)
        after = metrics_text(LOKI)
        d = (metric_sum(after, "loki_discarded_samples_total", tenant=tenant, reason="rate_limited") or 0) - \
            (metric_sum(before, "loki_discarded_samples_total", tenant=tenant, reason="rate_limited") or 0)
        ra = h.get("retry-after")
        record("loki", proto if proto == "otlp" else "push_api", "ingestion_rate", s, b,
               f'loki_discarded_samples_total{{reason="rate_limited",tenant="{tenant}"}} と loki_discarded_bytes_total',
               "再試行する（429）。待てばレートが戻る" + (f"。Retry-After: {ra}" if ra else "。Retry-After ヘッダーは付かない"))
        check(f"Loki {proto}: 取り込みレートの超過は 429", s == 429, f"HTTP {s}、discarded の増分={d}、Retry-After={ra}")


# ---------------------------------------------------------------- A: Tempo
def tempo_trace(run, n_spans, name_prefix="op", pad=0, same_trace=True, tid=None):
    """1 つのトレースに n_spans 本のスパン。pad は属性の長さ（大きさを稼ぐ）。"""
    tid = tid or os.urandom(16).hex()
    now = time.time_ns()
    spans = []
    for i in range(n_spans):
        spans.append({"traceId": tid if same_trace else os.urandom(16).hex(), "spanId": os.urandom(8).hex(), "name": f"{name_prefix}{i}",
                      "kind": 2, "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000),
                      "attributes": [{"key": "pad", "value": {"stringValue": "p" * pad}},
                                     {"key": "e09.run", "value": {"stringValue": run}}]})
    return tid, json.dumps({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "e09-svc"}}]},
                                               "scopeSpans": [{"scope": {"name": "e09"}, "spans": spans}]}]})


def tempo_push(tenant, body):
    return hreq("POST", f"{TEMPO_OTLP}/v1/traces", {"X-Scope-OrgID": tenant, "Content-Type": "application/json"}, body)


def tempo_trace_size(tenant, tid):
    s, b, _ = hreq("GET", f"{TEMPO}/api/v2/traces/{tid}", {"X-Scope-OrgID": tenant})
    if s != 200:
        return s, 0
    try:
        j = json.loads(b)
        # 見つからないときは 200 のまま {"trace":{}} が返る
        n = sum(len(ss.get("spans", [])) for rs in j["trace"].get("resourceSpans", []) for ss in rs["scopeSpans"])
        return s, n
    except Exception:
        return s, -1


def part_a_tempo():
    log("== A-3. Tempo の上限超過")
    # 取り込みレート: 上限 1KB/秒、バースト 2KB に対して 10KB ほどのバッチ
    before = metrics_text(TEMPO)
    tid, body = tempo_trace(RUN_ID, 40, pad=200)
    s, b, h = tempo_push("e09-trate", body)
    time.sleep(1)
    after = metrics_text(TEMPO)
    d = (metric_sum(after, "tempo_discarded_spans_total", tenant="e09-trate", reason="rate_limited") or 0) - \
        (metric_sum(before, "tempo_discarded_spans_total", tenant="e09-trate", reason="rate_limited") or 0)
    ra = h.get("retry-after")
    record("tempo", "otlp_http", "ingestion_rate", s, b,
           'tempo_discarded_spans_total{reason="rate_limited",tenant="e09-trate"}',
           "再試行する（ResourceExhausted）。ただしバッチがバーストより大きいなら、再送しても通らない。分割する"
           + (f"。Retry-After: {ra}" if ra else ""))
    check("Tempo OTLP: 取り込みレートの超過は拒否される（429）", s == 429, f"HTTP {s}、discarded の増分={d}、Retry-After={ra}（送ったスパン 40）")

    # トレースの大きさ: 上限 2,000 バイト。1 本のトレースに 50 スパン（約 15KB）
    before = metrics_text(TEMPO)
    tid, body = tempo_trace(RUN_ID, 50, pad=200)
    s, b, h = tempo_push("e09-tsize", body)
    time.sleep(3)
    after = metrics_text(TEMPO)
    d = (metric_sum(after, "tempo_discarded_spans_total", tenant="e09-tsize", reason="trace_too_large") or 0) - \
        (metric_sum(before, "tempo_discarded_spans_total", tenant="e09-tsize", reason="trace_too_large") or 0)
    gs, got = tempo_trace_size("e09-tsize", tid)
    record("tempo", "otlp_http", "trace_size", s, b or "(空の本文)",
           'tempo_discarded_spans_total{reason="trace_too_large",tenant="e09-tsize"}（取り込みの後で live-store が捨てる。応答には出ない）',
           "HTTP 200 のまま。送る側には失敗が見えない。再試行しても無駄（同じトレースは常に大きすぎる）")
    check("Tempo OTLP: トレースの大きさの超過は受け口では 200 で、後から捨てられる", s == 200 and d > 0,
          f"HTTP {s}、discarded の増分={d}、後で取得できたスパン={got}（送信 50、取得 API の状態 {gs}）")
    results["trace_size_detail"] = {"one_big_batch": {"sent_spans": 50, "http_status": s, "discarded_spans": d,
                                                      "retrievable_spans": got, "get_api_status": gs}}
    # 同じトレースに、小さいバッチ（3 スパン、約 1KB）を 8 回重ねる。途中から上限を超える
    before = metrics_text(TEMPO)
    tid2 = os.urandom(16).hex()
    codes = []
    for _ in range(8):
        _, body = tempo_trace(RUN_ID, 3, pad=200, tid=tid2)
        codes.append(tempo_push("e09-tsize", body)[0])
        time.sleep(0.3)
    time.sleep(4)
    after = metrics_text(TEMPO)
    d2 = (metric_sum(after, "tempo_discarded_spans_total", tenant="e09-tsize", reason="trace_too_large") or 0) - \
         (metric_sum(before, "tempo_discarded_spans_total", tenant="e09-tsize", reason="trace_too_large") or 0)
    gs2, got2 = tempo_trace_size("e09-tsize", tid2)
    results["trace_size_detail"]["many_small_batches"] = {"batches": 8, "spans_per_batch": 3, "http_statuses": codes,
                                                           "discarded_spans": d2, "retrievable_spans": got2, "get_api_status": gs2}
    log(f"  小さいバッチ 8 回（計 24 スパン）: HTTP {codes}、捨てられたスパン={d2}、取得できたスパン={got2}")
    notes.append(f"Tempo のトレースサイズ上限: 50 スパンの 1 バッチは全部捨てられ（取得できたスパン {got}）、"
                 f"3 スパンの小バッチ 8 回は {got2}/24 スパンが残る。送信側の応答はどちらも HTTP 200")


def mimir_series_by_name(tenant, matcher):
    r = mimir_query(tenant, f"count by (__name__) ({matcher})")
    return {x["metric"].get("__name__", ""): int(float(x["value"][1])) for x in r}


def part_a_tempo_generator():
    log("== A-4. Tempo metrics-generator の系列数の上限（200）")
    before = metrics_text(TEMPO)
    # 前回の系列が枠を使い続けているテナントは避け、空いている（アクティブ系列が 1 以下の）ものを使う
    tenant = None
    for i in range(1, GEN_SLOTS + 1):
        act = metric_sum(before, "tempo_metrics_generator_registry_active_series", tenant=f"e09-tgen-{i}")
        if act is None or act <= 1:
            tenant = f"e09-tgen-{i}"
            break
    if tenant is None:
        raise SystemExit("e09-tgen-* がすべて使用中。約 15 分待ってやり直す")
    log(f"  使うテナント: {tenant}")
    # 第 1 波: span_name が別々の 60 スパン。span_name ごとに calls(1) + latency(15+) 系列ができる
    names = [f"gen{RUN_ID}_{i}" for i in range(60)]
    now = time.time_ns()
    tid = os.urandom(16).hex()
    spans = [{"traceId": tid, "spanId": os.urandom(8).hex(), "name": n, "kind": 2, "startTimeUnixNano": str(now),
              "endTimeUnixNano": str(now + 1_000_000)} for n in names]
    body = json.dumps({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "e09-gen"}}]},
                                          "scopeSpans": [{"spans": spans}]}]})
    s, b, h = tempo_push(tenant, body)
    log(f"  第 1 波（60 種類の span_name）: HTTP {s}")
    first = names[0]
    last = names[-1]

    def q_calls(name):
        r = mimir_query(tenant, f'traces_spanmetrics_calls_total{{span_name="{name}"}}')
        return float(r[0]["value"][1]) if r else None

    def overflow():
        return mimir_series_by_name(tenant, '{metric_overflow="true"}')

    deadline = time.time() + 120
    while time.time() < deadline:
        if overflow():
            break
        time.sleep(5)
    time.sleep(20)  # 収集の周期（15 秒）を 1 回以上待つ
    total = mimir_count(tenant, 'count({__name__=~"traces_spanmetrics_.*"})')
    by_name = mimir_series_by_name(tenant, f'{{__name__=~"traces_spanmetrics_.*", span_name=~"gen{RUN_ID}_.*"}}')
    ov = overflow()
    first_calls_1 = q_calls(first)
    last_calls_1 = q_calls(last)
    named = mimir_count(tenant, f'count({{__name__="traces_spanmetrics_calls_total", span_name=~"gen{RUN_ID}_.*"}})')
    log(f"  第 1 波の後: 全系列={total}、span_name 別の calls 系列={named}、overflow={ov}、"
        f"first={first_calls_1}、last={last_calls_1}")

    # 第 2 波: すでにある名前（first）を 5 回、まだ無い名前（new）を 3 回
    newname = f"gen{RUN_ID}_late"
    now = time.time_ns()
    spans = [{"traceId": os.urandom(16).hex(), "spanId": os.urandom(8).hex(), "name": first, "kind": 2,
              "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000)} for _ in range(5)]
    spans += [{"traceId": os.urandom(16).hex(), "spanId": os.urandom(8).hex(), "name": newname, "kind": 2,
               "startTimeUnixNano": str(now), "endTimeUnixNano": str(now + 1_000_000)} for _ in range(3)]
    body = json.dumps({"resourceSpans": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "e09-gen"}}]},
                                          "scopeSpans": [{"spans": spans}]}]})
    s2, _, _ = tempo_push(tenant, body)
    ov_calls_before = None
    r = mimir_query(tenant, 'traces_spanmetrics_calls_total{metric_overflow="true"}')
    ov_calls_before = float(r[0]["value"][1]) if r else None
    deadline = time.time() + 90
    first_calls_2 = first_calls_1
    while time.time() < deadline:
        time.sleep(5)
        first_calls_2 = q_calls(first)
        if first_calls_1 is not None and first_calls_2 is not None and first_calls_2 >= first_calls_1 + 5:
            break
    time.sleep(5)
    late_calls = q_calls(newname)
    r = mimir_query(tenant, 'traces_spanmetrics_calls_total{metric_overflow="true"}')
    ov_calls_after = float(r[0]["value"][1]) if r else None
    after = metrics_text(TEMPO)
    limited = (metric_sum(after, "tempo_metrics_generator_registry_series_limited_total", tenant=tenant) or 0) - \
              (metric_sum(before, "tempo_metrics_generator_registry_series_limited_total", tenant=tenant) or 0)
    active = metric_sum(after, "tempo_metrics_generator_registry_active_series", tenant=tenant)
    log(f"  第 2 波の後: first {first_calls_1}→{first_calls_2}、late={late_calls}、"
        f"overflow の calls {ov_calls_before}→{ov_calls_after}、limited 増分={limited}、active={active}")
    results["generator"] = {
        "tenant": tenant, "max_active_series": 200, "span_names_sent": 60, "http_status_first_wave": s, "http_status_second_wave": s2,
        "series_in_mimir_total_all_runs": total, "series_by_metric_this_run": by_name, "overflow_series_by_metric": ov,
        "calls_series_with_span_name": named,
        "existing_series_before": first_calls_1, "existing_series_after_more_spans": first_calls_2,
        "late_new_name_calls": late_calls, "overflow_calls_before": ov_calls_before, "overflow_calls_after": ov_calls_after,
        "series_limited_total_delta": limited, "registry_active_series": active,
    }
    record("tempo", "metrics_generator", "active_series", s, b or "(空の本文。生成側の上限はスパンの取り込み応答に出ない)",
           'Mimir の {metric_overflow="true"} 系列と tempo_metrics_generator_registry_series_limited_total',
           "エラーにならないので再試行の対象外。超えた分は metric_overflow=\"true\" の 1 系列に畳まれる")
    check("Tempo generator: 取り込み応答は 200 のまま", s == 200 and s2 == 200, f"HTTP {s}/{s2}")
    check("Tempo generator: 超えた分が metric_overflow=\"true\" の系列として Mimir に出る", bool(ov), f"overflow の系列={ov}")
    check("Tempo generator: 既存の系列は上限後も更新され続ける",
          first_calls_1 is not None and first_calls_2 is not None and first_calls_2 >= first_calls_1 + 5,
          f"{first} の calls {first_calls_1} → {first_calls_2}（5 件追加）")
    check("Tempo generator: 上限後の新しい名前は個別の系列にならない", late_calls is None,
          f"gen{RUN_ID}_late の個別系列={late_calls}（None なら無い）")


# ---------------------------------------------------------------- B: 隔離
class Victim:
    """巻き添えを測る役。一定の書き込み（1 秒ごと）と問い合わせ（0.5 秒ごと）を続ける。"""

    def __init__(self):
        self.writes = []   # (時刻, 状態)
        self.queries = []  # (時刻, ミリ秒, ok)
        self.stop = threading.Event()
        self.threads = [threading.Thread(target=self._write, daemon=True), threading.Thread(target=self._query, daemon=True)]

    def start(self):
        for t in self.threads:
            t.start()

    def _write(self):
        while not self.stop.is_set():
            t0 = time.time()
            try:
                s, _, _ = rw_push("e09-victim", "e09_victim", 0, 50)
            except Exception:
                s = 0
            self.writes.append((t0, s))
            self.stop.wait(max(0, 1.0 - (time.time() - t0)))

    def _query(self):
        while not self.stop.is_set():
            t0 = time.time()
            try:
                s, b, _ = hreq("GET", f"{MIMIR}/prometheus/api/v1/query?" + urllib.parse.urlencode({"query": "sum(e09_victim)"}),
                               {"X-Scope-OrgID": "e09-victim"}, timeout=30)
                ok = s == 200
            except Exception:
                ok = False
            self.queries.append((t0, (time.time() - t0) * 1000, ok))
            self.stop.wait(max(0, 0.5 - (time.time() - t0)))

    def window(self, a, b):
        w = [x for x in self.writes if a <= x[0] < b]
        q = [x for x in self.queries if a <= x[0] < b]
        return w, q


def pct(vals, p):
    if not vals:
        return None
    v = sorted(vals)
    k = max(0, min(len(v) - 1, int(round(p / 100 * (len(v) - 1)))))
    return round(v[k], 1)


def container_mem_mib():
    try:
        out = subprocess.run(["docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", MIMIR_CONTAINER],
                             capture_output=True, text=True, timeout=60).stdout.strip()
        val = out.split("/")[0].strip()
        m = re.match(r"([\d.]+)\s*([KMG]iB)", val)
        if not m:
            return None
        f = {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[m.group(2)]
        return round(float(m.group(1)) * f, 1)
    except Exception:
        return None


def mimir_snapshot(tenant):
    t = metrics_text(MIMIR)
    return {
        "heap_inuse_bytes": metric_sum(t, "go_memstats_heap_inuse_bytes"),
        "memory_series": metric_sum(t, "cortex_ingester_memory_series"),
        "discarded_series_limit": metric_sum(t, "cortex_discarded_samples_total", user=tenant, reason="per_user_series_limit") or 0,
        "discarded_total": metric_sum(t, "cortex_discarded_samples_total", user=tenant) or 0,
    }


def isolation_scenario(label, tenant, victim):
    log(f"== B. {label}（テナント {tenant}）")
    rows = []
    metric = f"e09_noisy_{label}_{RUN_ID}"
    sent_total = 0
    last_delta = 0.0
    prev_mem = container_mem_mib()
    prev_heap = mimir_snapshot(tenant)["heap_inuse_bytes"]
    for step in range(0, STEPS + 1):
        # 段階 0 は何も送らない基準値
        stopped = False
        t_a = time.time()
        http_status = None
        if step > 0:
            mem_now = container_mem_mib()
            if mem_now is not None and (mem_now > MEM_STOP_MIB or mem_now + max(last_delta, 0) * 1.2 > MEM_PROJ_MIB):
                log(f"  メモリが {mem_now} MiB。安全のため段階 {step} の前で止める")
                rows.append({"scenario": label, "tenant": tenant, "step": step, "series_sent_total": sent_total,
                             "stopped": True, "stop_reason": f"コンテナのメモリ {mem_now} MiB（停止の目安 {MEM_STOP_MIB:.0f} MiB、次の段階の増分を見込んで {MEM_PROJ_MIB:.0f} MiB）"})
                break
            snap0 = mimir_snapshot(tenant)
            http_status, body, _ = rw_push(tenant, metric, sent_total, STEP)
            sent_total += STEP
            log(f"  段階 {step}: {STEP} 系列を送った。HTTP {http_status}")
        else:
            snap0 = mimir_snapshot(tenant)
        # 巻き添えの観測窓。問い合わせが 20 回以上たまるまで待つ
        dwell_end = time.time() + 11
        while True:
            time.sleep(0.5)
            w, q = victim.window(t_a, time.time())
            if time.time() >= dwell_end and len(q) >= DWELL_MIN_QUERIES:
                break
            if time.time() > t_a + 40:
                break
        t_b = time.time()
        w, q = victim.window(t_a, t_b)
        snap1 = mimir_snapshot(tenant)
        mem = container_mem_mib()
        accepted = mimir_count(tenant, f'count({{__name__="{metric}"}})') if step > 0 else 0
        qms = [x[1] for x in q if x[2]]
        w_ok = sum(1 for x in w if x[1] == 200 or x[1] == 204)
        row = {
            "scenario": label, "tenant": tenant, "step": step,
            "series_sent_total": sent_total,
            "series_accepted": accepted,
            "series_rejected": max(sent_total - accepted, 0),
            "rejected_samples_counter_delta": round(snap1["discarded_total"] - snap0["discarded_total"], 0),
            "last_push_http_status": http_status,
            "heap_inuse_bytes": snap1["heap_inuse_bytes"],
            "heap_inuse_mib": round((snap1["heap_inuse_bytes"] or 0) / 1048576, 1),
            "container_mem_mib": mem,
            "memory_series": snap1["memory_series"],
            "victim_writes": len(w), "victim_writes_ok": w_ok,
            "victim_write_success_rate": round(w_ok / len(w), 4) if w else None,
            "victim_queries": len(q), "victim_queries_ok": len(qms),
            "victim_query_p50_ms": pct(qms, 50), "victim_query_p95_ms": pct(qms, 95),
            "victim_query_max_ms": round(max(qms), 1) if qms else None,
            "stopped": False,
        }
        rows.append(row)
        log(f"    受理={accepted} 拒否={row['series_rejected']} heap={row['heap_inuse_mib']}MiB コンテナ={mem}MiB "
            f"series={snap1['memory_series']} 書込成功={w_ok}/{len(w)} 問合せ p50={row['victim_query_p50_ms']}ms p95={row['victim_query_p95_ms']}ms n={len(q)}")
        if mem is not None and prev_mem is not None:
            last_delta = max(mem - prev_mem, 0)
        prev_mem = mem if mem is not None else prev_mem
        if mem is not None and mem > MEM_STOP_MIB:
            row["stopped"] = True
            row["stop_reason"] = f"コンテナのメモリが {mem} MiB で、停止の目安 {MEM_STOP_MIB:.0f} MiB を超えた"
            log("  メモリの目安を超えたので、この段階で止める")
            break
    return rows


def part_b():
    victim = Victim()
    victim.start()
    time.sleep(4)
    try:
        only = os.environ.get("E09_SCENARIOS", "capped,loose").split(",")
        if "capped" in only:
            results["isolation"] += isolation_scenario("capped", B_CAPPED, victim)
            time.sleep(5)
        if "loose" in only:
            results["isolation"] += isolation_scenario("loose", B_LOOSE, victim)
    finally:
        victim.stop.set()
        for t in victim.threads:
            t.join(timeout=5)
    isolation_checks()


def isolation_checks():
    for label in ("capped", "loose"):
        rows = [r for r in results["isolation"] if r["scenario"] == label and not r.get("stopped") or (r["scenario"] == label and r.get("stopped") and "series_accepted" in r)]
        measured = [r for r in rows if "victim_queries" in r]
        check(f"巻き添え役の問い合わせが各段階で 20 回以上（{label}）",
              bool(measured) and all(r["victim_queries"] >= DWELL_MIN_QUERIES for r in measured),
              f"各段階の回数={[r['victim_queries'] for r in measured]}")
    capped = [r for r in results["isolation"] if r["scenario"] == "capped" and "series_accepted" in r]
    if capped:
        mx = max(r["series_accepted"] for r in capped)
        check(f"上限あり: 受理された系列は {B_CAP:,} を超えない", mx <= B_CAP, f"最大の受理={mx}")
        results_loose = [r for r in results["isolation"] if r["scenario"] == "loose" and r["step"] > 0 and "series_accepted" in r]
        if results_loose:
            check("上限を緩めると、メモリの安全装置が働くまで送った系列がすべて受理される",
                  all(r["series_rejected"] == 0 for r in results_loose),
                  f"段階ごとの拒否={[r['series_rejected'] for r in results_loose]}、停止の有無={[r.get('stopped') for r in results['isolation'] if r['scenario']=='loose']}")
    stopped = [r for r in results["isolation"] if r.get("stopped")]
    if stopped:
        notes.append("メモリの安全装置が働いた: " + "; ".join(f"{r['scenario']} 段階 {r['step']}: {r['stop_reason']}" for r in stopped))


# ---------------------------------------------------------------- main
def read_mem_limit():
    """Mimir コンテナのメモリ上限（MiB）を docker inspect で読む。読めなければ None。"""
    try:
        out = subprocess.run(["docker", "inspect", "--format", "{{.HostConfig.Memory}}", MIMIR_CONTAINER],
                             capture_output=True, text=True, timeout=30).stdout.strip()
        v = int(out)
        return v / 1048576 if v > 0 else None
    except Exception:
        return None


def fresh_guard():
    """B の開始前の状態を記録し、作り直した直後でなければ理由を出して終了コード 1 にする。"""
    t = metrics_text(MIMIR)
    mem = container_mem_mib()
    snap = {"memory_series": metric_sum(t, "cortex_ingester_memory_series"),
            "heap_inuse_mib": round((metric_sum(t, "go_memstats_heap_inuse_bytes") or 0) / 1048576, 1),
            "container_mem_mib": mem}
    leftovers = {}
    for ten in (B_CAPPED, B_LOOSE):
        n = mimir_count(ten, 'count({__name__=~"e09_noisy_.*"})')
        if n:
            leftovers[ten] = n
    results["isolation_start"] = {**snap, "leftover_series_by_tenant": leftovers}
    log(f"B の開始前: 系列={snap['memory_series']}、heap={snap['heap_inuse_mib']}MiB、コンテナ={mem}MiB、残っている暴走役の系列={leftovers}")
    frac = float(os.environ.get("E09_FRESH_MEM_FRAC", "0.5"))
    reasons = []
    if leftovers:
        reasons.append(f"暴走役のテナントに前の実行の系列が残っている: {leftovers}")
    if mem is not None and MEM_LIMIT_MIB and mem > MEM_LIMIT_MIB * frac:
        reasons.append(f"コンテナのメモリが上限の {frac:.0%} を超えている（{mem} MiB / {MEM_LIMIT_MIB:.0f} MiB）")
    if reasons:
        raise SystemExit("B を始めない。環境を作り直した直後ではない。\n  - " + "\n  - ".join(reasons) +
                         "\n  環境を作り直してから流す。前回の結果を使うなら E09_PART=a E09_REUSE_B=1")


def main():
    global MEM_LIMIT_MIB, MEM_STOP_MIB, MEM_PROJ_MIB
    if PART not in ("a", "b", "all"):
        raise SystemExit("E09_PART は a、b、all のどれか")
    log(f"E9 開始 RUN_ID={RUN_ID} PART={PART}")
    for u, name in ((MIMIR, "Mimir"), (LOKI, "Loki"), (TEMPO, "Tempo")):
        s, _, _ = hreq("GET", u + "/ready", timeout=10)
        if s != 200:
            raise SystemExit(f"{name} が ready でない: HTTP {s}")
    MEM_LIMIT_MIB = read_mem_limit()
    if MEM_LIMIT_MIB:
        MEM_STOP_MIB = MEM_LIMIT_MIB * 0.8
        MEM_PROJ_MIB = MEM_LIMIT_MIB * 0.95
    else:
        notes.append("コンテナのメモリ上限を docker inspect で読めなかったため、停止の目安は既定の 800 MiB")
    log(f"メモリ: 上限={MEM_LIMIT_MIB}MiB、停止の目安={MEM_STOP_MIB:.0f}MiB")
    install_overrides()
    wait_overrides()
    if PART in ("b", "all"):
        fresh_guard()
    if PART in ("a", "all"):
        part_a_mimir()
        part_a_loki()
        part_a_tempo()
        part_a_tempo_generator()
    if PART in ("b", "all"):
        part_b()
    elif os.environ.get("E09_REUSE_B") == "1":
        # 明示の指定があるときだけ、前の実行の B を引き継ぐ
        prev_path = os.path.join(ROOT, "experiments", "e09-limits", "data", "isolation-run.json")
        with open(prev_path) as f:
            prev = json.load(f)
        results["isolation"] = prev["measurements"]["isolation"]
        results["isolation_ran_at"] = prev["ran_at"]
        isolation_checks()
        notes.append(f"measurements.isolation は {prev['ran_at']} の実行を引き継いだ（E09_REUSE_B=1、data/isolation-run.json）")
    mt = metrics_text(MIMIR)
    out = {
        "experiment": "e09",
        "title": "テナントの上限: 超えたとき何が返るか、暴走テナントを隔離できるか",
        "ran_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "duration_sec": int(time.time() - t_start),
        "versions": {"mimir": "3.2.7", "loki": "3.7.11", "tempo": "3.1.2"},
        "params": {"run_id": RUN_ID, "step_series": STEP, "steps": STEPS, "part": PART, "b_test": B_TEST, "memory_limit_mib": MEM_LIMIT_MIB, "memory_stop_mib": MEM_STOP_MIB,
                   "memory_projection_mib": MEM_PROJ_MIB,
                   "tenants": {"mimir": ["e09-series", "e09-noisy", B_CAPPED, B_LOOSE, "e09-victim"],
                               "loki": [f"e09-lstream-{k}-{i}" for i in range(1, LOKI_SLOTS + 1) for k in ("push", "otlp")] + ["e09-lrate-push", "e09-lrate-otlp"],
                               "tempo": ["e09-trate", "e09-tsize"] + [f"e09-tgen-{i}" for i in range(1, GEN_SLOTS + 1)]}},
        "measurements": results,
        "checks": checks,
        "notes": notes,
    }
    path = os.environ.get("E09_OUT") or os.path.join(ROOT, "results", "e09.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")
    failed = [c for c in checks if not c["pass"]]
    log(f"結果: {path}（確認 {len(checks)} 件中、失敗 {len(failed)} 件）")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
