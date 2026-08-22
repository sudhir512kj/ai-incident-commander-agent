from typing import Annotated, Optional
from datetime import datetime, timezone
from pydantic import BaseModel, Field
from langgraph.graph.message import add_messages


class IncidentState(BaseModel):
    # Input
    alert_payload: dict = Field(default_factory=dict)

    # Triage outputs
    incident_id: str = ""
    severity: str = ""
    affected_services: list[str] = Field(default_factory=list)
    deduplicated: bool = False
    triage_summary: str = ""

    # Diagnostics outputs
    root_cause: str = ""
    logs_summary: str = ""
    relevant_runbooks: list[str] = Field(default_factory=list)

    # Remediation plan
    remediation_plan: list[dict] = Field(default_factory=list)
    blast_radius: str = ""

    # HITL
    human_decision: str = ""   # approved | rejected
    human_notes: str = ""
    hitl_sent_at: str = ""

    # Execution
    executed_steps: list[dict] = Field(default_factory=list)
    execution_status: str = ""

    # Post-mortem
    post_mortem: str = ""

    # Workflow metadata
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    workflow_errors: list[str] = Field(default_factory=list)
    tool_source: str = "mcp"   # mcp | direct

    # Conversation messages (for agent reasoning)
    messages: Annotated[list, add_messages] = Field(default_factory=list)

    class Config:
        arbitrary_types_allowed = True
