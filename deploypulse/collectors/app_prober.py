"""Active HTTP availability, deep dependency, and telemetry prober."""
from __future__ import annotations

import time
from typing import Any, Dict, Optional
import httpx


class AppProber:
    def __init__(self, timeout_seconds: float = 2.5):
        self.timeout_seconds = timeout_seconds

    def probe_service(
        self,
        health_url: str,
        telemetry_url: str = "",
        deep_health_url: str = "",
    ) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "is_up": False,
            "http_status": 0,
            "probe_latency_ms": 0.0,
            "health_payload": None,
            "telemetry": None,
            "deep_health": None,
            "db_healthy": True,
            "db_latency_ms": 0.0,
            "error": None,
        }

        with httpx.Client(timeout=self.timeout_seconds) as client:
            t0 = time.perf_counter()
            try:
                resp = client.get(health_url)
                latency_ms = (time.perf_counter() - t0) * 1000.0
                result["probe_latency_ms"] = round(latency_ms, 2)
                result["http_status"] = resp.status_code
                result["is_up"] = 200 <= resp.status_code < 400
                try:
                    result["health_payload"] = resp.json()
                except Exception:
                    result["health_payload"] = {"raw": resp.text[:200]}
            except Exception as exc:
                result["probe_latency_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                result["error"] = str(exc)
                return result

            if deep_health_url:
                try:
                    d_resp = client.get(deep_health_url)
                    if d_resp.status_code == 200:
                        d_json = d_resp.json()
                        result["deep_health"] = d_json
                        db_info = d_json.get("database", {})
                        result["db_healthy"] = db_info.get("status") == "ok"
                        result["db_latency_ms"] = float(db_info.get("latency_ms", 0.0))
                    else:
                        result["deep_health"] = d_resp.json() if "json" in d_resp.headers.get("content-type", "") else {"status_code": d_resp.status_code}
                        result["db_healthy"] = False
                except Exception as exc:
                    result["deep_health"] = {"status": "error", "error": str(exc)}
                    result["db_healthy"] = False

            if telemetry_url:
                try:
                    t_resp = client.get(telemetry_url)
                    if t_resp.status_code == 200:
                        result["telemetry"] = t_resp.json()
                except Exception:
                    pass

        return result
