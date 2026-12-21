"""E13 の結果を results/e13.json に書く。section（delivery か failover）の分だけを書き換える。"""
import json
import os

TITLE = "OpenTelemetry Collector から Datadog と Grafana Cloud へ OTLP を送る"
_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
PATH = os.path.join(_ROOT, "results", "e13.json")


def update(section, *, ran_at, duration_sec, params, measurements, checks, notes, versions=None):
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as f:
            doc = json.load(f)
    else:
        doc = {}
    out = {"experiment": "E13", "title": TITLE}
    for key in ("ran_at", "duration_sec", "versions", "params", "measurements", "checks", "notes"):
        out[key] = doc.get(key, {})
    out["ran_at"][section] = ran_at
    out["duration_sec"][section] = duration_sec
    out["params"][section] = params
    out["measurements"][section] = measurements
    out["checks"][section] = checks
    out["notes"][section] = notes
    if versions:
        out["versions"].update(versions)
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with open(PATH, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
