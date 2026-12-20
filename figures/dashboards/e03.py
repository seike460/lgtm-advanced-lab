"""Grafana のダッシュボード JSON を results から生成します。

results/e03.json を読み、config/grafana/provisioning/dashboards/results-e03.json を書きます。
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
GDS = {"type": "datasource", "uid": "grafana"}
BLUE = {"mode": "fixed", "fixedColor": "blue"}


def load(name):
    return json.loads((ROOT / "results" / f"{name}.json").read_text(encoding="utf-8"))


def time_range(res):
    # 実験を実行した時間帯です（ran_at から duration_sec さかのぼります）
    end = datetime.fromisoformat(res["ran_at"].replace("Z", "+00:00")).astimezone(timezone.utc)
    start = end - timedelta(seconds=res["duration_sec"])
    fmt = lambda t: t.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return {"from": fmt(start), "to": fmt(end)}


def target(fields, values):
    frame = {"schema": {"refId": "A", "fields": fields}, "data": {"values": values}}
    return [{"refId": "A", "datasource": GDS, "queryType": "snapshot", "snapshot": [frame]}]


def bargauge(pid, title, pos, names, vals, unit, vmax, decimals=None):
    defaults = {"unit": unit, "min": 0, "max": vmax, "color": BLUE}
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "id": pid, "type": "bargauge", "title": title,
        "gridPos": dict(zip("xywh", pos)), "datasource": GDS,
        "targets": target([{"name": "name", "type": "string"}, {"name": "value", "type": "number"}], [names, vals]),
        "options": {
            "orientation": "horizontal", "displayMode": "basic", "valueMode": "color",
            "showUnfilled": True, "namePlacement": "top",
            "reduceOptions": {"values": True, "calcs": ["lastNotNull"], "fields": ""},
            "text": {"titleSize": 24, "valueSize": 32},
        },
        "fieldConfig": {"defaults": defaults, "overrides": []},
    }


def stat(pid, title, pos, value, unit, decimals=None):
    defaults = {"unit": unit, "color": BLUE}
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "id": pid, "type": "stat", "title": title,
        "gridPos": dict(zip("xywh", pos)), "datasource": GDS,
        "targets": target([{"name": title, "type": "number"}], [[value]]),
        "options": {
            "colorMode": "none", "graphMode": "none", "textMode": "value", "justifyMode": "center",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "text": {"titleSize": 24, "valueSize": 56},
        },
        "fieldConfig": {"defaults": defaults, "overrides": []},
    }


def write(res, uid, title, panels):
    dash = {
        "uid": uid, "title": title, "description": "Values from results/%s.json" % res["experiment"],
        "timezone": "browser", "schemaVersion": 41, "editable": False,
        "time": time_range(res), "panels": panels,
    }
    out = ROOT / "config" / "grafana" / "provisioning" / "dashboards" / f"{uid}.json"
    out.write_text(json.dumps(dash, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("wrote", out)



def main():
    e3, e4 = load("e03"), load("e04")
    me = e3["measurements"]["methods"]
    d4 = e4["measurements"]
    dim = d4["span_metrics_with_dimensions"]
    keys = ["classic", "native", "traceql"]
    names = ["classic histogram", "native histogram", "TraceQL metrics"]
    err = [me[k]["quantile_error"]["p99"] * 100 for k in keys]
    ser = [me[k]["series"] for k in keys]
    qms = [me[k]["query_ms"]["median"] for k in keys]
    panels = [
        bargauge(1, "p99 error", (0, 0, 8, 11), names, err, "percent", max(err), 1),
        bargauge(2, "Series in Mimir", (8, 0, 8, 11), names, ser, "none", max(ser), 0),
        bargauge(3, "Query time (median)", (16, 0, 8, 11), names, qms, "suffix: ms", max(qms), 1),
        stat(4, "classic series, default dimensions", (0, 11, 6, 6), dim["series_without_extra_dims_classic"], "none", 0),
        stat(5, "classic series, 2 more dimensions", (6, 11, 6, 6), dim["series"], "none", 0),
        stat(6, "p99 of sent values", (12, 11, 6, 6), d4["truth_seconds"]["all"]["p99"] * 1000, "suffix: ms", 0),
        stat(7, "p99 by TraceQL metrics", (18, 11, 6, 6), d4["methods"]["traceql"]["quantile_seconds"]["p99"] * 1000, "suffix: ms", 0),
    ]
    write(e3, "results-e03", "E3 span metrics", panels)


main()
