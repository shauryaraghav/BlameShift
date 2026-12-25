"""DeployPulse Flask application factory."""
from __future__ import annotations

import time
from flask import Flask, g, request
from flask_cors import CORS

from deploypulse.api.routes_dashboard import bp_dashboard
from deploypulse.api.routes_deploys import bp_deploys
from deploypulse.api.routes_faults import bp_faults
from deploypulse.api.routes_incidents import bp_incidents
from deploypulse.api.routes_logs import bp_logs
from deploypulse.api.routes_metrics import bp_metrics
from deploypulse.api.routes_remediation import bp_remediation
from deploypulse.api.routes_services import bp_services
from deploypulse.config import settings
from deploypulse.database import configure_database, init_db
from deploypulse.engine.detector import monitoring_engine
from deploypulse.engine.slo_tracker import api_latency_tracker
from deploypulse.metrics.prometheus_metrics import API_LATENCY_MS, API_REQUESTS_TOTAL


def create_app(database_url: str | None = None, start_monitors: bool | None = None) -> Flask:
    if database_url:
        configure_database(database_url)
    init_db()

    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.config["SECRET_KEY"] = settings.secret_key
    CORS(app)

    @app.before_request
    def _start_timer():
        g._dp_start = time.perf_counter()

    @app.after_request
    def _record_api_latency(response):
        start = getattr(g, "_dp_start", None)
        if start is not None:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            endpoint = request.endpoint or request.path
            if request.path.startswith("/api/"):
                api_latency_tracker.record(elapsed_ms)
            API_LATENCY_MS.labels(endpoint=endpoint).observe(elapsed_ms)
            API_REQUESTS_TOTAL.labels(
                method=request.method,
                endpoint=endpoint,
                status=str(response.status_code),
            ).inc()
            response.headers["X-DeployPulse-Latency-Ms"] = f"{elapsed_ms:.2f}"
        return response

    app.register_blueprint(bp_dashboard)
    app.register_blueprint(bp_services)
    app.register_blueprint(bp_metrics)
    app.register_blueprint(bp_logs)
    app.register_blueprint(bp_incidents)
    app.register_blueprint(bp_remediation)
    app.register_blueprint(bp_faults)
    app.register_blueprint(bp_deploys)

    should_start = settings.start_monitors if start_monitors is None else start_monitors
    if should_start:
        monitoring_engine.start()

    return app
