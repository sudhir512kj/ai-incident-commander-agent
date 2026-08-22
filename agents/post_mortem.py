"""Post-Mortem Generator: produces blameless post-mortem and indexes it into the knowledge base."""
import logging
from langchain_core.messages import SystemMessage, HumanMessage
from agents.state import IncidentState
from agents.llm_factory import get_llm

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are an SRE Post-Mortem writer. Generate a blameless post-mortem document.

Structure:
## Incident Summary
## Timeline
## Root Cause Analysis
## Impact
## Resolution
## Action Items (owner, deadline)
## Prevention Measures

Be concise, factual, and blameless."""


async def post_mortem_generator(state: IncidentState) -> dict:
    llm = get_llm()
    executed_summary = "\n".join(
        f"- Step {s['step']}: {s['command_key']} → {s['result']['status']}"
        for s in state.executed_steps
    ) or "No steps executed."

    try:
        response = await llm.ainvoke([
            SystemMessage(content=SYSTEM_PROMPT),
            HumanMessage(content=(
                f"Incident ID: {state.incident_id}\n"
                f"Severity: {state.severity}\n"
                f"Affected Services: {', '.join(state.affected_services)}\n"
                f"Root Cause: {state.root_cause}\n"
                f"Execution Status: {state.execution_status}\n"
                f"Steps Executed:\n{executed_summary}\n"
                f"Human Decision: {state.human_decision} — {state.human_notes}\n\n"
                "Write the post-mortem."
            )),
        ])
        post_mortem_text = response.content

        # Auto-index into knowledge base for future RAG retrieval
        try:
            from knowledge.runbook_store import _collection
            _collection.add(
                ids=[f"pm-{state.incident_id}"],
                documents=[post_mortem_text],
                metadatas=[{
                    "title": f"Post-Mortem: {state.incident_id} — {', '.join(state.affected_services)}",
                    "tags": f"post-mortem,{state.severity},{','.join(state.affected_services)}",
                }],
            )
            logger.info(f"Post-mortem indexed for {state.incident_id}")
        except Exception as e:
            logger.warning(f"Post-mortem indexing failed: {e}")

        return {"post_mortem": post_mortem_text, "messages": [response]}
    except Exception as e:
        logger.error(f"Post-mortem generation error: {e}")
        return {
            "post_mortem": f"Post-mortem generation failed for {state.incident_id}: {e}",
            "workflow_errors": [f"post_mortem_error: {e}"],
        }
