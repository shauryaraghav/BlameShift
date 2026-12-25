"""Tests for AST code-context inspection, traceback parsing, and log ingestion."""
from __future__ import annotations

import os
from deploypulse.collectors.log_collector import extract_traceback_location, parse_log_line
from deploypulse.engine.code_context import inspect_target_codebase, read_code_snippet


def test_codebase_inspection_on_attendance_system(client, seeded_service):
    root = seeded_service["root_dir"]
    if not os.path.isdir(root):
        return
    info = inspect_target_codebase(root)
    assert info["summary"]["python_files"] >= 1
    assert info["summary"]["total_routes"] >= 4
    assert any(r["path"] == "/health" for r in info["routes"])

    vis = client.get("/api/services/attendance-system/visibility")
    assert vis.status_code == 200
    payload = vis.get_json()
    assert payload["codebase_summary"]["total_routes"] >= 4
    assert len(payload["dependencies"]) >= 2


def test_traceback_parsing_and_code_snippet_extraction(client, seeded_service):
    target_file = os.path.join(seeded_service["root_dir"], "run.py")
    tb = (
        "Traceback (most recent call last):\n"
        f'  File "{target_file}", line 111, in _simulate_attendance_ratio\n'
        "    return round((attended / total) * 100.0, 2)\n"
        "ZeroDivisionError: division by zero\n"
    )
    fpath, lineno = extract_traceback_location(tb)
    assert fpath == target_file
    assert lineno == 111

    snip = read_code_snippet(fpath, lineno, radius=4)
    assert snip is not None
    assert any(line["is_target"] for line in snip["excerpt"])

    parsed = parse_log_line('{"level":"ERROR","message":"ZeroDivisionError","route":"/student/attendance"}', "attendance-system")
    assert parsed is not None
    assert parsed["level"] == "ERROR"
    assert parsed["route"] == "/student/attendance"

    res = client.post("/api/telemetry/ingest", json={
        "service_slug": "attendance-system",
        "level": "ERROR",
        "message": "ZeroDivisionError: division by zero",
        "traceback": tb,
        "route": "/student/attendance",
    })
    assert res.status_code == 201
    logs = client.get("/api/logs?level=ERROR").get_json()["logs"]
    assert len(logs) == 1
    assert logs[0]["line_number"] == 111
