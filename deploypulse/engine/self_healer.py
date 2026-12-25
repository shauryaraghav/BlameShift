"""Policy-controlled Self-Healing Engine with approval gates and recovery verification."""
from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
import httpx
from sqlalchemy import desc
from sqlalchemy.orm import Session

from deploypulse.collectors.app_prober import AppProber
from deploypulse.config import settings
from deploypulse.engine.deploys import find_suspect, revert_deploy
from deploypulse.engine.supervisor import supervisor
from deploypulse.metrics.prometheus_metrics import MTTR_SECONDS, RECOVERY_ATTEMPTS_TOTAL
from deploypulse.models import DeployEvent, DeploySuspect, Incident, LogEntry, RemediationAction, RollbackSnapshot, ServiceTarget


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def is_risky_action(action_type: str) -> bool:
    return action_type in set(settings.risky_actions)


def select_action_for_incident(incident: Incident, diagnosis_action: Optional[str] = None) -> tuple[str, str]:
    if incident.category == "process_down":
        return "restart_service", "low"
    if incident.category == "db_failure":
        return "db_vacuum_repair", "high"
    if diagnosis_action in {"rollback_snapshot", "db_vacuum_repair", "kill_runaway_process"}:
        return diagnosis_action, "high"
    if incident.category in {"latency_breach", "memory_spike", "http_error", "runtime_exception"}:
        return "clear_transient_faults", "low"
    return (diagnosis_action or "restart_service"), ("high" if is_risky_action(diagnosis_action or "") else "low")


def plan_and_maybe_execute_remediation(
    session: Session,
    incident: Incident,
    service: ServiceTarget,
    recommended_action: Optional[str] = None,
) -> Optional[RemediationAction]:
    # Avoid duplicate active remediation for the same incident
    active = (
        session.query(RemediationAction)
        .filter(
            RemediationAction.incident_id == incident.id,
            RemediationAction.status.in_(["pending_approval", "approved", "executing", "succeeded"]),
        )
        .first()
    )
    if active:
        return active

    action_type, risk_level = select_action_for_incident(incident, recommended_action)
    requires_approval = is_risky_action(action_type) or not settings.auto_approve_safe_actions
    reason = f"Auto-planned remediation for {incident.category} ({incident.severity})"

    suspect = find_suspect(session, service, incident)
    if suspect:
        deploy = session.get(DeployEvent, suspect.deploy_id)
        action_type, risk_level, requires_approval = "rollback_deploy", "high", True
        reason = f"Commit {deploy.sha[:7]} '{deploy.message}' is the likely cause (score {suspect.score})"

    # Enforce restart rate limit guardrail
    if action_type == "restart_service":
        cutoff = _utcnow() - timedelta(minutes=10)
        recent_restarts = (
            session.query(RemediationAction)
            .filter(
                RemediationAction.service_id == service.id,
                RemediationAction.action_type == "restart_service",
                RemediationAction.created_at >= cutoff,
            )
            .count()
        )
        if recent_restarts >= settings.max_auto_restarts_per_window:
            action_type = "rollback_snapshot"
            risk_level = "high"
            requires_approval = True

    failed_before = (
        session.query(RemediationAction)
        .filter(RemediationAction.incident_id == incident.id, RemediationAction.status.in_(["failed", "rejected"]))
        .order_by(desc(RemediationAction.id))
        .first()
    )
    if failed_before:
        incident.status = "awaiting_approval" if failed_before.status == "failed" else incident.status
        session.flush()
        return failed_before

    action = RemediationAction(
        incident_id=incident.id,
        service_id=service.id,
        action_type=action_type,
        risk_level=risk_level,
        requires_approval=requires_approval,
        status="pending_approval" if requires_approval else "approved",
        reason=reason,
        approved_by=None if requires_approval else "policy-engine",
    )
    session.add(action)
    session.flush()

    if requires_approval:
        incident.status = "awaiting_approval"
        session.flush()
        return action

    if settings.auto_heal_enabled and service.auto_heal:
        execute_remediation(session, action.id)
    return action


def approve_remediation(session: Session, action_id: int, actor: str = "operator") -> RemediationAction:
    action = session.query(RemediationAction).filter(RemediationAction.id == action_id).one()
    if action.status not in {"pending_approval", "failed"}:
        return action
    action.status = "approved"
    action.approved_by = actor
    session.flush()
    return execute_remediation(session, action.id)


