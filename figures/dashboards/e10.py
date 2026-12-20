"""results/e10.json から Grafana のダッシュボード JSON（results-e10.json）を作ります。

値は Grafana 組み込みのデータソースの snapshot クエリとして埋め込みます。
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "results" / "e10.json"
OUT = ROOT / "config" / "grafana" / "provisioning" / "dashboards" / "results-e10.json"
GDS = {"type": "datasource", "uid": "grafana"}


def iso(t):
    return t.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def bargauge(pid, title, x, y, w, h, names, vals, unit, decimals=None):
    """名前と値の 2 列のデータフレームを横棒にします。"""
    frame = {
        "schema": {"refId": "A", "fields": [{"name": "name", "type": "string"}, {"name": "value", "type": "number"}]},
        "data": {"values": [names, vals]},
    }
    defaults = {"unit": unit, "min": 0, "max": max(vals), "color": {"mode": "fixed", "fixedColor": "blue"}}
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "id": pid, "type": "bargauge", "title": title,
        "gridPos": {"x": x, "y": y, "w": w, "h": h},
        "datasource": GDS,
        "targets": [{"refId": "A", "datasource": GDS, "queryType": "snapshot", "snapshot": [frame]}],
        "options": {
            "orientation": "horizontal", "displayMode": "basic", "valueMode": "color",
            "showUnfilled": True, "namePlacement": "top",
            "reduceOptions": {"values": True, "calcs": ["lastNotNull"], "fields": ""},
            "text": {"titleSize": 24, "valueSize": 36},
        },
        "fieldConfig": {"defaults": defaults, "overrides": []},
    }


def main():
    d = json.loads(SRC.read_text())
    m = d["measurements"]
    T, A, X = m["truth"], m["arms"], m["extrapolate"]
    names = ["Truth", "Before sampling", "After tail sampling", "After 10% sampling"]

    def col(key):
        # 対応: measurements.truth.<key> と measurements.arms.{before,after,prob}.<key>
        return [T[key]] + [A[a][key] for a in ("before", "after", "prob")]

    ps = [
        bargauge(1, "Requests per second", 0, 0, 8, 14, names, col("rate_rps"), "reqps", 1),
        bargauge(2, "Error rate", 8, 0, 8, 14, names, col("error_ratio"), "percentunit", 1),
        bargauge(3, "p99 latency", 16, 0, 8, 14, names, col("p99_ms"), "suffix: ms", 0),
        # 対応: truth.requests / extrapolate.without_extrapolate.requests / extrapolate.with_extrapolate.requests
        bargauge(4, "Request count, 10% sampling", 0, 14, 24, 9,
                 ["Sent", "Without extrapolate", "With extrapolate"],
                 [T["requests"], X["without_extrapolate"]["requests"], X["with_extrapolate"]["requests"]],
                 "none", 0),
    ]
    end = datetime.strptime(d["ran_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    start = end - timedelta(seconds=d["duration_sec"])
    dash = {
        "uid": "results-e10", "title": "E10 sampling order",
        "description": "Values from results/e10.json",
        "timezone": "browser", "schemaVersion": 41, "editable": False,
        "time": {"from": iso(start), "to": iso(end)},
        "panels": ps,
    }
    OUT.write_text(json.dumps(dash, indent=2, ensure_ascii=False) + "\n")
    print(OUT)


main()
