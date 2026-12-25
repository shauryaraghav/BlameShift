"""Local process supervisor and rollback snapshot manager."""
from __future__ import annotations

import hashlib
import os
import shlex
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from typing import Dict, Optional
import psutil

from deploypulse.collectors.system_collector import find_pid_by_port
from deploypulse.config import settings


class ProcessSupervisor:
    """Manages local target processes, log capture, restarts, and snapshots."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._processes: Dict[str, subprocess.Popen] = {}

    def ensure_started(self, slug: str, root_dir: str, command: str, port: int = 8000, log_file: str = "") -> Optional[int]:
        with self._lock:
            proc = self._processes.get(slug)
            if proc and proc.poll() is None:
                return proc.pid

            existing_pid = find_pid_by_port(port)
            if existing_pid:
                return existing_pid

            return self._spawn_locked(slug, root_dir, command, log_file)

    def start_service(self, slug: str, root_dir: str, command: str, log_file: str = "") -> Optional[int]:
        with self._lock:
            return self._spawn_locked(slug, root_dir, command, log_file)

    def stop_service(self, slug: str, pid: Optional[int] = None, force: bool = False) -> bool:
        with self._lock:
            proc = self._processes.pop(slug, None)
            target_pid = proc.pid if proc and proc.poll() is None else pid
            if not target_pid:
                return False
            return self._terminate_pid(target_pid, force=force)

    def restart_service(self, slug: str, root_dir: str, command: str, pid: Optional[int] = None, port: int = 8000, log_file: str = "", force: bool = False) -> Optional[int]:
        with self._lock:
            proc = self._processes.pop(slug, None)
            target_pid = proc.pid if proc and proc.poll() is None else (pid or find_pid_by_port(port))
            if target_pid:
                self._terminate_pid(target_pid, force=force)
                time.sleep(0.6)
            return self._spawn_locked(slug, root_dir, command, log_file)

    def _spawn_locked(self, slug: str, root_dir: str, command: str, log_file: str = "") -> Optional[int]:
        if not os.path.isdir(root_dir):
            raise FileNotFoundError(f"Target directory not found: {root_dir}")

        args = shlex.split(command, posix=(os.name != "nt"))
        if args and args[0] in {"python", "python3"}:
            args[0] = sys.executable

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env.setdefault("DEPLOYPULSE_FAULT_INJECTION", "1")

        stdout_target = subprocess.DEVNULL
        stderr_target = subprocess.STDOUT
        log_fh = None
        if log_file:
            os.makedirs(os.path.dirname(log_file), exist_ok=True)
            log_fh = open(log_file, "a", encoding="utf-8", buffering=1)
            stdout_target = log_fh

        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP

        proc = subprocess.Popen(
            args,
            cwd=root_dir,
            env=env,
            stdout=stdout_target,
            stderr=stderr_target,
            creationflags=creationflags,
        )
        self._processes[slug] = proc
        if log_fh is not None:
            # Close parent file descriptor after child inherits handle on Windows/POSIX
            log_fh.close()
        return proc.pid

    def _terminate_pid(self, pid: int, force: bool = False) -> bool:
        try:
            parent = psutil.Process(pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            return False

        children = parent.children(recursive=True)
        targets = children + [parent]
        for p in targets:
            try:
                if force:
                    p.kill()
                else:
                    p.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass

        _gone, alive = psutil.wait_procs(targets, timeout=3.0)
        for p in alive:
            try:
                p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return True

    def create_snapshot(self, slug: str, db_path: str, root_dir: str, label: str = "healthy-auto") -> Optional[dict]:
        if not db_path or not os.path.isfile(db_path):
            return None
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        snap_dir = os.path.join(settings.snapshots_dir, slug, ts)
        os.makedirs(snap_dir, exist_ok=True)

        dest_db = os.path.join(snap_dir, os.path.basename(db_path))
        shutil.copy2(db_path, dest_db)

        env_file = os.path.join(root_dir, ".env")
        if os.path.isfile(env_file):
            shutil.copy2(env_file, os.path.join(snap_dir, ".env"))

        checksum = _sha256_file(dest_db)
        return {
            "service_slug": slug,
            "label": label,
            "snapshot_path": snap_dir,
            "db_checksum": checksum,
        }

    def restore_snapshot(self, snapshot_path: str, db_path: str, root_dir: str) -> bool:
        if not snapshot_path or not os.path.isdir(snapshot_path):
            return False
        restored = False
        snap_db = os.path.join(snapshot_path, os.path.basename(db_path))
        if db_path and os.path.isfile(snap_db):
            shutil.copy2(snap_db, db_path)
            restored = True
        snap_env = os.path.join(snapshot_path, ".env")
        if os.path.isfile(snap_env):
            shutil.copy2(snap_env, os.path.join(root_dir, ".env"))
            restored = True
        return restored


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(65536):
            h.update(chunk)
    return h.hexdigest()


supervisor = ProcessSupervisor()
