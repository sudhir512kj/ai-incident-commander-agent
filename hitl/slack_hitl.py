"""Human-in-the-Loop: sends Slack approval request and waits for decision."""
import os
import json
import logging
from datetime import datetime, timezone
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from agents.state import IncidentState

logger = logging.getLogger(__name__)


def build_approval_blocks(state: IncidentState) -> list[dict]:
    plan_text = "\n".join(
        f"{s['step']}. `{s['command_key']}` — {s['description']} (risk: {s.get('risk_level','?')})"
        for s in state.remediation_plan
    ) or "_No steps planned_"
    return [
        {"type": "header", "text": {"type": "plain_text", "text": f"🚨 Incident Approval Required: {state.incident_id}"}},
        {"type": "section", "fields": [
            {"type": "mrkdwn", "text": f"*Severity:* {state.severity}"},
            {"type": "mrkdwn", "text": f"*Services:* {', '.join(state.affected_services)}"},
        ]},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Root Cause:*\n{state.root_cause[:500]}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Remediation Plan:*\n{plan_text}"}},
        {"type": "section", "text": {"type": "mrkdwn", "text": f"*Blast Radius:* {state.blast_radius}"}},
        {"type": "divider"},
        {"type": "actions", "block_id": f"hitl_{state.incident_id}", "elements": [
            {"type": "button", "text": {"type": "plain_text", "text": "✅ Approve"},
             "style": "primary", "action_id": "approve_remediation",
             "value": json.dumps({"incident_id": state.incident_id, "decision": "approved"})},
            {"type": "button", "text": {"type": "plain_text", "text": "❌ Reject"},
             "style": "danger", "action_id": "reject_remediation",
             "value": json.dumps({"incident_id": state.incident_id, "decision": "rejected"})},
        ]},
    ]


def send_approval_request(state: IncidentState) -> bool:
    token = os.getenv("SLACK_BOT_TOKEN", "")
    channel = os.getenv("SLACK_APPROVAL_CHANNEL", "#incidents")

    if not token or token.startswith("xoxb-your"):
        print("\n" + "=" * 60)
        print(f"[HITL] APPROVAL REQUIRED: {state.incident_id}")
        print(f"  Severity : {state.severity}")
        print(f"  Services : {', '.join(state.affected_services)}")
        print(f"  Summary  : {state.triage_summary[:200]}")
        print(f"  Root Cause: {state.root_cause[:300]}")
        print("  Remediation Plan:")
        for s in state.remediation_plan:
            print(f"    {s['step']}. {s['command_key']} — {s['description']}")
        print(f"  Blast Radius: {state.blast_radius}")
        print("=" * 60 + "\n")
        return True

    try:
        WebClient(token=token).chat_postMessage(
            channel=channel,
            text=f"Incident {state.incident_id} requires approval",
            blocks=build_approval_blocks(state),
        )
        return True
    except SlackApiError as e:
        logger.error(f"Slack error: {e.response['error']}")
        return False


async def human_approval_node(state: IncidentState) -> dict:
    """LangGraph interrupt node — sends notification and records timestamp."""
    send_approval_request(state)
    return {"hitl_sent_at": datetime.now(timezone.utc).isoformat()}
