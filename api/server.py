"""FastAPI backend: alert ingestion, HITL resume, status, Slack webhook, and metrics endpoints."""
import os
import uuid
import logging
from datetime import datetime, timezone
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, field_validator
from langgraph.types import Command
from orchestrator import get_graph
from guardrails.safety import redact_pii

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="AI Incident Commander",
    version="2.0.0",
    description="Autonomous SRE incident response with MCP tools, HITL gates, and safety guardrails",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# In-memory incident registry (thread_id → incident_id mapping for Slack webhook)
_incident_registry: dict[str, str] = {}


@app.middleware("http")
async def add_request_id(request: Request, call_next):
    request_id = str(uuid.uuid4())[:8]
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled error on {request.url}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": str(exc)},
    )


# ── Request/Response Models ──────────────────────────────────────────────────

class AlertPayload(BaseModel):
    source: str = "pagerduty"
    service: str
    severity: str = "critical"
    message: str
    metadata: dict = {}

    @field_validator("severity")
    @classmethod
    def validate_severity(cls, v):
        if v not in ("critical", "high", "medium", "low"):
            raise ValueError("severity must be critical|high|medium|low")
        return v


class HITLDecision(BaseModel):
    incident_id: str
    thread_id: str
    decision: str
    notes: str = ""

    @field_validator("decision")
    @classmethod
    def validate_decision(cls, v):
        if v not in ("approved", "rejected"):
            raise ValueError("decision must be approved|rejected")
        return v


# ── Endpoints ────────────────────────────────────────────────────────────────

@app.post("/api/v1/alert", status_code=status.HTTP_202_ACCEPTED)
async def ingest_alert(payload: AlertPayload):
    """Ingest a new alert and start the incident workflow."""
    thread_id = str(uuid.uuid4())
    graph = get_graph()

    alert_dict = {
        "source": payload.source,
        "service": payload.service,
        "severity": payload.severity,
        "message": redact_pii(payload.message),
        "metadata": payload.metadata,
        "ingested_at": datetime.now(timezone.utc).isoformat(),
    }

    config = {"configurable": {"thread_id": thread_id}}
    result = await graph.ainvoke({"alert_payload": alert_dict}, config=config)

    incident_id = result.get("incident_id", "")
    _incident_registry[incident_id] = thread_id

    logger.info(f"Incident {incident_id} created | thread={thread_id} | severity={result.get('severity')}")
    return {
        "thread_id": thread_id,
        "incident_id": incident_id,
        "severity": result.get("severity"),
        "affected_services": result.get("affected_services"),
        "triage_summary": result.get("triage_summary"),
        "status": "awaiting_approval",
        "approve_url": f"/api/v1/approve",
        "status_url": f"/api/v1/incident/{thread_id}",
    }


@app.post("/api/v1/approve")
async def submit_decision(decision: HITLDecision):
    """Submit human approval or rejection for a pending incident."""
    graph = get_graph()
    config = {"configurable": {"thread_id": decision.thread_id}}

    # Verify incident exists
    state = graph.get_state(config)
    if not state or not state.values:
        raise HTTPException(status_code=404, detail=f"Incident thread {decision.thread_id} not found")

    result = await graph.ainvoke(
        Command(resume={"human_decision": decision.decision, "human_notes": decision.notes}),
        config=config,
    )

    logger.info(f"Incident {decision.incident_id} {decision.decision} | thread={decision.thread_id}")
    return {
        "incident_id": decision.incident_id,
        "decision": decision.decision,
        "execution_status": result.get("execution_status"),
        "executed_steps": len(result.get("executed_steps", [])),
        "post_mortem_preview": result.get("post_mortem", "")[:600],
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/api/v1/incident/{thread_id}")
async def get_incident_state(thread_id: str):
    """Get full current state of an incident workflow."""
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id}}
    state = graph.get_state(config)
    if not state or not state.values:
        raise HTTPException(status_code=404, detail="Incident not found")
    v = state.values
    return {
        "incident_id": v.get("incident_id"),
        "severity": v.get("severity"),
        "affected_services": v.get("affected_services"),
        "triage_summary": v.get("triage_summary"),
        "root_cause": v.get("root_cause", "")[:400],
        "remediation_plan": v.get("remediation_plan"),
        "blast_radius": v.get("blast_radius"),
        "human_decision": v.get("human_decision"),
        "hitl_sent_at": v.get("hitl_sent_at"),
        "execution_status": v.get("execution_status"),
        "executed_steps": len(v.get("executed_steps", [])),
        "post_mortem": v.get("post_mortem", "")[:800],
        "workflow_errors": v.get("workflow_errors", []),
        "tool_source": v.get("tool_source"),
        "created_at": v.get("created_at"),
        "next_step": [str(n) for n in state.next],
    }


@app.get("/api/v1/incidents")
async def list_incidents():
    """List all tracked incidents (from in-memory registry)."""
    return {"incidents": [
        {"incident_id": inc_id, "thread_id": thread_id}
        for inc_id, thread_id in _incident_registry.items()
    ], "total": len(_incident_registry)}


@app.post("/api/v1/slack/actions")
async def slack_actions(request: Request):
    """Handle Slack interactive button clicks (Approve/Reject)."""
    import json
    from urllib.parse import parse_qs
    body = await request.body()
    parsed = parse_qs(body.decode())
    payload = json.loads(parsed.get("payload", ["{}"])[0])

    actions = payload.get("actions", [])
    if not actions:
        return {"ok": True}

    action = actions[0]
    value = json.loads(action.get("value", "{}"))
    incident_id = value.get("incident_id", "")
    raw_decision = value.get("decision", "rejected")

    thread_id = _incident_registry.get(incident_id) or value.get("thread_id", incident_id)
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id}}
    await graph.ainvoke(
        Command(resume={"human_decision": raw_decision, "human_notes": "via Slack"}),
        config=config,
    )
    return {"ok": True, "incident_id": incident_id, "decision": raw_decision}


@app.get("/api/v1/audit")
async def get_audit_log(limit: int = 50):
    """Return recent audit log entries."""
    import os
    audit_file = "audit_log.jsonl"
    if not os.path.exists(audit_file):
        return {"entries": [], "total": 0}
    with open(audit_file) as f:
        lines = f.readlines()
    entries = [json.loads(l) for l in lines[-limit:] if l.strip()]
    return {"entries": entries, "total": len(lines)}


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "version": "2.0.0",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@app.get("/metrics")
async def metrics():
    """Basic operational metrics."""
    import os
    audit_count = 0
    if os.path.exists("audit_log.jsonl"):
        with open("audit_log.jsonl") as f:
            audit_count = sum(1 for _ in f)
    return {
        "total_incidents": len(_incident_registry),
        "total_audit_entries": audit_count,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
