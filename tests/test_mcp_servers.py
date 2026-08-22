"""Unit tests: MCP server tool functions (called directly, not via transport)."""
import json
import pytest


class TestK8sMcpServer:
    def test_get_pod_logs_returns_string(self):
        from mcp_servers.k8s_mcp_server import get_pod_logs
        result = get_pod_logs("production", "app-pod-1")
        assert isinstance(result, str)
        assert "production/app-pod-1" in result

    def test_get_deployment_status_is_valid_json(self):
        from mcp_servers.k8s_mcp_server import get_deployment_status
        result = get_deployment_status("production", "payment-service")
        data = json.loads(result)
        assert data["deployment"] == "payment-service"
        assert "ready_replicas" in data

    def test_get_service_dependencies_has_upstream(self):
        from mcp_servers.k8s_mcp_server import get_service_dependencies
        result = get_service_dependencies("payment-service")
        data = json.loads(result)
        assert "upstream" in data
        assert "downstream" in data

    def test_list_pods_returns_list(self):
        from mcp_servers.k8s_mcp_server import list_pods
        result = list_pods("production")
        data = json.loads(result)
        assert isinstance(data, list)
        assert len(data) > 0


class TestObservabilityMcpServer:
    def test_get_cloudwatch_metrics_structure(self):
        from mcp_servers.observability_mcp_server import get_cloudwatch_metrics
        result = get_cloudwatch_metrics("payment-service", "MemoryUtilization")
        data = json.loads(result)
        assert data["service"] == "payment-service"
        assert "datapoints" in data
        assert data["anomaly_detected"] is True

    def test_get_error_rate_has_rate(self):
        from mcp_servers.observability_mcp_server import get_error_rate
        result = get_error_rate("payment-service")
        data = json.loads(result)
        assert 0 <= data["error_rate_percent"] <= 100

    def test_get_latency_p99_has_slo_breach(self):
        from mcp_servers.observability_mcp_server import get_latency_p99
        result = get_latency_p99("payment-service")
        data = json.loads(result)
        assert "p99_ms" in data
        assert "slo_breached" in data

    def test_get_recent_deployments_returns_list(self):
        from mcp_servers.observability_mcp_server import get_recent_deployments
        result = get_recent_deployments("payment-service")
        data = json.loads(result)
        assert isinstance(data, list)


class TestRunbookMcpServer:
    def test_search_runbooks_returns_results(self):
        from mcp_servers.runbook_mcp_server import search_runbooks
        result = search_runbooks("OOMKilled memory pod")
        data = json.loads(result)
        assert isinstance(data, list)
        assert len(data) >= 1

    def test_get_runbook_by_id_found(self):
        from mcp_servers.runbook_mcp_server import get_runbook_by_id
        result = get_runbook_by_id("rb-001")
        data = json.loads(result)
        assert data["id"] == "rb-001"
        assert "OOMKilled" in data["title"]

    def test_get_runbook_by_id_not_found(self):
        from mcp_servers.runbook_mcp_server import get_runbook_by_id
        result = get_runbook_by_id("rb-nonexistent")
        data = json.loads(result)
        assert "error" in data

    def test_list_runbook_categories(self):
        from mcp_servers.runbook_mcp_server import list_runbook_categories
        result = list_runbook_categories()
        data = json.loads(result)
        assert "categories" in data
        assert data["total_runbooks"] >= 4

    def test_add_post_mortem_indexes_successfully(self):
        import uuid
        from mcp_servers.runbook_mcp_server import add_post_mortem
        unique_id = uuid.uuid4().hex[:8]
        result = add_post_mortem(
            incident_id=unique_id,
            title="Test Post-Mortem",
            content="Root cause: test. Resolution: fixed.",
            tags="test,unit",
        )
        data = json.loads(result)
        assert data["status"] == "indexed"
