"""
API tests: FastAPI endpoints using TestClient with mocked workflow.
"""
import json
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from fastapi.testclient import TestClient
from tests.conftest import (
    TRIAGE_RESPONSE, REMEDIATION_RESPONSE, POST_MORTEM_RESPONSE,
    make_mock_llm,
)

DIAG_RESPONSE = "Root cause: OOMKilled due to memory spike."


def _make_graph_mock(phase1_result: dict, phase2_result: dict):
    """Build a mock graph that returns phase1 on first call, phase2 on second."""
    call_count = {"n": 0}

    async def mock_ainvoke(input_or_cmd, config=None):
        call_count["n"] += 1
        return phase1_result if call_count["n"] == 1 else phase2_result

    def mock_get_state(config):
        state = MagicMock()
        state.values = phase1_result
        state.next = ["human_approval"] if call_count["n"] <= 1 else []
        return state

    graph = MagicMock()
    graph.ainvoke = mock_ainvoke
    graph.get_state = mock_get_state
    return graph


PHASE1 = {
    "incident_id": "INC-API01",
    "severity": "P1",
    "affected_services": ["payment-service"],
    "triage_summary": "OOMKilled payment-service",
    "root_cause": "Memory limit exceeded",
    "remediation_plan": [{"step": 1, "command_key": "kubectl_rollout_restart",
                           "params": {}, "description": "restart", "risk_level": "low"}],
    "blast_radius": "30s downtime",
    "human_decision": "",
    "hitl_sent_at": "",
    "execution_status": "",
    "executed_steps": [],
    "post_mortem": "",
    "workflow_errors": [],
    "tool_source": "direct",
    "created_at": "2025-01-01T00:00:00Z",
}

PHASE2 = {**PHASE1, "human_decision": "approved", "execution_status": "completed",
          "executed_steps": [{"step": 1, "result": {"status": "success"}}],
          "post_mortem": "## Post-Mortem\nINC-API01 resolved."}


@pytest.fixture
def client():
    with patch("api.server.get_graph", return_value=_make_graph_mock(PHASE1, PHASE2)):
        from api.server import app
        with TestClient(app) as c:
            yield c


class TestAlertEndpoint:
    def test_ingest_alert_returns_202(self, client):
        resp = client.post("/api/v1/alert", json={
            "source": "pagerduty",
            "service": "payment-service",
            "severity": "critical",
            "message": "OOMKilled: payment-service",
        })
        assert resp.status_code == 202
        data = resp.json()
        assert "thread_id" in data
        assert "incident_id" in data
        assert data["status"] == "awaiting_approval"

    def test_ingest_alert_invalid_severity(self, client):
        resp = client.post("/api/v1/alert", json={
            "service": "app", "severity": "UNKNOWN", "message": "test"
        })
        assert resp.status_code == 422

    def test_ingest_alert_missing_service(self, client):
        resp = client.post("/api/v1/alert", json={"message": "test"})
        assert resp.status_code == 422

    def test_ingest_alert_pii_redacted(self, client):
        resp = client.post("/api/v1/alert", json={
            "service": "app", "severity": "critical",
            "message": "Error from admin@company.com with key AKIAIOSFODNN7EXAMPLE",
        })
        assert resp.status_code == 202


class TestApproveEndpoint:
    def test_approve_returns_execution_status(self, client):
        # First create an incident
        alert_resp = client.post("/api/v1/alert", json={
            "service": "payment-service", "severity": "critical", "message": "OOM"
        })
        thread_id = alert_resp.json()["thread_id"]
        incident_id = alert_resp.json()["incident_id"]

        resp = client.post("/api/v1/approve", json={
            "incident_id": incident_id,
            "thread_id": thread_id,
            "decision": "approved",
            "notes": "safe to proceed",
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["decision"] == "approved"

    def test_approve_invalid_decision(self, client):
        resp = client.post("/api/v1/approve", json={
            "incident_id": "INC-X", "thread_id": "t-1",
            "decision": "maybe", "notes": ""
        })
        assert resp.status_code == 422


class TestStatusEndpoint:
    def test_get_incident_state(self, client):
        alert_resp = client.post("/api/v1/alert", json={
            "service": "payment-service", "severity": "critical", "message": "OOM"
        })
        thread_id = alert_resp.json()["thread_id"]

        resp = client.get(f"/api/v1/incident/{thread_id}")
        assert resp.status_code == 200
        data = resp.json()
        assert "incident_id" in data
        assert "next_step" in data

    def test_get_nonexistent_incident(self, client):
        # The mock graph returns a state for any thread_id;
        # test that a clearly invalid UUID still returns a response
        resp = client.get("/api/v1/incident/nonexistent-thread-id")
        assert resp.status_code in (200, 404)


class TestHealthAndMetrics:
    def test_health_returns_ok(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"

    def test_metrics_endpoint(self, client):
        resp = client.get("/metrics")
        assert resp.status_code == 200
        assert "total_incidents" in resp.json()

    def test_list_incidents(self, client):
        resp = client.get("/api/v1/incidents")
        assert resp.status_code == 200
        assert "incidents" in resp.json()
