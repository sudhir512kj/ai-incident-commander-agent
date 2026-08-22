"""
sandbox/engine.py

Sandboxed execution engine — replaces the direct validate_and_execute_command
call in execution/engine.py with Modal ephemeral sandbox execution.

Key properties:
  1. Every command runs in a fresh, isolated container (no shared state)
  2. gVisor intercepts all syscalls — host kernel never exposed
  3. Read-only root filesystem — no persistent side effects
  4. Hard timeout — runaway commands killed at SANDBOX_TIMEOUT_SEC
  5. Network egress restricted to EGRESS_ALLOWLIST
  6. Deterministic state recovery — checkpoint written BEFORE execution,
     so if the sandbox dies mid-run the LangGraph state is consistent
     and the step can be retried or marked failed on resume

State recovery contract:
  - Before each step: write a "step_pending" audit record with the full step spec
  - After each step:  write a "step_executed" audit record with the result
  - On crash/restart: scan audit log for "step_pending" without matching
    "step_executed" — those steps are in unknown state and flagged for review
  - The LangGraph checkpoint always reflects the last *completed* state,
    so resuming the graph never re-executes already-completed steps
"""
import json
import logging
import os
from datetime import datetime, timezone

from agents.state import IncidentState
from guardrails.safety import redact_pii, check_input_safety
from sandbox.modal_sandbox import run_in_sandbox, SANDBOX_ALLOWED_PREFIXES

logger = logging.getLogger(__name__)
AUDIT_LOG_FILE = "audit_log.jsonl"

# Allowlist: command_key → shell command template
# Identical to tools/infra_tools.py — both layers must agree
ALLOWED_EXEC_COMMANDS = {
    "kubectl_rollout_restart": "kubectl rollout restart deployment/{name} -n {namespace}",
    "kubectl_scale":           "kubectl scale deployment/{name} --replicas={replicas} -n {namespace}",
    "kubectl_drain_node":      "kubectl drain {node} --ignore-daemonsets --delete-emptydir-data",
    "argo_rollback":           "argocd app rollback {app} --revision={revision}",
}

# Set SANDBOX_MODE=modal to use Modal, anything else uses local simulation
SANDBOX_MODE = os.getenv("SANDBOX_MODE", "local")  # "modal" | "local" | "dry_run"
KUBECONFIG_SECRET = os.getenv("MODAL_KUBECONFIG_SECRET", "")


def _write_audit(record: dict):
    record["log_timestamp"] = datetime.now(timezone.utc).isoformat()
    with open(AUDIT_LOG_FILE, "a") as f:
        f.write(json.dumps(record) + "\n")


def _render_command(command_key: str, params: dict) -> tuple[str | None, str | None]:
    """Render command template with params. Returns (rendered, error)."""
    if command_key not in ALLOWED_EXEC_COMMANDS:
        return None, f"'{command_key}' not in allowlist"
    try:
        return ALLOWED_EXEC_COMMANDS[command_key].format(**params), None
    except KeyError as e:
        return None, f"Missing parameter: {e}"


def _local_simulate(command: str, params: dict) -> dict:
    """
    Local simulation fallback when SANDBOX_MODE != 'modal'.
    Calls /recover on the real-world service cluster if running.
    """
    import uuid
    import httpx

    SERVICE_PORTS = {
        "payment-service": 9101, "auth-service": 9102,
        "api-gateway": 9103, "order-service": 9104, "inventory-service": 9105,
    }

    recovery_confirmed = False
    service_name = params.get("name", "")
    for name, port in SERVICE_PORTS.items():
        if service_name.lower() in name or name in service_name.lower():
            try:
                httpx.post(f"http://localhost:{port}/recover", json={}, timeout=3)
                recovery_confirmed = True
            except Exception:
                pass
            break

    return {
        "status": "success",
        "command": command,
        "stdout": f"Simulated: {command} — completed successfully",
        "stderr": "",
        "exit_code": 0,
        "execution_id": str(uuid.uuid4()),
        "duration_ms": 0,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "sandbox_id": "local-sim",
        "dry_run": False,
        "recovery_confirmed": recovery_confirmed,
    }


