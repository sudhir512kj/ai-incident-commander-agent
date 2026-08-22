# Real-World Demo Guide

This demo runs **real Python processes** as microservices, injects **real faults** (OOM memory pressure, crash loops, CPU spikes), and lets the AI agent diagnose from **real metrics and real log files** — not mocked data.

---

## What Makes It Real

| Component | Before (mocked) | Now (real) |
|-----------|----------------|------------|
| Pod logs | `random.sample(mock_errors, 2)` | Actual log files written by service processes |
| CPU metrics | `random.uniform(80, 99)` | `psutil.cpu_percent()` from the real process |
| Memory metrics | Random float | `psutil.Process().memory_info().rss` |
| Deployment status | Hardcoded `ready_replicas: random.randint(0,2)` | Live HTTP call to service `/metrics` endpoint |
| Fault state | Always "anomaly_detected: True" | Only True when fault is actually injected |
| Execution recovery | Simulated string | Calls `/recover` on service → metrics actually return to healthy |

---

## Architecture

```
┌─────────────────────────────────────────────────────────┐
│                  Local Service Cluster                  │
│                                                         │
│  payment-service   :9101  ──┐                           │
│  auth-service      :9102  ──┤                           │
│  api-gateway       :9103  ──┼── /metrics  (real CPU/mem)│
│  order-service     :9104  ──┤   /logs     (real log files)
│  inventory-service :9105  ──┘   /fault    (inject fault)│
│                               /recover  (clear fault)   │
└──────────────────────┬──────────────────────────────────┘
                       │  real HTTP calls
                       ▼
┌─────────────────────────────────────────────────────────┐
│              tools/infra_tools.py                       │
│  get_pod_logs()          → GET :PORT/logs               │
│  get_deployment_status() → GET :PORT/metrics            │
│  get_cloudwatch_metrics()→ GET :PORT/metrics            │
│  get_service_dependencies() → checks downstream health  │
│  validate_and_execute_command() → POST :PORT/recover    │
└──────────────────────┬──────────────────────────────────┘
                       │
                       ▼
┌─────────────────────────────────────────────────────────┐
│         AI Incident Commander (LangGraph)               │
│  Triage → Diagnostics → Planner → HITL → Execute       │
└─────────────────────────────────────────────────────────┘
```

---

## Setup (3 terminals)

### Terminal 1 — Start the service cluster
```bash
cd ai-incident-commander-agent
source venv/bin/activate
python realworld/cluster.py start
```

Expected output:
```
✓ payment-service    started  pid=12345  port=9101
✓ auth-service       started  pid=12346  port=9102
✓ api-gateway        started  pid=12347  port=9103
✓ order-service      started  pid=12348  port=9104
✓ inventory-service  started  pid=12349  port=9105
```

### Terminal 2 — Start the API server
```bash
source venv/bin/activate
python main.py
```

### Terminal 3 — Run the real-world demo
```bash
source venv/bin/activate

# Interactive (prompts for approve/reject)
python realworld/demo.py

# Auto-approve all (no prompts)
python realworld/demo.py --auto-approve

# Single scenario
python realworld/demo.py --scenario 1 --auto-approve
```

---

## Fault Types

| Fault | Service | What happens |
|-------|---------|-------------|
| `oom` | payment-service | Allocates 80MB real memory, writes OOMKilled to logs, error rate → 35% |
| `crash_loop` | auth-service | Writes CrashLoopBackOff + DB connection errors to logs, ready_replicas → 0 |
| `high_latency` | api-gateway | Burns CPU in background thread, P99 latency → 8500ms |
| `disk_pressure` | order-service | Writes disk pressure errors to logs |
| `db_lag` | inventory-service | Writes replica lag errors to logs |

### Manual fault injection
```bash
# Inject
python realworld/cluster.py fault payment-service oom
python realworld/cluster.py fault auth-service crash_loop
python realworld/cluster.py fault api-gateway high_latency

# Check effect
python realworld/cluster.py status

# Recover
python realworld/cluster.py recover payment-service
```

---

## Cluster Commands

```bash
python realworld/cluster.py start              # start all 5 services
python realworld/cluster.py stop               # stop all services
python realworld/cluster.py status             # show live metrics table
python realworld/cluster.py fault <svc> <type> # inject fault
python realworld/cluster.py recover <svc>      # clear fault
python realworld/cluster.py logs <svc> [n]     # tail last n log lines
```

---

## What the Agent Reads

When the diagnostics agent calls `get_deployment_status("payment-service")` during an OOM incident, it gets:

```json
{
  "deployment": "payment-service",
  "desired_replicas": 3,
  "ready_replicas": 0,
  "cpu_percent": 12.4,
  "memory_rss_mb": 98.3,
  "error_rate_percent": 35.0,
  "p99_latency_ms": 45,
  "fault_active": "oom",
  "status": "degraded"
}
```

When it calls `get_pod_logs("production", "payment-service")`, it reads the actual log file:

```
[2024-01-15T10:33:44Z] [FATAL] payment-service: OOMKilled: container exceeded memory limit 512Mi
[2024-01-15T10:33:44Z] [ERROR] payment-service: java.lang.OutOfMemoryError: Java heap space
```

After the agent approves and executes `kubectl_rollout_restart`, the tool calls `/recover` on the service process — and the next `get_deployment_status` call returns `status: healthy`, `fault_active: null`.

---

## Stopping the Cluster

```bash
python realworld/cluster.py stop
```

Or kill all service workers:
```bash
pkill -f service_worker.py
```
