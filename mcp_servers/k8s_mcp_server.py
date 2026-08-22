"""
MCP Server: Kubernetes read-only tools.
Exposes get_pod_logs, get_deployment_status, get_service_dependencies
as MCP tools over stdio transport.

Run standalone:  python mcp_servers/k8s_mcp_server.py
"""
import random
import json
from datetime import datetime, timezone
from mcp.server.mcpserver import MCPServer
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent
import asyncio

mcp = MCPServer("k8s-tools")


def get_pod_logs(namespace: str, pod_name: str, tail_lines: int = 50) -> str:
    """Fetch recent logs from a Kubernetes pod (read-only)."""
    mock_errors = [
        "OOMKilled: container exceeded memory limit 512Mi",
        "CrashLoopBackOff: back-off 5m0s restarting failed container",
        "Error: ECONNREFUSED 10.0.0.5:5432 - database connection refused",
        "FATAL: too many connections for role 'app_user'",
        "Warning: Liveness probe failed: HTTP probe failed with statuscode: 503",
    ]
    lines = random.sample(mock_errors, min(2, len(mock_errors)))
    return (
        f"[{datetime.now(timezone.utc).isoformat()}] Pod: {namespace}/{pod_name}\n"
        + "\n".join(f"  ERROR {e}" for e in lines)
    )


def get_deployment_status(namespace: str, deployment_name: str) -> str:
    """Get Kubernetes deployment rollout status (read-only)."""
    status = {
        "deployment": deployment_name,
        "namespace": namespace,
        "desired_replicas": 3,
        "ready_replicas": random.randint(0, 2),
        "conditions": [
            {"type": "Available", "status": "False", "reason": "MinimumReplicasUnavailable"},
            {"type": "Progressing", "status": "True", "reason": "ReplicaSetUpdated"},
        ],
        "last_update": datetime.now(timezone.utc).isoformat(),
    }
    return json.dumps(status)


def get_service_dependencies(service_name: str) -> str:
    """Get upstream/downstream service dependency map (read-only)."""
    deps = {
        "service": service_name,
        "upstream": ["api-gateway", "auth-service"],
        "downstream": ["postgres-primary", "redis-cache", "notification-service"],
        "critical_path": True,
        "slo_target": "99.9%",
    }
    return json.dumps(deps)


def list_pods(namespace: str) -> str:
    """List all pods in a namespace with their status (read-only)."""
    pods = [
        {"name": f"{namespace}-pod-{i}", "status": random.choice(["Running", "CrashLoopBackOff", "OOMKilled"]),
         "restarts": random.randint(0, 10), "age": f"{random.randint(1, 60)}m"}
        for i in range(1, 4)
    ]
    return json.dumps(pods)


if __name__ == "__main__":
    asyncio.run(stdio_server(mcp))