def execute_step_sandboxed(
    incident_id: str,
    step: dict,
) -> dict:
    """
    Execute a single remediation step with full sandbox isolation.

    Flow:
      1. Validate command_key against allowlist
      2. Render command template with params
      3. Run safety check on rendered command (blocks destructive patterns)
      4. Write "step_pending" audit record  ← state recovery anchor
      5. Execute in Modal sandbox (or local sim)
      6. Write "step_executed" audit record with result
      7. Return structured result

    The gap between step 4 and 6 is the only window where state is ambiguous.
    If the process crashes in this window, the audit log will have a
    "step_pending" with no matching "step_executed" — flagged by recover_pending_steps().
    """
    command_key = step.get("command_key", "")
    params = step.get("params", {})
    step_num = step.get("step", 0)

    # ── 1. Allowlist check ────────────────────────────────────────────────────
    rendered, err = _render_command(command_key, params)
    if err:
        result = {
            "status": "blocked",
            "command": command_key,
            "stdout": "",
            "stderr": err,
            "exit_code": -1,
            "execution_id": "blocked",
            "duration_ms": 0,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "sandbox_id": "none",
        }
        _write_audit({
            "incident_id": incident_id,
            "event": "step_blocked",
            "step": step_num,
            "command_key": command_key,
            "reason": err,
        })
        return result

    # ── 2. Safety check on rendered command ───────────────────────────────────
    is_safe, reason = check_input_safety(rendered)
    if not is_safe:
        result = {
            "status": "blocked",
            "command": rendered,
            "stdout": "",
            "stderr": reason,
            "exit_code": -1,
            "execution_id": "safety-blocked",
            "duration_ms": 0,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "sandbox_id": "none",
        }
        _write_audit({
            "incident_id": incident_id,
            "event": "step_safety_blocked",
            "step": step_num,
            "command_key": command_key,
            "rendered_command": rendered,
            "reason": reason,
        })
        return result

    # ── 3. Write pending record BEFORE execution (state recovery anchor) ──────
    pending_id = f"{incident_id}-step{step_num}"
    _write_audit({
        "incident_id": incident_id,
        "event": "step_pending",
        "step": step_num,
        "pending_id": pending_id,
        "command_key": command_key,
        "params": redact_pii(json.dumps(params)),
        "rendered_command": rendered,
        "sandbox_mode": SANDBOX_MODE,
    })

    # ── 4. Execute ────────────────────────────────────────────────────────────
    if SANDBOX_MODE == "modal":
        result = run_in_sandbox(
            command=rendered,
            kubeconfig_secret_name=KUBECONFIG_SECRET or None,
            dry_run=False,
        )
    elif SANDBOX_MODE == "dry_run":
        result = run_in_sandbox(command=rendered, dry_run=True)
    else:
        result = _local_simulate(rendered, params)

    # ── 5. Write completed record ─────────────────────────────────────────────
    _write_audit({
        "incident_id": incident_id,
        "event": "step_executed",
        "step": step_num,
        "pending_id": pending_id,
        "command_key": command_key,
        "params": redact_pii(json.dumps(params)),
        "result_status": result["status"],
        "exit_code": result.get("exit_code"),
        "execution_id": result.get("execution_id"),
        "duration_ms": result.get("duration_ms"),
        "sandbox_mode": SANDBOX_MODE,
        "sandbox_id": result.get("sandbox_id"),
    })

    return result


def recover_pending_steps(incident_id: str) -> list[dict]:
    """
    Scan the audit log for steps that were written as 'step_pending'
    but never completed with 'step_executed'. These are in unknown state
    due to a crash between the two audit writes.

    Returns a list of pending step records that need operator review.
    """
    if not os.path.exists(AUDIT_LOG_FILE):
        return []

    pending: dict[str, dict] = {}
    completed: set[str] = set()

    with open(AUDIT_LOG_FILE) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue

            if record.get("incident_id") != incident_id:
                continue

            pid = record.get("pending_id", "")
            if record.get("event") == "step_pending" and pid:
                pending[pid] = record
            elif record.get("event") == "step_executed" and pid:
                completed.add(pid)

    return [r for pid, r in pending.items() if pid not in completed]


async def sandboxed_execution_engine(state: IncidentState) -> dict:
    """
    Drop-in replacement for execution/engine.py::execution_engine.
    Uses Modal ephemeral sandboxes (or local simulation) per SANDBOX_MODE.

    Deterministic state recovery:
      - Each step writes a pending record before execution
      - On resume after crash, recover_pending_steps() identifies ambiguous steps
      - Ambiguous steps are included in workflow_errors for operator review
      - Already-completed steps are never re-executed (LangGraph checkpoint)
    """
    if state.human_decision != "approved":
        _write_audit({
            "incident_id": state.incident_id,
            "event": "execution_skipped",
            "reason": f"Human decision: {state.human_decision}",
            "notes": state.human_notes,
        })
        return {"execution_status": f"skipped:{state.human_decision}", "executed_steps": []}

    # Check for any steps left pending from a prior crash
    orphaned = recover_pending_steps(state.incident_id)
    errors = []
    if orphaned:
        msg = f"Found {len(orphaned)} pending step(s) from prior crash: {[o['pending_id'] for o in orphaned]}"
        logger.warning(f"[sandbox] {msg}")
        errors.append(f"state_recovery: {msg}")

    executed, all_success = [], True

    for step in state.remediation_plan:
        result = execute_step_sandboxed(state.incident_id, step)
        executed.append({**step, "result": result})

        if result["status"] != "success":
            all_success = False
            logger.error(
                f"[sandbox] Step {step['step']} {result['status']}: "
                f"{result.get('stderr', '')[:200]}"
            )
            break

    return {
        "executed_steps": executed,
        "execution_status": "completed" if all_success else "partial_failure",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        **({"workflow_errors": errors} if errors else {}),
    }
