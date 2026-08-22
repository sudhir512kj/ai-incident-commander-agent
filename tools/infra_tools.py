"""
Infrastructure tools — real HTTP calls to the local service cluster.
Falls back to simulated data if a service is offline (graceful degradation).
"""
import httpx
import uuid
import json
import os
from datetime import datetime, timezone
from langchain_core.tools import tool
from knowledge.runbook_store import search_runbooks_vector

# Service registry — maps service name to its metrics port
SERVICE_PORTS = {
    "payment-service":   9101,
    "auth-service":      9102,
    "api-gateway":       9103,
    "order-service":     9104,
    "inventory-service": 9105,
}

LOG_DIR = os.path.join(os.path.dirname(__file__), "..", "realworld", "logs")


def _service_url(service_name: str) -> str | None:
    """Resolve service name to base URL, fuzzy match on partial names."""
    for name, port in SERVICE_PORTS.items():
        if service_name.lower() in name or name in service_name.lower():
            return f"http://localhost:{port}"
    return None


def _get_metrics(service_name: str) -> dict | None:
    url = _service_url(service_name)
    if not url:
        return None
    try:
        r = httpx.get(f"{url}/metrics", timeout=3)
        return r.json()
    except Exception:
        return None


@tool
def get_pod_logs(namespace: str, pod_name: str, tail_lines: int = 50) -> str:
    """Fetch recent logs from a running service pod (reads real log files)."""
    # pod_name often matches service name
    service = pod_name.split("-")[0] + "-" + pod_name.split("-")[1] if "-" in pod_name else pod_name
    url = _service_url(service) or _service_url(pod_name)

    if url:
        try:
            r = httpx.get(f"{url}/logs", timeout=3)
            data = r.json()
            lines = data.get("lines", [])[-tail_lines:]
            if lines:
                return f"[{datetime.now(timezone.utc).isoformat()}] Pod: {namespace}/{pod_name}\n" + "".join(lines)
        except Exception:
            pass

    # Fallback: read log file directly
    log_file = os.path.join(LOG_DIR, f"{pod_name}.log")
    if not os.path.exists(log_file):
        # Try matching by prefix
        for fname in os.listdir(LOG_DIR) if os.path.exists(LOG_DIR) else []:
            if pod_name.split("-")[0] in fname:
                log_file = os.path.join(LOG_DIR, fname)
                break

    if os.path.exists(log_file):
        with open(log_file) as f:
            lines = f.readlines()[-tail_lines:]
        return f"[{datetime.now(timezone.utc).isoformat()}] Pod: {namespace}/{pod_name}\n" + "".join(lines)

    return f"[{datetime.now(timezone.utc).isoformat()}] Pod: {namespace}/{pod_name}\n  No logs available (service may be offline)"


@tool
def get_deployment_status(namespace: str, deployment_name: str) -> dict:
    """Get real deployment health status from the running service."""
    metrics = _get_metrics(deployment_name)

    if metrics:
        fault = metrics.get("fault", {}).get("type")
        status = metrics.get("status", "unknown")
        ready = 0 if fault in ("crash_loop", "oom") else (1 if fault else 3)
        return {
            "deployment": deployment_name,
            "namespace": namespace,
            "desired_replicas": 3,
            "ready_replicas": ready,
            "cpu_percent": metrics.get("cpu_percent", 0),
            "memory_rss_mb": metrics.get("memory_rss_mb", 0),
            "error_rate_percent": metrics.get("error_rate_percent", 0),
            "p99_latency_ms": metrics.get("p99_latency_ms", 45),
            "fault_active": fault,
            "status": status,
            "conditions": [
                {"type": "Available", "status": "False" if fault else "True",
                 "reason": fault or "MinimumReplicasAvailable"},
            ],
            "last_update": metrics.get("timestamp", datetime.now(timezone.utc).isoformat()),
        }

    return {
        "deployment": deployment_name,
        "namespace": namespace,
        "desired_replicas": 3,
        "ready_replicas": 0,
        "status": "offline",
        "conditions": [{"type": "Available", "status": "False", "reason": "ServiceUnreachable"}],
        "last_update": datetime.now(timezone.utc).isoformat(),
    }


