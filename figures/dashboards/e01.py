"""results/e01.json から Grafana のダッシュボード JSON（results-e01.json）を作ります。

値は Grafana 組み込みのデータソースの snapshot クエリとして埋め込みます。
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "results" / "e01.json"
OUT = ROOT / "config" / "grafana" / "provisioning" / "dashboards" / "results-e01.json"
GDS = {"type": "datasource", "uid": "grafana"}


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def bargauge(pid, title, x, w, names, vals, unit):
    """名前と値の 2 列のデータフレームを横棒にします。"""
    frame = {
        "schema": {"refId": "A", "fields": [{"name": "name", "type": "string"}, {"name": "value", "type": "number"}]},
        "data": {"values": [names, vals]},
    }
    return {
        "id": pid, "type": "bargauge", "title": title,
        "gridPos": {"x": x, "y": 0, "w": w, "h": 22},
        "datasource": GDS,
        "targets": [{"refId": "A", "datasource": GDS, "queryType": "snapshot", "snapshot": [frame]}],
        "options": {
            "orientation": "horizontal", "displayMode": "basic", "valueMode": "color",
            "showUnfilled": True, "namePlacement": "top",
            "reduceOptions": {"values": True, "calcs": ["lastNotNull"], "fields": ""},
            "text": {"titleSize": 26, "valueSize": 40},
        },
        "fieldConfig": {
            "defaults": {"unit": unit, "min": 0, "max": max(vals), "decimals": 0 if unit == "none" else 1,
                         "color": {"mode": "fixed", "fixedColor": "blue"}},
            "overrides": [],
        },
    }


def main():
    d = json.loads(SRC.read_text())
    m = d["measurements"]
    names = ["A: default labels", "B: structured metadata"]
    q = m["queries"]["q1_one_pod"]
    panels = [
        # 対応: measurements.streams.{A,B}.series_api
        ("Streams", [m["streams"][k]["series_api"] for k in "AB"], "none"),
        # 対応: measurements.after_ingest.{A,B}.heap_inuse_bytes
        ("Ingester heap", [m["after_ingest"][k]["heap_inuse_bytes"] for k in "AB"], "decbytes"),
        # 対応: measurements.chunks.{A,B}.chunks_flushed
        ("Chunks", [m["chunks"][k]["chunks_flushed"] for k in "AB"], "none"),
        # 対応: measurements.queries.q1_one_pod.{A,B}.stats.total_bytes_processed
        ("Bytes read, one pod", [q[k]["stats"]["total_bytes_processed"] for k in "AB"], "decbytes"),
    ]
    ps = [bargauge(i + 1, t, i * 6, 6, names, v, u) for i, (t, v, u) in enumerate(panels)]
    end = datetime.strptime(d["ran_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    start = end - timedelta(seconds=d["duration_sec"])
    dash = {
        "uid": "results-e01", "title": "E1 Loki labels",
        "description": "Values from results/e01.json",
        "timezone": "browser", "schemaVersion": 41, "editable": False,
        "time": {"from": iso(start), "to": iso(end)},
        "panels": ps,
    }
    OUT.write_text(json.dumps(dash, indent=2, ensure_ascii=False) + "\n")
    print(OUT)


main()
