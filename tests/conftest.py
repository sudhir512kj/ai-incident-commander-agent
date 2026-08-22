"""Shared test fixtures — mock LLM, mock tools, and test state factory."""
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from langchain_core.messages import AIMessage
from agents.state import IncidentState


# ── Mock LLM responses ───────────────────────────────────────────────────────

TRIAGE_RESPONSE = json.dumps({
    "incident_id": "INC-TEST01",
    "severity": "P1",
    "affected_services": ["payment-service"],
    "deduplicated": False,
    "summary": "Payment service is OOMKilled due to memory spike.",
})

REMEDIATION_RESPONSE = json.dumps({
    "remediation_plan": [{
        "step": 1,
        "command_key": "kubectl_rollout_restart",
        "params": {"name": "payment-service", "namespace": "production"},
        "description": "Restart payment-service to clear OOM state",
        "risk_level": "low",
    }],
    "blast_radius": "~30s rolling restart on payment-service",
})

POST_MORTEM_RESPONSE = """## Incident Summary
INC-TEST01: payment-service OOMKilled.

## Root Cause
Memory limit exceeded due to traffic spike.

## Resolution
Rolling restart cleared the OOM state.

## Action Items
- Increase memory limits (owner: platform-team, deadline: 2025-08-01)
"""


def make_mock_llm(response_text: str) -> MagicMock:
    """Return a mock LLM that always returns the given text."""
    llm = MagicMock()
    llm.ainvoke = AsyncMock(return_value=AIMessage(content=response_text))
    llm.bind_tools = MagicMock(return_value=llm)
    return llm


# ── State factory ────────────────────────────────────────────────────────────

def make_alert_state(message: str = "OOMKilled: payment-service") -> IncidentState:
    return IncidentState(alert_payload={
        "source": "pagerduty",
        "service": "payment-service",
        "severity": "critical",
        "message": message,
        "metadata": {"namespace": "production"},
    })


def make_diagnosed_state() -> IncidentState:
    return IncidentState(
        alert_payload={"service": "payment-service", "message": "OOMKilled"},
        incident_id="INC-TEST01",
        severity="P1",
        affected_services=["payment-service"],
        root_cause="Memory limit exceeded — OOMKilled after traffic spike.",
        logs_summary="Pod restarted 5 times. Memory at 98%.",
        relevant_runbooks=["OOMKilled Pod Recovery"],
    )


def make_planned_state() -> IncidentState:
    state = make_diagnosed_state()
    return state.model_copy(update={
        "remediation_plan": [{
            "step": 1,
            "command_key": "kubectl_rollout_restart",
            "params": {"name": "payment-service", "namespace": "production"},
            "description": "Restart payment-service",
            "risk_level": "low",
        }],
        "blast_radius": "~30s rolling restart",
    })


def make_approved_state() -> IncidentState:
    state = make_planned_state()
    return state.model_copy(update={
        "human_decision": "approved",
        "human_notes": "Confirmed safe to restart",
    })
