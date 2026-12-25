"""Deploy tracking: record commits, blame incidents on them, revert them."""
from __future__ import annotations

import json
import os
import subprocess
from datetime import timedelta
from typing import Optional

from sqlalchemy import desc

from deploypulse.models import DeployEvent, DeploySuspect, LogEntry, utcnow

WINDOW = timedelta(minutes=30)
THRESHOLD = 0.4


def git(root: str, *args: str) -> str:
    cmd = ["git", "-C", root, "-c", "user.name=DeployPulse", "-c", "user.email=deploypulse@localhost", *args]
    return subprocess.run(cmd, check=True, capture_output=True, text=True, timeout=30).stdout.strip()


def require_own_repo(root: str) -> None:
    """Refuse to touch a parent repository: the target must be its own repo root."""
    if os.path.realpath(git(root, "rev-parse", "--show-toplevel")) != os.path.realpath(root):
        raise ValueError("target root_dir is not the top of its own git repository")


def record_deploy(session, service, ref: str = "HEAD") -> DeployEvent:
    require_own_repo(service.root_dir)
    sha = git(service.root_dir, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
    message = git(service.root_dir, "log", "-1", "--format=%s", sha)
    files = git(service.root_dir, "diff-tree", "--no-commit-id", "--name-only", "-r", "--root", sha).splitlines()
    event = DeployEvent(service_slug=service.slug, sha=sha, message=message[:256], files_json=json.dumps(files))
    session.add(event)
    session.flush()
    return event


def find_suspect(session, service, incident) -> Optional[DeploySuspect]:
    """Score = 0.5 * recency + 0.5 if a traceback file is in the commit."""
    latest = (
        session.query(DeployEvent)
        .filter(DeployEvent.service_slug == service.slug)
        .order_by(desc(DeployEvent.id))
        .first()
    )
    # db_failure is a data problem, so reverting code is not proposed for it
    if not latest or latest.rolled_back or incident.category == "db_failure":
        return None
    age = utcnow() - latest.deployed_at
    if age > WINDOW:
        return None
    changed = {os.path.realpath(os.path.join(service.root_dir, f)) for f in json.loads(latest.files_json)}
    rows = session.query(LogEntry.file_path).filter(LogEntry.incident_id == incident.id, LogEntry.file_path.isnot(None))
    file_hit = any(os.path.realpath(path) in changed for (path,) in rows)
    score = 0.5 * max(0.0, 1 - age / WINDOW) + (0.5 if file_hit else 0.0)
    if score < THRESHOLD:
        return None
    suspect = DeploySuspect(incident_id=incident.id, deploy_id=latest.id, score=round(score, 2))
    session.add(suspect)
    session.flush()
    return suspect


def revert_deploy(service, event: DeployEvent) -> str:
    """git revert keeps history. A dirty tree or conflict aborts without changes."""
    require_own_repo(service.root_dir)
    if git(service.root_dir, "status", "--porcelain", "--untracked-files=no"):
        raise RuntimeError("target has uncommitted changes; not reverting")
    try:
        git(service.root_dir, "revert", "--no-edit", event.sha)
    except subprocess.CalledProcessError:
        git(service.root_dir, "revert", "--abort")
        raise
    event.rolled_back = True
    return git(service.root_dir, "rev-parse", "--short", "HEAD")
