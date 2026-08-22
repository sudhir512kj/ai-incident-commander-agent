"""
Local cluster manager — starts real Python processes simulating microservices.
Each service runs on its own port and exposes real CPU/memory metrics.

Services:
  payment-service   → port 9101
  auth-service      → port 9102
  api-gateway       → port 9103
  order-service     → port 9104
  inventory-service → port 9105

Usage:
  python realworld/cluster.py start     # start all services
  python realworld/cluster.py stop      # stop all services
  python realworld/cluster.py status    # show health of all services
  python realworld/cluster.py fault <service> <type>   # inject fault
  python realworld/cluster.py recover <service>        # clear fault
"""
import sys
import os
import json
import time
import signal
import subprocess
import httpx

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PID_FILE = os.path.join(BASE_DIR, "cluster.pids")
WORKER = os.path.join(BASE_DIR, "service_worker.py")
PYTHON = os.path.join(BASE_DIR, "..", "venv", "bin", "python")

SERVICES = {
    "payment-service":   9101,
    "auth-service":      9102,
    "api-gateway":       9103,
    "order-service":     9104,
    "inventory-service": 9105,
}

FAULT_TYPES = ["oom", "crash_loop", "high_latency", "disk_pressure", "db_lag"]


def _load_pids() -> dict:
    if os.path.exists(PID_FILE):
        with open(PID_FILE) as f:
            return json.load(f)
    return {}


def _save_pids(pids: dict):
    with open(PID_FILE, "w") as f:
        json.dump(pids, f)


def start():
    pids = _load_pids()
    print("Starting local service cluster...\n")
    for name, port in SERVICES.items():
        if name in pids:
            try:
                os.kill(pids[name], 0)
                print(f"  ✓ {name:<22} already running (pid {pids[name]})")
                continue
            except ProcessLookupError:
                pass

        proc = subprocess.Popen(
            [PYTHON, WORKER, "--name", name, "--port", str(port)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=os.path.join(BASE_DIR, ".."),
        )
        pids[name] = proc.pid
        print(f"  ✓ {name:<22} started  pid={proc.pid}  port={port}  http://localhost:{port}/metrics")

    _save_pids(pids)
    time.sleep(1.5)
    print("\nCluster ready. Run: python realworld/cluster.py status")


def stop():
    pids = _load_pids()
    if not pids:
        print("No running cluster found.")
        return
    print("Stopping cluster...")
    for name, pid in pids.items():
        try:
            os.kill(pid, signal.SIGTERM)
            print(f"  ✓ {name} (pid {pid}) stopped")
        except ProcessLookupError:
            print(f"  - {name} was not running")
    if os.path.exists(PID_FILE):
        os.remove(PID_FILE)
    print("Cluster stopped.")


def status():
    print(f"\n{'Service':<24} {'Port':<6} {'Status':<12} {'CPU%':<7} {'Mem MB':<9} {'Fault'}")
    print("─" * 72)
    for name, port in SERVICES.items():
        try:
            r = httpx.get(f"http://localhost:{port}/metrics", timeout=2)
            m = r.json()
            fault = m.get("fault", {}).get("type") or "none"
            status_str = m.get("status", "?")
            color = "\033[92m" if status_str == "healthy" else "\033[91m"
            reset = "\033[0m"
            print(f"  {color}{name:<22}{reset}  {port:<6} {status_str:<12} {m.get('cpu_percent',0):<7.1f} {m.get('memory_rss_mb',0):<9.1f} {fault}")
        except Exception:
            print(f"  \033[91m{name:<22}\033[0m  {port:<6} {'OFFLINE':<12}")
    print()


def fault(service: str, fault_type: str):
    if service not in SERVICES:
        print(f"Unknown service: {service}. Options: {list(SERVICES.keys())}")
        sys.exit(1)
    if fault_type not in FAULT_TYPES:
        print(f"Unknown fault type: {fault_type}. Options: {FAULT_TYPES}")
        sys.exit(1)
    port = SERVICES[service]
    r = httpx.post(f"http://localhost:{port}/fault", json={"type": fault_type}, timeout=5)
    print(f"✓ Fault '{fault_type}' injected into {service}: {r.json()}")


def recover(service: str):
    if service not in SERVICES:
        print(f"Unknown service: {service}")
        sys.exit(1)
    port = SERVICES[service]
    r = httpx.post(f"http://localhost:{port}/recover", json={}, timeout=5)
    print(f"✓ {service} recovering: {r.json()}")


def logs(service: str, tail: int = 20):
    if service not in SERVICES:
        print(f"Unknown service: {service}")
        sys.exit(1)
    port = SERVICES[service]
    r = httpx.get(f"http://localhost:{port}/logs", timeout=5)
    data = r.json()
    lines = data.get("lines", [])[-tail:]
    print(f"\n--- {service} logs (last {len(lines)} lines) ---")
    for line in lines:
        print(line, end="")
    print()


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "start":
        start()
    elif cmd == "stop":
        stop()
    elif cmd == "status":
        status()
    elif cmd == "fault" and len(sys.argv) == 4:
        fault(sys.argv[2], sys.argv[3])
    elif cmd == "recover" and len(sys.argv) == 3:
        recover(sys.argv[2])
    elif cmd == "logs" and len(sys.argv) >= 3:
        logs(sys.argv[2], int(sys.argv[3]) if len(sys.argv) > 3 else 20)
    else:
        print(__doc__)
