"""Tests for anomaly detection and AI/code-context diagnostics."""
from __future__ import annotations

import os
from deploypulse.database import db_session
from deploypulse.engine.detector import MonitoringEngine
from deploypulse.engine.diagnostics import diagnose_incident
from deploypulse.models import Incident, LogEntry, MetricSample, ServiceTarget


def test_anomaly_detection_and_code_context_diagnosis(app, seeded_service):
    engine = MonitoringEngine()
    target_file = os.path.join(seeded_service["root_dir"], "run.py")

    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == "attendance-system").one()
        sample = MetricSample(
            service_id=svc.id,
            is_up=True,
            http_status=200,
            probe_latency_ms=640.0,
            p95_latency_ms=640.0,
            error_rate_pct=25.0,
            db_healthy=True,
        )
        session.add(sample)
        log = LogEntry(
            service_slug=svc.slug,
            level="ERROR",
            source="exception_hook",
            message="ZeroDivisionError: division by zero on GET /student/attendance",
            file_path=target_file,
            line_number=111,
            route="/student/attendance",
        )
        session.add(log)
        session.flush()

        probe = {"is_up": True, "http_status": 200, "probe_latency_ms": 640.0, "db_healthy": True, "deep_health": {}}
        proc = {"alive": True, "process_cpu_pct": 12.0, "process_memory_mb": 95.0}
        anomalies = engine._detect_anomalies(svc, probe, proc, sample, [log], recent_unhandled=1)
        cats = {a["category"] for a in anomalies}
        assert {"latency_breach", "http_error", "runtime_exception"}.issubset(cats)

        inc = Incident(
            service_id=svc.id,
            fingerprint="fp-runtime-test",
            title="Unhandled ZeroDivisionError",
            category="runtime_exception",
            severity="high",
            status="open",
            affected_component="/student/attendance",
            summary="division by zero",
            mttd_seconds=2.0,
        )
        session.add(inc)
        session.flush()

        report = diagnose_incident(session, inc.id, use_llm=False)
        assert report.engine == "heuristic"
        assert "ZeroDivisionError" in report.root_cause
        assert len(report.to_dict()["code_snippets"]) >= 1
