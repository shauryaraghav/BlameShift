# BlameShift

**Did the last deploy break it? BlameShift finds the commit and, with your approval, reverts it.**

BlameShift is a local-first AIOps monitoring and self-healing platform built with Python, Flask, SQLAlchemy (PostgreSQL or SQLite), Prometheus, Grafana and Docker, with Kubernetes manifests.

## What it does

- **Monitors** a running service: availability, latency, error rate, CPU, memory and database health.
- **Collects logs** and parses Python tracebacks.
- **Opens incidents** for process crashes, latency breaches, HTTP error storms, exceptions, database failures and resource spikes.
- **Diagnoses** them with rule-based analysis plus source code context, optionally refined by a local Ollama model.
- **Heals** them: safe actions such as restarts run automatically, risky ones wait for approval, and every fix is verified.
- **Blames deploys:** links an incident to a recent commit and proposes a `git revert`.
- **Reports** MTTD, MTTR, uptime, error budget and recovery rate on a dashboard.

## How deploy blame works

1. Each deploy is registered with its commit SHA and changed files.
2. When an incident opens, the latest deploy from the past 30 minutes is scored: up to 0.5 for recency, plus 0.5 if a traceback file is in the commit.
3. A score of 0.4 or more queues a rollback that always needs approval.
4. On approval, BlameShift runs `git revert`, restarts the service and checks that it recovered.

## Run with Docker

Start Docker Desktop, then:

```bash
git clone https://github.com/shauryaraghav/BlameShift.git
cd BlameShift
docker compose up --build
```

| Service | Address |
|---|---|
| Dashboard | http://127.0.0.1:5050 |
| Prometheus | http://127.0.0.1:9090 |
| Grafana (`admin` / `deploypulse-local`) | http://127.0.0.1:3001 |

A bundled demo app starts inside the container. Stop with `docker compose down` (add `-v` to delete the data).

## Run without Docker

Needs Python 3.10+ and Git. Uses SQLite.

```bash
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:5050.

## Demo: a bad commit

```bash
# with Docker
docker compose exec deploypulse python scripts/demo_bad_deploy.py
# without Docker
python scripts/demo_bad_deploy.py
```

It commits a divide-by-zero in a temporary copy of the demo app, shows the blame, approves the revert and confirms the route goes from HTTP 500 to 200. It uses its own temporary database, so it does not appear on the dashboard.

## Demo: fault injection

In the dashboard, open **Fault Injection Lab**, trigger a fault, then watch **Incidents** and **Self-Healing & Approvals**.

## Monitor your own service

Copy `.env.example` to `.env` and set the `TARGET_*` values (for Docker, set them under `environment` in `docker-compose.yml`). The service needs a health URL. Telemetry, deep health and fault hooks are optional; see `demo_app/run.py` for the expected format.

To track deploys, the service folder must be its own Git repository on the same machine as BlameShift. Register a deploy with:

```bash
curl -X POST http://127.0.0.1:5050/api/deploys -H "Content-Type: application/json" -d '{"restart": true}'
```

Put that line in `.git/hooks/post-commit` to do it on every commit.

## Tests

```bash
python -m pytest tests -v
python scripts/evaluate_targets.py
```

## Limitations

- Blame is a heuristic and looks only at the latest deploy.
- One bad commit can open several incidents, each with its own approval.
- The API has no authentication, so keep it on localhost.
- Internal names (package, environment variables, dashboard title) still use `deploypulse`.
