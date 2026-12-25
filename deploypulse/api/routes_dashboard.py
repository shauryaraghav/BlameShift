"""Dashboard UI, Kubernetes liveness/readiness probes, and Prometheus /metrics."""
from __future__ import annotations

from flask import Blueprint, Response, jsonify, render_template

from deploypulse.database import check_database_health
from deploypulse.metrics.prometheus_metrics import render_prometheus_metrics

bp_dashboard = Blueprint("dashboard", __name__)


@bp_dashboard.get("/")
def index():
    return render_template("index.html")


@bp_dashboard.get("/healthz")
def healthz():
    return jsonify({"status": "alive", "service": "deploypulse"}), 200


@bp_dashboard.get("/readyz")
def readyz():
    db = check_database_health()
    code = 200 if db["status"] == "ok" else 503
    return jsonify({"status": "ready" if code == 200 else "not_ready", "database": db}), code


@bp_dashboard.get("/metrics")
def prometheus_metrics():
    payload, content_type = render_prometheus_metrics()
    return Response(payload, mimetype=content_type)
