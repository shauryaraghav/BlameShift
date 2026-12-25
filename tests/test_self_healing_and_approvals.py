"""Tests for policy-controlled self-healing, risky-action approval gates, and snapshot rollback."""
from __future__ import annotations

from deploypulse.database import db_session
from deploypulse.engine.self_healer import plan_and_maybe_execute_remediation, reject_remediation
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import Incident, RollbackSnapshot, ServiceTarget


def test_risky_action_requires_operator_approval(client, seeded_service, tmp_path):
    with db_session() as session:
        svc = session.query(ServiceTarget).filter(ServiceTarget.slug == "attendance-system").one()
        inc = Incident(
            service_id=svc.id,
            fingerprint="fp-db-fail",
            title="Database failure detected",
            category="db_failure",
            severity="critical",
            status="open",
            affected_component="database",
            summary="SQLite lock",
            mttd_seconds=1.5,
        )
        session.add(inc)
        session.flush()

        act = plan_and_maybe_execute_remediation(session, inc, svc)
        assert act is not None
        assert act.action_type == "db_vacuum_repair"
        assert act.risk_level == "high"
        assert act.requires_approval is True
        assert act.status == "pending_approval"
        assert inc.status == "awaiting_approval"
        act_id = act.id

    # Rejecting must keep it unexecuted
    resp = client.post(f"/api/remediations/{act_id}/reject", json={"actor": "qa-lead", "reason": "Inspect first"})
    assert resp.status_code == 200
    assert resp.get_json()["remediation"]["status"] == "rejected"


def test_snapshot_and_rollback_approval_workflow(client, seeded_service):
    snap_resp = client.post("/api/snapshots", json={"service_slug": "attendance-system", "label": "pre-test"})
    assert snap_resp.status_code == 201
    snap_id = snap_resp.get_json()["snapshot"]["id"]

    rb_resp = client.post(f"/api/snapshots/{snap_id}/rollback", json={"require_approval": True})
    assert rb_resp.status_code == 200
    rem = rb_resp.get_json()["remediation"]
    assert rem["action_type"] == "rollback_snapshot"
    assert rem["status"] == "pending_approval"

    with db_session() as session:
        rems = session.query(RollbackSnapshot).all()
        assert len(rems) >= 1
