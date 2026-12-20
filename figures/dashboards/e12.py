"""results/e12.json から Grafana ダッシュボード results-e12.json を作ります。

値はすべて results/e12.json から読みます。手で数値を書き写しません。
スナップショット（組み込みデータソースの snapshot クエリ）として値を埋め込みます。
"""
import json
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "results" / "e12.json"
OUT = ROOT / "config" / "grafana" / "provisioning" / "dashboards" / "results-e12.json"

data = json.loads(SRC.read_text(encoding="utf-8"))
M = data["measurements"]
GDS = {"type": "datasource", "uid": "grafana"}

# 表示名と results のキーの対応
VARIANTS = [
    ("V0 no instrumentation", "v0"),
    ("V1 SDK direct, sync", "v1"),
    ("V2 collector, sync", "v2"),
    ("V3 collector + decouple", "v3"),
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


def bar(pid, title, x, values, unit, vmin=0):
    names = [n for n, _ in VARIANTS]
    return {
        "id": pid,
        "type": "bargauge",
        "title": title,
        "gridPos": grid(x, 0, 8, 12),
        "datasource": GDS,
        "targets": [snapshot_target([{"name": "name", "type": "string"}, {"name": "value", "type": "number"}], [names, values])],
        "options": {
            "orientation": "horizontal",
            "displayMode": "basic",
            "valueMode": "color",
            "showUnfilled": True,
            "namePlacement": "top",
            "reduceOptions": {"values": True, "calcs": ["lastNotNull"], "fields": ""},
            "text": {"titleSize": 22, "valueSize": 34},
        },
        "fieldConfig": {
            "defaults": {"unit": unit, "decimals": 0, "min": vmin, "color": {"mode": "fixed", "fixedColor": "blue"}},
            "overrides": [],
        },
    }


init = [M["variants"][k]["init_ms"]["median"] for _, k in VARIANTS]
wait = [M["caller_wait_c1"]["variants"][k]["diff_vs_v0_ms"]["median"] for _, k in VARIANTS]
billed = [M["variants"][k]["warm_billed_ms"]["median"] for _, k in VARIANTS]

fc = M["first_call"]
b1_v2, b1_v3 = fc["v2"]["b1"], fc["v3"]["b1"]
b2_v2, b2_v3 = fc["v2"]["b2"], fc["v3"]["b2"]
# 「回数 / 試行数」の文字列にして、1 枚の stat に 1 つずつ入れます
counts = [
    ("V2 first trace in 60 s", b1_v2["first_arrived_within_60s"], b1_v2["runs"]),
    ("V3 first trace in 60 s", b1_v3["first_arrived_within_60s"], b1_v3["runs"]),
    ("V3 after next call", b1_v3["first_arrived_after_second_call"], b1_v3["runs"]),
    ("V2 env discarded, in 90 s", b2_v2["arrived_within_90s"], b2_v2["runs"]),
    ("V3 env discarded, in 90 s", b2_v3["arrived_within_90s"], b2_v3["runs"]),
]
# 上の段に 3 枚、下の段に 2 枚を置きます
POS = [(0, 12, 8), (8, 12, 8), (16, 12, 8), (0, 18, 12), (12, 18, 12)]


def stat(pid, x, y, w, name, arrived, runs):
    return {
        "id": pid,
        "type": "stat",
        "title": "",
        "gridPos": grid(x, y, w, 6),
        "datasource": GDS,
        "targets": [snapshot_target([{"name": name, "type": "string"}], [[f"{arrived} / {runs}"]])],
        "options": {
            "textMode": "value_and_name",
            "colorMode": "none",
            "graphMode": "none",
            "justifyMode": "center",
            "wideLayout": False,
            "orientation": "auto",
            "reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": "/.*/"},
            "text": {"titleSize": 20, "valueSize": 56},
        },
        "fieldConfig": {"defaults": {"color": {"mode": "fixed", "fixedColor": "blue"}}, "overrides": []},
    }


panels = [
    bar(1, "Cold start init", 0, init, "suffix: ms"),
    bar(2, "Caller wait added", 8, wait, "suffix: ms", vmin=-50),
    bar(3, "Billed duration", 16, billed, "suffix: ms"),
]
for i, ((name, a, r), (x, y, w)) in enumerate(zip(counts, POS)):
    panels.append(stat(4 + i, x, y, w, name, a, r))

ran_at = datetime.fromisoformat(data["ran_at"].replace("Z", "+00:00"))
start = ran_at - timedelta(seconds=data["duration_sec"])
iso = lambda d: d.strftime("%Y-%m-%dT%H:%M:%S.000Z")

dash = {
    "uid": "results-e12",
    "title": "E12 Lambda to Grafana Cloud",
    "description": "Values from results/e12.json",
    "timezone": "browser",
    "schemaVersion": 41,
    "editable": False,
    "time": {"from": iso(start), "to": iso(ran_at)},
    "panels": panels,
}
OUT.write_text(json.dumps(dash, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(OUT, dash["time"], init, wait, billed, counts)
