"""Metrics, historical time-series, SLOs, and on-demand probe APIs."""
from __future__ import annotations

from flask import Blueprint, jsonify, request
from sqlalchemy import desc

from deploypulse.collectors.system_collector import collect_host_metrics
from deploypulse.config import settings
from deploypulse.database import check_database_health, db_session
from deploypulse.engine.detector import monitoring_engine
from deploypulse.engine.slo_tracker import compute_slo_summary
from deploypulse.models import DeployEvent, MetricSample, ServiceTarget

bp_metrics = Blueprint("metrics_api", __name__, url_prefix="/api")


@bp_metrics.get("/metrics")
def current_metrics():
    host = collect_host_metrics(settings.base_dir)
    db_health = check_database_health()
    with db_session() as session:
        services = session.query(ServiceTarget).all()
        service_metrics = {}
        for svc in services:
            latest = (
                session.query(MetricSample)
                .filter(MetricSample.service_id == svc.id)
                .order_by(desc(MetricSample.timestamp))
                .first()
            )
            service_metrics[svc.slug] = latest.to_dict() if latest else None
    return jsonify({
        "host": host,
        "deploypulse_db": db_health,
        "services": service_metrics,
    })


@bp_metrics.get("/metrics/history")
def metrics_history():
    slug = request.args.get("service", settings.target_service_slug)
    limit = min(300, max(10, int(request.args.get("limit", 60))))
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"service": slug, "samples": []})
        rows = (
            session.query(MetricSample)
            .filter(MetricSample.service_id == svc.id)
            .order_by(desc(MetricSample.timestamp))
            .limit(limit)
            .all()
        )
        rows.reverse()
        deploys = session.query(DeployEvent).filter(DeployEvent.service_slug == slug)
        if rows:
            deploys = deploys.filter(DeployEvent.deployed_at >= rows[0].timestamp)
        return jsonify({
            "service": slug,
            "samples": [r.to_dict() for r in rows],
            "deploys": [d.to_dict() for d in deploys.all()],
        })


@bp_metrics.get("/slo")
def slo_summary():
    slug = request.args.get("service")
    with db_session() as session:
        return jsonify(compute_slo_summary(session, service_slug=slug))


@bp_metrics.post("/probe-now")
def probe_now():
    results = monitoring_engine.run_single_cycle()
    return jsonify({"status": "ok", "results": results})
