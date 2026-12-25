# DeployPulse — Local-First AIOps Monitoring & Self-Healing Platform

DeployPulse is a local-first AIOps control plane built with **Python, Flask, SQLAlchemy (PostgreSQL / SQLite WAL), Prometheus, Grafana, Docker, and Kubernetes-ready manifests**. It monitors real running applications, correlates logs and source code context, diagnoses failures with local AI (Ollama + AST/traceback analysis), and executes policy-controlled self-healing with verification and human approval gates for risky actions.

---

## First Integration Assessment: `attendance-system` vs `Site-Aware RAG Chatbot`

Both local projects were inspected prior to modification:

| Criterion | `attendance-system` (Selected) | `Site-Aware RAG Chatbot` |
| :--- | :--- | :--- |
| **Architecture** | Clean FastAPI + SQLAlchemy (`attendance.db`) + Vite React | FastAPI + SQLite + Next.js + Chrome Extension |
| **Runtime Determinism** | Lightweight, deterministic millisecond API latency | Heavy ML/NLP + Ollama LLM calls (10–60s variance) |
| **Observability Fit** | Clean `/health`, modular routers (`auth`, `student`, `teacher`, `coordinator`, `admin`, `excel`), services & models | Monolithic 617-line `main.py` with global singletons |
| **Self-Healing Feasibility** | Fast startup (<2s), clean process supervision, deterministic DB checks | Slower cold start and external/LLM timeout noise |

**Decision:** `attendance-system` (`C:\Users\user\Desktop\Projects\attendance-system`) was chosen for V1 integration. A lightweight, non-disruptive telemetry module (`backend/app/telemetry.py`) was added and attached via `attach_telemetry(app)` in `backend/app/main.py`, leaving all normal attendance workflows unchanged.

---

## Core Capabilities

1. **Real-Time Monitoring**: OS & process metrics via `psutil` (CPU, RSS memory, disk, network, threads, open sockets), HTTP availability & latency probing, error rate tracking, and deep database health (`SELECT 1` + table counts).
2. **Centralized Logging**: Rotating structured JSON log tailing + telemetry log ingestion + automatic Python traceback parsing and error fingerprinting.
3. **Incident Management**: Automatic anomaly detection (`process_down`, `db_failure`, `latency_breach`, `http_error`, `runtime_exception`, `memory_spike`, `cpu_saturation`), severity classification, deduplication, and MTTD tracking.
4. **AI Diagnostics**: Combines correlated logs, tracebacks, metric anomalies, and exact source-code snippets from the target codebase (`code_context.py`), querying local **Ollama** (`qwen2.5:1.5b` / `llama3:latest`) with a deterministic AST/rule fallback.
5. **Self-Healing Engine**: Policy-controlled remediation (`restart_service`, `clear_transient_faults`, `db_vacuum_repair`, `rollback_snapshot`, `kill_runaway_process`), approval gate for risky actions, and post-action health verification + MTTR calculation.
6. **Observability Dashboard**: Real-time Flask UI (`http://127.0.0.1:5050`) with live charts, incident RCA drawer, approval queue, developer visibility, centralized log search, and fault-injection lab.
7. **SLO & Reliability Tracking**: Live MTTD, MTTR, uptime %, error budget, detection recall %, recovery success %, and API p95 latency compliance.
8. **Developer Visibility**: Live AST map of target routers/endpoints/services/models, dependencies, process tree, and recent code failures with highlighted source lines.
9. **Controlled Fault Injection**: Test `process_crash`, `latency_spike`, `http_error_storm`, `runtime_exception`, `db_failure`, and `memory_spike` end-to-end.

---

## Quick Start (Localhost V1)

By default DeployPulse monitors the bundled `demo_app/`. To monitor your own service, set the `TARGET_*` variables (see `.env.example`).

```bash
cd DeployPulse
python -m pip install -r requirements.txt
python app.py --host 127.0.0.1 --port 5050
```

- **Dashboard**: `http://127.0.0.1:5050`
- **Prometheus Metrics**: `http://127.0.0.1:5050/metrics`
- **K8s Probes**: `http://127.0.0.1:5050/healthz` and `http://127.0.0.1:5050/readyz`

> By default (`TARGET_AUTO_START=true`), DeployPulse automatically supervises and monitors the bundled `demo_app` on `http://127.0.0.1:8000`.

### Optional: PostgreSQL, Prometheus & Grafana via Docker Compose

When Docker is available:
```bash
docker compose up --build
```
- **Postgres**: `127.0.0.1:5432`
- **DeployPulse**: `http://127.0.0.1:5050`
- **Prometheus**: `http://127.0.0.1:9090`
- **Grafana**: `http://127.0.0.1:3001` (pre-provisioned with `DeployPulse AIOps Overview`)

Kubernetes manifests are available under [`k8s/`](k8s/).

---

## Deploy tracking: did the last commit break it?

Register each deploy (the target must be its own git repository):

```bash
curl -X POST http://127.0.0.1:5050/api/deploys -H "Content-Type: application/json" -d '{"restart": true}'
```

To do this on every commit, put that line in the target's `.git/hooks/post-commit`.

When an incident opens, the latest deploy (last 30 minutes) is scored on recency and on whether a traceback file is in its diff. A likely cause queues a `git revert`, which always needs approval. See it end to end with `python scripts/demo_bad_deploy.py`.

## Reproducible Testing & Target Verification

Run the full automated unit + live `attendance-system` integration test suite:
```bash
python -m pytest tests -v
```

Run the standalone empirical SLO evaluation benchmark:
```bash
python scripts/evaluate_targets.py
```
