"""
Fake microservice worker — a real Python process that:
  - Serves HTTP on a port (real network)
  - Reports real CPU/memory metrics via /metrics
  - Accepts fault injection via POST /fault
  - Writes real log lines to a log file
  - Can be killed/restarted by the execution engine

Usage:
  python realworld/service_worker.py --name payment-service --port 9101
"""
import argparse
import asyncio
import json
import logging
import os
import sys
import time
import threading
import psutil
from datetime import datetime, timezone
from http.server import HTTPServer, BaseHTTPRequestHandler

LOG_DIR = os.path.join(os.path.dirname(__file__), "logs")
os.makedirs(LOG_DIR, exist_ok=True)

# Shared fault state
_fault = {"type": None, "since": None}
_start_time = time.time()
_request_count = 0
_error_count = 0
_proc = psutil.Process(os.getpid())


def ts():
    return datetime.now(timezone.utc).isoformat()


def write_log(name: str, level: str, msg: str):
    log_file = os.path.join(LOG_DIR, f"{name}.log")
    line = f"[{ts()}] [{level}] {name}: {msg}\n"
    with open(log_file, "a") as f:
        f.write(line)
    if level in ("ERROR", "FATAL"):
        print(line, end="", file=sys.stderr)


def inject_fault(name: str, fault_type: str):
    global _fault
    _fault = {"type": fault_type, "since": ts()}
    write_log(name, "ERROR", f"FAULT INJECTED: {fault_type}")

    if fault_type == "oom":
        write_log(name, "FATAL", "OOMKilled: container exceeded memory limit 512Mi")
        write_log(name, "ERROR", "java.lang.OutOfMemoryError: Java heap space")
        # Allocate real memory to spike usage
        threading.Thread(target=_memory_spike, daemon=True).start()

    elif fault_type == "crash_loop":
        write_log(name, "FATAL", "CrashLoopBackOff: back-off 5m0s restarting failed container")
        write_log(name, "ERROR", "Error: ECONNREFUSED 10.0.0.5:5432 - database connection refused")
        write_log(name, "ERROR", "FATAL: too many connections for role 'app_user' (500/500)")

    elif fault_type == "high_latency":
        write_log(name, "ERROR", "P99 latency spiked to 8500ms (SLO threshold: 500ms)")
        write_log(name, "ERROR", "Downstream timeout: postgres-primary not responding within 5000ms")
        threading.Thread(target=_cpu_spike, daemon=True).start()

    elif fault_type == "disk_pressure":
        write_log(name, "ERROR", "Node disk pressure: /var/lib/kubelet usage at 95%")
        write_log(name, "ERROR", "Eviction threshold reached: imagefs.available<10%")

    elif fault_type == "db_lag":
        write_log(name, "ERROR", "PostgreSQL replica lag: 45s (threshold: 30s)")
        write_log(name, "ERROR", "Read queries degraded: replica behind primary by 128MB WAL")


def _memory_spike():
    """Allocate real memory for 30 seconds to simulate OOM pressure."""
    try:
        data = bytearray(80 * 1024 * 1024)  # 80MB
        time.sleep(30)
        del data
    except Exception:
        pass


def _cpu_spike():
    """Burn CPU for 20 seconds to simulate high latency."""
    end = time.time() + 20
    while time.time() < end:
        _ = sum(i * i for i in range(10000))
        time.sleep(0.01)


def clear_fault(name: str):
    global _fault
    _fault = {"type": None, "since": None}
    write_log(name, "INFO", "Fault cleared — service recovering")


class ServiceHandler(BaseHTTPRequestHandler):
    service_name = "unknown"

    def log_message(self, fmt, *args):
        pass  # suppress default HTTP logs

    def do_GET(self):
        global _request_count, _error_count

        if self.path == "/health":
            fault_type = _fault.get("type")
            if fault_type in ("crash_loop", "oom"):
                self._respond(503, {"status": "unhealthy", "fault": fault_type})
                _error_count += 1
            else:
                self._respond(200, {"status": "ok", "service": self.service_name, "uptime_s": round(time.time() - _start_time)})
            _request_count += 1

        elif self.path == "/metrics":
            mem = _proc.memory_info()
            cpu = _proc.cpu_percent(interval=0.1)
            fault_type = _fault.get("type")
            latency = 8500 if fault_type == "high_latency" else 45
            error_rate = 35.0 if fault_type in ("crash_loop", "oom") else 0.2

            metrics = {
                "service": self.service_name,
                "timestamp": ts(),
                "pid": os.getpid(),
                "uptime_seconds": round(time.time() - _start_time),
                "cpu_percent": cpu,
                "memory_rss_mb": round(mem.rss / 1024 / 1024, 1),
                "memory_vms_mb": round(mem.vms / 1024 / 1024, 1),
                "system_cpu_percent": psutil.cpu_percent(interval=0.1),
                "system_memory_percent": psutil.virtual_memory().percent,
                "system_disk_percent": psutil.disk_usage("/").percent,
                "request_count": _request_count,
                "error_count": _error_count,
                "error_rate_percent": round(error_rate, 2),
                "p99_latency_ms": latency,
                "fault": _fault,
                "status": "degraded" if fault_type else "healthy",
            }
            self._respond(200, metrics)
            _request_count += 1

        elif self.path == "/logs":
            log_file = os.path.join(LOG_DIR, f"{self.service_name}.log")
            if os.path.exists(log_file):
                with open(log_file) as f:
                    lines = f.readlines()[-50:]
                self._respond(200, {"service": self.service_name, "lines": lines, "total": len(lines)})
            else:
                self._respond(200, {"service": self.service_name, "lines": [], "total": 0})

        else:
            self._respond(404, {"error": "not found"})

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length) or b"{}")

        if self.path == "/fault":
            fault_type = body.get("type", "")
            inject_fault(self.service_name, fault_type)
            self._respond(200, {"ok": True, "fault": fault_type, "service": self.service_name})

        elif self.path == "/recover":
            clear_fault(self.service_name)
            self._respond(200, {"ok": True, "service": self.service_name, "status": "recovering"})

        else:
            self._respond(404, {"error": "not found"})

    def _respond(self, code: int, data: dict):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", len(body))
        self.end_headers()
        self.wfile.write(body)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()

    ServiceHandler.service_name = args.name
    write_log(args.name, "INFO", f"Service starting on port {args.port}")

    server = HTTPServer(("0.0.0.0", args.port), ServiceHandler)
    print(f"[{args.name}] running on http://localhost:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
