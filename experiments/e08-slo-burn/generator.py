"""合成のリクエストカウンターを /metrics に出す。エラー率は予定表どおりに変える。
乱数を使わず、100ms ごとに決まった数だけ足す（再現できるように）。"""
import os, threading, time
from http.server import BaseHTTPRequestHandler, HTTPServer

PER_TICK = 10          # 100ms あたり 10 件 = 100 件/秒
phases = []
for item in os.environ["SCHEDULE"].split(","):
    name, sec, rate = item.split(":")
    phases.append((name, float(sec), float(rate)))
T0 = time.time()
lock = threading.Lock()
ok = 0.0
err = 0.0

def current(now):
    t = now - T0
    for name, sec, rate in phases:
        if t < sec:
            return name, rate
        t -= sec
    return phases[-1][0], phases[-1][2]

def loop():
    global ok, err
    n = 0
    while True:
        n += 1
        time.sleep(max(0, T0 + n * 0.1 - time.time()))
        _, rate = current(time.time())
        with lock:
            err += PER_TICK * rate
            ok += PER_TICK * (1 - rate)

class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def do_GET(self):
        with lock:
            # 小数の端数は整数に丸めて出す（カウンターは単調増加）
            body = ("# TYPE demo_requests_total counter\n"
                    f'demo_requests_total{{code="ok"}} {int(ok)}\n'
                    f'demo_requests_total{{code="error"}} {int(err)}\n')
        if self.path.startswith("/schedule"):
            import json
            body = json.dumps({"t0": T0, "elapsed": time.time() - T0, "phases": phases})
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(body.encode())

threading.Thread(target=loop, daemon=True).start()
HTTPServer(("0.0.0.0", 8000), H).serve_forever()