def reject_remediation(session: Session, action_id: int, actor: str = "operator", reason: str = "Rejected by operator") -> RemediationAction:
    action = session.query(RemediationAction).filter(RemediationAction.id == action_id).one()
    action.status = "rejected"
    action.approved_by = actor
    action.execution_log = (action.execution_log + f"\nRejected by {actor}: {reason}").strip()
    action.completed_at = _utcnow()
    session.flush()
    return action


def execute_remediation(session: Session, action_id: int) -> RemediationAction:
    action = session.query(RemediationAction).filter(RemediationAction.id == action_id).one()
    incident = session.query(Incident).filter(Incident.id == action.incident_id).one()
    service = session.query(ServiceTarget).filter(ServiceTarget.id == action.service_id).one()

    action.status = "executing"
    action.executed_at = _utcnow()
    incident.status = "healing"
    session.flush()

    logs: list[str] = []
    exec_ok = False
    try:
        if action.action_type == "restart_service":
            port = _extract_port(service.health_url)
            new_pid = supervisor.restart_service(
                slug=service.slug,
                root_dir=service.root_dir,
                command=service.command,
                pid=service.pid,
                port=port,
                log_file=service.log_file,
            )
            service.pid = new_pid
            logs.append(f"Restarted service '{service.slug}' with PID={new_pid}")
            exec_ok = bool(new_pid)

        elif action.action_type == "kill_runaway_process":
            port = _extract_port(service.health_url)
            new_pid = supervisor.restart_service(
                slug=service.slug,
                root_dir=service.root_dir,
                command=service.command,
                pid=service.pid,
                port=port,
                log_file=service.log_file,
                force=True,
            )
            service.pid = new_pid
            logs.append(f"Force-killed runaway process and respawned PID={new_pid}")
            exec_ok = bool(new_pid)

        elif action.action_type == "clear_transient_faults":
            cleared = False
            if service.fault_url:
                try:
                    with httpx.Client(timeout=3.0) as client:
                        resp = client.post(service.fault_url, json={"fault_type": "reset"})
                        cleared = resp.status_code == 200
                        logs.append(f"Sent fault/state reset to {service.fault_url} -> HTTP {resp.status_code}")
                except Exception as exc:
                    logs.append(f"Fault reset endpoint failed ({exc}); falling back to service restart")
            if not cleared:
                port = _extract_port(service.health_url)
                new_pid = supervisor.restart_service(
                    slug=service.slug,
                    root_dir=service.root_dir,
                    command=service.command,
                    pid=service.pid,
                    port=port,
                    log_file=service.log_file,
                )
                service.pid = new_pid
                logs.append(f"Recycled worker process PID={new_pid}")
                cleared = bool(new_pid)
            exec_ok = cleared

        elif action.action_type == "db_vacuum_repair":
            if service.fault_url:
                try:
                    with httpx.Client(timeout=3.0) as client:
                        client.post(service.fault_url, json={"fault_type": "reset", "target": "db_error"})
                        logs.append("Cleared DB fault flag via target control hook")
                except Exception:
                    pass
            if service.db_path and os.path.isfile(service.db_path):
                conn = sqlite3.connect(service.db_path, timeout=5.0)
                try:
                    check = [row[0] for row in conn.execute("PRAGMA quick_check;").fetchall()]
                    if check == ["ok"]:
                        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchall()
                        conn.execute("VACUUM;")
                        logs.append(f"quick_check ok; checkpointed and vacuumed {service.db_path}")
                        exec_ok = True
                    else:
                        logs.append(f"quick_check found corruption, restore a snapshot: {check[:3]}")
                        exec_ok = False
                finally:
                    conn.close()
            else:
                logs.append("Target DB path not configured or missing")
                exec_ok = False

        elif action.action_type == "rollback_deploy":
            suspect = session.query(DeploySuspect).filter(DeploySuspect.incident_id == incident.id).one()
            deploy = session.get(DeployEvent, suspect.deploy_id)
            if not deploy.rolled_back:
                logs.append(f"Reverted {deploy.sha[:7]}; HEAD is now {revert_deploy(service, deploy)}")
            service.pid = supervisor.restart_service(
                slug=service.slug, root_dir=service.root_dir, command=service.command,
                pid=service.pid, port=_extract_port(service.health_url), log_file=service.log_file,
            )
            exec_ok = bool(service.pid)

        elif action.action_type == "rollback_snapshot":
            snap = (
                session.query(RollbackSnapshot)
                .filter(RollbackSnapshot.service_slug == service.slug)
                .order_by(desc(RollbackSnapshot.created_at))
                .first()
            )
            if not snap:
                logs.append("No rollback snapshot available")
                exec_ok = False
            else:
                supervisor.stop_service(service.slug, pid=service.pid)
                restored = supervisor.restore_snapshot(snap.snapshot_path, service.db_path, service.root_dir)
                new_pid = supervisor.start_service(service.slug, service.root_dir, service.command, service.log_file)
                service.pid = new_pid
                logs.append(f"Restored snapshot '{snap.label}' (ok={restored}) and started PID={new_pid}")
                exec_ok = restored and bool(new_pid)

        else:
            logs.append(f"Unsupported action_type: {action.action_type}")
            exec_ok = False

        failing_route = (
            session.query(LogEntry.route)
            .filter(LogEntry.incident_id == incident.id, LogEntry.route.isnot(None))
            .order_by(desc(LogEntry.id))
            .limit(1)
            .scalar()
        )
        verified = _verify_recovery(service, logs, failing_route) if exec_ok else False
        action.verification_status = "verified" if verified else "failed"
        action.status = "succeeded" if (exec_ok and verified) else "failed"
        action.completed_at = _utcnow()

        RECOVERY_ATTEMPTS_TOTAL.labels(
            service=service.slug,
            action_type=action.action_type,
            outcome=action.status,
        ).inc()

        if action.status == "succeeded":
            service.status = "healthy"
            incident.status = "resolved"
            incident.resolved_at = _utcnow()
            ref_start = incident.fault_injected_at or incident.detected_at
            incident.mttr_seconds = max(0.1, (incident.resolved_at - ref_start).total_seconds())
            MTTR_SECONDS.observe(incident.mttr_seconds)
            logs.append(f"Recovery verified. Incident #{incident.id} resolved in {incident.mttr_seconds:.2f}s.")
        else:
            incident.status = "open"
            logs.append(f"Recovery verification failed for Incident #{incident.id}.")
    except Exception as exc:
        action.status = "failed"
        action.verification_status = "error"
        action.completed_at = _utcnow()
        incident.status = "open"
        logs.append(f"Remediation raised exception: {exc}")

    action.execution_log = "\n".join(logs)
    session.flush()
    return action


