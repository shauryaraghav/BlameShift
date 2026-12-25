"""Live end-to-end integration test against attendance-system on localhost."""
from __future__ import annotations

import os
import time
import httpx
import pytest

from deploypulse import create_app
from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.detector import monitoring_engine
from deploypulse.engine.slo_tracker import compute_slo_summary
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import ServiceTarget


def test_e2e_live_attendance_monitoring_faults_and_self_healing(tmp_path):
    """Spawns attendance-system on port 8011, injects real faults, and verifies detection & recovery targets."""
    target_root = os.path.join(settings.base_dir, "demo_app")
    if not os.path.isdir(target_root):
        pytest.skip("attendance-system project not present")

    test_port = 8011
    db_file = tmp_path / "e2e_deploypulse.db"
    old_ollama = settings.ollama_enabled
    old_auto_start = settings.target_auto_start
    settings.ollama_enabled = False
    settings.target_auto_start = False
    settings.snapshots_dir = str(tmp_path / "snapshots")

    app = create_app(database_url=f"sqlite:///{db_file}", start_monitors=False)
    app.config["TESTING"] = True
    log_file = str(tmp_path / "attendance-e2e.log")

    pid = supervisor.start_service(
        slug="attendance-e2e",
        root_dir=target_root,
        command=f"python run.py --host 127.0.0.1 --port {test_port}",
        log_file=log_file,
    )
    assert pid is not None

    try:
        # Wait for uvicorn to listen
        ready = False
        for _ in range(25):
            try:
                r = httpx.get(f"http://127.0.0.1:{test_port}/health", timeout=1.0)
                if r.status_code == 200:
                    ready = True
                    break
            except Exception:
                time.sleep(0.4)
        assert ready, "attendance-system failed to start on test port"

        with db_session() as session:
            svc = ServiceTarget(
                slug="attendance-e2e",
                name="Attendance E2E",
                service_type="fastapi",
                root_dir=target_root,
                command=f"python run.py --host 127.0.0.1 --port {test_port}",
                health_url=f"http://127.0.0.1:{test_port}/health",
                telemetry_url=f"http://127.0.0.1:{test_port}/_deploypulse/telemetry",
                deep_health_url=f"http://127.0.0.1:{test_port}/_deploypulse/health/deep",
                fault_url=f"http://127.0.0.1:{test_port}/_deploypulse/faults",
                log_file=log_file,
                db_path=os.path.join(target_root, "demo.db"),
                pid=pid,
                auto_heal=True,
            )
            session.add(svc)

        # Baseline healthy probe
        monitoring_engine.run_single_cycle()
        client = app.test_client()

        # Inject 4 controlled faults sequentially and verify detection + auto-recovery
        for fault in ("latency_spike", "http_error_storm", "runtime_exception", "process_crash"):
            inj = client.post("/api/faults/inject", json={"service_slug": "attendance-e2e", "fault_type": fault})
            assert inj.status_code == 201
            time.sleep(0.4)
            monitoring_engine.run_single_cycle()
            time.sleep(0.4)
            monitoring_engine.run_single_cycle()

        with db_session() as session:
            slo = compute_slo_summary(session, service_slug="attendance-e2e")

        assert slo["fault_runs_total"] == 4
        assert slo["detection_recall_pct"] >= 95.0
        assert slo["recovery_success_pct"] >= 80.0
        assert slo["mttd_median_seconds"] < 30.0
        assert slo["mttr_median_seconds"] < 60.0
    finally:
        with db_session() as session:
            svc = session.query(ServiceTarget).filter(ServiceTarget.slug == "attendance-e2e").first()
            cur_pid = svc.pid if svc else pid
        supervisor.stop_service("attendance-e2e", pid=cur_pid, force=True)
        settings.ollama_enabled = old_ollama
        settings.target_auto_start = old_auto_start
