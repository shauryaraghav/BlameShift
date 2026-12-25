"""Prometheus metrics registry and exposition helpers for DeployPulse."""
from __future__ import annotations

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST

REGISTRY = CollectorRegistry(auto_describe=True)

TARGET_UP = Gauge(
    "deploypulse_target_up",
    "Whether the monitored target service is healthy (1) or down/degraded (0)",
    ["service"],
    registry=REGISTRY,
)
TARGET_PROBE_LATENCY_MS = Gauge(
    "deploypulse_target_probe_latency_ms",
    "HTTP health probe latency in milliseconds",
    ["service"],
    registry=REGISTRY,
)
TARGET_P95_LATENCY_MS = Gauge(
    "deploypulse_target_p95_latency_ms",
    "Observed target application p95 request latency in milliseconds",
    ["service"],
    registry=REGISTRY,
)
TARGET_ERROR_RATE_PCT = Gauge(
    "deploypulse_target_error_rate_pct",
    "Observed target application 5xx/exception error rate percentage",
    ["service"],
    registry=REGISTRY,
)
TARGET_CPU_PCT = Gauge(
    "deploypulse_target_process_cpu_percent",
    "Target process CPU usage percentage",
    ["service"],
    registry=REGISTRY,
)
TARGET_MEMORY_MB = Gauge(
    "deploypulse_target_process_memory_mb",
    "Target process resident memory in MB",
    ["service"],
    registry=REGISTRY,
)
TARGET_DB_UP = Gauge(
    "deploypulse_target_db_up",
    "Whether the target service database is healthy (1) or failing (0)",
    ["service"],
    registry=REGISTRY,
)
HOST_CPU_PCT = Gauge(
    "deploypulse_host_cpu_percent",
    "Host CPU usage percentage",
    registry=REGISTRY,
)
HOST_MEMORY_PCT = Gauge(
    "deploypulse_host_memory_percent",
    "Host memory usage percentage",
    registry=REGISTRY,
)
HOST_DISK_PCT = Gauge(
    "deploypulse_host_disk_percent",
    "Host disk usage percentage",
    registry=REGISTRY,
)

INCIDENTS_OPEN = Gauge(
    "deploypulse_incidents_open",
    "Current number of open incidents",
    ["service", "severity"],
    registry=REGISTRY,
)
INCIDENTS_TOTAL = Counter(
    "deploypulse_incidents_total",
    "Total incidents detected",
    ["service", "category"],
    registry=REGISTRY,
)
RECOVERY_ATTEMPTS_TOTAL = Counter(
    "deploypulse_recovery_attempts_total",
    "Total remediation attempts",
    ["service", "action_type", "outcome"],
    registry=REGISTRY,
)
MTTD_SECONDS = Histogram(
    "deploypulse_mttd_seconds",
    "Mean time to detect incidents in seconds",
    buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120),
    registry=REGISTRY,
)
MTTR_SECONDS = Histogram(
    "deploypulse_mttr_seconds",
    "Mean time to recover from incidents in seconds",
    buckets=(1, 2, 5, 10, 20, 30, 45, 60, 120, 300),
    registry=REGISTRY,
)

API_REQUESTS_TOTAL = Counter(
    "deploypulse_api_requests_total",
    "Total requests served by DeployPulse API",
    ["method", "endpoint", "status"],
    registry=REGISTRY,
)
API_LATENCY_MS = Histogram(
    "deploypulse_api_latency_ms",
    "DeployPulse API request latency in milliseconds",
    ["endpoint"],
    buckets=(2, 5, 10, 25, 50, 100, 150, 200, 500, 1000),
    registry=REGISTRY,
)


def render_prometheus_metrics() -> tuple[bytes, str]:
    return generate_latest(REGISTRY), CONTENT_TYPE_LATEST
