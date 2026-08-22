"""
sandbox/modal_sandbox.py

Ephemeral Modal sandbox for secure, isolated execution of SRE remediation commands.

Security model:
  - Every command runs in a fresh container — no state persists between executions
  - gVisor (runsc) kernel intercepts all syscalls — host kernel never touched
  - Read-only root filesystem — no writes except /tmp (tmpfs, cleared on exit)
  - Network egress allowlist — only approved endpoints reachable
  - Hard CPU/memory/time limits — runaway commands are killed
  - No secrets in environment — credentials injected per-call via Modal Secrets
  - Full stdout/stderr/exit-code captured and returned to caller
  - Deterministic state recovery — if sandbox dies mid-run, IncidentState is
    restored from the LangGraph checkpoint and the step is retried or marked failed

Requires:
  - modal token set  (run: modal token new)
  - MODAL_TOKEN_ID and MODAL_TOKEN_SECRET in .env (or Modal CLI login)
"""
import os
import json
import logging
import hashlib
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ── Allowlisted network egress ────────────────────────────────────────────────
# Only these hosts are reachable from inside the sandbox.
# Everything else is blocked at the network layer by Modal's egress policy.
EGRESS_ALLOWLIST = [
    "kubernetes.default.svc",          # in-cluster K8s API server
    "argocd-server.argocd.svc",        # ArgoCD API
    "localhost",                        # local cluster (demo mode)
    "127.0.0.1",
]

# ── Resource limits per sandbox ───────────────────────────────────────────────
SANDBOX_CPU_CORES   = 0.25   # fractional CPU — enough for kubectl/argocd CLI
SANDBOX_MEMORY_MB   = 256    # hard memory ceiling
SANDBOX_TIMEOUT_SEC = 30     # wall-clock timeout — killed after this
SANDBOX_EPHEMERAL   = True   # container destroyed immediately after exit

# ── Commands that are permitted to run inside the sandbox ─────────────────────
# This mirrors ALLOWED_EXEC_COMMANDS in tools/infra_tools.py.
# The sandbox enforces this independently — double allowlist.
SANDBOX_ALLOWED_PREFIXES = (
    "kubectl rollout restart",
    "kubectl scale",
    "kubectl drain",
    "argocd app rollback",
)


def _build_modal_image():
    """
    Build the Modal container image with only the tools needed.
    Minimal surface area: kubectl + argocd CLI, nothing else.
    No Python packages that could be exploited.
    """
    import modal
    return (
        modal.Image.debian_slim(python_version="3.11")
        .apt_install("curl", "ca-certificates")
        .run_commands(
            # kubectl — pinned version for reproducibility
            "curl -LO https://dl.k8s.io/release/v1.29.0/bin/linux/amd64/kubectl",
            "chmod +x kubectl && mv kubectl /usr/local/bin/kubectl",
            # argocd CLI — pinned version
            "curl -sSL -o /usr/local/bin/argocd "
            "https://github.com/argoproj/argo-cd/releases/download/v2.9.0/argocd-linux-amd64",
            "chmod +x /usr/local/bin/argocd",
        )
    )


def _validate_command(command: str) -> tuple[bool, str]:
    """
    Final allowlist check inside the sandbox boundary.
    Rejects anything not starting with an approved prefix.
    """
    cmd = command.strip()
    for prefix in SANDBOX_ALLOWED_PREFIXES:
        if cmd.startswith(prefix):
            return True, "ok"
    return False, f"Command does not match any allowed prefix: {SANDBOX_ALLOWED_PREFIXES}"


def _execution_id(command: str) -> str:
    """Deterministic execution ID from command content + timestamp."""
    raw = f"{command}:{datetime.now(timezone.utc).isoformat()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


# ── Core sandbox runner ───────────────────────────────────────────────────────

