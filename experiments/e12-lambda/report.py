#!/usr/bin/env python3
"""measure.sh の生データから results/e12.json を作る。標準ライブラリだけ。"""
import json
import os
import statistics
import sys
from datetime import datetime, timezone

out = os.environ["OUT"]
root = os.environ["ROOT"]
E = os.environ
VARS = ["v0", "v1", "v2", "v3"]


def num(s):
    return None if s == "-" else float(s)


def stat(values):
    v = sorted(x for x in values if x is not None)
    if not v:
        return None
    p95 = v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]
    return {"median": round(statistics.median(v), 2), "min": round(v[0], 2), "max": round(v[-1], 2), "p95": round(p95, 2), "n": len(v)}


def lines(path):
    with open(path) as f:
        return [l.split() for l in f if l.strip()]


variants, checks = {}, []
for v in VARS:
    cold = [[num(x) for x in r[:4]] for r in lines(f"{out}/{v}.cold.tsv")]
    warm = [[num(x) for x in r[:4]] for r in lines(f"{out}/{v}.warm.tsv")]
    vis = [float(x[0]) for x in lines(f"{out}/{v}.vis.txt")]
    ok_vis = [x for x in vis if x >= 0]
    stages, ratio = None, None
    if v != "v0":
        stages = {}
        for stage, _tid, spans in lines(f"{out}/{v}.a.tsv"):
            d = stages.setdefault(stage, {"delivered": 0, "calls": 0})
            d["calls"] += 1
            d["delivered"] += 1 if int(spans) > 0 else 0
        td = sum(s["delivered"] for s in stages.values())
        tc = sum(s["calls"] for s in stages.values())
        r = round(td / tc, 3)
        ratio = {"median": r, "min": r, "max": r, "delivered": td, "calls": tc}
    variants[v] = {
        "init_ms": stat([r[0] for r in cold]),
        "cold_duration_ms": stat([r[1] for r in cold]),
        "cold_billed_ms": stat([r[2] for r in cold]),
        "warm_duration_ms": stat([r[1] for r in warm]),
        "warm_billed_ms": stat([r[2] for r in warm]),
        "max_memory_mb": stat([r[3] for r in cold + warm]),
        "delivered_ratio": ratio,
        "delivery_by_stage": stages,
        "visible_after_sec": stat(ok_vis),
        "visible_timeouts": len(vis) - len(ok_vis),
    }
    checks.append({"name": f"{v}: コールドスタートを 15 回以上測れた", "pass": len(cold) >= 15, "detail": f"{len(cold)} 回"})
    checks.append({"name": f"{v}: 温まった状態を 100 回以上測れた", "pass": len(warm) >= 100, "detail": f"{len(warm)} 回"})
    if stages:
        n_last = stages.get("last", {"calls": 0})["calls"]
        checks.append({"name": f"{v}: 最後の呼び出しの段階を 3 回以上測れた", "pass": n_last >= 3, "detail": f"{n_last} 回"})

# B
first_call = {}
for v, n in [("v3", int(E["N_B_V3"])), ("v2", int(E["N_B_V2"]))]:
    b1 = [[float(x) for x in r] for r in lines(f"{out}/{v}.b1.tsv")]
    b2 = [float(r[0]) for r in lines(f"{out}/{v}.b2.tsv")]
    first_call[v] = {
        "b1": {
            "runs": len(b1),
            "first_arrived_within_60s": sum(1 for r in b1 if r[0] >= 0),
            "first_arrival_sec": [r[0] for r in b1],
            "first_arrived_after_second_call": sum(1 for r in b1 if r[1] >= 0),
            "second_arrived_within_30s": sum(1 for r in b1 if r[2] >= 0),
            "first_after_second_call_sec": [r[1] for r in b1],
            "second_arrival_sec": [r[2] for r in b1],
        },
        "b2": {"runs": len(b2), "arrived_within_90s": sum(1 for x in b2 if x >= 0), "arrival_sec": b2},
    }
    checks.append({"name": f"{v}: B1・B2 を {n} 回ずつ測れた", "pass": len(b1) == n and len(b2) == n, "detail": f"B1 {len(b1)} 回、B2 {len(b2)} 回"})

# C1
c1 = {}
for lap, v, ms in lines(f"{out}/c1.tsv"):
    c1.setdefault(int(lap), {})[v] = float(ms)
laps = [l for l in c1.values() if len(l) == 4]
caller = {"laps": len(laps), "variants": {}}
for v in VARS:
    caller["variants"][v] = {
        "wall_ms": stat([l[v] for l in laps]),
        "diff_vs_v0_ms": stat([l[v] - l["v0"] for l in laps]),
    }
checks.append({"name": f"C1: {E['N_C1']} 周を測れた", "pass": len(laps) == int(E["N_C1"]), "detail": f"{len(laps)} 周"})

# C2
c2 = {}
for l in open(f"{out}/c2.jsonl"):
    d = json.loads(l)
    c2.setdefault(d["window"], {})[d["variant"]] = {"duration": d["duration"], "post_runtime_ext": d["post_runtime_ext"]}

neg = int(open(f"{out}/negctl.txt").read().strip() or 0)
checks.append({"name": "陰性対照: 存在しない trace_id が「届かない」と判定される", "pass": neg == 0, "detail": f"スパン {neg} 個"})
r2 = variants["v2"]["delivered_ratio"]
checks.append({"name": "V2（同期）は 99% 以上届く", "pass": r2["median"] >= 0.99, "detail": f"{r2['delivered']} / {r2['calls']}"})

result = {
    "experiment": "e12",
    "title": "実機の AWS Lambda から OTLP で送る 4 構成の比較（コールドスタートと届き方）",
    "ran_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "duration_sec": int(E["DURATION"]),
    "versions": {
        "collector_layer": "0.25.0 (opentelemetry-collector v0.167.0)",
        "python_layer": "0.23.0 (opentelemetry-python 1.46.1)",
        "runtime": "python3.13",
    },
    "params": {
        "backend": E["BACKEND"], "run_id": E["RUN_ID"], "region": "ap-northeast-1", "architecture": "arm64", "memory_mb": 512,
        "cold_runs": int(E["N_COLD"]), "warm_runs": int(E["N_WARM"]), "last_runs": int(E["N_LAST"]), "c1_laps": int(E["N_C1"]),
    },
    "measurements": {"variants": variants, "first_call": first_call, "caller_wait_c1": caller, "cloudwatch_c2": c2, "negative_control_spans": neg},
    "checks": checks,
    "notes": [],
}
os.makedirs(f"{root}/results", exist_ok=True)
with open(f"{root}/results/e12.json", "w") as f:
    json.dump(result, f, ensure_ascii=False, indent=2)
    f.write("\n")
bad = [c for c in checks if not c["pass"]]
for c in bad:
    print("NG:", c["name"], c["detail"], file=sys.stderr)
sys.exit(1 if bad else 0)
