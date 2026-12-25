"""Centralized logging search and push telemetry ingestion APIs."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import desc

from deploypulse.collectors.log_collector import compute_fingerprint, extract_traceback_location
from deploypulse.database import db_session
from deploypulse.models import LogEntry

bp_logs = Blueprint("logs", __name__, url_prefix="/api")


@bp_logs.get("/logs")
def query_logs():
    service = request.args.get("service")
    level = request.args.get("level")
    q = request.args.get("q", "").strip()
    incident_id = request.args.get("incident_id", type=int)
    limit = min(300, max(1, int(request.args.get("limit", 100))))

    with db_session() as session:
        query = session.query(LogEntry)
        if service:
            query = query.filter(LogEntry.service_slug == service)
        if level and level.upper() != "ALL":
            query = query.filter(LogEntry.level == level.upper())
        if incident_id:
            query = query.filter(LogEntry.incident_id == incident_id)
        if q:
            query = query.filter(LogEntry.message.ilike(f"%{q}%"))
        rows = query.order_by(desc(LogEntry.timestamp)).limit(limit).all()
        return jsonify({"logs": [r.to_dict() for r in rows], "count": len(rows)})


@bp_logs.post("/telemetry/ingest")
def ingest_telemetry():
    payload = request.get_json(silent=True) or {}
    slug = payload.get("service_slug", "external")
    level = str(payload.get("level", "INFO")).upper()
    message = str(payload.get("message", "")).strip()
    if not message:
        return jsonify({"error": "message is required"}), 400
    tb = payload.get("traceback")
    fpath = payload.get("file_path")
    lineno = payload.get("line_number")
    if tb and not fpath:
        fpath, lineno = extract_traceback_location(tb)

    with db_session() as session:
        entry = LogEntry(
            service_slug=slug,
            level=level,
            source=payload.get("source", "push"),
            message=message,
            traceback=tb,
            file_path=fpath,
            line_number=lineno,
            route=payload.get("route"),
            fingerprint=compute_fingerprint(slug, level, message, fpath),
        )
        session.add(entry)
        session.flush()
        return jsonify({"log": entry.to_dict()}), 201
