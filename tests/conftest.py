"""Pytest fixtures for isolated DeployPulse test runs."""
from __future__ import annotations

import os
import sqlite3
import pytest

from deploypulse import create_app
from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.models import ServiceTarget


@pytest.fixture()
def app(tmp_path):
    db_file = tmp_path / "test_deploypulse.db"
    db_url = f"sqlite:///{db_file}"
    old_ollama = settings.ollama_enabled
    settings.ollama_enabled = False  # Keep unit tests deterministic and fast
    settings.snapshots_dir = str(tmp_path / "snapshots")
    flask_app = create_app(database_url=db_url, start_monitors=False)
    flask_app.config["TESTING"] = True
    yield flask_app
    settings.ollama_enabled = old_ollama


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def seeded_service(app):
    path = os.path.join(settings.base_dir, "demo_app", "demo.db")
    sqlite3.connect(path).close()
    with db_session() as session:
        svc = ServiceTarget(
            slug="attendance-system",
            name="Attendance Management System",
            service_type="fastapi",
            root_dir=os.path.join(settings.base_dir, "demo_app"),
            command="python run.py --host 127.0.0.1 --port 8000",
            health_url="http://127.0.0.1:8000/health",
            telemetry_url="http://127.0.0.1:8000/_deploypulse/telemetry",
            deep_health_url="http://127.0.0.1:8000/_deploypulse/health/deep",
            fault_url="http://127.0.0.1:8000/_deploypulse/faults",
            log_file=os.path.join(settings.base_dir, "demo_app", "logs", "demo.log"),
            db_path=os.path.join(settings.base_dir, "demo_app", "demo.db"),
            status="healthy",
            auto_heal=True,
        )
        session.add(svc)
        session.flush()
        return svc.to_dict()
