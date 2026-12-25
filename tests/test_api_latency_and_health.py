"""Tests for K8s health probes, Prometheus metrics, and <200ms p95 API latency."""
from __future__ import annotations

import time


def test_k8s_health_and_prometheus_metrics(client, seeded_service):
    r_live = client.get("/healthz")
    assert r_live.status_code == 200
    assert r_live.get_json()["status"] == "alive"

    r_ready = client.get("/readyz")
    assert r_ready.status_code == 200
    assert r_ready.get_json()["database"]["status"] == "ok"

    r_metrics = client.get("/metrics")
    assert r_metrics.status_code == 200
    body = r_metrics.data.decode("utf-8")
    assert "deploypulse_api_requests_total" in body
    assert "deploypulse_api_latency_ms" in body


def test_monitoring_api_p95_latency_under_200ms(client, seeded_service):
    endpoints = [
        "/api/services",
        "/api/metrics",
        "/api/metrics/history?service=attendance-system",
        "/api/incidents",
        "/api/logs",
        "/api/slo",
        "/api/remediations",
    ]
    latencies_ms = []
    for i in range(49):
        ep = endpoints[i % len(endpoints)]
        t0 = time.perf_counter()
        resp = client.get(ep)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert resp.status_code == 200
        latencies_ms.append(elapsed_ms)

    latencies_ms.sort()
    p95 = latencies_ms[int((len(latencies_ms) - 1) * 0.95)]
    assert p95 < 200.0, f"Expected API p95 < 200ms, got {p95:.2f}ms"

    slo = client.get("/api/slo").get_json()
    assert slo["monitoring_api_latency"]["p95_ms"] < 200.0
    assert slo["targets_compliance"]["api_p95_lt_200ms"] is True
