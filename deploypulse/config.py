"""Central 12-factor configuration for DeployPulse."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List
from dotenv import load_dotenv

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(_BASE_DIR, ".env"))


def _as_bool(val: str | None, default: bool = False) -> bool:
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Config:
    base_dir: str = _BASE_DIR
    host: str = os.getenv("DEPLOYPULSE_HOST", "127.0.0.1")
    port: int = int(os.getenv("DEPLOYPULSE_PORT", "5050"))
    env: str = os.getenv("DEPLOYPULSE_ENV", "development")
    secret_key: str = os.getenv("SECRET_KEY", "deploypulse-local-dev-secret")

    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{os.path.join(_BASE_DIR, 'deploypulse.db')}")
    snapshots_dir: str = os.path.join(_BASE_DIR, "snapshots")
    logs_dir: str = os.path.join(_BASE_DIR, "logs")

    probe_interval_seconds: float = float(os.getenv("PROBE_INTERVAL_SECONDS", "2.0"))
    detection_interval_seconds: float = float(os.getenv("DETECTION_INTERVAL_SECONDS", "2.0"))
    metric_retention_hours: int = int(os.getenv("METRIC_RETENTION_HOURS", "24"))

    slo_uptime_target: float = float(os.getenv("SLO_UPTIME_TARGET", "99.5"))
    p95_latency_threshold_ms: float = float(os.getenv("P95_LATENCY_THRESHOLD_MS", "300.0"))
    error_rate_threshold_pct: float = float(os.getenv("ERROR_RATE_THRESHOLD_PCT", "10.0"))
    cpu_threshold_pct: float = float(os.getenv("CPU_THRESHOLD_PCT", "85.0"))
    memory_threshold_mb: float = float(os.getenv("MEMORY_THRESHOLD_MB", "512.0"))

    auto_heal_enabled: bool = _as_bool(os.getenv("AUTO_HEAL_ENABLED"), True)
    auto_approve_safe_actions: bool = _as_bool(os.getenv("AUTO_APPROVE_SAFE_ACTIONS"), True)
    risky_actions: List[str] = field(
        default_factory=lambda: [
            item.strip()
            for item in os.getenv(
                "RISKY_ACTIONS",
                "rollback_deploy,rollback_snapshot,db_vacuum_repair,kill_runaway_process",
            ).split(",")
            if item.strip()
        ]
    )
    max_auto_restarts_per_window: int = int(os.getenv("MAX_AUTO_RESTARTS_PER_WINDOW", "5"))

    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen2.5:1.5b")
    ollama_timeout_seconds: float = float(os.getenv("OLLAMA_TIMEOUT_SECONDS", "8.0"))
    ollama_enabled: bool = _as_bool(os.getenv("OLLAMA_ENABLED"), True)

    target_service_slug: str = os.getenv("TARGET_SERVICE_SLUG", "demo-app")
    target_service_name: str = os.getenv("TARGET_SERVICE_NAME", "Demo App")
    target_root_dir: str = os.getenv(
        "TARGET_ROOT_DIR",
        os.path.join(_BASE_DIR, "demo_app"),
    )
    target_command: str = os.getenv("TARGET_COMMAND", "python run.py --host 127.0.0.1 --port 8000")
    target_health_url: str = os.getenv("TARGET_HEALTH_URL", "http://127.0.0.1:8000/health")
    target_telemetry_url: str = os.getenv("TARGET_TELEMETRY_URL", "http://127.0.0.1:8000/_deploypulse/telemetry")
    target_deep_health_url: str = os.getenv("TARGET_DEEP_HEALTH_URL", "http://127.0.0.1:8000/_deploypulse/health/deep")
    target_fault_url: str = os.getenv("TARGET_FAULT_URL", "http://127.0.0.1:8000/_deploypulse/faults")
    target_log_file: str = os.getenv(
        "TARGET_LOG_FILE",
        os.path.join(_BASE_DIR, "demo_app", "logs", "demo.log"),
    )
    target_db_path: str = os.getenv(
        "TARGET_DB_PATH",
        os.path.join(_BASE_DIR, "demo_app", "demo.db"),
    )
    target_auto_start: bool = _as_bool(os.getenv("TARGET_AUTO_START"), True)
    start_monitors: bool = _as_bool(os.getenv("DEPLOYPULSE_START_MONITORS"), True)


settings = Config()
