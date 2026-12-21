"""E13 failover の集計。tmp/e13/failover/ に保存したファイルを数えて results/e13.json に書く。
リポジトリ直下から python3 experiments/e13-multi-vendor-otlp/failover.py"""
import calendar
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import results  # noqa: E402

ROOT = results._ROOT
OUT = os.path.join(ROOT, "tmp", "e13", "failover")
CASES = [
    ("default", {"queue_enabled": True, "queue_size": 1000}),
    ("small", {"queue_enabled": True, "queue_size": 5}),
    ("noqueue", {"queue_enabled": False, "queue_size": None}),
]
COLLECTOR_VERSION = "0.167.0"
METRIC_NAMES = [
    "otelcol_receiver_accepted_spans",
    "otelcol_receiver_refused_spans",
    "otelcol_exporter_sent_spans",
    "otelcol_exporter_send_failed_spans",
    "otelcol_exporter_enqueue_failed_spans",
    "otelcol_exporter_queue_size",
    "otelcol_exporter_queue_capacity",
]
# OTel SDK の送信エラーの行（アプリのログ）
SDK_ERR = re.compile(r"(?i)(failed to upload|traces export|metrics export|logs export|exporter.*(fail|error)|otlp.*(fail|error))")
COLLECTOR_ERR = re.compile(r"(?i)(\berror\b|\bwarn\b|failed)")


def read_spans(path):
    """JSON Lines の OTLP トレースから (trace_id, span_id) -> (開始時刻（秒）, service.name) の一覧と、重複を含む件数を返す。"""
    total, seen = 0, {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            doc = json.loads(line)
            for rs in doc.get("resourceSpans", []):
                svc = ""
                for a in rs.get("resource", {}).get("attributes", []):
                    if a["key"] == "service.name":
                        svc = a["value"].get("stringValue", "")
                for ss in rs.get("scopeSpans", []):
                    for sp in ss.get("spans", []):
                        total += 1
                        key = (sp["traceId"], sp["spanId"])
                        seen.setdefault(key, (int(sp["startTimeUnixNano"]) / 1e9, svc))
    return total, seen


def phase(t, times):
    if t < times["stop"]:
        return "before"
    if t < times["start"]:
        return "during"
    return "after"


def parse_prom(path):
    """メトリクス名ごとに {ラベルの要点: 値} を返す。名前は実物のまま（_total の有無も含めて）。"""
    found = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                continue
            m = re.match(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)\{([^}]*)\}\s+(\S+)", line)
            if not m:
                continue
            name, labels, val = m.groups()
            base = re.sub(r"_total$", "", name)
            if base not in METRIC_NAMES:
                continue
            exp = re.search(r'exporter="([^"]+)"', labels)
            rec = re.search(r'receiver="([^"]+)"', labels)
            # E13_SELFMON=1 のときの自分のメトリクス用（selfmon）の exporter・receiver は数えない
            if any(m and m.group(1).endswith("/selfmon") for m in (exp, rec)):
                continue
            key = (exp.group(1) if exp else rec.group(1) if rec else "") 
            found.setdefault(name, {})[key] = float(val)
    return found


def mask(s):
    s = re.sub(r"https?://[^\s\"]+", "<url>", s)
    s = re.sub(r"\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b", "<ip>", s)
    s = re.sub(r"^\S+\s*\|\s*", "", s)  # docker compose logs の接頭辞
    s = re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z?", "<time>", s)
    return s.strip()[:300]


CTRL = re.compile(r"[\x00-\x1f\x7f]")


def kind_of(msg):
    msg = re.sub(r"https?://[^\s\"]+", "<url>", msg)
    return re.sub(r"\b\d{1,3}(\.\d{1,3}){3}(:\d+)?\b", "<ip>", msg)


