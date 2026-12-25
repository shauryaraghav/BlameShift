"""Self-healing remediation approvals, policy inspection, and rollback snapshots."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import desc

from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.self_healer import approve_remediation, execute_remediation, reject_remediation
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import Incident, RemediationAction, RollbackSnapshot, ServiceTarget

bp_remediation = Blueprint("remediation", __name__, url_prefix="/api")


@bp_remediation.get("/remediations")
def list_remediations():
    status = request.args.get("status")
    limit = min(200, max(1, int(request.args.get("limit", 50))))
    with db_session() as session:
        q = session.query(RemediationAction)
        if status:
            q = q.filter(RemediationAction.status == status)
        rows = q.order_by(desc(RemediationAction.created_at)).limit(limit).all()
        return jsonify({
            "remediations": [r.to_dict() for r in rows],
            "policy": {
                "auto_heal_enabled": settings.auto_heal_enabled,
                "auto_approve_safe_actions": settings.auto_approve_safe_actions,
                "risky_actions": settings.risky_actions,
                "max_auto_restarts_per_window": settings.max_auto_restarts_per_window,
            },
        })


@bp_remediation.post("/remediations/<int:action_id>/approve")
def approve_action(action_id: int):
    body = request.get_json(silent=True) or {}
    actor = body.get("actor", "operator")
    with db_session() as session:
        act = session.query(RemediationAction).filter(RemediationAction.id == action_id).first()
        if not act:
            return jsonify({"error": "Remediation action not found"}), 404
        updated = approve_remediation(session, action_id, actor=actor)
        return jsonify({"remediation": updated.to_dict()})


@bp_remediation.post("/remediations/<int:action_id>/reject")
def reject_action(action_id: int):
    body = request.get_json(silent=True) or {}
    actor = body.get("actor", "operator")
    reason = body.get("reason", "Rejected by operator")
    with db_session() as session:
        act = session.query(RemediationAction).filter(RemediationAction.id == action_id).first()
        if not act:
            return jsonify({"error": "Remediation action not found"}), 404
        updated = reject_remediation(session, action_id, actor=actor, reason=reason)
        return jsonify({"remediation": updated.to_dict()})


@bp_remediation.get("/snapshots")
def list_snapshots():
    slug = request.args.get("service", settings.target_service_slug)
    with db_session() as session:
        snaps = (
            session.query(RollbackSnapshot)
            .filter(RollbackSnapshot.service_slug == slug)
            .order_by(desc(RollbackSnapshot.created_at))
            .limit(25)
            .all()
        )
        return jsonify({"snapshots": [s.to_dict() for s in snaps]})


@bp_remediation.post("/snapshots")
def create_snapshot():
    body = request.get_json(silent=True) or {}
    slug = body.get("service_slug", settings.target_service_slug)
    label = body.get("label", "manual-verified")
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404
        meta = supervisor.create_snapshot(svc.slug, svc.db_path, svc.root_dir, label=label)
        if not meta:
            return jsonify({"error": "Could not snapshot target DB/config"}), 400
        snap = RollbackSnapshot(**meta)
        session.add(snap)
        session.flush()
        return jsonify({"snapshot": snap.to_dict()}), 201


@bp_remediation.post("/snapshots/<int:snapshot_id>/rollback")
def trigger_rollback(snapshot_id: int):
    body = request.get_json(silent=True) or {}
    require_approval = bool(body.get("require_approval", True))
    with db_session() as session:
        snap = session.query(RollbackSnapshot).filter(RollbackSnapshot.id == snapshot_id).first()
        if not snap:
            return jsonify({"error": "Snapshot not found"}), 404
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == snap.service_slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404

        inc = Incident(
            service_id=svc.id,
            fingerprint=f"manual-rollback-{snapshot_id}",
            title=f"Operator rollback to snapshot '{snap.label}'",
            category="rollback_request",
            severity="high",
            status="awaiting_approval" if require_approval else "healing",
            affected_component="database/config",
            summary=f"Requested restore of snapshot #{snapshot_id}",
            mttd_seconds=0.1,
        )
        session.add(inc)
        session.flush()

        act = RemediationAction(
            incident_id=inc.id,
            service_id=svc.id,
            action_type="rollback_snapshot",
            risk_level="high",
            requires_approval=require_approval,
            status="pending_approval" if require_approval else "approved",
            reason=f"Rollback to snapshot {snap.label}",
        )
        session.add(act)
        session.flush()

        if not require_approval:
            execute_remediation(session, act.id)
        return jsonify({"remediation": act.to_dict(), "incident": inc.to_dict()})
