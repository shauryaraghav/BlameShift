"""ORM models for DeployPulse AIOps persistence."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from deploypulse.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ServiceTarget(Base):
    __tablename__ = "service_targets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    service_type: Mapped[str] = mapped_column(String(32), default="fastapi")
    root_dir: Mapped[str] = mapped_column(String(512), nullable=False)
    command: Mapped[str] = mapped_column(String(512), nullable=False)
    health_url: Mapped[str] = mapped_column(String(256), nullable=False)
    telemetry_url: Mapped[str] = mapped_column(String(256), default="")
    deep_health_url: Mapped[str] = mapped_column(String(256), default="")
    fault_url: Mapped[str] = mapped_column(String(256), default="")
    log_file: Mapped[str] = mapped_column(String(512), default="")
    db_path: Mapped[str] = mapped_column(String(512), default="")
    pid: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="unknown")  # healthy, degraded, down, starting
    auto_heal: Mapped[bool] = mapped_column(Boolean, default=True)
    last_probe_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    metrics: Mapped[list["MetricSample"]] = relationship(back_populates="service", cascade="all, delete-orphan")
    incidents: Mapped[list["Incident"]] = relationship(back_populates="service", cascade="all, delete-orphan")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "slug": self.slug,
            "name": self.name,
            "service_type": self.service_type,
            "root_dir": self.root_dir,
            "command": self.command,
            "health_url": self.health_url,
            "telemetry_url": self.telemetry_url,
            "deep_health_url": self.deep_health_url,
            "fault_url": self.fault_url,
            "log_file": self.log_file,
            "db_path": self.db_path,
            "pid": self.pid,
            "status": self.status,
            "auto_heal": self.auto_heal,
            "last_probe_at": self.last_probe_at.isoformat() + "Z" if self.last_probe_at else None,
        }


class MetricSample(Base):
    __tablename__ = "metric_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("service_targets.id", ondelete="CASCADE"), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    is_up: Mapped[bool] = mapped_column(Boolean, default=True)
    http_status: Mapped[int] = mapped_column(Integer, default=200)
    probe_latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    p95_latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    error_rate_pct: Mapped[float] = mapped_column(Float, default=0.0)
    request_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    process_cpu_pct: Mapped[float] = mapped_column(Float, default=0.0)
    process_memory_mb: Mapped[float] = mapped_column(Float, default=0.0)
    host_cpu_pct: Mapped[float] = mapped_column(Float, default=0.0)
    host_memory_pct: Mapped[float] = mapped_column(Float, default=0.0)
    host_disk_pct: Mapped[float] = mapped_column(Float, default=0.0)
    net_bytes_sent: Mapped[float] = mapped_column(Float, default=0.0)
    net_bytes_recv: Mapped[float] = mapped_column(Float, default=0.0)
    thread_count: Mapped[int] = mapped_column(Integer, default=0)
    db_healthy: Mapped[bool] = mapped_column(Boolean, default=True)
    db_latency_ms: Mapped[float] = mapped_column(Float, default=0.0)

    service: Mapped["ServiceTarget"] = relationship(back_populates="metrics")

    __table_args__ = (Index("idx_metrics_service_ts", "service_id", "timestamp"),)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "service_id": self.service_id,
            "timestamp": self.timestamp.isoformat() + "Z",
            "is_up": self.is_up,
            "http_status": self.http_status,
            "probe_latency_ms": round(self.probe_latency_ms, 2),
            "p95_latency_ms": round(self.p95_latency_ms, 2),
            "error_rate_pct": round(self.error_rate_pct, 2),
            "request_count": self.request_count,
            "error_count": self.error_count,
            "process_cpu_pct": round(self.process_cpu_pct, 2),
            "process_memory_mb": round(self.process_memory_mb, 2),
            "host_cpu_pct": round(self.host_cpu_pct, 2),
            "host_memory_pct": round(self.host_memory_pct, 2),
            "host_disk_pct": round(self.host_disk_pct, 2),
            "net_bytes_sent": self.net_bytes_sent,
            "net_bytes_recv": self.net_bytes_recv,
            "thread_count": self.thread_count,
            "db_healthy": self.db_healthy,
            "db_latency_ms": round(self.db_latency_ms, 2),
        }


class LogEntry(Base):
    __tablename__ = "log_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_slug: Mapped[str] = mapped_column(String(64), index=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(16), index=True)  # INFO, WARNING, ERROR, CRITICAL
    source: Mapped[str] = mapped_column(String(128), default="app")
    message: Mapped[str] = mapped_column(Text, nullable=False)
    traceback: Mapped[str | None] = mapped_column(Text, nullable=True)
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    line_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    route: Mapped[str | None] = mapped_column(String(256), nullable=True)
    fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    incident_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)

    __table_args__ = (Index("idx_logs_slug_ts", "service_slug", "timestamp"),)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "service_slug": self.service_slug,
            "timestamp": self.timestamp.isoformat() + "Z",
            "level": self.level,
            "source": self.source,
            "message": self.message,
            "traceback": self.traceback,
            "file_path": self.file_path,
            "line_number": self.line_number,
            "route": self.route,
            "fingerprint": self.fingerprint,
            "incident_id": self.incident_id,
        }


class Incident(Base):
    __tablename__ = "incidents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("service_targets.id", ondelete="CASCADE"), index=True)
    fingerprint: Mapped[str] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(String(256), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)  # process_down, http_error, latency_breach, db_failure, memory_spike, runtime_exception
    severity: Mapped[str] = mapped_column(String(16), default="high")  # critical, high, medium, low
    status: Mapped[str] = mapped_column(String(32), default="open", index=True)  # open, diagnosing, healing, awaiting_approval, resolved
    affected_component: Mapped[str] = mapped_column(String(256), default="api")
    summary: Mapped[str] = mapped_column(Text, default="")
    detected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    fault_injected_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    mttd_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    mttr_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)

    service: Mapped["ServiceTarget"] = relationship(back_populates="incidents")
    diagnoses: Mapped[list["DiagnosisReport"]] = relationship(back_populates="incident", cascade="all, delete-orphan")
    remediations: Mapped[list["RemediationAction"]] = relationship(back_populates="incident", cascade="all, delete-orphan")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "service_id": self.service_id,
            "service_slug": self.service.slug if self.service else None,
            "fingerprint": self.fingerprint,
            "title": self.title,
            "category": self.category,
            "severity": self.severity,
            "status": self.status,
            "affected_component": self.affected_component,
            "summary": self.summary,
            "detected_at": self.detected_at.isoformat() + "Z",
            "fault_injected_at": self.fault_injected_at.isoformat() + "Z" if self.fault_injected_at else None,
            "resolved_at": self.resolved_at.isoformat() + "Z" if self.resolved_at else None,
            "mttd_seconds": round(self.mttd_seconds, 2) if self.mttd_seconds is not None else None,
            "mttr_seconds": round(self.mttr_seconds, 2) if self.mttr_seconds is not None else None,
            "occurrence_count": self.occurrence_count,
            "latest_diagnosis": self.diagnoses[-1].to_dict() if self.diagnoses else None,
            "remediations": [r.to_dict() for r in self.remediations],
        }


class DiagnosisReport(Base):
    __tablename__ = "diagnosis_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    engine: Mapped[str] = mapped_column(String(32), default="heuristic")  # ollama, heuristic
    model_name: Mapped[str] = mapped_column(String(64), default="rule-ast-v1")
    root_cause: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_fix: Mapped[str] = mapped_column(Text, nullable=False)
    recommended_action: Mapped[str] = mapped_column(String(64), default="restart_service")
    affected_files_json: Mapped[str] = mapped_column(Text, default="[]")
    code_snippets_json: Mapped[str] = mapped_column(Text, default="[]")
    evidence_json: Mapped[str] = mapped_column(Text, default="[]")
    confidence: Mapped[float] = mapped_column(Float, default=0.85)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    incident: Mapped["Incident"] = relationship(back_populates="diagnoses")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "incident_id": self.incident_id,
            "engine": self.engine,
            "model_name": self.model_name,
            "root_cause": self.root_cause,
            "explanation": self.explanation,
            "recommended_fix": self.recommended_fix,
            "recommended_action": self.recommended_action,
            "affected_files": json.loads(self.affected_files_json or "[]"),
            "code_snippets": json.loads(self.code_snippets_json or "[]"),
            "evidence": json.loads(self.evidence_json or "[]"),
            "confidence": round(self.confidence, 2),
            "duration_ms": round(self.duration_ms, 2),
            "created_at": self.created_at.isoformat() + "Z",
        }


class RemediationAction(Base):
    __tablename__ = "remediation_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    service_id: Mapped[int] = mapped_column(Integer, index=True)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), default="low")  # low, high
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    # pending_approval, approved, rejected, executing, succeeded, failed
    reason: Mapped[str] = mapped_column(Text, default="")
    execution_log: Mapped[str] = mapped_column(Text, default="")
    verification_status: Mapped[str] = mapped_column(String(32), default="unverified")
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    incident: Mapped["Incident"] = relationship(back_populates="remediations")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "incident_id": self.incident_id,
            "service_id": self.service_id,
            "action_type": self.action_type,
            "risk_level": self.risk_level,
            "requires_approval": self.requires_approval,
            "status": self.status,
            "reason": self.reason,
            "execution_log": self.execution_log,
            "verification_status": self.verification_status,
            "approved_by": self.approved_by,
            "created_at": self.created_at.isoformat() + "Z",
            "executed_at": self.executed_at.isoformat() + "Z" if self.executed_at else None,
            "completed_at": self.completed_at.isoformat() + "Z" if self.completed_at else None,
        }


class FaultInjectionRun(Base):
    __tablename__ = "fault_injection_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_slug: Mapped[str] = mapped_column(String(64), index=True)
    fault_type: Mapped[str] = mapped_column(String(64), nullable=False)
    parameters_json: Mapped[str] = mapped_column(Text, default="{}")
    injected_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    detected_incident_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    detected: Mapped[bool] = mapped_column(Boolean, default=False)
    recovered: Mapped[bool] = mapped_column(Boolean, default=False)
    detection_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    recovery_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "service_slug": self.service_slug,
            "fault_type": self.fault_type,
            "parameters": json.loads(self.parameters_json or "{}"),
            "injected_at": self.injected_at.isoformat() + "Z",
            "detected_incident_id": self.detected_incident_id,
            "detected": self.detected,
            "recovered": self.recovered,
            "detection_seconds": round(self.detection_seconds, 2) if self.detection_seconds is not None else None,
            "recovery_seconds": round(self.recovery_seconds, 2) if self.recovery_seconds is not None else None,
            "notes": self.notes,
        }


class RollbackSnapshot(Base):
    __tablename__ = "rollback_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_slug: Mapped[str] = mapped_column(String(64), index=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    snapshot_path: Mapped[str] = mapped_column(String(512), nullable=False)
    db_checksum: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "service_slug": self.service_slug,
            "label": self.label,
            "snapshot_path": self.snapshot_path,
            "db_checksum": self.db_checksum,
            "created_at": self.created_at.isoformat() + "Z",
        }


class DeployEvent(Base):
    __tablename__ = "deploy_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    service_slug: Mapped[str] = mapped_column(String(64), index=True)
    sha: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(String(256), default="")
    files_json: Mapped[str] = mapped_column(Text, default="[]")
    rolled_back: Mapped[bool] = mapped_column(Boolean, default=False)
    deployed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "service_slug": self.service_slug,
            "sha": self.sha,
            "message": self.message,
            "files": json.loads(self.files_json or "[]"),
            "rolled_back": self.rolled_back,
            "deployed_at": self.deployed_at.isoformat() + "Z",
        }


class DeploySuspect(Base):
    __tablename__ = "deploy_suspects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    incident_id: Mapped[int] = mapped_column(Integer, index=True)
    deploy_id: Mapped[int] = mapped_column(Integer)
    score: Mapped[float] = mapped_column(Float)
