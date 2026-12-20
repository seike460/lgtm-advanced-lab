"""Grafana のダッシュボード JSON を results から生成します。

results/e05.json を読み、config/grafana/provisioning/dashboards/results-e05.json を書きます。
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
    res = load("e05")
    m = res["measurements"]
    s = m["summary_by_scenario"]
    q = {x["id"]: x for x in m["queries"]}
    plan = res["params"]["plan"]
    names = ["Bug traces", "Attribute search", "More attributes", "Structural operators"]
    # 各シナリオで、種類ごとの先頭の問い合わせを選びます（古い図と同じく precision、hits の順）
    def pick(sc, tier):
        c = [dict(v, id=k) for k, v in s[sc].items() if v["tier"] == tier]
        return max(c, key=lambda v: (v["precision"], v["hits"]))
    titles = {"A": "A: N+1 queries", "B": "B: error propagation", "C": "C: retries"}
    pos = {"A": (0, 0), "B": (8, 0), "C": (16, 0)}
    panels = []
    for i, sc in enumerate("ABC", 1):
        truth = sum(p["traces"] for p in plan if p["scenario"] == sc and p["role"] == "bug")
        vals = [truth, pick(sc, "naive")["hits"], pick(sc, "attr_strong")["hits"], pick(sc, "structural")["hits"]]
        panels.append(bargauge(i, titles[sc], (*pos[sc], 8, 22), names, vals, "none", max(vals), 0))
    write(res, "results-e05", "E5 TraceQL structural operators", panels)


main()
