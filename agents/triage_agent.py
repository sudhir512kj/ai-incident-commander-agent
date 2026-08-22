"""Triage Agent: parses alerts, deduplicates, and correlates signals."""
import uuid
import json
import re
import logging
from langchain_core.messages import SystemMessage, HumanMessage
from agents.state import IncidentState
from agents.llm_factory import get_llm

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a Site Reliability Engineering Triage Agent.
Given a raw alert payload, you must:
1. Assign a unique incident ID (format: INC-XXXXXX)
2. Determine severity: P1 (critical), P2 (high), P3 (medium)
3. Identify all affected services
4. Deduplicate if this is a repeat/flapping alert
5. Summarize the core issue in 2 sentences

Respond ONLY with valid JSON:
{
  "incident_id": "INC-XXXXXX",
  "severity": "P1|P2|P3",
  "affected_services": ["service1"],
  "deduplicated": false,
  "summary": "Brief summary."
}"""


async def triage_agent(state: IncidentState) -> dict:
    llm = get_llm()
    try:
        response = await llm.ainvoke([
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=f"Alert payload:\n{state.alert_payload}"),
        ])
        match = re.search(r"\{.*\}", response.content, re.DOTALL)
        if not match:
            raise ValueError("No JSON in LLM response")
        data = json.loads(match.group())
        return {
            "incident_id": data.get("incident_id", f"INC-{uuid.uuid4().hex[:6].upper()}"),
            "severity": data.get("severity", "P2"),
            "affected_services": data.get("affected_services", []),
            "deduplicated": data.get("deduplicated", False),
            "triage_summary": data.get("summary", ""),
            "messages": [response],
        }
    except Exception as e:
        logger.error(f"Triage agent error: {e}")
        svc = state.alert_payload.get("service", "unknown")
        return {
            "incident_id": f"INC-{uuid.uuid4().hex[:6].upper()}",
            "severity": "P2",
            "affected_services": [svc],
            "deduplicated": False,
            "triage_summary": f"Auto-triage fallback: {state.alert_payload.get('message', '')}",
            "workflow_errors": [f"triage_error: {e}"],
        }
