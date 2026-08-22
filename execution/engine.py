"""Execution Engine: validates, executes approved steps, writes audit logs, indexes post-mortem."""
import json
import logging
from datetime import datetime, timezone
from agents.state import IncidentState
from tools.infra_tools import validate_and_execute_command
from guardrails.safety import redact_pii

logger = logging.getLogger(__name__)
AUDIT_LOG_FILE = "audit_log.jsonl"


def _write_audit(record: dict):
    record["log_timestamp"] = datetime.now(timezone.utc).isoformat()
    with open(AUDIT_LOG_FILE, "a") as f:
        f.write(json.dumps(record) + "\n")


async def execution_engine(state: IncidentState) -> dict:
    if state.human_decision != "approved":
        _write_audit({
            "incident_id": state.incident_id,
            "event": "execution_skipped",
            "reason": f"Human decision: {state.human_decision}",
            "notes": state.human_notes,
        })
        return {"execution_status": f"skipped:{state.human_decision}", "executed_steps": []}

    executed, all_success = [], True

    for step in state.remediation_plan:
        result = validate_and_execute_command(step["command_key"], step.get("params", {}))
        _write_audit({
            "incident_id": state.incident_id,
            "event": "step_executed",
            "step": step["step"],
            "command_key": step["command_key"],
            "params": redact_pii(json.dumps(step.get("params", {}))),
            "result_status": result["status"],
            "execution_id": result.get("execution_id"),
        })
        executed.append({**step, "result": result})
        if result["status"] != "success":
            all_success = False
            logger.error(f"Step {step['step']} failed: {result.get('reason')}")
            break

    return {
        "executed_steps": executed,
        "execution_status": "completed" if all_success else "partial_failure",
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
