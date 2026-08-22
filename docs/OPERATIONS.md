# Operations & Runbook Guide

## Quick Start

```bash
# 1. Clone and enter project
cd /Users/sudhirmeena/ai-incident-commander-agent

# 2. Activate virtual environment
source venv/bin/activate

# 3. Configure environment
cp .env.example .env
# Edit .env — minimum required: OPENAI_API_KEY or ANTHROPIC_API_KEY

# 4. Start the server
python main.py

# 5. In another terminal, run the demo
source venv/bin/activate
python demo/demo_runner.py
```

---

## Environment Configuration

### Minimum Required (Demo Mode)
```bash
OPENAI_API_KEY=sk-...          # OR use ANTHROPIC_API_KEY
LLM_PROVIDER=openai            # openai | anthropic
```

### Full Production Configuration
```bash
# LLM
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
LLM_PROVIDER=openai

# Slack (optional — console fallback if not set)
SLACK_BOT_TOKEN=xoxb-...
SLACK_SIGNING_SECRET=...
SLACK_APPROVAL_CHANNEL=#incidents

# Postgres (optional — MemorySaver fallback if not set)
POSTGRES_URI=postgresql://user:pass@localhost:5432/incident_commander

# Langfuse (optional — tracing disabled if not set)
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_HOST=https://cloud.langfuse.com

# Server
API_HOST=0.0.0.0
API_PORT=8000
```

---

## Running the Demo

### Option 1: Interactive Demo UI (Recommended)
```bash
# Terminal 1: Start API server
python main.py

# Terminal 2: Start demo UI server
python demo/demo_server.py
# Open http://localhost:8080 in browser
```

### Option 2: CLI Demo Runner
```bash
python demo/demo_runner.py
# Runs all 4 scenarios with colored output
```

### Option 3: Manual curl
```bash
# Trigger incident
curl -X POST http://localhost:8000/api/v1/alert \
  -H "Content-Type: application/json" \
  -d '{"service":"payment-service","severity":"critical","message":"OOMKilled: 5 restarts"}'

# Approve (use thread_id from above response)
curl -X POST http://localhost:8000/api/v1/approve \
  -H "Content-Type: application/json" \
  -d '{"incident_id":"INC-XXX","thread_id":"<thread_id>","decision":"approved","notes":"Safe to proceed"}'
```

---

## Demo Scenarios

| Scenario | Service | Alert Type | Expected Outcome |
|----------|---------|------------|-----------------|
| OOM Kill | payment-service | Memory exhaustion | `kubectl_rollout_restart` |
| CrashLoop | auth-service | DB connection exhaustion | `kubectl_scale` or `argo_rollback` |
| High Latency | api-gateway | P99 latency spike | Diagnostics + plan |
| Rejection Flow | order-service | Disk pressure | Plan generated, rejected, post-mortem only |

---

## Monitoring & Observability

### Audit Log
```bash
# View recent audit entries
cat audit_log.jsonl | python -m json.tool | head -100

# Via API
curl http://localhost:8000/api/v1/audit?limit=20
```

### Metrics
```bash
curl http://localhost:8000/metrics
```

### Langfuse Traces
If `LANGFUSE_PUBLIC_KEY` is configured, all agent traces appear at https://cloud.langfuse.com with:
- Per-agent spans (triage, diagnostics, planner, execution, post_mortem)
- Input/output state captured per node
- LLM token usage and latency

---

## Slack Integration Setup

1. Create a Slack App at https://api.slack.com/apps
2. Add Bot Token Scopes: `chat:write`, `channels:read`
3. Enable Interactivity → set Request URL to `https://your-domain/api/v1/slack/actions`
4. Install app to workspace, copy Bot Token
5. Set `SLACK_BOT_TOKEN` and `SLACK_APPROVAL_CHANNEL` in `.env`
6. Invite bot to channel: `/invite @your-bot-name`

---

## Production Deployment

### Docker
```bash
docker build -t incident-commander .
docker run -p 8000:8000 --env-file .env incident-commander
```

### Docker Compose (with Postgres)
```bash
docker-compose up -d
```

### Kubernetes
```bash
kubectl apply -f k8s/deployment.yaml
kubectl apply -f k8s/service.yaml
```

---

## Troubleshooting

### "No module named 'langchain_openai'"
```bash
source venv/bin/activate
pip install -r requirements.txt
```

### "OPENAI_API_KEY not set"
```bash
cp .env.example .env
# Add your API key to .env
```

### Graph hangs at human_approval
The graph is correctly paused waiting for approval. Submit via:
```bash
curl -X POST http://localhost:8000/api/v1/approve \
  -d '{"incident_id":"INC-XXX","thread_id":"<id>","decision":"approved","notes":""}'
```

### ChromaDB embedding warnings
These are expected — `DefaultEmbeddingFunction` uses a local sentence-transformer model downloaded on first run. Subsequent runs use cache.

### MCP servers not connecting
Expected in demo mode — the system automatically falls back to direct LangChain tools. Check logs for `"MCP tool load failed"` — this is handled gracefully.

---

## Adding Custom Runbooks

```python
from knowledge.runbook_store import _collection

_collection.add(
    ids=["rb-custom-001"],
    documents=["When X happens: 1) Do A. 2) Do B. 3) Verify with C."],
    metadatas=[{"title": "Custom Runbook: X Recovery", "tags": "custom,x,recovery"}],
)
```

---

## Extending the Allowlist

In `tools/infra_tools.py`, add to `ALLOWED_EXEC_COMMANDS`:
```python
ALLOWED_EXEC_COMMANDS = {
    ...
    "my_custom_command": "my-cli {param1} --flag={param2}",
}
```

The remediation planner's system prompt must also be updated to include the new `command_key`.

---

## Running Tests

```bash
source venv/bin/activate

# All tests
pytest

# With coverage
pytest --cov=. --cov-report=html

# Specific test file
pytest tests/test_guardrails.py -v

# Watch mode
pytest-watch
```

Test files:
- `test_guardrails.py` — Safety rules and PII redaction
- `test_runbook_store.py` — ChromaDB vector search
- `test_infra_tools.py` — Mock infrastructure tools
- `test_mcp_servers.py` — MCP server functions
- `test_execution.py` — Execution engine + audit log
- `test_agents.py` — Individual agent unit tests
- `test_api.py` — FastAPI endpoint tests
- `test_workflow_integration.py` — Full E2E workflow tests
