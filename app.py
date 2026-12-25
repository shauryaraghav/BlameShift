"""DeployPulse CLI entrypoint (Localhost AIOps Monitoring & Self-Healing Platform)."""
from __future__ import annotations

import argparse
from deploypulse import create_app
from deploypulse.config import settings
from deploypulse.engine.detector import monitoring_engine


def main() -> None:
    parser = argparse.ArgumentParser(description="DeployPulse AIOps Platform")
    parser.add_argument("--host", default=settings.host)
    parser.add_argument("--port", type=int, default=settings.port)
    parser.add_argument("--no-monitors", action="store_true", help="Disable background monitor thread")
    args = parser.parse_args()

    app = create_app(start_monitors=not args.no_monitors)
    print(f"\n  DeployPulse AIOps Control Plane")
    print(f"  Dashboard -> http://{args.host}:{args.port}")
    print(f"  Metrics   -> http://{args.host}:{args.port}/metrics\n")

    try:
        app.run(host=args.host, port=args.port, threaded=True, use_reloader=False)
    finally:
        monitoring_engine.stop()


if __name__ == "__main__":
    main()
