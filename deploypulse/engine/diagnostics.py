"""AI Diagnostics Engine: analyzes logs, metrics, exceptions, and code context."""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional
import httpx
from sqlalchemy import desc
from sqlalchemy.orm import Session

from deploypulse.config import settings
from deploypulse.engine.code_context import read_code_snippet, resolve_route_file
from deploypulse.models import DiagnosisReport, Incident, LogEntry, MetricSample, ServiceTarget


_ACTION_BY_CATEGORY = {
    "process_down": "restart_service",
    "http_error": "clear_transient_faults",
    "latency_breach": "clear_transient_faults",
    "memory_spike": "clear_transient_faults",
    "runtime_exception": "clear_transient_faults",
    "db_failure": "db_vacuum_repair",
}


def diagnose_incident(session: Session, incident_id: int, use_llm: bool = True) -> DiagnosisReport:
    incident = session.query(Incident).filter(Incident.id == incident_id).one()
    service = session.query(ServiceTarget).filter(ServiceTarget.id == incident.service_id).one()

    recent_logs = (
        session.query(LogEntry)
        .filter(LogEntry.service_slug == service.slug)
        .order_by(desc(LogEntry.timestamp))
        .limit(15)
        .all()
    )
    recent_metrics = (
        session.query(MetricSample)
        .filter(MetricSample.service_id == service.id)
        .order_by(desc(MetricSample.timestamp))
        .limit(8)
        .all()
    )

    code_snippets, affected_files = _gather_code_context(service, incident, recent_logs)
    evidence = _build_evidence(incident, recent_logs, recent_metrics)

    t0 = time.perf_counter()
    llm_result: Optional[Dict[str, Any]] = None
    if use_llm and settings.ollama_enabled:
        llm_result = _query_ollama(service, incident, recent_logs, recent_metrics, code_snippets)

    heuristic = _heuristic_diagnosis(service, incident, recent_logs, recent_metrics, affected_files)
    duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if llm_result:
        report = DiagnosisReport(
            incident_id=incident.id,
            engine="ollama",
            model_name=llm_result.get("model", settings.ollama_model),
            root_cause=str(llm_result.get("root_cause") or heuristic["root_cause"]),
            explanation=str(llm_result.get("explanation") or heuristic["explanation"]),
            recommended_fix=str(llm_result.get("recommended_fix") or heuristic["recommended_fix"]),
            recommended_action=str(llm_result.get("recommended_action") or heuristic["recommended_action"]),
            affected_files_json=json.dumps(affected_files),
            code_snippets_json=json.dumps(code_snippets),
            evidence_json=json.dumps(evidence),
            confidence=float(llm_result.get("confidence", 0.88)),
            duration_ms=duration_ms,
        )
    else:
        report = DiagnosisReport(
            incident_id=incident.id,
            engine="heuristic",
            model_name="deploypulse-ast-analyzer-v1",
            root_cause=heuristic["root_cause"],
            explanation=heuristic["explanation"],
            recommended_fix=heuristic["recommended_fix"],
            recommended_action=heuristic["recommended_action"],
            affected_files_json=json.dumps(affected_files),
            code_snippets_json=json.dumps(code_snippets),
            evidence_json=json.dumps(evidence),
            confidence=heuristic["confidence"],
            duration_ms=duration_ms,
        )

    session.add(report)
    session.flush()
    return report


