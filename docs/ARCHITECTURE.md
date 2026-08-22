# Architecture Deep Dive

## System Overview

The AI Incident Commander is a **multi-agent autonomous SRE system** built on LangGraph's stateful workflow engine. It ingests alerts, diagnoses root causes, proposes remediation, gates on human approval, executes safely, and generates post-mortems — all in a single coherent workflow.

---

## Component Map

```
┌─────────────────────────────────────────────────────────────────────┐
│                        External Triggers                            │
│          PagerDuty  ·  Datadog  ·  CloudWatch  ·  Manual API        │
└──────────────────────────────┬──────────────────────────────────────┘
                               │  POST /api/v1/alert
                               ▼
┌─────────────────────────────────────────────────────────────────────┐
│                     FastAPI Gateway (api/server.py)                 │
│  • Request ID middleware    • CORS                                  │
│  • Input validation         • PII redaction on ingestion            │
│  • Global exception handler • Audit log viewer                      │
└──────────────────────────────┬──────────────────────────────────────┘
                               │  ainvoke(alert_payload)
                               ▼
┌─────────────────────────────────────────────────────────────────────┐
│              LangGraph StateGraph (orchestrator.py)                 │
│                                                                     │
│  ┌──────────┐   ┌─────────────┐   ┌──────────────┐                 │
│  │  Triage  │──▶│ Diagnostics │──▶│   Planner    │                 │
│  │  Agent   │   │   Agent     │   │   Agent      │                 │
│  └──────────┘   └─────────────┘   └──────┬───────┘                 │
│                                          │                          │
│                              interrupt_before                       │
│                                          ▼                          │
│                              ┌───────────────────┐                 │
│                              │  Human Approval   │ ◀── Slack / API  │
│                              │  Gate (HITL)      │                 │
│                              └─────────┬─────────┘                 │
│                                        │                            │
│                          approved ◀────┴────▶ rejected             │
│                              │                    │                 │
│                              ▼                    ▼                 │
│                    ┌──────────────────┐   ┌──────────────┐         │
│                    │ Execution Engine │   │  Post-Mortem │         │
│                    │  (allowlisted)   │──▶│  Generator   │         │
│                    └──────────────────┘   └──────────────┘         │
└─────────────────────────────────────────────────────────────────────┘
                               │
                    ┌──────────┴──────────┐
                    │   Support Services  │
                    │  ChromaDB (RAG)     │
                    │  MCP Servers (3x)   │
                    │  Audit Log (JSONL)  │
                    │  Langfuse (traces)  │
                    └─────────────────────┘
```

---

## Agent Responsibilities

### 1. Triage Agent (`agents/triage_agent.py`)
- **Input**: Raw alert payload (source, service, severity, message)
- **Output**: `incident_id`, `severity` (P1/P2/P3), `affected_services`, `deduplicated`, `triage_summary`
- **LLM Role**: Structured JSON extraction from unstructured alert text
- **Fallback**: Auto-generates incident ID and uses alert service name if LLM fails

### 2. Diagnostics Agent (`agents/diagnostics_agent.py`)
- **Input**: Triage output + alert payload
- **Output**: `root_cause`, `logs_summary`, `relevant_runbooks`
- **LLM Role**: Agentic tool-calling loop (max 6 iterations)
- **Tools**: Pod logs, deployment status, CloudWatch metrics, runbook search, service dependencies
- **Tool Source**: MCP servers (preferred) → direct LangChain tools (fallback)

### 3. Remediation Planner (`agents/remediation_planner.py`)
- **Input**: Root cause + relevant runbooks + affected services
- **Output**: `remediation_plan` (list of steps), `blast_radius`
- **LLM Role**: Generates structured JSON plan with allowlisted command keys
- **Safety**: Each step validated by `validate_remediation_plan()` before returning
- **Fallback**: Single `kubectl_rollout_restart` step if LLM fails

### 4. Human Approval Gate (`hitl/slack_hitl.py`)
- **Mechanism**: LangGraph `interrupt_before=["human_approval"]` pauses the graph
- **Notification**: Slack interactive message with Approve/Reject buttons (console fallback)
- **Resume**: `POST /api/v1/approve` or Slack button → `Command(resume=...)` → graph continues

### 5. Execution Engine (`execution/engine.py`)
- **Input**: Approved remediation plan
- **Output**: `executed_steps`, `execution_status`
- **Safety**: Allowlist validation before every command
- **Audit**: Every step written to `audit_log.jsonl` with PII redaction
- **Simulation**: Commands are rendered and logged (not actually run against real infra)

### 6. Post-Mortem Generator (`agents/post_mortem.py`)
- **Input**: Full incident state (root cause, execution results, human decision)
- **Output**: `post_mortem` (markdown document)
- **Auto-indexing**: Post-mortem stored in ChromaDB for future RAG retrieval
- **Structure**: Summary → Timeline → RCA → Impact → Resolution → Action Items → Prevention

---

