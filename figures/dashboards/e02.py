"""Grafana のダッシュボード JSON を results から生成します。

results/e02.json を読み、config/grafana/provisioning/dashboards/results-e02.json を書きます。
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
    res = load("e02")
    m = res["measurements"]
    sc = m["logql_scaling"]
    names = [f"{d['minutes']} min" for d in sc]
    logql = [d["requests"]["median_ms"] for d in sc]
    rule = [d["promql_requests"]["median_ms"] for d in sc]
    vmax = max(logql + rule)
    al = m["aligned_instant_vs_recorded"]["requests"]
    panels = [
        bargauge(1, "LogQL query time by range", (0, 0, 12, 13), names, logql, "suffix: ms", vmax, 0),
        bargauge(2, "Recording rule query time by range", (12, 0, 12, 13), names, rule, "suffix: ms", vmax, 1),
        stat(3, "Rule count vs LogQL recount, mean", (0, 13, 8, 6), al["mean_rel_diff"], "percentunit", 1),
        stat(4, "Rule count vs LogQL recount, max", (8, 13, 8, 6), al["max_rel_diff"], "percentunit", 1),
        stat(5, "Series added in Mimir", (16, 13, 8, 6), m["mimir_series_total"], "none", 0),
    ]
    write(res, "results-e02", "E2 logs to metrics", panels)


main()
