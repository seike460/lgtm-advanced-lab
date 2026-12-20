"""results/e08.json から Grafana ダッシュボード results-e08.json を作ります。

値はすべて results/e08.json から読みます。手で数値を書き写しません。
スナップショット（組み込みデータソースの snapshot クエリ）として値を埋め込みます。
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "results" / "e08.json"
OUT = ROOT / "config" / "grafana" / "provisioning" / "dashboards" / "results-e08.json"

data = json.loads(SRC.read_text(encoding="utf-8"))
m = data["measurements"]
params = data["params"]
series = m["timeseries"]
alerts = m["alerts"]

GDS = {"type": "datasource", "uid": "grafana"}

# 標本の時刻 t は、実験の開始からの秒数です。実験の開始は ran_at から duration_sec さかのぼった時刻とします。
ran_at = datetime.fromisoformat(data["ran_at"].replace("Z", "+00:00"))
start = ran_at - timedelta(seconds=data["duration_sec"])
epoch_ms = [int((start + timedelta(seconds=d["t"])).timestamp() * 1000) for d in series]

# 表示名と results のキーの対応
ALERTS = [
    ("Multi-window", "BurnMultiWindow"),
    ("Long window", "BurnLongOnly"),
    ("Simple threshold", "NaiveThreshold"),
]


def snapshot_target(fields, values):
    return {
        "refId": "A",
        "datasource": GDS,
        "queryType": "snapshot",
        "snapshot": [{"schema": {"refId": "A", "fields": fields}, "data": {"values": values}}],
    }


def grid(x, y, w, h):
    return {"x": x, "y": y, "w": w, "h": h}


burn = {
    "id": 1,
    "type": "timeseries",
    "title": "Burn rate",
    "gridPos": grid(0, 0, 24, 9),
    "datasource": GDS,
    "targets": [
        snapshot_target(
            [
                {"name": "time", "type": "time"},
                {"name": f"long window ({int(params['window_long_sec'] // 60)}m)", "type": "number"},
                {"name": f"short window ({int(params['window_short_sec'])}s)", "type": "number"},
            ],
            [epoch_ms, [d["burn_long"] for d in series], [d["burn_short"] for d in series]],
        )
    ],
    "options": {
        "legend": {"displayMode": "list", "placement": "bottom"},
        "tooltip": {"mode": "multi"},
    },
    "fieldConfig": {
        "defaults": {
            "custom": {"lineWidth": 3, "thresholdsStyle": {"mode": "line"}, "axisSoftMin": 0},
            "thresholds": {
                "mode": "absolute",
                "steps": [{"color": "transparent", "value": None}, {"color": "red", "value": params["threshold_burn_rate"]}],
            },
        },
        "overrides": [],
    },
}

state_fields = [{"name": "time", "type": "time"}] + [{"name": n, "type": "string"} for n, _ in ALERTS]
state_values = [epoch_ms] + [[d[f"state_{k}"] for d in series] for _, k in ALERTS]
states = {
    "id": 2,
    "type": "state-timeline",
    "title": "Alert state",
    "gridPos": grid(0, 9, 24, 6),
    "datasource": GDS,
    "targets": [snapshot_target(state_fields, state_values)],
    "options": {
        "mergeValues": True,
        "showValue": "never",
        "rowHeight": 0.8,
        "legend": {"showLegend": False},
        "tooltip": {"mode": "single"},
    },
    "fieldConfig": {
        "defaults": {
            "custom": {"fillOpacity": 90, "lineWidth": 0},
            "color": {"mode": "thresholds"},
            "mappings": [
                {
                    "type": "value",
                    "options": {
                        "inactive": {"text": "inactive", "color": "green", "index": 0},
                        "pending": {"text": "pending", "color": "yellow", "index": 1},
                        "firing": {"text": "firing", "color": "red", "index": 2},
                    },
                }
            ],
        },
        "overrides": [],
    },
}


def bar(pid, title, x, key):
    names = [n for n, _ in ALERTS]
    vals = [alerts[k][key] for _, k in ALERTS]
    return {
        "id": pid,
        "type": "bargauge",
        "title": title,
        "gridPos": grid(x, 15, 12, 7),
        "datasource": GDS,
        "targets": [snapshot_target([{"name": "name", "type": "string"}, {"name": "value", "type": "number"}], [names, vals])],
        "options": {
            "orientation": "horizontal",
            "displayMode": "basic",
            "valueMode": "color",
            "showUnfilled": True,
            "namePlacement": "left",
            "reduceOptions": {"values": True, "calcs": ["lastNotNull"], "fields": ""},
            "text": {"titleSize": 24, "valueSize": 36},
        },
        "fieldConfig": {
            "defaults": {"unit": "suffix: s", "decimals": 0, "min": 0, "color": {"mode": "fixed", "fixedColor": "blue"}},
            "overrides": [],
        },
    }


panels = [
    burn,
    states,
    bar(3, "Seconds from outage start to firing", 0, "fire_after_outage_start_sec"),
    bar(4, "Seconds from recovery to resolved", 12, "resolve_after_recovery_sec"),
]

dash = {
    "uid": "results-e08",
    "title": "E8 SLO burn rate",
    "description": "Values from results/e08.json",
    "timezone": "browser",
    "schemaVersion": 41,
    "editable": False,
    "time": {
        "from": datetime.fromtimestamp(epoch_ms[0] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        "to": datetime.fromtimestamp(epoch_ms[-1] / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
    },
    "panels": panels,
}
OUT.write_text(json.dumps(dash, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(OUT, dash["time"], epoch_ms[0], epoch_ms[-1])
