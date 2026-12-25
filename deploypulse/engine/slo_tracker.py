"""SLO/SLA, MTTD, MTTR, Detection Recall, Recovery Rate, and API Latency tracker."""
from __future__ import annotations

import math
import threading
from collections import deque
from typing import Any, Deque, Dict, List
from sqlalchemy import desc
from sqlalchemy.orm import Session

from deploypulse.config import settings
from deploypulse.models import (
    FaultInjectionRun,
    Incident,
    MetricSample,
    RemediationAction,
    ServiceTarget,
)


class ApiLatencyTracker:
    """In-memory ring buffer tracking DeployPulse's own HTTP API response latencies."""

    def __init__(self, maxlen: int = 1000) -> None:
        self._lock = threading.Lock()
        self._samples_ms: Deque[float] = deque(maxlen=maxlen)

    def record(self, latency_ms: float) -> None:
        with self._lock:
            self._samples_ms.append(float(latency_ms))

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            vals = sorted(self._samples_ms)
        if not vals:
            return {"count": 0, "p50_ms": 0.0, "p95_ms": 0.0, "p99_ms": 0.0, "max_ms": 0.0, "slo_compliant": True}
        return {
            "count": len(vals),
            "p50_ms": round(_percentile(vals, 50), 2),
            "p95_ms": round(_percentile(vals, 95), 2),
            "p99_ms": round(_percentile(vals, 99), 2),
            "max_ms": round(vals[-1], 2),
            "slo_compliant": _percentile(vals, 95) < 200.0,
        }


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)


api_latency_tracker = ApiLatencyTracker()


def compute_slo_summary(session: Session, service_slug: str | None = None) -> Dict[str, Any]:
    svc_query = session.query(ServiceTarget)
    if service_slug:
        svc_query = svc_query.filter(ServiceTarget.slug == service_slug)
    services = svc_query.all()
    svc_ids = [s.id for s in services]

    samples_q = session.query(MetricSample)
    incidents_q = session.query(Incident)
    remed_q = session.query(RemediationAction)
    faults_q = session.query(FaultInjectionRun)

    if svc_ids:
        samples_q = samples_q.filter(MetricSample.service_id.in_(svc_ids))
        incidents_q = incidents_q.filter(Incident.service_id.in_(svc_ids))
        remed_q = remed_q.filter(RemediationAction.service_id.in_(svc_ids))
    if service_slug:
        faults_q = faults_q.filter(FaultInjectionRun.service_slug == service_slug)

    recent_samples = samples_q.order_by(desc(MetricSample.timestamp)).limit(1000).all()
    total_samples = len(recent_samples)
    up_samples = sum(1 for s in recent_samples if s.is_up and s.db_healthy)
    uptime_pct = round((up_samples / total_samples) * 100.0, 3) if total_samples else 100.0

    incidents = incidents_q.all()
    mttd_vals = sorted([i.mttd_seconds for i in incidents if i.mttd_seconds is not None])
    mttr_vals = sorted([i.mttr_seconds for i in incidents if i.mttr_seconds is not None])

    avg_mttd = round(sum(mttd_vals) / len(mttd_vals), 2) if mttd_vals else 0.0
    median_mttd = round(_percentile(mttd_vals, 50), 2) if mttd_vals else 0.0
    avg_mttr = round(sum(mttr_vals) / len(mttr_vals), 2) if mttr_vals else 0.0
    median_mttr = round(_percentile(mttr_vals, 50), 2) if mttr_vals else 0.0

    completed_remediations = [r for r in remed_q.all() if r.status in {"succeeded", "failed"}]
    succeeded_remediations = [r for r in completed_remediations if r.status == "succeeded"]
    recovery_success_pct = (
        round((len(succeeded_remediations) / len(completed_remediations)) * 100.0, 2)
        if completed_remediations
        else 100.0
    )

    fault_runs = faults_q.all()
    detected_faults = sum(1 for f in fault_runs if f.detected)
    detection_recall_pct = (
        round((detected_faults / len(fault_runs)) * 100.0, 2)
        if fault_runs
        else 100.0
    )

    slo_target = settings.slo_uptime_target
    allowed_downtime_pct = max(0.001, 100.0 - slo_target)
    consumed_pct = max(0.0, 100.0 - uptime_pct)
    error_budget_remaining_pct = round(max(0.0, 100.0 - (consumed_pct / allowed_downtime_pct) * 100.0), 2)

    api_perf = api_latency_tracker.snapshot()

    return {
        "uptime_pct": uptime_pct,
        "slo_target_pct": slo_target,
        "slo_met": uptime_pct >= slo_target,
        "error_budget_remaining_pct": error_budget_remaining_pct,
        "sample_count": total_samples,
        "incidents_total": len(incidents),
        "incidents_open": sum(1 for i in incidents if i.status != "resolved"),
        "incidents_resolved": sum(1 for i in incidents if i.status == "resolved"),
        "mttd_avg_seconds": avg_mttd,
        "mttd_median_seconds": median_mttd,
        "mttr_avg_seconds": avg_mttr,
        "mttr_median_seconds": median_mttr,
        "detection_recall_pct": detection_recall_pct,
        "fault_runs_total": len(fault_runs),
        "recovery_success_pct": recovery_success_pct,
        "remediations_completed": len(completed_remediations),
        "remediations_succeeded": len(succeeded_remediations),
        "monitoring_api_latency": api_perf,
        "targets_compliance": {
            "detection_recall_ge_95": detection_recall_pct >= 95.0,
            "api_p95_lt_200ms": api_perf["p95_ms"] < 200.0,
            "recovery_success_ge_80": recovery_success_pct >= 80.0,
            "median_detection_lt_30s": median_mttd < 30.0,
            "median_recovery_lt_60s": median_mttr < 60.0,
        },
    }