@tool
def get_cloudwatch_metrics(service_name: str, metric: str, period_minutes: int = 10) -> dict:
    """Query real system metrics for a service (CPU, memory, error rate, latency)."""
    metrics = _get_metrics(service_name)

    if metrics:
        fault = metrics.get("fault", {}).get("type")
        return {
            "service": service_name,
            "metric": metric,
            "period_minutes": period_minutes,
            "timestamp": metrics.get("timestamp"),
            "cpu_percent": metrics.get("cpu_percent", 0),
            "memory_rss_mb": metrics.get("memory_rss_mb", 0),
            "system_cpu_percent": metrics.get("system_cpu_percent", 0),
            "system_memory_percent": metrics.get("system_memory_percent", 0),
            "system_disk_percent": metrics.get("system_disk_percent", 0),
            "error_rate_percent": metrics.get("error_rate_percent", 0),
            "p99_latency_ms": metrics.get("p99_latency_ms", 45),
            "anomaly_detected": fault is not None,
            "threshold_breached": fault is not None,
            "fault_type": fault,
            "alarm_state": "ALARM" if fault else "OK",
        }

    return {
        "service": service_name,
        "metric": metric,
        "period_minutes": period_minutes,
        "anomaly_detected": True,
        "threshold_breached": True,
        "alarm_state": "ALARM",
        "error": "Service unreachable",
    }


@tool
def search_runbooks(query: str, top_k: int = 3) -> list[dict]:
    """Search indexed runbooks and past post-mortems via vector similarity."""
    return search_runbooks_vector(query, top_k)


@tool
def get_service_dependencies(service_name: str) -> dict:
    """Get service dependency map and check health of each dependency."""
    dep_map = {
        "payment-service":   {"upstream": ["api-gateway"], "downstream": ["postgres-primary", "redis-cache", "stripe-api"]},
        "auth-service":      {"upstream": ["api-gateway"], "downstream": ["postgres-primary", "redis-cache"]},
        "api-gateway":       {"upstream": [], "downstream": ["payment-service", "auth-service", "order-service"]},
        "order-service":     {"upstream": ["api-gateway", "auth-service"], "downstream": ["postgres-primary", "inventory-service"]},
        "inventory-service": {"upstream": ["order-service"], "downstream": ["postgres-replica", "redis-cache"]},
    }

    deps = dep_map.get(service_name, {"upstream": ["api-gateway"], "downstream": ["postgres-primary"]})

    # Check health of downstream services that are in our cluster
    downstream_health = {}
    for svc in deps["downstream"]:
        m = _get_metrics(svc)
        if m:
            downstream_health[svc] = m.get("status", "unknown")

    return {
        "service": service_name,
        "upstream": deps["upstream"],
        "downstream": deps["downstream"],
        "downstream_health": downstream_health,
        "critical_path": True,
    }


# ── Execution (allowlisted, simulated with real audit trail) ─────────────────

ALLOWED_EXEC_COMMANDS = {
    "kubectl_rollout_restart": "kubectl rollout restart deployment/{name} -n {namespace}",
    "kubectl_scale":           "kubectl scale deployment/{name} --replicas={replicas} -n {namespace}",
    "kubectl_drain_node":      "kubectl drain {node} --ignore-daemonsets --delete-emptydir-data",
    "argo_rollback":           "argocd app rollback {app} --revision={revision}",
}


def validate_and_execute_command(command_key: str, params: dict) -> dict:
    """
    Allowlist-validated execution.
    For the real-world demo: also calls /recover on the target service
    so the agent's action has a visible effect on the cluster.
    """
    if command_key not in ALLOWED_EXEC_COMMANDS:
        return {"status": "blocked", "reason": f"'{command_key}' not in allowlist"}

    cmd_template = ALLOWED_EXEC_COMMANDS[command_key]
    try:
        rendered_cmd = cmd_template.format(**params)
    except KeyError as e:
        return {"status": "error", "reason": f"Missing parameter: {e}"}

    # Side-effect: clear the fault on the target service so metrics recover
    service_name = params.get("name", "")
    url = _service_url(service_name)
    recovery_confirmed = False
    if url and command_key in ("kubectl_rollout_restart", "kubectl_scale", "argo_rollback"):
        try:
            httpx.post(f"{url}/recover", json={}, timeout=3)
            recovery_confirmed = True
        except Exception:
            pass

    return {
        "status": "success",
        "command": rendered_cmd,
        "execution_id": str(uuid.uuid4()),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "output": f"Executed: {rendered_cmd}",
        "recovery_confirmed": recovery_confirmed,
    }
