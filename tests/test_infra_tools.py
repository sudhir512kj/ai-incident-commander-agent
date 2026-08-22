"""Unit tests: tools/infra_tools.py and execution/engine.py"""
import pytest
from tools.infra_tools import (
    get_pod_logs, get_deployment_status, get_cloudwatch_metrics,
    get_service_dependencies, validate_and_execute_command,
)


class TestInfraTools:
    @pytest.mark.asyncio
    async def test_get_pod_logs_returns_string(self):
        result = await get_pod_logs.ainvoke({"namespace": "production", "pod_name": "app-pod-1"})
        assert isinstance(result, str)
        assert "production/app-pod-1" in result

    @pytest.mark.asyncio
    async def test_get_deployment_status_structure(self):
        result = await get_deployment_status.ainvoke(
            {"namespace": "production", "deployment_name": "payment-service"}
        )
        data = result if isinstance(result, dict) else {}
        assert "deployment" in str(result)

    @pytest.mark.asyncio
    async def test_get_cloudwatch_metrics_has_datapoints(self):
        result = await get_cloudwatch_metrics.ainvoke(
            {"service_name": "payment-service", "metric": "MemoryUtilization"}
        )
        assert "datapoints" in str(result) or "anomaly" in str(result)

    @pytest.mark.asyncio
    async def test_get_service_dependencies_has_upstream(self):
        result = await get_service_dependencies.ainvoke({"service_name": "payment-service"})
        assert "upstream" in str(result)


class TestValidateAndExecuteCommand:
    def test_allowed_rollout_restart(self):
        result = validate_and_execute_command(
            "kubectl_rollout_restart",
            {"name": "payment-service", "namespace": "production"},
        )
        assert result["status"] == "success"
        assert "kubectl rollout restart" in result["command"]

    def test_allowed_scale(self):
        result = validate_and_execute_command(
            "kubectl_scale",
            {"name": "payment-service", "namespace": "production", "replicas": 3},
        )
        assert result["status"] == "success"

    def test_blocked_unknown_command(self):
        result = validate_and_execute_command("rm_rf_everything", {})
        assert result["status"] == "blocked"

    def test_missing_param_returns_error(self):
        result = validate_and_execute_command("kubectl_rollout_restart", {"name": "app"})
        assert result["status"] == "error"
        assert "namespace" in result["reason"]

    def test_argo_rollback(self):
        result = validate_and_execute_command(
            "argo_rollback", {"app": "payment-service", "revision": "42"}
        )
        assert result["status"] == "success"
        assert "argocd" in result["command"]
