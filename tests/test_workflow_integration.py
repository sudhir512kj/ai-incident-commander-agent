"""
Integration tests: full LangGraph workflow end-to-end with mocked LLM.
No real API keys required — all LLM calls are intercepted.
"""
import pytest
from unittest.mock import patch
from tests.conftest import (
    TRIAGE_RESPONSE, REMEDIATION_RESPONSE, POST_MORTEM_RESPONSE,
    make_mock_llm,
)

DIAG_RESPONSE = "Root cause: OOMKilled due to memory spike. Runbooks: OOMKilled Pod Recovery."

ALERT = {"source": "pagerduty", "service": "payment-service",
         "severity": "critical", "message": "OOMKilled"}


def _patches(diag=DIAG_RESPONSE):
    """Return a list of patch context managers for all agent LLMs."""
    return [
        patch("agents.triage_agent.get_llm", return_value=make_mock_llm(TRIAGE_RESPONSE)),
        patch("agents.diagnostics_agent.get_llm", return_value=make_mock_llm(diag)),
        patch("agents.remediation_planner.get_llm", return_value=make_mock_llm(REMEDIATION_RESPONSE)),
        patch("agents.post_mortem.get_llm", return_value=make_mock_llm(POST_MORTEM_RESPONSE)),
    ]


async def _run_to_hitl(graph, thread_id: str) -> dict:
    config = {"configurable": {"thread_id": thread_id}}
    return await graph.ainvoke({"alert_payload": ALERT}, config=config)


async def _resume(graph, thread_id: str, decision: str) -> dict:
    from langgraph.types import Command
    config = {"configurable": {"thread_id": thread_id}}
    return await graph.ainvoke(
        Command(resume={"human_decision": decision, "human_notes": "test"}),
        config=config,
    )


class TestWorkflowIntegration:
    @pytest.mark.asyncio
    async def test_workflow_reaches_hitl_interrupt(self, tmp_path, monkeypatch):
        """Workflow pauses at human_approval after triage→diag→plan."""
        monkeypatch.chdir(tmp_path)
        from orchestrator import build_graph

        with _patches()[0], _patches()[1], _patches()[2], _patches()[3]:
            graph = build_graph()
            result = await _run_to_hitl(graph, "t-001")

        assert result.get("incident_id") == "INC-TEST01"
        assert result.get("severity") == "P1"
        assert result.get("remediation_plan", []) != []
        # post_mortem not yet generated (paused at HITL)
        assert result.get("post_mortem", "") == ""

        state = graph.get_state({"configurable": {"thread_id": "t-001"}})
        assert "human_approval" in [str(n) for n in state.next]

    @pytest.mark.asyncio
    async def test_workflow_approved_completes_fully(self, tmp_path, monkeypatch):
        """After approval, execution runs and post-mortem is generated."""
        monkeypatch.chdir(tmp_path)
        from orchestrator import build_graph

        with _patches()[0], _patches()[1], _patches()[2], _patches()[3]:
            graph = build_graph()
            await _run_to_hitl(graph, "t-002")

            # Inject human_decision into state then resume
            graph.update_state(
                {"configurable": {"thread_id": "t-002"}},
                {"human_decision": "approved", "human_notes": "safe to proceed"},
            )
            final = await graph.ainvoke(None, config={"configurable": {"thread_id": "t-002"}})

        assert final.get("execution_status") == "completed"
        assert len(final.get("executed_steps", [])) >= 1
        assert final.get("post_mortem", "") != ""

    @pytest.mark.asyncio
    async def test_workflow_rejected_skips_execution(self, tmp_path, monkeypatch):
        """After rejection, execution is skipped but post-mortem is still generated."""
        monkeypatch.chdir(tmp_path)
        from orchestrator import build_graph

        with _patches()[0], _patches()[1], _patches()[2], _patches()[3]:
            graph = build_graph()
            await _run_to_hitl(graph, "t-003")

            graph.update_state(
                {"configurable": {"thread_id": "t-003"}},
                {"human_decision": "rejected", "human_notes": "not safe"},
            )
            final = await graph.ainvoke(None, config={"configurable": {"thread_id": "t-003"}})

        # When rejected, execution node is skipped entirely — execution_status stays empty
        assert final.get("human_decision") == "rejected"
        assert final.get("executed_steps", []) == []
        assert final.get("post_mortem", "") != ""

    @pytest.mark.asyncio
    async def test_workflow_state_persists_across_resume(self, tmp_path, monkeypatch):
        """All phase-1 state (triage/diag/plan) is intact after resume."""
        monkeypatch.chdir(tmp_path)
        from orchestrator import build_graph

        with _patches()[0], _patches()[1], _patches()[2], _patches()[3]:
            graph = build_graph()
            await _run_to_hitl(graph, "t-004")

            graph.update_state(
                {"configurable": {"thread_id": "t-004"}},
                {"human_decision": "approved", "human_notes": "ok"},
            )
            final = await graph.ainvoke(None, config={"configurable": {"thread_id": "t-004"}})

        assert final.get("incident_id") == "INC-TEST01"
        assert final.get("root_cause", "") != ""
        assert final.get("remediation_plan", []) != []
        assert final.get("execution_status") == "completed"
        assert final.get("post_mortem", "") != ""
