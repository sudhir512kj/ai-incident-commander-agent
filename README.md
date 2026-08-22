# AI Incident Commander & Auto-Remediation Agent

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![CI — Feature → Dev](https://github.com/sudhir512kj/ai-incident-commander-agent/actions/workflows/pr-feature-to-dev.yml/badge.svg)](https://github.com/sudhir512kj/ai-incident-commander-agent/actions/workflows/pr-feature-to-dev.yml)
[![CI — Merge → Main](https://github.com/sudhir512kj/ai-incident-commander-agent/actions/workflows/merge-to-main.yml/badge.svg)](https://github.com/sudhir512kj/ai-incident-commander-agent/actions/workflows/merge-to-main.yml)

An autonomous SRE incident response system built with **LangGraph multi-agent workflows**, featuring Human-in-the-Loop approval gates, safety guardrails, MCP tool servers, and full observability.

---

## Architecture

```
[ PagerDuty / Datadog / CloudWatch Alert ]
                    │
                    ▼  POST /api/v1/alert
        ┌───────────────────────────┐
        │   FastAPI Gateway         │
        │   • PII redaction         │
        │   • Input validation      │
        │   • Request ID tracing    │
        └───────────┬───────────────┘
                    │
                    ▼
┌───────────────────────────────────────────────────┐
│            LangGraph StateGraph                   │
│                                                   │
│  ┌──────────┐  ┌─────────────┐  ┌─────────────┐  │
│  │  Triage  │→ │ Diagnostics │→ │  Planner    │  │
│  │  Agent   │  │   Agent     │  │  Agent      │  │
│  └──────────┘  └──────┬──────┘  └──────┬──────┘  │
│                       │ MCP/Tools       │ Safety  │
│                       ▼                ▼          │
│              ┌──────────────────────────────┐     │
│              │  Human-in-the-Loop Gate      │     │
│              │  interrupt_before=["hitl"]   │     │
│              │  → Slack / API approval      │     │
│              └──────────────┬───────────────┘     │
│                    approved │ rejected             │
│                    ┌────────┘                      │
│                    ▼                               │
│          ┌──────────────────┐                      │
│          │ Execution Engine │                      │
│          │ allowlist + audit│                      │
│          └────────┬─────────┘                      │
│                   ▼                                │
│          ┌──────────────────┐                      │
│          │ Post-Mortem Gen  │                      │
│          │ → ChromaDB index │                      │
│          └──────────────────┘                      │
└───────────────────────────────────────────────────┘
```

---

## Project Structure

```
├── main.py                      # Uvicorn entry point
├── orchestrator.py              # LangGraph StateGraph definition
├── agents/
│   ├── state.py                 # IncidentState Pydantic schema
│   ├── llm_factory.py           # OpenAI / Anthropic LLM factory (cached)
│   ├── triage_agent.py          # Alert parsing, severity, deduplication
│   ├── diagnostics_agent.py     # Agentic tool-calling loop (max 6 iters)
│   ├── remediation_planner.py   # Step-by-step action plan + safety check
│   └── post_mortem.py           # Blameless post-mortem + ChromaDB index
├── tools/
│   └── infra_tools.py           # LangChain tools: K8s, CloudWatch, runbooks
├── knowledge/
│   └── runbook_store.py         # ChromaDB vector store (seeded runbooks)
├── mcp_servers/
│   ├── k8s_mcp_server.py        # MCP: Kubernetes diagnostics tools
│   ├── observability_mcp_server.py  # MCP: CloudWatch / metrics tools
│   ├── runbook_mcp_server.py    # MCP: Runbook RAG tools
│   └── mcp_client.py            # MCP client with direct-tool fallback
├── hitl/
│   └── slack_hitl.py            # Slack approval blocks + console fallback
├── execution/
│   └── engine.py                # Allowlist-validated execution + JSONL audit
├── guardrails/
│   └── safety.py                # Destructive command blocking + PII redaction
├── telemetry/
│   └── tracing.py               # Langfuse tracing decorator
├── api/
│   └── server.py                # FastAPI endpoints (CORS, middleware, metrics)
├── demo/
│   ├── demo_runner.py           # CLI demo: 4 scenarios with colored output
│   ├── demo_server.py           # HTTP server for demo UI (port 8080)
│   └── static/
│       └── index.html           # Interactive browser demo dashboard
├── mock_infra/
│   └── alert_simulator.py       # Minimal alert simulator
├── tests/                       # 70 tests (unit + integration + E2E)
├── docs/
│   ├── ARCHITECTURE.md          # Deep-dive architecture documentation
│   ├── API_REFERENCE.md         # Full API reference with examples
│   └── OPERATIONS.md            # Setup, deployment, troubleshooting
├── Dockerfile
├── docker-compose.yml           # API + Demo UI + Postgres
└── requirements.txt
```

---

## Quick Start

### Prerequisites
- Python 3.11+
- OpenAI or Anthropic API key

### 1. Setup
```bash
cd ai-incident-commander-agent
source venv/bin/activate
cp .env.example .env
# Edit .env — add OPENAI_API_KEY (minimum required)
```

### 2. Start the API Server
```bash
python main.py
# Server running at http://localhost:8000
# Swagger UI at http://localhost:8000/docs
```

### 3. Run the Demo

**Option A — Interactive Browser UI (recommended)**
```bash
# Terminal 2
python demo/demo_server.py
# Open http://localhost:8080
```

**Option B — CLI Demo (4 scenarios)**
```bash
python demo/demo_runner.py
```

**Option C — Manual curl**
```bash
# Trigger incident
curl -X POST http://localhost:8000/api/v1/alert \
  -H "Content-Type: application/json" \
  -d '{"service":"payment-service","severity":"critical","message":"OOMKilled: 5 restarts"}'

# Approve (use thread_id from response)
curl -X POST http://localhost:8000/api/v1/approve \
  -H "Content-Type: application/json" \
  -d '{"incident_id":"INC-XXX","thread_id":"<thread_id>","decision":"approved","notes":"Safe to proceed"}'
```

### 4. Docker Compose (API + UI + Postgres)
```bash
docker-compose up -d
# API:     http://localhost:8000
# Demo UI: http://localhost:8080
```

---

## Demo Scenarios

| # | Scenario | Service | Severity | Decision |
|---|----------|---------|----------|----------|
| 1 | OOM Kill | payment-service | P1 Critical | Approved → restart |
| 2 | CrashLoopBackOff | auth-service | P1 Critical | Approved → scale/rollback |
| 3 | High Latency | api-gateway | P2 High | Approved → remediate |
| 4 | Disk Pressure | order-service | P2 High | **Rejected** → post-mortem only |
| 5 | DB Replica Lag | inventory-service | P3 Medium | Approved |

---

## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| POST | `/api/v1/alert` | Ingest alert, start workflow → `202 Accepted` |
| POST | `/api/v1/approve` | Submit HITL decision (approved/rejected) |
| GET | `/api/v1/incident/{thread_id}` | Get full incident state |
| GET | `/api/v1/incidents` | List all incidents |
| POST | `/api/v1/slack/actions` | Slack interactive button webhook |
| GET | `/api/v1/audit` | View audit log entries |
| GET | `/health` | Health check |
| GET | `/metrics` | Operational metrics |

Full reference: [docs/API_REFERENCE.md](docs/API_REFERENCE.md)

---

## Workflow Nodes

| Node | Role | Key Behavior |
|------|------|-------------|
| `triage` | Parse alert, assign severity | LLM → structured JSON, fallback on error |
| `diagnostics` | Fetch logs/metrics, search runbooks | Agentic loop, MCP → direct tool fallback |
| `planner` | Generate step-by-step action plan | LLM + safety validation, fallback plan |
| `human_approval` | Pause workflow, send Slack notification | `interrupt_before` gate |
| `execute` | Execute approved steps with audit logging | Allowlist enforcement, JSONL audit |
| `post_mortem` | Write blameless post-mortem | LLM + auto-index into ChromaDB |

---

## Security Features

| Feature | Implementation |
|---------|---------------|
| Allowlist enforcement | Only 4 pre-approved `kubectl`/`argocd` commands execute |
| Destructive command blocking | Regex blocks `DROP TABLE`, `rm -rf`, `kubectl delete ns`, etc. |
| PII redaction | Emails, AWS keys, secrets, internal IPs redacted before audit logging |
| Immutable audit log | All tool calls logged to `audit_log.jsonl` |
| HITL gate | All mutative actions require explicit human approval |
| Input validation | Severity and decision fields validated at API layer |

---

## LLM Configuration

Set `LLM_PROVIDER` in `.env`:

| Provider | Model | Env Var |
|----------|-------|---------|
| `openai` (default) | GPT-4o | `OPENAI_API_KEY` |
| `anthropic` | Claude 3.5 Sonnet | `ANTHROPIC_API_KEY` |

---

## Testing

```bash
source venv/bin/activate
pytest                          # 70 tests
pytest --cov=. --cov-report=html  # with coverage
```

| Test File | Coverage |
|-----------|---------|
| `test_guardrails.py` | Safety rules, PII redaction |
| `test_runbook_store.py` | ChromaDB vector search |
| `test_infra_tools.py` | Mock K8s/CloudWatch tools |
| `test_mcp_servers.py` | MCP server functions |
| `test_execution.py` | Execution engine + audit log |
| `test_agents.py` | Individual agent unit tests |
| `test_api.py` | FastAPI endpoint tests |
| `test_workflow_integration.py` | Full E2E workflow (approve + reject) |

---

## Documentation

- [Architecture Deep Dive](docs/ARCHITECTURE.md) — component map, data flow, state schema, safety architecture
- [API Reference](docs/API_REFERENCE.md) — all endpoints with request/response examples
- [Operations Guide](docs/OPERATIONS.md) — setup, Slack integration, deployment, troubleshooting
