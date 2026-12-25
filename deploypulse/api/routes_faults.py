"""Controlled Fault Injection APIs to test detection, alerting, diagnostics, and recovery."""
from __future__ import annotations

import json
import httpx
from flask import Blueprint, jsonify, request
from sqlalchemy import desc

from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import FaultInjectionRun, ServiceTarget

bp_faults = Blueprint("faults", __name__, url_prefix="/api/faults")

AVAILABLE_FAULTS = [
    {
        "type": "process_crash",
        "label": "Process Crash (SIGKILL)",
        "description": "Terminates the target application process to verify process-down detection and automatic restart.",
        "risk": "low",
    },
    {
        "type": "latency_spike",
        "label": "API Latency Spike (550ms)",
        "description": "Injects real request delay on the target app to trigger p95 SLA breach detection and recovery.",
        "risk": "low",
    },
    {
        "type": "http_error_storm",
        "label": "HTTP 500 Error Storm",
        "description": "Triggers HTTP 500 responses on target requests to verify error-rate alerting and healing.",
        "risk": "low",
    },
    {
        "type": "runtime_exception",
        "label": "Unhandled Code Exception",
        "description": "Executes a real unhandled ZeroDivisionError in target service code to test traceback capture and AI code diagnostics.",
        "risk": "low",
    },
    {
        "type": "db_failure",
        "label": "Database Dependency Failure",
        "description": "Simulates a target DB outage in /_deploypulse/health/deep, queuing a risky approval-gated DB repair.",
        "risk": "high",
    },
    {
        "type": "memory_spike",
        "label": "Memory Leak Pressure (550MB)",
        "description": "Allocates an in-process buffer to cross the RSS threshold and test memory pressure detection.",
        "risk": "low",
    },
]


@bp_faults.get("")
def list_faults():
    with db_session() as session:
        runs = (
            session.query(FaultInjectionRun)
            .order_by(desc(FaultInjectionRun.injected_at))
            .limit(40)
            .all()
        )
        return jsonify({"available_faults": AVAILABLE_FAULTS, "runs": [r.to_dict() for r in runs]})


@bp_faults.post("/inject")
def inject_fault():
    body = request.get_json(silent=True) or {}
    slug = body.get("service_slug", settings.target_service_slug)
    fault_type = body.get("fault_type", "latency_spike")
    params = body.get("parameters") or {}

    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404

        if fault_type == "reset":
            if svc.fault_url:
                try:
                    with httpx.Client(timeout=3.0) as client:
                        client.post(svc.fault_url, json={"fault_type": "reset"})
                except Exception:
                    pass
            return jsonify({"status": "reset", "service": slug})

        outcome_note = ""
        if fault_type == "process_crash":
            stopped = supervisor.stop_service(svc.slug, pid=svc.pid, force=True)
            svc.pid = None
            outcome_note = f"Killed target process (stopped={stopped})"
        else:
            if not svc.fault_url:
                return jsonify({"error": "Target service does not expose a fault injection hook"}), 400
            try:
                with httpx.Client(timeout=4.0) as client:
                    resp = client.post(
                        svc.fault_url,
                        json={"fault_type": fault_type, "parameters": params},
                    )
                    outcome_note = f"Target fault hook returned HTTP {resp.status_code}: {resp.text[:200]}"
            except Exception as exc:
                return jsonify({"error": f"Failed to reach target fault hook: {exc}"}), 502

        run = FaultInjectionRun(
            service_slug=svc.slug,
            fault_type=fault_type,
            parameters_json=json.dumps(params),
            notes=outcome_note,
        )
        session.add(run)
        session.flush()
        return jsonify({"fault_run": run.to_dict()}), 201
