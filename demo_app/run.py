"""Small FastAPI target so DeployPulse runs out of the box."""
import argparse
import logging
import os
import sqlite3
import time
import traceback
from collections import deque
from datetime import datetime, timezone

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "demo.db")
app = FastAPI()
with sqlite3.connect(DB) as c:
    c.execute("CREATE TABLE IF NOT EXISTS students (id INTEGER PRIMARY KEY, attended INT, total INT)")
    c.execute("INSERT OR IGNORE INTO students VALUES (1, 18, 20)")

faults: dict = {}
requests_log: deque = deque(maxlen=50)   # (latency_ms, is_error)
exceptions: deque = deque(maxlen=20)
leak: list = []
seq = 0


@app.middleware("http")
async def observe(request: Request, call_next):
    global seq
    if request.url.path.startswith("/_deploypulse"):
        return await call_next(request)
    start = time.perf_counter()
    if faults.get("latency_spike"):
        time.sleep(0.55)
    try:
        if faults.get("http_error_storm") and request.url.path != "/health":
            response = JSONResponse({"error": "injected"}, status_code=500)
        else:
            response = await call_next(request)
    except Exception as exc:
        seq += 1
        exceptions.append({
            "id": f"{os.getpid()}-{seq}", "timestamp": datetime.now(timezone.utc).isoformat(),
            "error_type": type(exc).__name__, "error_message": str(exc),
            "method": request.method, "route": request.url.path,
            "traceback": traceback.format_exc(),
        })
        logging.exception("Unhandled error")
        response = JSONResponse({"error": "internal"}, status_code=500)
    requests_log.append(((time.perf_counter() - start) * 1000, response.status_code >= 500))
    return response


def ratio(attended: int, total: int) -> float:
    return round(attended / total * 100, 2)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/students/{student_id}/attendance")
def attendance(student_id: int):
    with sqlite3.connect(DB) as c:
        row = c.execute("SELECT attended, total FROM students WHERE id=?", (student_id,)).fetchone()
    if not row:
        return JSONResponse({"error": "not found"}, status_code=404)
    return {"attendance_pct": ratio(*row)}


@app.get("/_deploypulse/health/deep")
def deep_health():
    return {"database": {"status": "error" if faults.get("db_failure") else "ok", "latency_ms": 1.0}}


@app.get("/_deploypulse/telemetry")
def telemetry():
    latencies = sorted(r[0] for r in requests_log)
    errors = sum(r[1] for r in requests_log)
    rate = 100 * errors / len(requests_log) if requests_log else 0.0
    return {
        "total_requests": len(requests_log), "error_count": errors, "recent_error_rate_pct": rate,
        "p95_latency_ms": latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0,
        "recent_exception_count": len(exceptions), "recent_exceptions": list(exceptions),
    }


@app.post("/_deploypulse/faults")
async def inject(request: Request):
    kind = (await request.json()).get("fault_type")
    if os.getenv("DEPLOYPULSE_FAULT_INJECTION") != "1":
        return JSONResponse({"error": "fault injection disabled"}, status_code=403)
    if kind == "reset":
        for store in (faults, requests_log, exceptions, leak):
            store.clear()
    elif kind in {"latency_spike", "http_error_storm", "db_failure"}:
        faults[kind] = True
        requests_log.append((550.0 if kind == "latency_spike" else 1.0, kind == "http_error_storm"))
    elif kind == "runtime_exception":
        try:
            ratio(1, 0)
        except ZeroDivisionError as exc:
            exceptions.append({"id": f"{os.getpid()}-inj-{time.time()}", "error_type": "ZeroDivisionError",
                               "error_message": str(exc), "route": "/students/1/attendance",
                               "traceback": traceback.format_exc()})
    elif kind == "memory_spike":
        leak.append(b"x" * (550 * 1024 * 1024))
    else:
        return JSONResponse({"error": "unknown fault"}, status_code=400)
    return {"status": "ok"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    uvicorn.run(app, host=args.host, port=args.port)
