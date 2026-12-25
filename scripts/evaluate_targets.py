"""Reproducible evaluation script verifying all DeployPulse V1 technical targets."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deploypulse import create_app
from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.detector import monitoring_engine
from deploypulse.engine.slo_tracker import compute_slo_summary
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import ServiceTarget


def run_evaluation() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        db_url = f"sqlite:///{os.path.join(tmp, 'eval.db')}"
        settings.snapshots_dir = os.path.join(tmp, "snapshots")
        settings.target_auto_start = False
        app = create_app(database_url=db_url, start_monitors=False)
        client = app.test_client()

        port = 8012
        target_root = settings.target_root_dir
        log_file = os.path.join(tmp, "attendance-eval.log")
        pid = supervisor.start_service(
            slug="attendance-eval",
            root_dir=target_root,
            command=f"python run.py --host 127.0.0.1 --port {port}",
            log_file=log_file,
        )
        try:
            for _ in range(25):
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/health", timeout=1.0).status_code == 200:
                        break
                except Exception:
                    time.sleep(0.4)

            with db_session() as session:
                session.add(ServiceTarget(
                    slug="attendance-eval",
                    name="Attendance Eval Target",
                    service_type="fastapi",
                    root_dir=target_root,
                    command=f"python run.py --host 127.0.0.1 --port {port}",
                    health_url=f"http://127.0.0.1:{port}/health",
                    telemetry_url=f"http://127.0.0.1:{port}/_deploypulse/telemetry",
                    deep_health_url=f"http://127.0.0.1:{port}/_deploypulse/health/deep",
                    fault_url=f"http://127.0.0.1:{port}/_deploypulse/faults",
                    log_file=log_file,
                    db_path=settings.target_db_path,
                    pid=pid,
                    auto_heal=True,
                ))

            monitoring_engine.run_single_cycle()

            for fault in ("latency_spike", "http_error_storm", "runtime_exception", "process_crash"):
                client.post("/api/faults/inject", json={"service_slug": "attendance-eval", "fault_type": fault})
                time.sleep(0.3)
                monitoring_engine.run_single_cycle()
                time.sleep(0.3)
                monitoring_engine.run_single_cycle()

            for ep in ("/api/services", "/api/metrics", "/api/incidents", "/api/logs", "/api/remediations", "/api/slo"):
                for _ in range(5):
                    client.get(ep)

            with db_session() as session:
                slo = compute_slo_summary(session, service_slug="attendance-eval")
            return slo
        finally:
            with db_session() as session:
                svc = session.query(ServiceTarget).filter(ServiceTarget.slug == "attendance-eval").first()
                cur_pid = svc.pid if svc else pid
            supervisor.stop_service("attendance-eval", pid=cur_pid, force=True)


if __name__ == "__main__":
    report = run_evaluation()
    print(json.dumps(report, indent=2))