def _gather_code_context(
    service: ServiceTarget,
    incident: Incident,
    logs: List[LogEntry],
) -> tuple[List[Dict[str, Any]], List[str]]:
    snippets: List[Dict[str, Any]] = []
    files: List[str] = []
    seen_files = set()

    for log in logs:
        if log.file_path and log.file_path not in seen_files:
            seen_files.add(log.file_path)
            files.append(log.file_path)
            snip = read_code_snippet(log.file_path, log.line_number)
            if snip:
                snippets.append(snip)
        if log.route and service.root_dir:
            route_match = resolve_route_file(service.root_dir, log.route)
            if route_match:
                fpath = os.path.join(service.root_dir, route_match["file"])
                if fpath not in seen_files:
                    seen_files.add(fpath)
                    files.append(route_match["file"])
                    snip = read_code_snippet(fpath, route_match["line"])
                    if snip:
                        snippets.append(snip)
        if len(snippets) >= 3:
            break

    if not snippets and service.root_dir and incident.affected_component:
        route_match = resolve_route_file(service.root_dir, incident.affected_component)
        if route_match:
            files.append(route_match["file"])
            snip = read_code_snippet(os.path.join(service.root_dir, route_match["file"]), route_match["line"])
            if snip:
                snippets.append(snip)

    return snippets, files


def _build_evidence(
    incident: Incident,
    logs: List[LogEntry],
    metrics: List[MetricSample],
) -> List[str]:
    evidence: List[str] = [f"Incident category={incident.category}, severity={incident.severity}"]
    if metrics:
        latest = metrics[0]
        evidence.append(
            f"Latest metric: up={latest.is_up}, http={latest.http_status}, probe={latest.probe_latency_ms:.1f}ms, "
            f"p95={latest.p95_latency_ms:.1f}ms, err_rate={latest.error_rate_pct:.1f}%, "
            f"mem={latest.process_memory_mb:.1f}MB, db_ok={latest.db_healthy}"
        )
    for log in logs[:4]:
        if log.level in {"ERROR", "CRITICAL", "WARNING"}:
            loc = f" ({log.file_path}:{log.line_number})" if log.file_path else ""
            evidence.append(f"[{log.level}] {log.message[:180]}{loc}")
    return evidence


def _heuristic_diagnosis(
    service: ServiceTarget,
    incident: Incident,
    logs: List[LogEntry],
    metrics: List[MetricSample],
    affected_files: List[str],
) -> Dict[str, Any]:
    cat = incident.category
    latest = metrics[0] if metrics else None
    err_log = next((l for l in logs if l.level in {"ERROR", "CRITICAL"}), None)

    if cat == "process_down":
        return {
            "root_cause": f"Target process for '{service.name}' terminated or stopped listening on {service.health_url}.",
            "explanation": (
                f"Active health probing failed with connection error and OS process check confirmed PID {service.pid or 'unknown'} "
                f"is no longer running. {('Last error log: ' + err_log.message[:160]) if err_log else ''}"
            ).strip(),
            "recommended_fix": "Restart the service via ProcessSupervisor and verify /health and /_deploypulse/health/deep return 200 OK.",
            "recommended_action": "restart_service",
            "confidence": 0.96,
        }

    if cat == "db_failure":
        return {
            "root_cause": "Application database connectivity or integrity check failed.",
            "explanation": (
                f"Deep dependency health probe reported database failure (db_healthy=False). "
                f"Observed in {service.db_path or 'target database'}."
            ),
            "recommended_fix": "Clear transient DB fault / run WAL checkpoint repair, or restore last verified database snapshot if corruption persists.",
            "recommended_action": "db_vacuum_repair",
            "confidence": 0.93,
        }

    if cat == "latency_breach":
        p95 = latest.p95_latency_ms if latest else 0.0
        probe = latest.probe_latency_ms if latest else 0.0
        return {
            "root_cause": f"API latency SLA breach detected (probe={probe:.1f}ms, p95={p95:.1f}ms > {settings.p95_latency_threshold_ms}ms).",
            "explanation": (
                "Request handler latency exceeded the configured SLO threshold due to blocking work, contention, or injected slow-path fault."
            ),
            "recommended_fix": "Clear active latency fault / recycle workers and inspect slow route handlers in code context.",
            "recommended_action": "clear_transient_faults",
            "confidence": 0.91,
        }

    if cat == "memory_spike":
        mem = latest.process_memory_mb if latest else 0.0
        return {
            "root_cause": f"Abnormal memory growth detected ({mem:.1f} MB RSS > {settings.memory_threshold_mb} MB limit).",
            "explanation": "Process resident memory spiked sharply, indicating retained buffers or an in-memory leak.",
            "recommended_fix": "Release retained diagnostic buffers / restart worker process to reclaim memory.",
            "recommended_action": "clear_transient_faults",
            "confidence": 0.90,
        }

    if cat == "runtime_exception":
        loc = f"{err_log.file_path}:{err_log.line_number}" if err_log and err_log.file_path else (affected_files[0] if affected_files else "application router")
        msg = err_log.message[:200] if err_log else incident.summary
        return {
            "root_cause": f"Unhandled runtime exception in {loc}: {msg}",
            "explanation": (
                f"Telemetry exception hook captured an unhandled traceback originating in {loc}. "
                "Inspect the highlighted lines in the Code Context panel to patch the offending guard/calculation."
            ),
            "recommended_fix": f"Add input/error guard around {loc} and clear transient error state.",
            "recommended_action": "clear_transient_faults",
            "confidence": 0.94,
        }

    return {
        "root_cause": f"Elevated HTTP 5xx error rate detected on {service.name} ({latest.error_rate_pct:.1f}% errors)." if latest else incident.title,
        "explanation": f"Service returned failing HTTP responses. {err_log.message[:180] if err_log else ''}".strip(),
        "recommended_fix": "Reset transient error state or restart service if errors persist.",
        "recommended_action": _ACTION_BY_CATEGORY.get(cat, "restart_service"),
        "confidence": 0.87,
    }


