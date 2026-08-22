# API Reference

Base URL: `http://localhost:8000`

All responses include `X-Request-ID` header for tracing.

---

## POST /api/v1/alert

Ingest a new alert and start the incident workflow. Returns immediately after triage + diagnostics + planning (paused at HITL gate).

**Request Body**
```json
{
  "source": "pagerduty",
  "service": "payment-service",
  "severity": "critical",
  "message": "OOMKilled: payment-service restarted 5 times in 10 minutes",
  "metadata": {
    "namespace": "production",
    "pod": "payment-service-7d9f8b-xk2p1"
  }
}
```

| Field | Type | Required | Values |
|-------|------|----------|--------|
| `source` | string | No | `pagerduty`, `datadog`, any string |
| `service` | string | **Yes** | Service name |
| `severity` | string | No | `critical`, `high`, `medium`, `low` |
| `message` | string | **Yes** | Alert message (PII auto-redacted) |
| `metadata` | object | No | Arbitrary key-value pairs |

**Response** `202 Accepted`
```json
{
  "thread_id": "a1b2c3d4-...",
  "incident_id": "INC-A3F9B2",
  "severity": "P1",
  "affected_services": ["payment-service"],
  "triage_summary": "OOMKilled event on payment-service pod, 5 restarts in 10 minutes indicating memory pressure.",
  "status": "awaiting_approval",
  "approve_url": "/api/v1/approve",
  "status_url": "/api/v1/incident/a1b2c3d4-..."
}
```

---

## POST /api/v1/approve

Submit human approval or rejection for a pending incident. Resumes the paused workflow.

**Request Body**
```json
{
  "incident_id": "INC-A3F9B2",
  "thread_id": "a1b2c3d4-...",
  "decision": "approved",
  "notes": "Confirmed OOM issue, safe to restart"
}
```

| Field | Type | Required | Values |
|-------|------|----------|--------|
| `incident_id` | string | **Yes** | From alert response |
| `thread_id` | string | **Yes** | From alert response |
| `decision` | string | **Yes** | `approved` or `rejected` |
| `notes` | string | No | Human operator notes |

**Response** `200 OK`
```json
{
  "incident_id": "INC-A3F9B2",
  "decision": "approved",
  "execution_status": "completed",
  "executed_steps": 2,
  "post_mortem_preview": "## Incident Summary\nPayment service experienced OOMKilled events...",
  "completed_at": "2024-01-15T10:35:22.123Z"
}
```

---

## GET /api/v1/incident/{thread_id}

Get the full current state of an incident workflow.

**Path Parameter**: `thread_id` — UUID from alert response

**Response** `200 OK`
```json
{
  "incident_id": "INC-A3F9B2",
  "severity": "P1",
  "affected_services": ["payment-service"],
  "triage_summary": "OOMKilled event...",
  "root_cause": "Pod exceeded 512Mi memory limit due to cache growth...",
  "remediation_plan": [
    {
      "step": 1,
      "command_key": "kubectl_rollout_restart",
      "params": {"name": "payment-service", "namespace": "production"},
      "description": "Restart payment-service pods to clear OOM state",
      "risk_level": "low"
    }
  ],
  "blast_radius": "Payment service (~2000 req/min) will have ~30s rolling restart downtime",
  "human_decision": "approved",
  "hitl_sent_at": "2024-01-15T10:34:01.000Z",
  "execution_status": "completed",
  "executed_steps": 1,
  "post_mortem": "## Incident Summary\n...",
  "workflow_errors": [],
  "tool_source": "direct",
  "created_at": "2024-01-15T10:33:45.000Z",
  "next_step": []
}
```

**Response** `404 Not Found` — if thread_id doesn't exist

---

## GET /api/v1/incidents

List all tracked incidents in the current server session.

**Response** `200 OK`
```json
{
  "incidents": [
    {"incident_id": "INC-A3F9B2", "thread_id": "a1b2c3d4-..."},
    {"incident_id": "INC-B7C1D5", "thread_id": "e5f6g7h8-..."}
  ],
  "total": 2
}
```

---

## POST /api/v1/slack/actions

Slack interactive webhook endpoint. Handles button clicks from Slack approval messages.

**Request**: URL-encoded form with `payload` field (Slack format)

**Response** `200 OK`
```json
{"ok": true, "incident_id": "INC-A3F9B2", "decision": "approved"}
```

Configure this URL in your Slack App's Interactivity settings:
`https://your-domain.com/api/v1/slack/actions`

---

## GET /api/v1/audit

Return recent audit log entries from `audit_log.jsonl`.

**Query Parameters**:
- `limit` (int, default 50) — number of recent entries to return

**Response** `200 OK`
```json
{
  "entries": [
    {
      "incident_id": "INC-A3F9B2",
      "event": "step_executed",
      "step": 1,
      "command_key": "kubectl_rollout_restart",
      "params": "{\"name\": \"payment-service\", \"namespace\": \"production\"}",
      "result_status": "success",
      "execution_id": "uuid-...",
      "log_timestamp": "2024-01-15T10:35:10.000Z"
    }
  ],
  "total": 1
}
```

---

## GET /health

Health check endpoint.

**Response** `200 OK`
```json
{
  "status": "ok",
  "version": "2.0.0",
  "timestamp": "2024-01-15T10:30:00.000Z"
}
```

---

## GET /metrics

Basic operational metrics.

**Response** `200 OK`
```json
{
  "total_incidents": 5,
  "total_audit_entries": 12,
  "timestamp": "2024-01-15T10:30:00.000Z"
}
```

---

## Error Responses

All errors follow this format:
```json
{
  "error": "Internal server error",
  "detail": "Specific error message"
}
```

| Status | Meaning |
|--------|---------|
| `400` | Validation error (invalid severity, decision, etc.) |
| `404` | Incident/thread not found |
| `422` | Request body schema error |
| `500` | Unhandled server error |

---

## Interactive API Docs

When the server is running, visit:
- **Swagger UI**: http://localhost:8000/docs
- **ReDoc**: http://localhost:8000/redoc
- **OpenAPI JSON**: http://localhost:8000/openapi.json
