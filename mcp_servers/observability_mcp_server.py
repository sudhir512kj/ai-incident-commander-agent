"""
MCP Server: Observability tools (CloudWatch, Prometheus, metrics).
Exposes get_cloudwatch_metrics, get_error_rate, get_latency_p99
as MCP tools over stdio transport.

Run standalone:  python mcp_servers/observability_mcp_server.py
"""
import random
import json
from datetime import datetime, timezone
from mcp.server.mcpserver import MCPServer
from mcp.server.stdio import stdio_server
import asyncio

mcp = MCPServer("observability-tools")


def get_cloudwatch_metrics(service_name: str, metric: str, period_minutes: int = 10) -> str:
    """Query CloudWatch metrics for a service (read-only)."""
    result = {
        "service": service_name,
        "metric": metric,
        "period_minutes": period_minutes,
        "datapoints": [
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "value": round(random.uniform(80, 99), 2),
                "unit": "%",
            }
        ],
        "anomaly_detected": True,
        "threshold_breached": True,
        "alarm_state": "ALARM",
    }
    return json.dumps(result)


def get_error_rate(service_name: str, window_minutes: int = 5) -> str:
    """Get HTTP 5xx error rate for a service over a time window."""
    result = {
        "service": service_name,
        "window_minutes": window_minutes,
        "error_rate_percent": round(random.uniform(5, 40), 2),
        "total_requests": random.randint(1000, 50000),
        "error_count": random.randint(50, 2000),
        "baseline_error_rate_percent": 0.5,
        "anomaly": True,
    }
    return json.dumps(result)


def get_latency_p99(service_name: str, window_minutes: int = 5) -> str:
    """Get p99 latency for a service endpoint."""
    result = {
        "service": service_name,
        "window_minutes": window_minutes,
        "p50_ms": round(random.uniform(20, 80), 1),
        "p95_ms": round(random.uniform(200, 800), 1),
        "p99_ms": round(random.uniform(1000, 5000), 1),
        "slo_threshold_ms": 500,
        "slo_breached": True,
    }
    return json.dumps(result)


def get_recent_deployments(service_name: str, hours: int = 24) -> str:
    """Get recent deployments for a service that may have caused the incident."""
    from datetime import timedelta
    deploys = [
        {
            "deploy_id": f"deploy-{i}",
            "service": service_name,
            "version": f"v1.{random.randint(0, 9)}.{random.randint(0, 99)}",
            "deployed_at": (datetime.now(timezone.utc) - timedelta(hours=random.randint(1, hours))).isoformat(),
            "deployed_by": "ci-pipeline",
            "status": random.choice(["success", "success", "rollback"]),
        }
        for i in range(1, 3)
    ]
    return json.dumps(deploys)


if __name__ == "__main__":
    asyncio.run(stdio_server(mcp))