def error_kinds(path):
    """Collector のログの error フィールドを、exporter ごと・文面の種類ごとに数える。"""
    kinds = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                d = json.loads(line.rstrip("\n").split("\t")[-1])
            except ValueError:
                continue
            if not isinstance(d, dict) or "error" not in d:
                continue
            exp = d.get("otelcol.component.id", "")
            k = kind_of(str(d["error"]))
            kinds.setdefault(exp, {})
            kinds[exp][k] = kinds[exp].get(k, 0) + 1
    return kinds


def iso_to_epoch(ts):
    m = re.match(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?Z", ts)
    base = calendar.timegm(time.strptime(m.group(1), "%Y-%m-%dT%H:%M:%S"))
    return base + (float(m.group(2)) if m.group(2) else 0.0)


def request_view(name, times, traces):
    """負荷の記録（1 行 1 リクエスト）と、受け口ごとの trace_id -> service.name の集合を突き合わせる。"""
    empty = lambda: {"sent": 0, "status_2xx": 0, "status_other": 0, "neither": 0,
                     "a_any": 0, "b_any": 0, "a_order_api": 0, "a_inventory": 0,
                     "b_order_api": 0, "b_inventory": 0}
    out = {"before": empty(), "during": empty(), "after": empty()}
    with open(os.path.join(OUT, f"{name}-load.jsonl"), encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            c = out[phase(iso_to_epoch(r["ts"]), times)]
            c["sent"] += 1
            c["status_2xx" if 200 <= r["status"] < 300 else "status_other"] += 1
            got = {s: traces[s].get(r["trace_id"], set()) for s in ("a", "b")}
            for s in ("a", "b"):
                if got[s]:
                    c[f"{s}_any"] += 1
                if "order-api" in got[s]:
                    c[f"{s}_order_api"] += 1
                if "inventory" in got[s]:
                    c[f"{s}_inventory"] += 1
            if not got["a"] and not got["b"]:
                c["neither"] += 1
    return out


def scan_logs(path, pattern):
    count, samples = 0, []
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            if pattern.search(line):
                count += 1
                m = CTRL.sub("", mask(line))
                # 数字を落とした形で同じ文面を 1 つにまとめる
                shape = re.sub(r"\d+", "N", m)
                if shape not in {re.sub(r"\d+", "N", x) for x in samples} and len(samples) < 2:
                    samples.append(m)
    return count, samples


def analyze(name):
    times = json.load(open(os.path.join(OUT, f"{name}-times.json")))
    sinks = {}
    for s in ("a", "b"):
        total, seen = read_spans(os.path.join(OUT, f"{name}-sink-{s}.jsonl"))
        sinks[s] = {"received": total, "unique": len(seen), "duplicates": total - len(seen), "_seen": seen}
    union = {}
    traces = {"a": {}, "b": {}}
    for s in ("a", "b"):
        union.update(sinks[s]["_seen"])
        for (tid, _), (_, svc) in sinks[s]["_seen"].items():
            traces[s].setdefault(tid, set()).add(svc)
    res = {"union_unique": len(union), "sinks": {}, "missing": {}}
    for s in ("a", "b"):
        missing = [k for k in union if k not in sinks[s]["_seen"]]
        by_phase = {"before": 0, "during": 0, "after": 0}
        for k in missing:
            by_phase[phase(union[k][0], times)] += 1
        res["sinks"][s] = {k: v for k, v in sinks[s].items() if k != "_seen"}
        res["missing"][s] = {"total": len(missing), **by_phase}
    res["union_by_phase"] = {"before": 0, "during": 0, "after": 0}
    for t, _ in union.values():
        res["union_by_phase"][phase(t, times)] += 1
    res["times_offset_sec"] = {
        "stop": round(times["stop"] - times["load_start"], 1),
        "start": round(times["start"] - times["load_start"], 1),
        "load_end": round(times["load_end"] - times["load_start"], 1),
    }
    res["collector_metrics"] = parse_prom(os.path.join(OUT, f"{name}-collector-metrics.prom"))
    for svc in ("order-api", "inventory"):
        c, smp = scan_logs(os.path.join(OUT, f"{name}-{svc}.log"), SDK_ERR)
        res[f"sdk_error_lines_{svc}"] = c
        res[f"sdk_error_samples_{svc}"] = smp
    c, _ = scan_logs(os.path.join(OUT, f"{name}-collector.log"), COLLECTOR_ERR)
    res["collector_error_lines"] = c
    res["collector_error_kinds"] = error_kinds(os.path.join(OUT, f"{name}-collector.log"))
    res["requests"] = request_view(name, times, traces)
    return res


def sdk_version():
    with open(os.path.join(ROOT, "apps", "go.mod"), encoding="utf-8") as f:
        m = re.search(r"go\.opentelemetry\.io/otel/sdk (v[\d.]+)", f.read())
    return m.group(1) if m else None


def main():
    measurements = {name: analyze(name) for name, _ in CASES}
    started = int(open(os.path.join(OUT, "started_epoch.txt")).read())
    ended = int(open(os.path.join(OUT, "ended_epoch.txt")).read())
    ran_at = open(os.path.join(OUT, "started_at.txt")).read().strip()
    checks = {
        "cases_completed": all(os.path.exists(os.path.join(OUT, f"{n}-times.json")) for n, _ in CASES),
        "sink_files_readable": all(
            measurements[n]["sinks"][s]["received"] > 0 for n, _ in CASES for s in ("a", "b")
        ),
        "collector_metrics_saved": all(measurements[n]["collector_metrics"] for n, _ in CASES),
    }
    notes = [
        "sink-b は docker compose stop で止め、約 90 秒後に start で起動した。止めている間、Collector のログに "
        "`dial tcp: lookup sink-b on <ip>: no such host`（名前が引けない失敗）が出た。",
        "止めた長さ（90 秒）は、exporter の再試行の既定の打ち切り（retry_on_failure.max_elapsed_time 300 秒）より短い。",
        "2 つを合わせた集合は、どちらかの受け口に届いたスパンだけを数えている。",
        "リクエスト単位の数え方: 負荷の道具が traceparent で渡した trace_id と、受け口のスパンの trace_id を突き合わせた。"
        "区分は、リクエストの ts を止めた時刻と起動した時刻で分けた。",
        "Collector のログの error フィールドの種類は measurements の collector_error_kinds にある（URL は <url>、IP は <ip> に置き換えた）。",
        "アプリの SDK の送信エラーは、order-api と inventory のログの行を数えた（sdk_error_lines_*、sdk_error_samples_*）。",
        "Collector のメトリクス名は 0.167.0 の実物のまま記録した（collector_metrics のキー。_total は付かない）。",
    ]
    results.update(
        "failover",
        ran_at=ran_at,
        duration_sec=ended - started,
        params={
            "rps": 20,
            "load_sec": 210,
            "stop_sink_b_at_sec": 30,
            "sink_b_down_sec": 90,
            "drain_sec": 60,
            "cases": {n: p for n, p in CASES},
            "collector_version": COLLECTOR_VERSION,
            "otel_sdk_version": sdk_version(),
            "app_sdk_export": {
                "trace_batch_timeout": "2s（apps/telemetry/telemetry.go に書いてある）",
                "metric_export_interval": "10s（同上）",
                "log_export_interval": "2s（同上）",
                "trace_batch_queue_size": "SDK の既定（コードで指定していない）",
                "trace_max_export_batch_size": "SDK の既定（コードで指定していない）",
                "trace_export_timeout": "SDK の既定（コードで指定していない）",
                "otlp_http_retry_and_timeout": "SDK の既定（コードで指定していない）",
                "trace_context": "負荷の道具が traceparent（sampled フラグ 01）を付けて送る",
            },
        },
        measurements=measurements,
        checks=checks,
        notes=notes,
        versions={"otel_collector_contrib": COLLECTOR_VERSION, "otel_go_sdk": sdk_version()},
    )


if __name__ == "__main__":
    main()
