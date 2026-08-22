"""Remediation Planner Agent: synthesizes diagnostics into a step-by-step action plan."""
import json
import re
import logging
from langchain_core.messages import SystemMessage, HumanMessage
from agents.state import IncidentState
from agents.llm_factory import get_llm
from guardrails.safety import validate_remediation_plan

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a Remediation Planner for a production SRE team.
Given the root cause and relevant runbooks, create a precise remediation plan.

Rules:
- Only include safe, reversible actions
- Each step must have: command_key (from allowlist), params, description, risk_level
- Allowed command_keys: kubectl_rollout_restart, kubectl_scale, kubectl_drain_node, argo_rollback
- Estimate blast_radius: services/users impacted during remediation

Respond ONLY with valid JSON:
{
  "remediation_plan": [
    {
      "step": 1,
      "command_key": "kubectl_rollout_restart",
      "params": {"name": "payment-service", "namespace": "production"},
      "description": "Restart payment-service pods to clear OOM state",
      "risk_level": "low"
    }
  ],
  "blast_radius": "Payment service (~2000 req/min) will have ~30s rolling restart downtime"
}"""


async def remediation_planner_agent(state: IncidentState) -> dict:
    llm = get_llm()
    try:
        response = await llm.ainvoke([
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=(
                f"Incident: {state.incident_id}\n"
                f"Root cause: {state.root_cause}\n"
                f"Relevant runbooks: {', '.join(state.relevant_runbooks)}\n"
                f"Affected services: {', '.join(state.affected_services)}\n\n"
                "Generate the remediation plan."
            )),
        ])

        match = re.search(r"\{.*\}", response.content, re.DOTALL)
        if not match:
            raise ValueError("No JSON in LLM response")

        data = json.loads(match.group())
        plan = data.get("remediation_plan", [])

        is_safe, issues = validate_remediation_plan(plan)
        if not is_safe:
            logger.warning(f"Unsafe steps removed: {issues}")
            plan = [s for i, s in enumerate(plan) if f"Step {i+1}" not in str(issues)]

        return {
            "remediation_plan": plan,
            "blast_radius": data.get("blast_radius", "Unknown"),
            "messages": [response],
        }
    except Exception as e:
        logger.error(f"Remediation planner error: {e}")
        # Safe fallback plan
        svc = state.affected_services[0] if state.affected_services else "unknown-service"
        return {
            "remediation_plan": [{
                "step": 1,
                "command_key": "kubectl_rollout_restart",
                "params": {"name": svc, "namespace": "production"},
                "description": f"Fallback: restart {svc} to recover from incident",
                "risk_level": "low",
            }],
            "blast_radius": f"Service {svc} will have brief rolling restart",
            "workflow_errors": [f"planner_error: {e}"],
        }
