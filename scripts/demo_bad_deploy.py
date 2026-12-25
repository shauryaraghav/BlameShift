"""Commit a bug, watch DeployPulse blame it, approve the revert."""
import os
import shutil
import sys
import tempfile

import httpx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from deploypulse import create_app
from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.deploys import git
from deploypulse.engine.detector import MonitoringEngine
from deploypulse.engine.supervisor import supervisor
from deploypulse.models import RemediationAction, ServiceTarget

PORT = 8013
URL = f"http://127.0.0.1:{PORT}"


def run() -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        root = os.path.join(tmp, "app")
        os.makedirs(root)
        source = os.path.join(root, "run.py")
        shutil.copy(os.path.join(settings.base_dir, "demo_app", "run.py"), source)
        with open(os.path.join(root, ".gitignore"), "w") as fh:
            fh.write("*.db\n__pycache__/\n")
        git(root, "init", "-q")
        git(root, "add", ".")
        git(root, "commit", "-qm", "working version")

        settings.ollama_enabled = False
        settings.snapshots_dir = os.path.join(tmp, "snapshots")
        client = create_app(f"sqlite:///{tmp}/dp.db", start_monitors=False).test_client()
        with db_session() as session:
            session.add(ServiceTarget(
                slug="bad-deploy", name="Bad deploy demo", root_dir=root,
                command=f"python run.py --port {PORT}", health_url=f"{URL}/health",
                telemetry_url=f"{URL}/_deploypulse/telemetry",
                deep_health_url=f"{URL}/_deploypulse/health/deep",
                log_file=os.path.join(tmp, "app.log"),
            ))
        try:
            def deploy():
                res = client.post("/api/deploys", json={"service_slug": "bad-deploy", "restart": True})
                assert res.status_code == 201, res.get_json()
                return res.get_json()["deploy"]

            deploy()
            code = open(source).read().replace("attended / total * 100", "attended / (total - total) * 100")
            open(source, "w").write(code)
            git(root, "commit", "-qam", "refactor attendance ratio")
            bad = deploy()
            before = httpx.get(f"{URL}/students/1/attendance", timeout=5).status_code
            MonitoringEngine().run_single_cycle()

            with db_session() as session:
                pending = session.query(RemediationAction).filter_by(action_type="rollback_deploy").all()
                ids = [a.id for a in pending]
                reasons = [a.reason for a in pending]
            assert ids, "no rollback proposed"
            assert bad["sha"][:7] in reasons[0]
            results = [client.post(f"/api/remediations/{i}/approve", json={}).get_json()["remediation"] for i in ids]
            after = httpx.get(f"{URL}/students/1/attendance", timeout=5).status_code
            return {"before": before, "after": after, "reason": reasons[0], "statuses": [r["status"] for r in results]}
        finally:
            with db_session() as session:
                pid = session.query(ServiceTarget).filter_by(slug="bad-deploy").one().pid
            supervisor.stop_service("bad-deploy", pid=pid, force=True)


if __name__ == "__main__":
    print(run())
