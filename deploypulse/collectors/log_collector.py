"""Centralized log collector: file tailer, JSON/traceback parser, and deduplicator."""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


_TRACE_FILE_RE = re.compile(r'File "([^"]+)", line (\d+), in ([^\r\n]+)')
_LOG_LEVEL_RE = re.compile(r"\b(CRITICAL|ERROR|WARNING|WARN|INFO|DEBUG)\b")


def compute_fingerprint(service_slug: str, level: str, message: str, file_path: Optional[str] = None) -> str:
    normalized = re.sub(r"\d+", "<N>", message.strip()[:200])
    raw = f"{service_slug}:{level}:{file_path or ''}:{normalized}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def extract_traceback_location(text: str) -> Tuple[Optional[str], Optional[int]]:
    matches = _TRACE_FILE_RE.findall(text or "")
    if not matches:
        return None, None
    # Prefer application code frame over site-packages
    for fpath, lineno, _fn in reversed(matches):
        if "site-packages" not in fpath and "Python3" not in fpath:
            return fpath, int(lineno)
    fpath, lineno, _fn = matches[-1]
    return fpath, int(lineno)


def parse_log_line(raw_line: str, service_slug: str, default_source: str = "file") -> Optional[Dict[str, Any]]:
    line = raw_line.strip()
    if not line:
        return None

    if line.startswith("{") and line.endswith("}"):
        try:
            payload = json.loads(line)
            level = str(payload.get("level", "INFO")).upper()
            if level == "WARN":
                level = "WARNING"
            message = str(payload.get("message") or payload.get("msg") or line)
            tb = payload.get("traceback")
            file_path = payload.get("file_path")
            line_number = payload.get("line_number")
            if tb and not file_path:
                file_path, line_number = extract_traceback_location(tb)
            route = payload.get("route")
            source = str(payload.get("source") or default_source)
            ts = _parse_ts(payload.get("timestamp"))
            return {
                "service_slug": service_slug,
                "timestamp": ts,
                "level": level,
                "source": source,
                "message": message,
                "traceback": tb,
                "file_path": file_path,
                "line_number": int(line_number) if line_number else None,
                "route": route,
                "fingerprint": compute_fingerprint(service_slug, level, message, file_path),
            }
        except json.JSONDecodeError:
            pass

    lvl_match = _LOG_LEVEL_RE.search(line)
    level = lvl_match.group(1) if lvl_match else "INFO"
    if level == "WARN":
        level = "WARNING"
    if "Traceback" in line or "Exception" in line or "Error:" in line:
        level = "ERROR"
    file_path, line_number = extract_traceback_location(line)
    return {
        "service_slug": service_slug,
        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None),
        "level": level,
        "source": default_source,
        "message": line[:2000],
        "traceback": line if "Traceback" in line else None,
        "file_path": file_path,
        "line_number": line_number,
        "route": None,
        "fingerprint": compute_fingerprint(service_slug, level, line, file_path),
    }


def _parse_ts(val: Any) -> datetime:
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass
    return datetime.now(timezone.utc).replace(tzinfo=None)


class LogTailer:
    """Incremental file tailer that remembers byte offsets per file."""

    def __init__(self) -> None:
        self._offsets: Dict[str, int] = {}
        self._seen_telemetry_ids: Dict[str, set] = {}

    def read_new_file_logs(self, log_file: str, service_slug: str, max_lines: int = 200) -> List[Dict[str, Any]]:
        if not log_file or not os.path.exists(log_file):
            return []
        try:
            size = os.path.getsize(log_file)
            offset = self._offsets.get(log_file, 0)
            if size < offset:
                offset = 0  # log rotated/truncated
            if offset == 0 and size > 128 * 1024:
                offset = max(0, size - 64 * 1024)
            with open(log_file, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(offset)
                lines = fh.readlines()
                self._offsets[log_file] = fh.tell()
        except OSError:
            return []

        parsed: List[Dict[str, Any]] = []
        for line in lines[-max_lines:]:
            item = parse_log_line(line, service_slug, default_source="log_file")
            if item:
                parsed.append(item)
        return parsed

    def extract_new_telemetry_logs(self, service_slug: str, telemetry: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not telemetry:
            return []
        seen = self._seen_telemetry_ids.setdefault(service_slug, set())
        items: List[Dict[str, Any]] = []

        for entry in telemetry.get("recent_logs", []):
            eid = entry.get("id") or f"{entry.get('timestamp')}:{entry.get('message', '')[:80]}"
            if eid in seen:
                continue
            seen.add(eid)
            if len(seen) > 2000:
                seen.clear()
                seen.add(eid)
            tb = entry.get("traceback")
            fpath = entry.get("file_path")
            lineno = entry.get("line_number")
            if tb and not fpath:
                fpath, lineno = extract_traceback_location(tb)
            level = str(entry.get("level", "INFO")).upper()
            msg = str(entry.get("message", ""))
            items.append({
                "service_slug": service_slug,
                "timestamp": _parse_ts(entry.get("timestamp")),
                "level": level,
                "source": entry.get("source", "telemetry"),
                "message": msg,
                "traceback": tb,
                "file_path": fpath,
                "line_number": int(lineno) if lineno else None,
                "route": entry.get("route"),
                "fingerprint": compute_fingerprint(service_slug, level, msg, fpath),
            })

        for exc in telemetry.get("recent_exceptions", []):
            eid = f"exc:{exc.get('id') or exc.get('timestamp')}:{exc.get('route')}"
            if eid in seen:
                continue
            seen.add(eid)
            tb = exc.get("traceback", "")
            fpath = exc.get("file_path")
            lineno = exc.get("line_number")
            if tb and not fpath:
                fpath, lineno = extract_traceback_location(tb)
            msg = f"{exc.get('error_type', 'Exception')}: {exc.get('error_message', '')} on {exc.get('method', 'GET')} {exc.get('route', '/')}"
            items.append({
                "service_slug": service_slug,
                "timestamp": _parse_ts(exc.get("timestamp")),
                "level": "ERROR",
                "source": "exception_hook",
                "message": msg,
                "traceback": tb,
                "file_path": fpath,
                "line_number": int(lineno) if lineno else None,
                "route": exc.get("route"),
                "fingerprint": compute_fingerprint(service_slug, "ERROR", msg, fpath),
            })
        return items
