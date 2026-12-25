"""Real-time Monitoring Loop, Anomaly Detector, and Incident Manager."""
from __future__ import annotations

import hashlib
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import desc

from deploypulse.collectors.app_prober import AppProber
from deploypulse.collectors.log_collector import LogTailer
from deploypulse.collectors.system_collector import collect_host_metrics, collect_process_metrics, find_pid_by_port
from deploypulse.config import settings
from deploypulse.database import db_session
from deploypulse.engine.diagnostics import diagnose_incident
from deploypulse.engine.self_healer import plan_and_maybe_execute_remediation
from deploypulse.engine.supervisor import supervisor
from deploypulse.metrics.prometheus_metrics import (
    HOST_CPU_PCT,
    HOST_DISK_PCT,
    HOST_MEMORY_PCT,
    INCIDENTS_OPEN,
    INCIDENTS_TOTAL,
    MTTD_SECONDS,
    TARGET_CPU_PCT,
    TARGET_DB_UP,
    TARGET_ERROR_RATE_PCT,
    TARGET_MEMORY_MB,
    TARGET_P95_LATENCY_MS,
    TARGET_PROBE_LATENCY_MS,
    TARGET_UP,
)
from deploypulse.models import (
    FaultInjectionRun,
    Incident,
    LogEntry,
    MetricSample,
    RollbackSnapshot,
    ServiceTarget,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class MonitoringEngine:
    """Runs periodic real-time probes, log collection, anomaly detection, and triggers healing."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._prober = AppProber(timeout_seconds=2.5)
        self._tailer = LogTailer()
        self._diag_in_flight: set[int] = set()
        self._lock = threading.Lock()
        self.cycle_lock = threading.RLock()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="DeployPulseMonitor", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def _run_loop(self) -> None:
        # Ensure primary target is registered and optionally started once at boot
        try:
            self.bootstrap_default_target()
        except Exception:
            pass

        while not self._stop_event.is_set():
            t0 = time.monotonic()
            try:
                self.run_single_cycle()
            except Exception:
                pass
            elapsed = time.monotonic() - t0
            sleep_for = max(0.3, settings.probe_interval_seconds - elapsed)
            self._stop_event.wait(timeout=sleep_for)

    def bootstrap_default_target(self) -> None:
        with db_session() as session:
            svc = session.query(ServiceTarget).filter(ServiceTarget.slug == settings.target_service_slug).first()
            if svc is None:
                svc = ServiceTarget(
                    slug=settings.target_service_slug,
                    name=settings.target_service_name,
                    service_type="fastapi",
                    root_dir=settings.target_root_dir,
                    command=settings.target_command,
                    health_url=settings.target_health_url,
                    telemetry_url=settings.target_telemetry_url,
                    deep_health_url=settings.target_deep_health_url,
                    fault_url=settings.target_fault_url,
                    log_file=settings.target_log_file,
                    db_path=settings.target_db_path,
                    auto_heal=True,
                )
                session.add(svc)
                session.flush()

            if settings.target_auto_start:
                port = _extract_port(svc.health_url)
                pid = supervisor.ensure_started(
                    slug=svc.slug,
                    root_dir=svc.root_dir,
                    command=svc.command,
                    port=port,
                    log_file=svc.log_file,
                )
                svc.pid = pid

            # Create initial baseline snapshot if none exists
            has_snap = session.query(RollbackSnapshot).filter(RollbackSnapshot.service_slug == svc.slug).first()
            if not has_snap:
                snap_meta = supervisor.create_snapshot(svc.slug, svc.db_path, svc.root_dir, label="baseline-healthy")
                if snap_meta:
                    session.add(RollbackSnapshot(**snap_meta))

    def run_single_cycle(self) -> List[Dict[str, Any]]:
        """Execute one full collection + detection pass across all registered services."""
        with self.cycle_lock:
            results: List[Dict[str, Any]] = []
            host = collect_host_metrics(settings.base_dir)
            HOST_CPU_PCT.set(host["host_cpu_pct"])
            HOST_MEMORY_PCT.set(host["host_memory_pct"])
            HOST_DISK_PCT.set(host["host_disk_pct"])

            with db_session() as session:
                services = session.query(ServiceTarget).all()
                for svc in services:
                    res = self._process_service(session, svc, host)
                    results.append(res)
                self._prune_old_metrics(session)
            return results

    def _process_service(self, session, svc: ServiceTarget, host: Dict[str, Any]) -> Dict[str, Any]:
        port = _extract_port(svc.health_url)
        probe = self._prober.probe_service(
            health_url=svc.health_url,
            telemetry_url=svc.telemetry_url,
            deep_health_url=svc.deep_health_url,
        )

        # Refresh PID if process is listening on port
        proc_metrics = collect_process_metrics(svc.pid)
        if not proc_metrics["alive"] and probe["is_up"]:
            discovered = find_pid_by_port(port)
            if discovered:
                svc.pid = discovered
                proc_metrics = collect_process_metrics(discovered)

        tel = probe.get("telemetry") or {}
        req_count = int(tel.get("total_requests", 0))
        err_count = int(tel.get("error_count", 0))
        recent_err_rate = float(tel.get("recent_error_rate_pct", tel.get("error_rate_pct", 0.0)))
        p95_ms = float(tel.get("p95_latency_ms", probe["probe_latency_ms"]))
        recent_unhandled = int(tel.get("recent_exception_count", 0))

        # Collect logs from file & telemetry
        file_logs = self._tailer.read_new_file_logs(svc.log_file, svc.slug)
        tel_logs = self._tailer.extract_new_telemetry_logs(svc.slug, tel)
        new_logs = file_logs + tel_logs
        inserted_logs: List[LogEntry] = []
        for item in new_logs:
            entry = LogEntry(**item)
            session.add(entry)
            inserted_logs.append(entry)
        if inserted_logs:
            session.flush()

        # Persist metric sample
        sample = MetricSample(
            service_id=svc.id,
            is_up=probe["is_up"],
            http_status=probe["http_status"],
            probe_latency_ms=probe["probe_latency_ms"],
            p95_latency_ms=p95_ms,
            error_rate_pct=recent_err_rate,
            request_count=req_count,
            error_count=err_count,
            process_cpu_pct=proc_metrics["process_cpu_pct"],
            process_memory_mb=proc_metrics["process_memory_mb"],
            host_cpu_pct=host["host_cpu_pct"],
            host_memory_pct=host["host_memory_pct"],
            host_disk_pct=host["host_disk_pct"],
            net_bytes_sent=host["net_bytes_sent"],
            net_bytes_recv=host["net_bytes_recv"],
            thread_count=proc_metrics["thread_count"],
            db_healthy=probe["db_healthy"],
            db_latency_ms=probe["db_latency_ms"],
        )
        session.add(sample)
        svc.last_probe_at = _utcnow()

        # Update Prometheus gauges
        TARGET_UP.labels(service=svc.slug).set(1.0 if probe["is_up"] else 0.0)
        TARGET_PROBE_LATENCY_MS.labels(service=svc.slug).set(probe["probe_latency_ms"])
        TARGET_P95_LATENCY_MS.labels(service=svc.slug).set(p95_ms)
        TARGET_ERROR_RATE_PCT.labels(service=svc.slug).set(recent_err_rate)
        TARGET_CPU_PCT.labels(service=svc.slug).set(proc_metrics["process_cpu_pct"])
        TARGET_MEMORY_MB.labels(service=svc.slug).set(proc_metrics["process_memory_mb"])
        TARGET_DB_UP.labels(service=svc.slug).set(1.0 if probe["db_healthy"] else 0.0)

        # Anomaly Detection
        anomalies = self._detect_anomalies(svc, probe, proc_metrics, sample, inserted_logs, recent_unhandled)

        if not probe["is_up"]:
            svc.status = "down"
        elif anomalies:
            svc.status = "degraded"
        else:
            svc.status = "healthy"

        created_or_updated_incidents: List[Incident] = []
        for anom in anomalies:
            inc = self._record_incident(session, svc, anom, inserted_logs)
            created_or_updated_incidents.append(inc)

        # Reconcile any active FaultInjectionRun that just got detected or recovered
        self._reconcile_fault_runs(session, svc, probe, anomalies)

        # Update open incidents gauge
        for sev in ("critical", "high", "medium", "low"):
            cnt = (
                session.query(Incident)
                .filter(Incident.service_id == svc.id, Incident.severity == sev, Incident.status != "resolved")
                .count()
            )
            INCIDENTS_OPEN.labels(service=svc.slug, severity=sev).set(cnt)

        session.flush()

        # Trigger AI diagnostics & self-healing for newly opened incidents
        for inc in created_or_updated_incidents:
            if inc.status == "open":
                self._handle_incident_pipeline(session, svc, inc)

        return {
            "service": svc.slug,
            "status": svc.status,
            "anomalies": [a["category"] for a in anomalies],
        }

    def _detect_anomalies(
        self,
        svc: ServiceTarget,
        probe: Dict[str, Any],
        proc_metrics: Dict[str, Any],
        sample: MetricSample,
        new_logs: List[LogEntry],
        recent_unhandled: int,
    ) -> List[Dict[str, Any]]:
        anomalies: List[Dict[str, Any]] = []

        if not probe["is_up"]:
            anomalies.append({
                "category": "process_down",
                "severity": "critical",
                "title": f"{svc.name} unavailable (HTTP {probe['http_status'] or 'ERR'})",
                "component": svc.health_url,
                "summary": probe.get("error") or f"Health probe failed with HTTP {probe['http_status']}",
            })
            return anomalies

        if not probe["db_healthy"]:
            deep_err = (probe.get("deep_health") or {}).get("database", {}).get("error", "Database probe failed")
            anomalies.append({
                "category": "db_failure",
                "severity": "critical",
                "title": f"Database health check failed on {svc.name}",
                "component": "database",
                "summary": str(deep_err),
            })

        if probe["probe_latency_ms"] > settings.p95_latency_threshold_ms or sample.p95_latency_ms > settings.p95_latency_threshold_ms:
            anomalies.append({
                "category": "latency_breach",
                "severity": "high",
                "title": f"Latency SLA breach ({max(probe['probe_latency_ms'], sample.p95_latency_ms):.1f}ms)",
                "component": "api",
                "summary": f"Probe={probe['probe_latency_ms']:.1f}ms, p95={sample.p95_latency_ms:.1f}ms > {settings.p95_latency_threshold_ms}ms",
            })

        if sample.error_rate_pct >= settings.error_rate_threshold_pct:
            anomalies.append({
                "category": "http_error",
                "severity": "high",
                "title": f"High HTTP error rate ({sample.error_rate_pct:.1f}%)",
                "component": "api",
                "summary": f"Error rate {sample.error_rate_pct:.1f}% exceeded threshold {settings.error_rate_threshold_pct}%",
            })

        err_logs = [l for l in new_logs if l.level in {"ERROR", "CRITICAL"} and (l.traceback or l.source == "exception_hook")]
        if err_logs or recent_unhandled > 0:
            top = err_logs[-1] if err_logs else None
            anomalies.append({
                "category": "runtime_exception",
                "severity": "high",
                "title": f"Unhandled runtime exception in {top.route or 'application'}" if top else "Unhandled runtime exception detected",
                "component": (top.file_path or top.route or "app") if top else "app",
                "summary": top.message[:260] if top else "Runtime exception recorded by telemetry hook",
            })

        if proc_metrics["process_memory_mb"] > settings.memory_threshold_mb:
            anomalies.append({
                "category": "memory_spike",
                "severity": "medium",
                "title": f"Memory pressure ({proc_metrics['process_memory_mb']:.1f} MB RSS)",
                "component": "process",
                "summary": f"RSS memory {proc_metrics['process_memory_mb']:.1f}MB > {settings.memory_threshold_mb}MB",
            })

        if proc_metrics["process_cpu_pct"] > settings.cpu_threshold_pct:
            anomalies.append({
                "category": "cpu_saturation",
                "severity": "medium",
                "title": f"High CPU usage ({proc_metrics['process_cpu_pct']:.1f}%)",
                "component": "process",
                "summary": f"Process CPU {proc_metrics['process_cpu_pct']:.1f}% > {settings.cpu_threshold_pct}%",
            })

        return anomalies

    def _record_incident(
        self,
        session,
        svc: ServiceTarget,
        anom: Dict[str, Any],
        new_logs: List[LogEntry],
    ) -> Incident:
        fp = hashlib.sha256(f"{svc.slug}:{anom['category']}".encode("utf-8")).hexdigest()[:16]
        existing = (
            session.query(Incident)
            .filter(
                Incident.service_id == svc.id,
                Incident.fingerprint == fp,
                Incident.status != "resolved",
            )
            .first()
        )
        if existing:
            existing.occurrence_count += 1
            existing.summary = anom["summary"]
            for log in new_logs:
                if log.level in {"ERROR", "CRITICAL"} and not log.incident_id:
                    log.incident_id = existing.id
            return existing

        now = _utcnow()
        # Check if a recent FaultInjectionRun matches so we measure true MTTD
        recent_fault = (
            session.query(FaultInjectionRun)
            .filter(
                FaultInjectionRun.service_slug == svc.slug,
                FaultInjectionRun.detected.is_(False),
                FaultInjectionRun.injected_at >= now - timedelta(minutes=2),
            )
            .order_by(desc(FaultInjectionRun.injected_at))
            .first()
        )
        fault_ts = recent_fault.injected_at if recent_fault else (now - timedelta(seconds=settings.probe_interval_seconds))
        mttd = max(0.1, (now - fault_ts).total_seconds())

        inc = Incident(
            service_id=svc.id,
            fingerprint=fp,
            title=anom["title"],
            category=anom["category"],
            severity=anom["severity"],
            status="open",
            affected_component=anom["component"],
            summary=anom["summary"],
            detected_at=now,
            fault_injected_at=fault_ts,
            mttd_seconds=mttd,
        )
        session.add(inc)
        session.flush()

        INCIDENTS_TOTAL.labels(service=svc.slug, category=anom["category"]).inc()
        MTTD_SECONDS.observe(mttd)

        for log in new_logs:
            if log.level in {"ERROR", "CRITICAL"} and not log.incident_id:
                log.incident_id = inc.id

        if recent_fault:
            recent_fault.detected = True
            recent_fault.detected_incident_id = inc.id
            recent_fault.detection_seconds = mttd

        return inc

    def _handle_incident_pipeline(self, session, svc: ServiceTarget, inc: Incident) -> None:
        # Fast heuristic diagnosis immediately, optional Ollama refinement if needed
        report = diagnose_incident(session, inc.id, use_llm=settings.ollama_enabled)
        plan_and_maybe_execute_remediation(session, inc, svc, recommended_action=report.recommended_action)

    def _reconcile_fault_runs(self, session, svc: ServiceTarget, probe: Dict[str, Any], anomalies: List[Dict[str, Any]]) -> None:
        open_faults = (
            session.query(FaultInjectionRun)
            .filter(FaultInjectionRun.service_slug == svc.slug, FaultInjectionRun.recovered.is_(False))
            .all()
        )
        now = _utcnow()
        for fr in open_faults:
            if fr.detected_incident_id:
                inc = session.query(Incident).filter(Incident.id == fr.detected_incident_id).first()
                if inc and inc.status == "resolved":
                    fr.recovered = True
                    fr.recovery_seconds = inc.mttr_seconds or (now - fr.injected_at).total_seconds()
            elif not anomalies and probe["is_up"] and probe["db_healthy"] and fr.detected:
                fr.recovered = True
                fr.recovery_seconds = (now - fr.injected_at).total_seconds()

    def _prune_old_metrics(self, session) -> None:
        cutoff = _utcnow() - timedelta(hours=settings.metric_retention_hours)
        session.query(MetricSample).filter(MetricSample.timestamp < cutoff).delete(synchronize_session=False)


def _extract_port(url: str) -> int:
    try:
        after_scheme = url.split("://", 1)[1]
        host_port = after_scheme.split("/", 1)[0]
        if ":" in host_port:
            return int(host_port.split(":")[1])
    except Exception:
        pass
    return 8000


monitoring_engine = MonitoringEngine()
