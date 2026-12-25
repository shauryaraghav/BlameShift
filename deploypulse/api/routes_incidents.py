"""Incident Management & AI Diagnostics APIs."""
from __future__ import annotations

from datetime import datetime, timezone
from flask import Blueprint, jsonify, request
from sqlalchemy import desc

from deploypulse.database import db_session
from deploypulse.engine.diagnostics import diagnose_incident
from deploypulse.models import Incident, LogEntry

bp_incidents = Blueprint("incidents", __name__, url_prefix="/api/incidents")


@bp_incidents.get("")
def list_incidents():
    status = request.args.get("status")
    severity = request.args.get("severity")
    limit = min(200, max(1, int(request.args.get("limit", 50))))

    with db_session() as session:
        q = session.query(Incident)
        if status and status != "all":
            q = q.filter(Incident.status == status)
        if severity and severity != "all":
            q = q.filter(Incident.severity == severity)
        rows = q.order_by(desc(Incident.detected_at)).limit(limit).all()
        return jsonify({"incidents": [r.to_dict() for r in rows]})


@bp_incidents.get("/<int:incident_id>")
def get_incident(incident_id: int):
    with db_session() as session:
        inc = session.query(Incident).filter(Incident.id == incident_id).first()
        if not inc:
            return jsonify({"error": "Incident not found"}), 404
        logs = (
            session.query(LogEntry)
            .filter(LogEntry.incident_id == inc.id)
            .order_by(desc(LogEntry.timestamp))
            .limit(20)
            .all()
        )
        data = inc.to_dict()
        data["correlated_logs"] = [l.to_dict() for l in logs]
        return jsonify({"incident": data})


@bp_incidents.post("/<int:incident_id>/diagnose")
def run_diagnosis(incident_id: int):
    body = request.get_json(silent=True) or {}
    use_llm = bool(body.get("use_llm", True))
    with db_session() as session:
        inc = session.query(Incident).filter(Incident.id == incident_id).first()
        if not inc:
            return jsonify({"error": "Incident not found"}), 404
        report = diagnose_incident(session, incident_id, use_llm=use_llm)
        return jsonify({"diagnosis": report.to_dict()})


@bp_incidents.post("/<int:incident_id>/resolve")
def resolve_incident(incident_id: int):
    with db_session() as session:
        inc = session.query(Incident).filter(Incident.id == incident_id).first()
        if not inc:
            return jsonify({"error": "Incident not found"}), 404
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        inc.status = "resolved"
        inc.resolved_at = now
        ref = inc.fault_injected_at or inc.detected_at
        inc.mttr_seconds = max(0.1, (now - ref).total_seconds())
        return jsonify({"incident": inc.to_dict()})