def _replay_ok(service: ServiceTarget, route: Optional[str]) -> bool:
    """Re-request (GET only) the route that failed, so an unfixed bug shows itself."""
    if not route or not route.startswith("/") or "{" in route:
        return True
    try:
        url = httpx.URL(service.health_url).copy_with(path=route)
        return httpx.get(url, timeout=3.0).status_code < 500
    except Exception:
        return False


def _verify_recovery(
    service: ServiceTarget, logs: list[str], failing_route: Optional[str] = None, max_wait_s: float = 12.0
) -> bool:
    prober = AppProber(timeout_seconds=2.0)
    deadline = time.monotonic() + max_wait_s
    while time.monotonic() < deadline:
        probe = prober.probe_service(health_url=service.health_url)
        if probe["is_up"]:
            # Replay first, so the telemetry read below includes its result
            if not _replay_ok(service, failing_route):
                logs.append(f"Route {failing_route} still fails after remediation")
                return False
            probe = prober.probe_service(
                health_url=service.health_url,
                telemetry_url=service.telemetry_url,
                deep_health_url=service.deep_health_url,
            )
        if probe["is_up"] and probe["db_healthy"]:
            tel = probe.get("telemetry") or {}
            p95 = float(tel.get("p95_latency_ms", probe["probe_latency_ms"]))
            err_rate = float(tel.get("recent_error_rate_pct", tel.get("error_rate_pct", 0.0)))
            clean = err_rate < settings.error_rate_threshold_pct and not int(tel.get("recent_exception_count", 0))
            if clean and probe["probe_latency_ms"] <= settings.p95_latency_threshold_ms and p95 <= settings.p95_latency_threshold_ms * 1.5:
                logs.append(
                    f"Health verification passed: HTTP {probe['http_status']} in {probe['probe_latency_ms']}ms, db_healthy=True"
                )
                return True
        time.sleep(0.8)
    logs.append("Health verification timed out without clean healthy check")
    return False


def _extract_port(url: str) -> int:
    try:
        after_scheme = url.split("://", 1)[1]
        host_port = after_scheme.split("/", 1)[0]
        if ":" in host_port:
            return int(host_port.split(":")[1])
    except Exception:
        pass
    return 8000