def _query_ollama(
    service: ServiceTarget,
    incident: Incident,
    logs: List[LogEntry],
    metrics: List[MetricSample],
    code_snippets: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    log_lines = [
        f"[{l.level}] {l.message[:220]} (file={l.file_path}:{l.line_number})"
        for l in logs[:6]
    ]
    metric_summary = (
        f"up={metrics[0].is_up}, http={metrics[0].http_status}, probe_ms={metrics[0].probe_latency_ms}, "
        f"p95_ms={metrics[0].p95_latency_ms}, err_rate={metrics[0].error_rate_pct}%, "
        f"cpu={metrics[0].process_cpu_pct}%, mem_mb={metrics[0].process_memory_mb}, db_healthy={metrics[0].db_healthy}"
        if metrics
        else "no recent metrics"
    )
    snippet_text = ""
    if code_snippets:
        s0 = code_snippets[0]
        lines = "\n".join(f"{'>>>' if x['is_target'] else '   '} {x['line']}: {x['code']}" for x in s0["excerpt"][:12])
        snippet_text = f"\nCode ({s0['file_path']}):\n{lines}"

    prompt = (
        "You are DeployPulse AIOps root-cause analyzer. Respond ONLY with a compact JSON object containing keys: "
        "root_cause, explanation, recommended_fix, recommended_action (one of restart_service, clear_transient_faults, db_vacuum_repair, rollback_snapshot), confidence (0-1).\n"
        f"Service: {service.name} ({service.slug})\n"
        f"Incident: {incident.title} | category={incident.category} | severity={incident.severity}\n"
        f"Metrics: {metric_summary}\n"
        f"Logs:\n" + "\n".join(log_lines) + snippet_text
    )

    try:
        with httpx.Client(timeout=settings.ollama_timeout_seconds) as client:
            resp = client.post(
                f"{settings.ollama_base_url.rstrip('/')}/api/generate",
                json={
                    "model": settings.ollama_model,
                    "prompt": prompt,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0.1, "num_predict": 220},
                },
            )
            if resp.status_code != 200:
                return None
            raw = resp.json().get("response", "").strip()
            match = re.search(r"\{.*\}", raw, re.DOTALL)
            if not match:
                return None
            parsed = json.loads(match.group(0))
            if not isinstance(parsed, dict) or not parsed.get("root_cause"):
                return None
            parsed["model"] = settings.ollama_model
            return parsed
    except Exception:
        return None
