"""results/e09.json から Grafana のダッシュボード JSON（results-e09.json）を作ります。

値は Grafana 組み込みのデータソースの snapshot クエリとして埋め込みます。
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "results" / "e09.json"
OUT = ROOT / "config" / "grafana" / "provisioning" / "dashboards" / "results-e09.json"
GDS = {"type": "datasource", "uid": "grafana"}

COMP = {"mimir": "Mimir", "loki": "Loki", "tempo": "Tempo"}
LIMIT = {"series": "series", "streams": "streams", "ingestion_rate": "rate", "trace_size": "size", "active_series": "generator"}
PROTO = {"remote_write": "API", "push_api": "API", "otlp": "OTLP", "otlp_http": "OTLP", "metrics_generator": "OTLP"}


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def stat(pid, title, x, y, w, h, value, unit="none", decimals=0, status=False):
    """単一の数値を stat にします。status=True なら HTTP ステータスの色を付けます。"""
    frame = {"schema": {"refId": "A", "fields": [{"name": "value", "type": "number"}]}, "data": {"values": [[value]]}}
    if status:
        color = {"mode": "thresholds"}
        thresholds = {"mode": "absolute", "steps": [
            {"color": "green", "value": None}, {"color": "orange", "value": 400}, {"color": "red", "value": 500}]}
    else:
        color = {"mode": "fixed", "fixedColor": "blue"}
        thresholds = {"mode": "absolute", "steps": [{"color": "blue", "value": None}]}
    return {
        "id": pid, "type": "stat", "title": title,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "datasource": GDS,
        "targets": [{"refId": "A", "datasource": GDS, "queryType": "snapshot", "snapshot": [frame]}],
        "options": {
            "colorMode": "background" if status else "value", "graphMode": "none", "textMode": "value",
            "justifyMode": "center", "orientation": "auto",
            "reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": ""},
            "text": {"titleSize": 22, "valueSize": 52},
        },
        "fieldConfig": {"defaults": {"unit": unit, "decimals": decimals, "color": color, "thresholds": thresholds}, "overrides": []},
    }


def main():
    d = json.loads(SRC.read_text())
    m = d["measurements"]
    ps = []
    # 対応: measurements.responses[i].http_status（11 通り。名前は component / limit / protocol から作る）
    for i, r in enumerate(m["responses"]):
        name = f'{COMP[r["component"]]} {LIMIT[r["limit"]]} / {PROTO[r["protocol"]]}'
        if r["limit"] == "active_series":
            name = "Tempo generator"
        w = 4
        ps.append(stat(i + 1, name, (i % 6) * w, (i // 6) * 5, w, 5, r["http_status"], status=True))
    cap = sorted((s for s in m["isolation"] if s["scenario"] == "capped"), key=lambda s: s["step"])
    last = cap[-1]
    w_ok = sum(s["victim_writes_ok"] for s in cap)
    w_all = sum(s["victim_writes"] for s in cap)
    p95 = max(s["victim_query_p95_ms"] for s in cap)
    base = len(ps) + 1
    # 対応: isolation（scenario=capped）の最後の step の series_sent_total と series_accepted、
    # 全 step の victim_writes_ok / victim_writes の合計比、victim_query_p95_ms の最大値
    ps += [
        stat(base, "Series sent", 0, 11, 6, 6, last["series_sent_total"], "none"),
        stat(base + 1, "Series accepted", 6, 11, 6, 6, last["series_accepted"], "none"),
        stat(base + 2, "Neighbor write success", 12, 11, 6, 6, w_ok / w_all, "percentunit", 1),
        stat(base + 3, "Neighbor query p95", 18, 11, 6, 6, p95, "ms", 1),
    ]
    end = datetime.strptime(d["ran_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    start = end - timedelta(seconds=d["duration_sec"])
    dash = {
        "uid": "results-e09", "title": "E9 tenant limits",
        "description": "Values from results/e09.json",
        "timezone": "browser", "schemaVersion": 41, "editable": False,
        "time": {"from": iso(start), "to": iso(end)},
        "panels": ps,
    }
    OUT.write_text(json.dumps(dash, indent=2, ensure_ascii=False) + "\n")
    print(OUT)


main()
