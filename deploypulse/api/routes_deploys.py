"""Deploy registration API."""
from __future__ import annotations

import subprocess

from flask import Blueprint, jsonify, request

from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.deploys import record_deploy
from deploypulse.engine.detector import monitoring_engine
from deploypulse.engine.self_healer import _extract_port, _verify_recovery
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import ServiceTarget

bp_deploys = Blueprint("deploys", __name__, url_prefix="/api/deploys")


@bp_deploys.post("")
def create_deploy():
    body = request.get_json(silent=True) or {}
    slug = body.get("service_slug", settings.target_service_slug)
    # Pause probing so a planned restart is not reported as an outage
    with monitoring_engine.cycle_lock, db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == slug).first()
        if not svc:
            return jsonify({"error": "Service not found"}), 404
        try:
            event = record_deploy(session, svc, str(body.get("sha") or "HEAD"))
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            return jsonify({"error": f"Could not read the commit: {exc}"}), 400
        if body.get("restart"):
            svc.pid = supervisor.restart_service(
                slug=svc.slug, root_dir=svc.root_dir, command=svc.command, pid=svc.pid,
                port=_extract_port(svc.health_url), log_file=svc.log_file,
            )
            _verify_recovery(svc, [])  # wait until it answers
        return jsonify({"deploy": event.to_dict()}), 201