## State Schema (`agents/state.py`)

```python
class IncidentState(BaseModel):
    # Input
    alert_payload: dict          # Raw alert from PagerDuty/Datadog

    # Triage
    incident_id: str             # INC-XXXXXX
    severity: str                # P1 | P2 | P3
    affected_services: list[str]
    deduplicated: bool
    triage_summary: str

    # Diagnostics
    root_cause: str
    logs_summary: str
    relevant_runbooks: list[str]

    # Planning
    remediation_plan: list[dict] # [{step, command_key, params, description, risk_level}]
    blast_radius: str

    # HITL
    human_decision: str          # approved | rejected
    human_notes: str
    hitl_sent_at: str

    # Execution
    executed_steps: list[dict]
    execution_status: str        # completed | partial_failure

    # Post-mortem
    post_mortem: str

    # Metadata
    created_at: str
    updated_at: str
    workflow_errors: list[str]
    tool_source: str             # mcp | direct
    messages: Annotated[list, add_messages]
```

---

## MCP Server Architecture

Three MCP servers expose tools over stdio transport:

| Server | Tools | Purpose |
|--------|-------|---------|
| `k8s_mcp_server.py` | `get_pod_logs`, `get_deployment_status`, `get_service_dependencies`, `list_pods` | Kubernetes diagnostics |
| `observability_mcp_server.py` | `get_cloudwatch_metrics`, `get_error_rate`, `get_latency_p99`, `get_recent_deployments` | Metrics & observability |
| `runbook_mcp_server.py` | `search_runbooks`, `get_runbook_by_id`, `list_runbook_categories`, `add_post_mortem` | Knowledge base RAG |

The MCP client (`mcp_servers/mcp_client.py`) tries `langchain-mcp-adapters` first, falls back to direct LangChain tools if unavailable.

---

## Safety Architecture

```
Alert Input
    │
    ▼
PII Redaction (redact_pii)
    │
    ▼
Triage → Diagnostics → Planner
                           │
                           ▼
                  validate_remediation_plan()
                  (check_input_safety per step)
                           │
                           ▼
                  Human Approval Gate ◀── REQUIRED
                           │
                           ▼
                  validate_and_execute_command()
                  (ALLOWED_EXEC_COMMANDS allowlist)
                           │
                           ▼
                  Audit Log (PII-redacted JSONL)
```

**Blocked patterns**: `DROP TABLE`, `DROP DATABASE`, `rm -rf`, `kubectl delete ns`, `kubectl delete namespace`, `> /dev/sda`, `format /dev/`, `truncate table`

**Allowlisted commands**:
- `kubectl_rollout_restart` → `kubectl rollout restart deployment/{name} -n {namespace}`
- `kubectl_scale` → `kubectl scale deployment/{name} --replicas={replicas} -n {namespace}`
- `kubectl_drain_node` → `kubectl drain {node} --ignore-daemonsets --delete-emptydir-data`
- `argo_rollback` → `argocd app rollback {app} --revision={revision}`

---

## Data Flow: Full Incident Lifecycle

```
1. Alert arrives at POST /api/v1/alert
   └─ PII redacted from message
   └─ thread_id (UUID) assigned
   └─ graph.ainvoke({alert_payload}, config) called

2. Triage Agent runs
   └─ LLM parses alert → incident_id, severity, services
   └─ State updated

3. Diagnostics Agent runs
   └─ LLM calls tools in loop (max 6 iterations)
   └─ Tools: pod logs, metrics, runbooks, dependencies
   └─ Root cause synthesized

4. Remediation Planner runs
   └─ LLM generates JSON plan
   └─ Safety validation applied
   └─ blast_radius estimated

5. Graph PAUSES at human_approval (interrupt_before)
   └─ Slack message sent (or console print)
   └─ API returns {status: "awaiting_approval"}

6. Human submits POST /api/v1/approve
   └─ graph.ainvoke(Command(resume={decision}), config)
   └─ Graph resumes

7a. If approved → Execution Engine
    └─ Each step: allowlist check → simulate → audit log
    └─ execution_status = "completed" | "partial_failure"

7b. If rejected → skip to Post-Mortem

8. Post-Mortem Generator runs
   └─ LLM writes blameless post-mortem
   └─ Auto-indexed into ChromaDB
   └─ Workflow complete
```

---

## Checkpointing & State Persistence

- **MemorySaver**: In-process memory (default, for demo/testing)
- **PostgresSaver**: Production-grade persistence (configure `POSTGRES_URI`)
- Each workflow step is checkpointed — graph can be resumed after server restart
- `thread_id` is the correlation key for all state lookups

---

## Telemetry

- **Langfuse**: Each agent node wrapped with `@trace_agent(name)` decorator
- **Traces**: Input state → agent execution → output state captured per node
- **Spans**: Nested spans for tool calls within diagnostics agent
- **Fallback**: Tracing silently disabled if `LANGFUSE_PUBLIC_KEY` not set
