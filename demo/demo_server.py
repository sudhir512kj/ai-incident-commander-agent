"""
Demo Web UI Server — serves the interactive demo dashboard on port 8080.
Usage: python demo/demo_server.py
"""
import asyncio
import json
import os
import sys
from http.server import HTTPServer, SimpleHTTPRequestHandler
from pathlib import Path

DEMO_DIR = Path(__file__).parent
STATIC_DIR = DEMO_DIR / "static"


class DemoHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format, *args):
        pass  # suppress default access logs


def main():
    port = int(os.getenv("DEMO_PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), DemoHandler)
    print(f"\n  AI Incident Commander — Demo UI")
    print(f"  ─────────────────────────────────")
    print(f"  Open: http://localhost:{port}")
    print(f"  API:  http://localhost:8000")
    print(f"\n  Make sure the API server is running: python main.py")
    print(f"  Press Ctrl+C to stop\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n  Demo UI stopped.")


if __name__ == "__main__":
    main()
