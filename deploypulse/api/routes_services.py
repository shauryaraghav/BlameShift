"""Service management and Developer Visibility APIs."""
from __future__ import annotations

import httpx
from flask import Blueprint, jsonify, request
from sqlalchemy import desc

from deploypulse.collectors.system_collector import collect_process_metrics
from deploypulse.database import db_session
from deploypulse.engine.code_context import inspect_target_codebase, read_code_snippet
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import Incident, LogEntry, MetricSample, ServiceTarget

bp_services = Blueprint("services", __name__, url_prefix="/api/services")


@bp_services.get("")
def list_services():
    with db_session() as session:
        services = session.query(ServiceTarget).order_by(ServiceTarget.id.asc()).all()
        out = []
        for svc in services:
            latest = (
                session.query(MetricSample)
                .filter(MetricSample.service_id == svc.id)
                .order_by(desc(MetricSample.timestamp))
                .first()
            )
            open_inc = (
                session.query(Incident)
                .filter(Incident.service_id == svc.id, Incident.status != "resolved")
                .count()
            )
            item = svc.to_dict()
            item["latest_metric"] = latest.to_dict() if latest else None
            item["open_incidents"] = open_inc
            out.append(item)
        return jsonify({"services": out})


@bp_services.post("")
def register_service():
    data = request.get_json(silent=True) or {}
    required = ["slug", "name", "root_dir", "command", "health_url"]
    missing = [k for k in required if not data.get(k)]
    if missing:
        return jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400

    with db_session() as session:
        existing = session.query(ServiceTarget).filter(ServiceTarget.slug == data["slug"]).first()
        if existing:
            return jsonify({"error": f"Service '{data['slug']}' already exists"}), 409
        svc = ServiceTarget(
            slug=data["slug"],
            name=data["name"],
            service_type=data.get("service_type", "python"),
            root_dir=data["root_dir"],
            command=data["command"],
            health_url=data["health_url"],
            telemetry_url=data.get("telemetry_url", ""),
            deep_health_url=data.get("deep_health_url", ""),
            fault_url=data.get("fault_url", ""),
            log_file=data.get("log_file", ""),
            db_path=data.get("db_path", ""),
            auto_heal=bool(data.get("auto_heal", True)),
        )
        session.add(svc)
        session.flush()
        return jsonify({"service": svc.to_dict()}), 201


@bp_services.post("/<slug>/start")
def start_service(slug: str):
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404
        pid = supervisor.start_service(svc.slug, svc.root_dir, svc.command, svc.log_file)
        svc.pid = pid
        svc.status = "starting"
        return jsonify({"status": "started", "pid": pid, "service": svc.to_dict()})


@bp_services.post("/<slug>/stop")
def stop_service(slug: str):
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404
        stopped = supervisor.stop_service(svc.slug, pid=svc.pid)
        svc.pid = None
        svc.status = "down"
        return jsonify({"status": "stopped" if stopped else "not_running", "service": svc.to_dict()})


@bp_services.post("/<slug>/restart")
def restart_service(slug: str):
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404
        pid = supervisor.restart_service(svc.slug, svc.root_dir, svc.command, pid=svc.pid, log_file=svc.log_file)
        svc.pid = pid
        svc.status = "starting"
        return jsonify({"status": "restarted", "pid": pid, "service": svc.to_dict()})


@bp_services.get("/<slug>/visibility")
def developer_visibility(slug: str):
    """Developer visibility: running components, code modules, recent failures, dependencies, execution status."""
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404

        proc_info = collect_process_metrics(svc.pid)
        codebase = inspect_target_codebase(svc.root_dir)

        live_telemetry = None
        deep_health = None
        if svc.telemetry_url:
            try:
                with httpx.Client(timeout=1.5) as client:
                    r = client.get(svc.telemetry_url)
                    if r.status_code == 200:
                        live_telemetry = r.json()
                    if svc.deep_health_url:
                        dr = client.get(svc.deep_health_url)
                        deep_health = dr.json()
            except Exception:
                pass

        recent_errors = (
            session.query(LogEntry)
            .filter(LogEntry.service_slug == svc.slug, LogEntry.level.in_(["ERROR", "CRITICAL"]))
            .order_by(desc(LogEntry.timestamp))
            .limit(10)
            .all()
        )
        failures_with_code = []
        for err in recent_errors:
            item = err.to_dict()
            if err.file_path:
                item["code_snippet"] = read_code_snippet(err.file_path, err.line_number, radius=5)
            failures_with_code.append(item)

        return jsonify({
            "service": svc.to_dict(),
            "process": proc_info,
            "codebase_summary": codebase["summary"],
            "modules": codebase["modules"][:30],
            "routes": codebase["routes"][:50],
            "dependencies": codebase["dependencies"],
            "live_telemetry": live_telemetry,
            "dependency_health": deep_health,
            "recent_code_failures": failures_with_code,
        })
