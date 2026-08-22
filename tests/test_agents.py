"""Unit tests: all agent nodes with mocked LLM (no real API calls)."""
import pytest
from unittest.mock import patch, AsyncMock, MagicMock
from langchain_core.messages import AIMessage
from tests.conftest import (
    make_alert_state, make_diagnosed_state, make_planned_state,
    make_approved_state, make_mock_llm,
    TRIAGE_RESPONSE, REMEDIATION_RESPONSE, POST_MORTEM_RESPONSE,
)


class TestTriageAgent:
    @pytest.mark.asyncio
    async def test_triage_parses_incident_id(self):
        with patch("agents.triage_agent.get_llm", return_value=make_mock_llm(TRIAGE_RESPONSE)):
            from agents.triage_agent import triage_agent
            result = await triage_agent(make_alert_state())
        assert result["incident_id"] == "INC-TEST01"
        assert result["severity"] == "P1"
        assert "payment-service" in result["affected_services"]

    @pytest.mark.asyncio
    async def test_triage_fallback_on_bad_llm_response(self):
        with patch("agents.triage_agent.get_llm", return_value=make_mock_llm("not json at all")):
            from agents.triage_agent import triage_agent
            result = await triage_agent(make_alert_state())
        assert result["incident_id"].startswith("INC-")
        assert result["severity"] == "P2"

    @pytest.mark.asyncio
    async def test_triage_extracts_service_from_alert(self):
        with patch("agents.triage_agent.get_llm", return_value=make_mock_llm("bad json")):
            from agents.triage_agent import triage_agent
            result = await triage_agent(make_alert_state())
        assert "payment-service" in result["affected_services"]


class TestRemediationPlanner:
    @pytest.mark.asyncio
    async def test_planner_returns_valid_plan(self):
        with patch("agents.remediation_planner.get_llm", return_value=make_mock_llm(REMEDIATION_RESPONSE)):
            from agents.remediation_planner import remediation_planner_agent
            result = await remediation_planner_agent(make_diagnosed_state())
        assert len(result["remediation_plan"]) == 1
        assert result["remediation_plan"][0]["command_key"] == "kubectl_rollout_restart"
        assert result["blast_radius"] != ""

    @pytest.mark.asyncio
    async def test_planner_fallback_on_bad_response(self):
        with patch("agents.remediation_planner.get_llm", return_value=make_mock_llm("no json here")):
            from agents.remediation_planner import remediation_planner_agent
            result = await remediation_planner_agent(make_diagnosed_state())
        # Fallback plan should still have a step
        assert len(result["remediation_plan"]) >= 1

    @pytest.mark.asyncio
    async def test_planner_filters_unsafe_steps(self):
        unsafe_plan = '{"remediation_plan": [{"step": 1, "command_key": "kubectl_rollout_restart", "params": {}, "description": "DROP TABLE users", "risk_level": "low"}], "blast_radius": "none"}'
        with patch("agents.remediation_planner.get_llm", return_value=make_mock_llm(unsafe_plan)):
            from agents.remediation_planner import remediation_planner_agent
            result = await remediation_planner_agent(make_diagnosed_state())
        # Unsafe step should be removed
        for step in result["remediation_plan"]:
            assert "DROP TABLE" not in step.get("description", "")


class TestPostMortemGenerator:
    @pytest.mark.asyncio
    async def test_post_mortem_returns_text(self):
        with patch("agents.post_mortem.get_llm", return_value=make_mock_llm(POST_MORTEM_RESPONSE)):
            from agents.post_mortem import post_mortem_generator
            result = await post_mortem_generator(make_approved_state())
        assert "post_mortem" in result
        assert len(result["post_mortem"]) > 50

    @pytest.mark.asyncio
    async def test_post_mortem_contains_incident_id(self):
        with patch("agents.post_mortem.get_llm", return_value=make_mock_llm(POST_MORTEM_RESPONSE)):
            from agents.post_mortem import post_mortem_generator
            result = await post_mortem_generator(make_approved_state())
        assert "INC-TEST01" in result["post_mortem"]
