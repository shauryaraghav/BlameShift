"""Regression tests for false recoveries."""
from deploypulse.database import db_session
from deploypulse.engine import self_healer
from deploypulse.models import Incident, RemediationAction, ServiceTarget


def test_failed_fix_is_not_retried_automatically(client, seeded_service, monkeypatch):
    monkeypatch.setattr(self_healer, "_verify_recovery", lambda *a, **k: False)
    with db_session() as session:
        svc = session.query(ServiceTarget).one()
        svc.fault_url = ""
        monkeypatch.setattr(self_healer.supervisor, "restart_service", lambda **k: 123)
        inc = Incident(service_id=svc.id, fingerprint="x", title="bug", category="runtime_exception",
                       severity="high", status="open", affected_component="app", summary="bug")
        session.add(inc)
        session.flush()
        self_healer.plan_and_maybe_execute_remediation(session, inc, svc)
        self_healer.plan_and_maybe_execute_remediation(session, inc, svc)
        assert session.query(RemediationAction).count() == 1
        assert inc.status == "awaiting_approval"


def test_replay_rejects_route_that_still_fails(monkeypatch):
    class Resp:
        status_code = 500
    monkeypatch.setattr(self_healer.httpx, "get", lambda *a, **k: Resp())
    svc = ServiceTarget(health_url="http://127.0.0.1:8000/health")
    assert self_healer._replay_ok(svc, "/broken") is False