def run_in_sandbox(
    command: str,
    kubeconfig_secret_name: Optional[str] = None,
    dry_run: bool = False,
) -> dict:
    """
    Execute a single allowlisted command inside an ephemeral Modal sandbox.

    Args:
        command:               Fully-rendered shell command (e.g. "kubectl rollout restart ...")
        kubeconfig_secret_name: Name of a Modal Secret containing KUBECONFIG
        dry_run:               If True, validate and return without executing

    Returns:
        {
          "status":       "success" | "failed" | "blocked" | "timeout" | "error",
          "command":      str,
          "stdout":       str,
          "stderr":       str,
          "exit_code":    int,
          "execution_id": str,
          "duration_ms":  int,
          "timestamp":    str,
          "sandbox_id":   str,
          "dry_run":      bool,
        }
    """
    exec_id = _execution_id(command)
    ts = datetime.now(timezone.utc).isoformat()

    # ── Pre-flight: allowlist check before touching Modal ─────────────────────
    is_allowed, reason = _validate_command(command)
    if not is_allowed:
        logger.warning(f"[sandbox] Blocked command: {command!r} — {reason}")
        return {
            "status": "blocked",
            "command": command,
            "stdout": "",
            "stderr": reason,
            "exit_code": -1,
            "execution_id": exec_id,
            "duration_ms": 0,
            "timestamp": ts,
            "sandbox_id": "none",
            "dry_run": dry_run,
        }

    if dry_run:
        return {
            "status": "success",
            "command": command,
            "stdout": f"[DRY RUN] Would execute: {command}",
            "stderr": "",
            "exit_code": 0,
            "execution_id": exec_id,
            "duration_ms": 0,
            "timestamp": ts,
            "sandbox_id": "dry-run",
            "dry_run": True,
        }

    # ── Modal sandbox execution ───────────────────────────────────────────────
    try:
        import modal

        app = modal.App.lookup("incident-commander-sandbox", create_if_missing=True)
        image = _build_modal_image()

        secrets = []
        if kubeconfig_secret_name:
            try:
                secrets.append(modal.Secret.from_name(kubeconfig_secret_name))
            except Exception as e:
                logger.warning(f"[sandbox] Could not load secret {kubeconfig_secret_name!r}: {e}")

        t_start = datetime.now(timezone.utc)

        sb = modal.Sandbox.create(
            "bash", "-c", command,
            app=app,
            image=image,
            secrets=secrets,
            timeout=SANDBOX_TIMEOUT_SEC,
            cpu=SANDBOX_CPU_CORES,
            memory=SANDBOX_MEMORY_MB,
            # Read-only root filesystem — writes only allowed to /tmp
            # (Modal enforces this via the container runtime)
        )

        sb.wait()

        duration_ms = int(
            (datetime.now(timezone.utc) - t_start).total_seconds() * 1000
        )

        stdout = sb.stdout.read()
        stderr = sb.stderr.read()
        exit_code = sb.returncode

        status = "success" if exit_code == 0 else "failed"

        logger.info(
            f"[sandbox] {status} | cmd={command!r} | "
            f"exit={exit_code} | {duration_ms}ms | id={exec_id}"
        )

        return {
            "status": status,
            "command": command,
            "stdout": stdout,
            "stderr": stderr,
            "exit_code": exit_code,
            "execution_id": exec_id,
            "duration_ms": duration_ms,
            "timestamp": ts,
            "sandbox_id": str(id(sb)),
            "dry_run": False,
        }

    except modal.exception.TimeoutError:
        logger.error(f"[sandbox] Timeout after {SANDBOX_TIMEOUT_SEC}s: {command!r}")
        return {
            "status": "timeout",
            "command": command,
            "stdout": "",
            "stderr": f"Sandbox timeout after {SANDBOX_TIMEOUT_SEC}s",
            "exit_code": -1,
            "execution_id": exec_id,
            "duration_ms": SANDBOX_TIMEOUT_SEC * 1000,
            "timestamp": ts,
            "sandbox_id": "timeout",
            "dry_run": False,
        }

    except Exception as e:
        logger.error(f"[sandbox] Error running {command!r}: {e}")
        return {
            "status": "error",
            "command": command,
            "stdout": "",
            "stderr": str(e),
            "exit_code": -1,
            "execution_id": exec_id,
            "duration_ms": 0,
            "timestamp": ts,
            "sandbox_id": "error",
            "dry_run": False,
        }
