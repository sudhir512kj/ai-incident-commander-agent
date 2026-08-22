# AI Incident Commander — Complete Workflow Documentation

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Entry Point & Request Lifecycle](#2-entry-point--request-lifecycle)
3. [Shared State — IncidentState](#3-shared-state--incidentstate)
4. [LangGraph Orchestrator](#4-langgraph-orchestrator)
5. [Node 1 — Triage Agent](#5-node-1--triage-agent)
6. [Node 2 — Diagnostics Agent](#6-node-2--diagnostics-agent)
7. [Node 3 — Remediation Planner](#7-node-3--remediation-planner)
8. [Node 4 — Human Approval Gate (HITL)](#8-node-4--human-approval-gate-hitl)
9. [Node 5 — Execution Engine](#9-node-5--execution-engine)
10. [Node 6 — Post-Mortem Generator](#10-node-6--post-mortem-generator)
11. [Safety & Guardrails Layer](#11-safety--guardrails-layer)
12. [Knowledge Base — ChromaDB RAG](#12-knowledge-base--chromadb-rag)
13. [MCP Tool Architecture](#13-mcp-tool-architecture)
14. [Telemetry & Tracing](#14-telemetry--tracing)
15. [Complete Data Flow Trace](#15-complete-data-flow-trace)
16. [Error Handling & Fallbacks](#16-error-handling--fallbacks)

---

## 1. System Overview

The AI Incident Commander is a **stateful multi-agent system** built on LangGraph. It receives production alerts, autonomously investigates them using real infrastructure tools, proposes a remediation plan, gates on a mandatory human decision, executes approved actions with a full audit trail, and generates a blameless post-mortem that feeds back into the knowledge base.

The entire lifecycle — from raw alert to post-mortem — runs as a single persistent LangGraph workflow identified by a `thread_id`. The workflow can be paused mid-execution (at the human approval gate), survive server restarts (via checkpointing), and be resumed by a human operator from any interface: REST API, Slack button, or browser UI.

```
External Alert Source
        │
        ▼
  FastAPI Gateway          ← input validation, PII redaction, request ID
        │
        ▼
  LangGraph StateGraph     ← stateful, checkpointed, resumable
        │
   ┌────┴────┐
   │ triage  │             ← LLM: parse alert → structured incident
   └────┬────┘
        │
   ┌────┴──────────┐
   │  diagnostics  │       ← LLM + tools: investigate root cause
   └────┬──────────┘
        │
   ┌────┴────┐
   │ planner │             ← LLM: generate remediation plan
   └────┬────┘
        │
   ┌────┴──────────────┐
   │  human_approval   │   ← INTERRUPT: pause, notify, wait
   └────┬──────────────┘
        │
   approved?──────────────────────────────┐
        │ yes                              │ no
   ┌────┴────┐                       ┌────┴──────────┐
   │ execute │                       │  post_mortem  │
   └────┬────┘                       └───────────────┘
        │
   ┌────┴──────────┐
   │  post_mortem  │       ← LLM: write + index into ChromaDB
   └───────────────┘
```

---

## 2. Entry Point & Request Lifecycle

**File:** `main.py` → `api/server.py`

### Server Startup

`main.py` calls `uvicorn.run("api.server:app", ...)` after loading `.env`. The FastAPI app in `api/server.py` registers two middleware layers and all endpoints before accepting connections.

### Middleware Chain

Every HTTP request passes through two layers before reaching any endpoint handler:

**Layer 1 — Request ID middleware** (`add_request_id`):
```python
request_id = str(uuid.uuid4())[:8]
request.state.request_id = request_id
response.headers["X-Request-ID"] = request_id
```
Every request gets an 8-character UUID attached to its state and echoed back in the response header. This correlates logs across the entire request lifecycle.

**Layer 2 — Global exception handler** (`global_exception_handler`):
Any unhandled exception anywhere in the stack is caught here, logged with full traceback, and returned as a structured `{"error": ..., "detail": ...}` JSON response with status 500. No raw Python exceptions ever reach the client.

### Alert Ingestion — `POST /api/v1/alert`

This is the workflow entry point. The full sequence:

```
1. Pydantic validates AlertPayload
   - severity must be: critical | high | medium | low
   - service and message are required

2. thread_id = uuid4()  ← unique workflow identifier

3. alert_dict built:
   - source, service, severity, metadata copied as-is
   - message passed through redact_pii() before storage
   - ingested_at timestamp added

4. graph.ainvoke({"alert_payload": alert_dict}, config={"configurable": {"thread_id": thread_id}})
   ← starts the LangGraph workflow, runs until interrupt_before["human_approval"]

5. result returned from graph (state after triage+diagnostics+planner)

6. incident_id → thread_id stored in _incident_registry dict

7. 202 Accepted returned with thread_id, incident_id, severity, triage_summary, status="awaiting_approval"
```

The `graph.ainvoke()` call runs the first three nodes (triage, diagnostics, planner) synchronously from the caller's perspective, then pauses at the `interrupt_before=["human_approval"]` checkpoint and returns control to the API handler. The workflow state is fully persisted in the checkpointer at this point.

### Approval — `POST /api/v1/approve`

```
1. Pydantic validates HITLDecision
   - decision must be: approved | rejected

2. graph.get_state(config) verifies the thread exists and has state

3. graph.ainvoke(Command(resume={"human_decision": decision, "human_notes": notes}), config)
   ← resumes the paused workflow from the human_approval node
   ← runs: human_approval → conditional_edge → execute (or post_mortem) → post_mortem → END

4. Returns execution_status, executed_steps count, post_mortem_preview[:600]
```

The `Command(resume=...)` is LangGraph's mechanism for injecting data into a paused workflow and resuming it. The `human_decision` and `human_notes` values are merged into the `IncidentState` before the conditional edge evaluates.

---

## 3. Shared State — IncidentState

**File:** `agents/state.py`

`IncidentState` is a Pydantic `BaseModel` that serves as the single shared data structure passed between every node in the graph. LangGraph serializes and deserializes it at every checkpoint.

```python
class IncidentState(BaseModel):
    # ── Input ──────────────────────────────────────────────────────
    alert_payload: dict          # raw alert: source, service, severity, message, metadata

    # ── Triage outputs ─────────────────────────────────────────────
    incident_id: str             # "INC-A3F9B2" — LLM-assigned or UUID fallback
    severity: str                # "P1" | "P2" | "P3"
    affected_services: list[str] # ["payment-service"]
    deduplicated: bool           # True if LLM identifies this as a repeat alert
    triage_summary: str          # 2-sentence human-readable summary

    # ── Diagnostics outputs ────────────────────────────────────────
    root_cause: str              # LLM synthesis after tool investigation
    logs_summary: str            # same as root_cause (full diagnostic narrative)
    relevant_runbooks: list[str] # titles of matched runbooks from ChromaDB

    # ── Remediation plan ───────────────────────────────────────────
    remediation_plan: list[dict] # [{step, command_key, params, description, risk_level}]
    blast_radius: str            # human-readable impact estimate

    # ── HITL ───────────────────────────────────────────────────────
    human_decision: str          # "" → "approved" | "rejected"
    human_notes: str             # operator notes from approval form
    hitl_sent_at: str            # ISO timestamp when notification was sent

    # ── Execution ──────────────────────────────────────────────────
    executed_steps: list[dict]   # [{...step, result: {status, command, execution_id}}]
    execution_status: str        # "completed" | "partial_failure"

    # ── Post-mortem ────────────────────────────────────────────────
    post_mortem: str             # full markdown post-mortem document

    # ── Workflow metadata ──────────────────────────────────────────
    created_at: str              # ISO timestamp, set at state creation
    updated_at: str              # ISO timestamp, updated by execution engine
    workflow_errors: list[str]   # non-fatal errors accumulated across nodes
    tool_source: str             # "mcp" | "direct"

    # ── Agent messages ─────────────────────────────────────────────
    messages: Annotated[list, add_messages]  # LangChain message history
```

**Key design decisions:**

- All fields have defaults so any node can return a partial dict — LangGraph merges it into the existing state rather than replacing the whole object.
- `messages` uses `Annotated[list, add_messages]` — LangGraph's reducer that appends new messages rather than overwriting, preserving the full conversation history across all agents.
- `workflow_errors` accumulates non-fatal errors from any node. A triage failure doesn't abort the workflow — it appends to `workflow_errors` and continues with fallback values.
- `human_decision` starts as `""`. The conditional edge after `human_approval` reads this field to decide whether to route to `execute` or `post_mortem`.

---

## 4. LangGraph Orchestrator

**File:** `orchestrator.py`

### Graph Construction

```python
def build_graph(checkpointer=None):
    graph = StateGraph(IncidentState)

    graph.add_node("triage",          trace_agent("triage")(triage_agent))
    graph.add_node("diagnostics",     trace_agent("diagnostics")(diagnostics_agent))
    graph.add_node("planner",         trace_agent("planner")(remediation_planner_agent))
    graph.add_node("human_approval",  human_approval_node)
    graph.add_node("execute",         trace_agent("execution")(execution_engine))
    graph.add_node("post_mortem",     trace_agent("post_mortem")(post_mortem_generator))

    graph.set_entry_point("triage")
    graph.add_edge("triage",       "diagnostics")
    graph.add_edge("diagnostics",  "planner")
    graph.add_edge("planner",      "human_approval")
    graph.add_conditional_edges("human_approval", _should_execute, {
        "execute":    "execute",
        "post_mortem": "post_mortem",
    })
    graph.add_edge("execute",      "post_mortem")
    graph.add_edge("post_mortem",  END)

    return graph.compile(checkpointer=cp, interrupt_before=["human_approval"])
```

Every node function is wrapped with `trace_agent(name)` before registration. This decorator adds Langfuse tracing around the async function call without changing its signature or behavior.

### The Interrupt Mechanism

`interrupt_before=["human_approval"]` is the most important line in the orchestrator. It tells LangGraph to:

1. Run all nodes up to (but not including) `human_approval`
2. Checkpoint the full state to the checkpointer
3. Return control to the caller (the API handler)
4. Wait until `graph.ainvoke(Command(resume=...), config)` is called again

This is what makes the workflow pausable across HTTP requests. The graph is not running in a background thread — it is fully suspended, serialized to memory (or Postgres), and can be resumed minutes or hours later.

### Conditional Routing

```python
def _should_execute(state: IncidentState) -> str:
    return "execute" if state.human_decision == "approved" else "post_mortem"
```

After the `human_approval` node runs (post-resume), this function reads `state.human_decision`. If `"approved"`, the graph routes to `execute` then `post_mortem`. If anything else (including `"rejected"`), it routes directly to `post_mortem`, bypassing execution entirely.

### Checkpointer & Singleton

`MemorySaver` is used by default — an in-process dict that stores all checkpoints keyed by `thread_id`. For production, replace with `PostgresSaver` by setting `POSTGRES_URI`. The `get_graph()` singleton ensures the same compiled graph instance (and same checkpointer) is reused across all API requests in a server session.

---

## 5. Node 1 — Triage Agent

**File:** `agents/triage_agent.py`  
**Input fields read:** `alert_payload`  
**Output fields written:** `incident_id`, `severity`, `affected_services`, `deduplicated`, `triage_summary`, `messages`

### What it does

The triage agent is the first LLM call in the workflow. It takes the raw, unstructured alert payload and converts it into a structured incident record. It answers four questions: what is the unique ID for this incident, how severe is it, which services are affected, and is this a duplicate of a recent alert.

### LLM Prompt

The system prompt instructs the LLM to act as an SRE triage agent and respond **only** with a specific JSON schema:

```json
{
  "incident_id": "INC-XXXXXX",
  "severity": "P1|P2|P3",
  "affected_services": ["service1"],
  "deduplicated": false,
  "summary": "Brief summary."
}
```

The human message contains the full `alert_payload` dict. The LLM sees the source, service name, severity string, message text, and any metadata.

### Severity Mapping

The LLM maps the raw alert severity to the internal P-level system:
- `critical` → `P1`
- `high` → `P2`
- `medium` → `P3`

### JSON Extraction

The agent does not trust the LLM to return clean JSON. It uses `re.search(r"\{.*\}", response.content, re.DOTALL)` to extract the first JSON object from the response, even if the LLM wraps it in markdown code fences or adds explanatory text. Then `json.loads()` parses it.

### Fallback Path

If the LLM call fails, the JSON regex finds nothing, or `json.loads()` raises, the except block runs:

```python
return {
    "incident_id": f"INC-{uuid.uuid4().hex[:6].upper()}",
    "severity": "P2",
    "affected_services": [state.alert_payload.get("service", "unknown")],
    "deduplicated": False,
    "triage_summary": f"Auto-triage fallback: {state.alert_payload.get('message', '')}",
    "workflow_errors": [f"triage_error: {e}"],
}
```

The workflow continues with a P2 severity and the service name from the original alert. The error is recorded in `workflow_errors` but does not abort the workflow.

### State after Triage

```
incident_id:       "INC-A3F9B2"
severity:          "P1"
affected_services: ["payment-service"]
deduplicated:      false
triage_summary:    "OOMKilled event on payment-service pod, 5 restarts in 10 minutes indicating memory pressure."
messages:          [AIMessage(content='{"incident_id": ...}')]
```

---

## 6. Node 2 — Diagnostics Agent

**File:** `agents/diagnostics_agent.py`  
**Input fields read:** `incident_id`, `severity`, `affected_services`, `alert_payload`  
**Output fields written:** `root_cause`, `logs_summary`, `relevant_runbooks`, `messages`

### What it does

The diagnostics agent is the most complex node. It runs an **agentic tool-calling loop** — the LLM decides which tools to call, calls them, reads the results, and decides whether to call more tools or synthesize a conclusion. This loop runs for up to 6 iterations.

### Tool Loading

Before the loop starts, `_get_tools()` is called:

```python
async def _get_tools() -> list[BaseTool]:
    try:
        from mcp_servers.mcp_client import get_mcp_tools
        tools = await get_mcp_tools()
        if tools:
            return tools
    except Exception as e:
        logger.warning(f"MCP tool load failed: {e}")
    # Fallback to direct LangChain tools
    from tools.infra_tools import (
        get_pod_logs, get_deployment_status,
        get_cloudwatch_metrics, search_runbooks, get_service_dependencies,
    )
    return [get_pod_logs, get_deployment_status, get_cloudwatch_metrics,
            search_runbooks, get_service_dependencies]
```

It first tries to load tools from the three MCP servers (K8s, Observability, Runbook) via `langchain-mcp-adapters`. If that fails for any reason, it falls back to the five direct LangChain `@tool` functions in `tools/infra_tools.py`. Either way, the diagnostics loop gets the same tool interface.

### The Agentic Loop

```python
llm = get_llm().bind_tools(tools)
tool_map = {t.name: t for t in tools}

for _ in range(6):
    response: AIMessage = await llm.ainvoke(messages)
    messages.append(response)

    if not response.tool_calls:
        break  # LLM decided it has enough information

    for tc in response.tool_calls:
        tool_fn = tool_map.get(tc["name"])
        if tool_fn:
            result = await tool_fn.ainvoke(tc["args"])
            messages.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))
```

`bind_tools(tools)` attaches the tool schemas to the LLM so it knows what tools are available and what arguments each requires. On each iteration:

1. The LLM receives the full message history (system prompt + human message + all previous AI responses + all previous tool results)
2. It either returns `tool_calls` (wants to call one or more tools) or returns plain `content` (has reached a conclusion)
3. If `tool_calls` is non-empty, each tool is executed and its result appended as a `ToolMessage`
4. If `tool_calls` is empty, the loop breaks

A typical investigation sequence for an OOM incident:
- Iteration 1: LLM calls `get_pod_logs(namespace="production", pod_name="payment-service")`
- Iteration 2: LLM calls `get_deployment_status(namespace="production", deployment_name="payment-service")`
- Iteration 3: LLM calls `get_cloudwatch_metrics(service_name="payment-service", metric="MemoryUtilization")`
- Iteration 4: LLM calls `search_runbooks(query="OOMKilled memory limit exceeded")`
- Iteration 5: LLM calls `get_service_dependencies(service_name="payment-service")`
- Iteration 6 (or earlier): LLM returns plain text conclusion — root cause synthesis

### Available Tools

| Tool | What it reads | Key output fields |
|------|--------------|-------------------|
| `get_pod_logs` | Real log files from `realworld/logs/` | Raw log lines with ERROR/FATAL entries |
| `get_deployment_status` | Live HTTP `/metrics` from service process | `ready_replicas`, `fault_active`, `error_rate_percent` |
| `get_cloudwatch_metrics` | Live HTTP `/metrics` from service process | `cpu_percent`, `memory_rss_mb`, `alarm_state`, `fault_type` |
| `search_runbooks` | ChromaDB vector similarity search | `[{id, title, content, score}]` |
| `get_service_dependencies` | Static dep map + live downstream health | `upstream`, `downstream`, `downstream_health` |

### Runbook Title Extraction

After the loop, the agent scans all `ToolMessage` objects looking for runbook search results:

```python
for msg in messages:
    if isinstance(msg, ToolMessage):
        data = json.loads(msg.content.replace("'", '"'))
        if isinstance(data, list) and data and "title" in data[0]:
            runbook_titles = [r["title"] for r in data]
```

These titles are stored in `relevant_runbooks` and passed to the planner.

### State after Diagnostics

```
root_cause:        "The payment-service pod is experiencing OOMKilled events due to memory
                    usage exceeding the 512Mi container limit. Logs show 5 restarts in 10
                    minutes. Deployment status shows 0/3 ready replicas. CloudWatch metrics
                    confirm memory at 98%. Relevant runbook: OOMKilled Pod Recovery."
relevant_runbooks: ["OOMKilled Pod Recovery"]
messages:          [HumanMessage, AIMessage(tool_calls), ToolMessage, AIMessage(tool_calls), ...]
```

---

## 7. Node 3 — Remediation Planner

**File:** `agents/remediation_planner.py`  
**Input fields read:** `incident_id`, `root_cause`, `relevant_runbooks`, `affected_services`  
**Output fields written:** `remediation_plan`, `blast_radius`, `messages`

### What it does

The planner takes the root cause narrative and matched runbook titles from diagnostics and produces a concrete, step-by-step action plan. Every step must use a `command_key` from the pre-approved allowlist. The LLM cannot invent new commands — it can only parameterize the four approved ones.

### LLM Prompt

The system prompt hard-codes the constraint that only four `command_key` values are valid:

```
kubectl_rollout_restart  — rolling restart of a deployment
kubectl_scale            — change replica count
kubectl_drain_node       — safely evict pods from a node
argo_rollback            — roll back an ArgoCD application to a prior revision
```

Each step in the plan must carry: `step` (integer), `command_key`, `params` (dict matching the command template), `description` (human-readable), and `risk_level` (`low` | `medium` | `high`).

The human message gives the LLM: incident ID, full root cause text, runbook titles, and affected service names. The LLM synthesizes these into a JSON plan:

```json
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
}
```

### Safety Validation Pass

After JSON parsing, every step is passed through `validate_remediation_plan()` from `guardrails/safety.py`:

```python
is_safe, issues = validate_remediation_plan(plan)
if not is_safe:
    plan = [s for i, s in enumerate(plan) if f"Step {i+1}" not in str(issues)]
```

This runs `check_input_safety()` on the concatenation of each step's `command` and `description` fields, blocking any step that matches a destructive regex pattern. Unsafe steps are silently removed from the plan before it is stored in state. The issues are logged as warnings but do not abort the workflow.

### Fallback Plan

If the LLM call fails or JSON parsing fails entirely, a single safe fallback step is returned:

```python
{
    "step": 1,
    "command_key": "kubectl_rollout_restart",
    "params": {"name": svc, "namespace": "production"},
    "description": f"Fallback: restart {svc} to recover from incident",
    "risk_level": "low",
}
```

This ensures the HITL gate always has something to show the operator, even in degraded LLM conditions.

### State after Planner

```
remediation_plan: [
  {step:1, command_key:"kubectl_rollout_restart",
   params:{name:"payment-service", namespace:"production"},
   description:"Restart payment-service pods to clear OOM state",
   risk_level:"low"}
]
blast_radius: "Payment service (~2000 req/min) will have ~30s rolling restart downtime"
```

---

## 8. Node 4 — Human Approval Gate (HITL)

**File:** `hitl/slack_hitl.py`  
**Input fields read:** `incident_id`, `severity`, `affected_services`, `triage_summary`, `root_cause`, `remediation_plan`, `blast_radius`  
**Output fields written:** `hitl_sent_at`

### What it does

This node is the mandatory human checkpoint. It sends a full incident summary and remediation plan to a human operator and records when the notification was sent. The graph then **pauses** — it does not proceed until a human submits a decision via the API or Slack.

### The Two-Phase Execution

This node executes in two distinct phases separated by the LangGraph interrupt:

**Phase 1 — Before interrupt (runs automatically):**
`human_approval_node` is called, which calls `send_approval_request(state)` and returns `{"hitl_sent_at": timestamp}`. The graph checkpoints this state and suspends.

**Phase 2 — After resume (triggered by operator):**
When `POST /api/v1/approve` is called, `Command(resume={"human_decision": ..., "human_notes": ...})` injects the decision into the state. The graph resumes from the checkpoint, the conditional edge `_should_execute` reads `state.human_decision`, and routes accordingly.

### Notification Channels

**Slack (when configured):**
`send_approval_request` builds a rich Slack Block Kit message using `build_approval_blocks()`:

```python
blocks = [
    header:  "🚨 Incident Approval Required: INC-A3F9B2"
    section: Severity + Services
    section: Root Cause (truncated to 500 chars)
    section: Remediation Plan (each step with command_key + risk)
    section: Blast Radius
    divider
    actions: [✅ Approve button, ❌ Reject button]
]
```

Each button's `value` field carries `{"incident_id": "INC-A3F9B2", "decision": "approved"}` as JSON. When clicked, Slack POSTs to `POST /api/v1/slack/actions`, which calls `Command(resume=...)` to resume the graph.

**Console fallback (when Slack not configured):**
If `SLACK_BOT_TOKEN` is missing or starts with `"xoxb-your"`, the full incident summary is printed to stdout. The operator then calls `POST /api/v1/approve` manually or via the browser UI.

### Why the Graph Truly Pauses

`interrupt_before=["human_approval"]` means LangGraph checkpoints state *before* entering the `human_approval` node. When `graph.ainvoke()` is called the first time, it runs triage → diagnostics → planner, then hits the interrupt boundary and returns. The `human_approval` node has not yet run.

When `graph.ainvoke(Command(resume=...), config)` is called, LangGraph:
1. Loads the checkpoint for `thread_id`
2. Merges the `resume` dict into the state (`human_decision`, `human_notes`)
3. Runs `human_approval` node (sends notification, records `hitl_sent_at`)
4. Evaluates `_should_execute` conditional edge
5. Continues to `execute` or `post_mortem`

### State after HITL

```
human_decision: "approved"          ← injected via Command(resume=...)
human_notes:    "Confirmed OOM — safe to restart"
hitl_sent_at:   "2024-01-15T10:34:01.000Z"
```

---

## 9. Node 5 — Execution Engine

**File:** `execution/engine.py`  
**Input fields read:** `human_decision`, `incident_id`, `remediation_plan`, `human_notes`  
**Output fields written:** `executed_steps`, `execution_status`, `updated_at`

### What it does

The execution engine iterates through every step in `remediation_plan`, validates each command against the allowlist, executes it, writes an immutable audit log entry, and accumulates results. It stops immediately on the first failure.

### Guard Check

The first thing the engine does is re-verify the human decision:

```python
if state.human_decision != "approved":
    _write_audit({
        "incident_id": state.incident_id,
        "event": "execution_skipped",
        "reason": f"Human decision: {state.human_decision}",
        "notes": state.human_notes,
    })
    return {"execution_status": f"skipped:{state.human_decision}", "executed_steps": []}
```

Even though the conditional edge already routes rejected incidents away from this node, this guard is a defense-in-depth check. If somehow the node is reached with a non-approved decision, it writes an audit entry and returns without executing anything.

### Per-Step Execution Loop

```python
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
        break  # halt on first failure — do not continue
```

For each step:
1. `validate_and_execute_command` checks the `command_key` against `ALLOWED_EXEC_COMMANDS`
2. If valid, renders the command template with `params` (e.g. `kubectl rollout restart deployment/payment-service -n production`)
3. Calls `/recover` on the target service process (real-world demo side-effect)
4. Returns `{status, command, execution_id, timestamp, output, recovery_confirmed}`
5. The audit record is written with PII-redacted params
6. If `status != "success"`, the loop breaks — partial failure is recorded

### Allowlist Enforcement

```python
ALLOWED_EXEC_COMMANDS = {
    "kubectl_rollout_restart": "kubectl rollout restart deployment/{name} -n {namespace}",
    "kubectl_scale":           "kubectl scale deployment/{name} --replicas={replicas} -n {namespace}",
    "kubectl_drain_node":      "kubectl drain {node} --ignore-daemonsets --delete-emptydir-data",
    "argo_rollback":           "argocd app rollback {app} --revision={revision}",
}
```

Any `command_key` not in this dict returns `{"status": "blocked", "reason": "...not in allowlist"}`. The command template uses Python's `str.format(**params)` — if a required parameter is missing, a `KeyError` is caught and returned as `{"status": "error", "reason": "Missing parameter: ..."}`. Neither case raises an exception — both are handled as structured failure results.

### Audit Log

Every execution event is appended to `audit_log.jsonl` as a newline-delimited JSON record:

```json
{"incident_id":"INC-A3F9B2","event":"step_executed","step":1,
 "command_key":"kubectl_rollout_restart",
 "params":"{\"name\": \"payment-service\", \"namespace\": \"production\"}",
 "result_status":"success","execution_id":"uuid-...","log_timestamp":"2024-01-15T10:35:10Z"}
```

The `params` field is passed through `redact_pii()` before writing — any email addresses, AWS access keys, secrets, or internal IP addresses are replaced with `<EMAIL>`, `<AWS_ACCESS_KEY>`, `<REDACTED_SECRET>`, `<INTERNAL_IP>` respectively.

### State after Execution

```
executed_steps: [
  {step:1, command_key:"kubectl_rollout_restart",
   params:{name:"payment-service", namespace:"production"},
   description:"Restart payment-service pods to clear OOM state",
   risk_level:"low",
   result:{status:"success", command:"kubectl rollout restart deployment/payment-service -n production",
           execution_id:"uuid-...", recovery_confirmed:true}}
]
execution_status: "completed"
updated_at: "2024-01-15T10:35:10.000Z"
```

---

## 10. Node 6 — Post-Mortem Generator

**File:** `agents/post_mortem.py`  
**Input fields read:** `incident_id`, `severity`, `affected_services`, `root_cause`, `execution_status`, `executed_steps`, `human_decision`, `human_notes`  
**Output fields written:** `post_mortem`, `messages`

### What it does

The post-mortem generator is the final node in every workflow path — it runs whether the incident was approved and executed, or rejected. It produces a structured blameless post-mortem document and automatically indexes it into ChromaDB so future incidents can retrieve it as a runbook.

### LLM Prompt

The system prompt instructs the LLM to write a blameless post-mortem with this exact structure:

```
## Incident Summary
## Timeline
## Root Cause Analysis
## Impact
## Resolution
## Action Items (owner, deadline)
## Prevention Measures
```

The human message provides the full incident context:

```python
f"Incident ID: {state.incident_id}\n"
f"Severity: {state.severity}\n"
f"Affected Services: {', '.join(state.affected_services)}\n"
f"Root Cause: {state.root_cause}\n"
f"Execution Status: {state.execution_status}\n"
f"Steps Executed:\n{executed_summary}\n"
f"Human Decision: {state.human_decision} — {state.human_notes}\n\n"
```

`executed_summary` is built as:
```
- Step 1: kubectl_rollout_restart → success
- Step 2: kubectl_scale → success
```
or `"No steps executed."` for rejected incidents.

### Auto-Indexing into ChromaDB

After the LLM generates the post-mortem text, it is immediately indexed into the runbook ChromaDB collection:

```python
_collection.add(
    ids=[f"pm-{state.incident_id}"],
    documents=[post_mortem_text],
    metadatas=[{
        "title": f"Post-Mortem: {state.incident_id} — {', '.join(state.affected_services)}",
        "tags": f"post-mortem,{state.severity},{','.join(state.affected_services)}",
    }],
)
```

This means every resolved incident becomes a searchable knowledge artifact. The next time a similar incident occurs, the diagnostics agent's `search_runbooks` tool will surface this post-mortem as a relevant result, giving the LLM historical context about what worked before.

### Blameless Principle

The system prompt explicitly says "blameless" — the LLM is instructed to focus on systemic causes and process improvements, not individual fault. Action items are assigned to roles or teams, not individuals.

### State after Post-Mortem

```
post_mortem: "## Incident Summary\nOn 2024-01-15, payment-service experienced OOMKilled
              events causing 5 pod restarts over 10 minutes...\n\n## Timeline\n..."
```

The workflow then reaches `END` and the graph terminates. The final state is persisted in the checkpointer and retrievable via `GET /api/v1/incident/{thread_id}` indefinitely.

---

## 11. Safety & Guardrails Layer

**File:** `guardrails/safety.py`

The safety layer operates at three distinct points in the workflow and is never bypassed.

### Layer 1 — Input Redaction (API ingestion)

Before the alert payload is ever stored in state, `redact_pii(payload.message)` runs in `POST /api/v1/alert`. Four regex patterns scan the message text:

| Pattern | Matches | Replacement |
|---------|---------|-------------|
| `[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}` | Email addresses | `<EMAIL>` |
| `AKIA[0-9A-Z]{16}` | AWS access key IDs | `<AWS_ACCESS_KEY>` |
| `(?i)(secret_key\|api_key\|password)\s*[:=]\s*\S+` | Secret/key/password assignments | `<REDACTED_SECRET>` |
| `\b(10\|172\.(16-31)\|192\.168)\.\d+\.\d+\b` | RFC-1918 private IPs | `<INTERNAL_IP>` |

This ensures PII never enters the LLM context, the state, or the audit log.

### Layer 2 — Plan Validation (after planner)

`validate_remediation_plan(plan)` is called inside `remediation_planner_agent` before the plan is stored in state. It iterates every step and calls `check_input_safety()` on the concatenation of `command` + `description`:

```python
_BLOCKED_PATTERNS = [
    r"\bDROP\s+TABLE\b",
    r"\bDROP\s+DATABASE\b",
    r"\brm\s+-rf\b",
    r"\bkubectl\s+delete\s+ns\b",
    r"\bkubectl\s+delete\s+namespace\b",
    r">\s*/dev/sda",
    r"\bformat\b.*\b/dev/",
    r"\btruncate\b.*\btable\b",
]
```

All patterns are compiled with `re.IGNORECASE`. Any step matching a blocked pattern is removed from the plan before it reaches the HITL gate. The operator never sees unsafe steps.

### Layer 3 — Allowlist Enforcement (execution)

`validate_and_execute_command` in `tools/infra_tools.py` is the final gate. Even if a step somehow passed plan validation, it cannot execute unless its `command_key` is a key in `ALLOWED_EXEC_COMMANDS`. This is a hard dict lookup — there is no fuzzy matching, no substring matching, no dynamic evaluation. The command template is then rendered with `str.format(**params)`, which only substitutes named placeholders — it cannot execute arbitrary code.

### Layer 4 — Audit Log PII Redaction (execution)

Before writing each audit record, `redact_pii(json.dumps(params))` runs on the step parameters. Even if a service name or namespace contained sensitive data, it is scrubbed before hitting the append-only `audit_log.jsonl`.

### Defense-in-Depth Summary

```
Alert message  →  redact_pii()           [API layer]
                       ↓
LLM plan       →  validate_remediation_plan()  [planner]
                       ↓
Human review   →  HITL gate              [mandatory]
                       ↓
Execution      →  ALLOWED_EXEC_COMMANDS  [allowlist]
                       ↓
Audit log      →  redact_pii()           [execution]
```

No single layer is sufficient alone. The system requires all four to be bypassed simultaneously for an unsafe command to execute — which is not possible given the allowlist is a static dict.

---

## 12. Knowledge Base — ChromaDB RAG

**File:** `knowledge/runbook_store.py`

### Collection Setup

An in-memory ChromaDB client creates a single collection named `"runbooks"` using `DefaultEmbeddingFunction` (a local sentence-transformer model). The collection is seeded with four documents on first use:

| ID | Title | Tags |
|----|-------|------|
| `rb-001` | OOMKilled Pod Recovery | OOMKilled, memory, kubernetes |
| `rb-002` | Database Connection Pool Exhaustion | database, postgres, connections |
| `rb-003` | CrashLoopBackOff Diagnosis | CrashLoopBackOff, kubernetes, crash |
| `pm-001` | Post-Mortem: Payment Service Outage 2024-03 | post-mortem, database, payment |

### Vector Search

```python
def search_runbooks_vector(query: str, top_k: int = 3) -> list[dict]:
    results = _collection.query(query_texts=[query], n_results=min(top_k, _collection.count()))
    return [{
        "id":      results["ids"][0][i],
        "title":   results["metadatas"][0][i]["title"],
        "content": doc,
        "score":   round(1 - results["distances"][0][i], 3),
    } for i, doc in enumerate(results["documents"][0])]
```

ChromaDB computes cosine distance between the query embedding and all document embeddings. `score = 1 - distance` — higher is more similar. Scores can be negative for completely dissimilar documents.

### Living Knowledge Base

Every time a post-mortem is generated, it is added to the collection with ID `pm-{incident_id}`. This means the knowledge base grows with every incident. The third OOM incident will find not just `rb-001` (the seed runbook) but also the post-mortems from the first and second OOM incidents, giving the diagnostics agent increasingly rich historical context over time.

---

## 13. MCP Tool Architecture

**Files:** `mcp_servers/`, `mcp_servers/mcp_client.py`

### Three MCP Servers

| Server | Script | Tools exposed |
|--------|--------|---------------|
| K8s | `k8s_mcp_server.py` | `get_pod_logs`, `get_deployment_status`, `get_service_dependencies`, `list_pods` |
| Observability | `observability_mcp_server.py` | `get_cloudwatch_metrics`, `get_error_rate`, `get_latency_p99`, `get_recent_deployments` |
| Runbook | `runbook_mcp_server.py` | `search_runbooks`, `get_runbook_by_id`, `list_runbook_categories`, `add_post_mortem` |

Each server is a standalone Python script that runs as a subprocess and communicates over stdio using the MCP protocol (`mcp.server.mcpserver.MCPServer`, `mcp.server.stdio.stdio_server`).

### Client Loading Strategy

`mcp_client.py` attempts to load tools from all three servers concurrently using `asyncio.gather`:

```python
results = await asyncio.gather(
    *[_load_mcp_tools_from_server(name, path) for name, path in MCP_SERVERS.items()],
    return_exceptions=True,
)
```

Each server load uses `langchain-mcp-adapters` to convert MCP tool definitions into LangChain `BaseTool` instances. If `langchain-mcp-adapters` is not installed, or if any server subprocess fails to start, that server's tools are silently skipped. If all three fail, `_get_fallback_tools()` returns the five direct LangChain tools from `tools/infra_tools.py`.

### Why MCP Matters

MCP (Model Context Protocol) decouples tool implementation from tool consumption. The diagnostics agent does not import `tools/infra_tools.py` directly — it asks the MCP client for tools. This means:
- Tools can be updated, replaced, or extended without touching agent code
- Each MCP server can run in a separate process with its own dependencies
- The same MCP servers can be consumed by other agents or other systems
- In production, MCP servers can run on remote hosts over network transports

---

## 14. Telemetry & Tracing

**File:** `telemetry/tracing.py`

### Langfuse Integration

Every agent node is wrapped with `@trace_agent(name)` before registration in the graph:

```python
def trace_agent(name: str):
    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        async def wrapper(*args, **kwargs):
            lf = get_langfuse()
            trace = lf.trace(name=name) if lf else None
            span = trace.span(name=name) if trace else None
            try:
                result = await fn(*args, **kwargs)
                if span:
                    span.end(output=str(result)[:500])
                return result
            except Exception as e:
                if span:
                    span.end(level="ERROR", status_message=str(e))
                raise
        return wrapper
    return decorator
```

When `LANGFUSE_PUBLIC_KEY` is set, each node execution creates a Langfuse trace with a span. The span captures the node output (truncated to 500 chars) on success, or the error message on failure. This gives a per-incident timeline in the Langfuse UI showing exactly how long each node took and what it returned.

### Silent Degradation

`get_langfuse()` returns `None` if the key is not set or initialization fails. The `trace_agent` wrapper checks `if lf else None` before creating traces — so the entire tracing layer is a no-op when Langfuse is not configured. No exceptions, no performance impact, no behavior change.

---

## 15. Complete Data Flow Trace

This section traces a single P1 OOM incident from alert to post-mortem, showing exactly which code runs and what state looks like at each checkpoint.

```
T+0s   POST /api/v1/alert
       payload: {service:"payment-service", severity:"critical",
                 message:"OOMKilled: 5 restarts in 10 minutes"}

       → redact_pii(message)          [no PII found, message unchanged]
       → thread_id = "a1b2c3d4-..."
       → graph.ainvoke({alert_payload: {...}}, config)

T+1s   NODE: triage
       → LLM called with alert_payload
       → LLM returns: {"incident_id":"INC-A3F9B2","severity":"P1",
                        "affected_services":["payment-service"],"deduplicated":false,
                        "summary":"OOMKilled event..."}
       → state.incident_id = "INC-A3F9B2"
       → state.severity = "P1"
       → CHECKPOINT saved

T+3s   NODE: diagnostics
       → _get_tools() → MCP fails → direct tools loaded
       → llm.bind_tools([get_pod_logs, get_deployment_status, ...])
       → Iteration 1: LLM calls get_pod_logs("production","payment-service")
         → reads realworld/logs/payment-service.log
         → returns: "[FATAL] OOMKilled: container exceeded memory limit 512Mi"
       → Iteration 2: LLM calls get_deployment_status("production","payment-service")
         → HTTP GET localhost:9101/metrics
         → returns: {ready_replicas:0, fault_active:"oom", error_rate:35%}
       → Iteration 3: LLM calls get_cloudwatch_metrics("payment-service","MemoryUtilization")
         → HTTP GET localhost:9101/metrics
         → returns: {memory_rss_mb:98.3, alarm_state:"ALARM"}
       → Iteration 4: LLM calls search_runbooks("OOMKilled memory limit")
         → ChromaDB vector search
         → returns: [{title:"OOMKilled Pod Recovery", score:0.87}]
       → Iteration 5: LLM returns plain text (no tool_calls) — root cause synthesized
       → state.root_cause = "payment-service OOMKilled due to memory exceeding 512Mi..."
       → state.relevant_runbooks = ["OOMKilled Pod Recovery"]
       → CHECKPOINT saved

T+8s   NODE: planner
       → LLM called with root_cause + runbook titles
       → LLM returns JSON plan
       → validate_remediation_plan(plan) → all steps safe
       → state.remediation_plan = [{step:1, command_key:"kubectl_rollout_restart",...}]
       → state.blast_radius = "~30s rolling restart downtime"
       → CHECKPOINT saved

T+8s   INTERRUPT: graph pauses before human_approval
       → graph.ainvoke() returns to API handler
       → API returns 202: {thread_id, incident_id:"INC-A3F9B2", status:"awaiting_approval"}

       ... operator reviews in Slack or browser UI ...

T+120s POST /api/v1/approve
       payload: {incident_id:"INC-A3F9B2", thread_id:"a1b2c3d4-...",
                 decision:"approved", notes:"Confirmed OOM — safe to restart"}

       → graph.get_state(config) → verifies thread exists
       → graph.ainvoke(Command(resume={human_decision:"approved",...}), config)

T+120s NODE: human_approval (resumes)
       → send_approval_request(state) → prints to console (Slack not configured)
       → state.hitl_sent_at = "2024-01-15T10:34:01Z"
       → _should_execute(state) → "approved" → routes to "execute"

T+120s NODE: execute
       → state.human_decision == "approved" ✓
       → Step 1: validate_and_execute_command("kubectl_rollout_restart",
                   {name:"payment-service", namespace:"production"})
         → command_key in ALLOWED_EXEC_COMMANDS ✓
         → rendered: "kubectl rollout restart deployment/payment-service -n production"
         → HTTP POST localhost:9101/recover → recovery_confirmed=True
         → result: {status:"success", execution_id:"uuid-..."}
       → _write_audit({event:"step_executed", result_status:"success",...})
       → state.executed_steps = [{...step, result:{status:"success",...}}]
       → state.execution_status = "completed"
       → CHECKPOINT saved

T+122s NODE: post_mortem
       → executed_summary = "- Step 1: kubectl_rollout_restart → success"
       → LLM called with full incident context
       → LLM returns full markdown post-mortem
       → _collection.add(ids=["pm-INC-A3F9B2"], documents=[post_mortem_text])
       → state.post_mortem = "## Incident Summary\n..."
       → CHECKPOINT saved

T+122s END
       → graph.ainvoke() returns final state to API handler
       → API returns: {execution_status:"completed", executed_steps:1,
                       post_mortem_preview:"## Incident Summary\n..."}
```

---

## 16. Error Handling & Fallbacks

Every node in the workflow has a defined fallback. No single failure can abort the entire workflow.

| Node | Failure scenario | Fallback behavior |
|------|-----------------|-------------------|
| `triage` | LLM call fails or bad JSON | UUID incident ID, P2 severity, service from alert payload, error in `workflow_errors` |
| `diagnostics` | MCP servers unavailable | Falls back to direct LangChain tools automatically |
| `diagnostics` | All tool calls fail | LLM synthesizes from alert text alone, loop exits at max 6 iterations |
| `planner` | LLM call fails or bad JSON | Single `kubectl_rollout_restart` fallback step for the first affected service |
| `planner` | Unsafe steps in plan | Unsafe steps silently removed, safe steps retained |
| `human_approval` | Slack API error | Falls back to console print, `hitl_sent_at` still recorded |
| `execute` | Command not in allowlist | `{status:"blocked"}` recorded in audit log, step marked failed, loop halts |
| `execute` | Missing params | `{status:"error"}` recorded, loop halts |
| `post_mortem` | LLM call fails | Error string stored in `post_mortem` field, error in `workflow_errors` |
| `post_mortem` | ChromaDB indexing fails | Warning logged, post-mortem text still stored in state |

### The `workflow_errors` Field

Non-fatal errors from any node are appended to `state.workflow_errors` as strings like `"triage_error: Connection timeout"`. This field is returned in `GET /api/v1/incident/{thread_id}` and visible in the browser UI. It gives operators visibility into degraded-mode operation without hiding the fact that something went wrong.

### LLM Factory Caching

`get_llm()` is decorated with `@lru_cache(maxsize=1)`. The LLM client is instantiated once per server process and reused across all agent calls. This avoids repeated authentication overhead and ensures consistent model configuration across the entire workflow.

```python
@lru_cache(maxsize=1)
def get_llm(temperature: float = 0) -> BaseChatModel:
    provider = os.getenv("LLM_PROVIDER", "openai").lower()
    if provider == "anthropic":
        return ChatAnthropic(model="claude-3-5-sonnet-20241022", temperature=temperature)
    else:
        return ChatOpenAI(model="gpt-4o", temperature=temperature)
```

`temperature=0` is used for all agents — deterministic outputs are critical for structured JSON extraction in triage and planner. The diagnostics agent benefits from determinism too: given the same tool results, the LLM should reach the same root cause conclusion.
