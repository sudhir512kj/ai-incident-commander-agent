"""Input/output guardrails: command allowlist enforcement and PII redaction."""
import re
from typing import Any

# Destructive command patterns to block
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

_COMPILED_BLOCKED = [re.compile(p, re.IGNORECASE) for p in _BLOCKED_PATTERNS]

# Simple PII patterns for redaction
_PII_PATTERNS = {
    "email": (re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}"), "<EMAIL>"),
    "aws_key": (re.compile(r"AKIA[0-9A-Z]{16}"), "<AWS_ACCESS_KEY>"),
    "secret_key": (re.compile(r"(?i)(secret[_-]?key|api[_-]?key|password)\s*[:=]\s*\S+"), "<REDACTED_SECRET>"),
    "ip_private": (re.compile(r"\b(10|172\.(1[6-9]|2\d|3[01])|192\.168)\.\d+\.\d+\b"), "<INTERNAL_IP>"),
}


def check_input_safety(text: str) -> tuple[bool, str]:
    """Returns (is_safe, reason). Blocks destructive commands."""
    for pattern in _COMPILED_BLOCKED:
        if pattern.search(text):
            return False, f"Blocked: matches destructive pattern '{pattern.pattern}'"
    return True, "ok"


def redact_pii(text: str) -> str:
    """Redact PII and secrets from text before logging."""
    for _, (pattern, replacement) in _PII_PATTERNS.items():
        text = pattern.sub(replacement, text)
    return text


def validate_remediation_plan(plan: list[dict]) -> tuple[bool, list[str]]:
    """Validate all steps in a remediation plan against safety rules."""
    issues = []
    for i, step in enumerate(plan):
        cmd = step.get("command", "") + " " + step.get("description", "")
        is_safe, reason = check_input_safety(cmd)
        if not is_safe:
            issues.append(f"Step {i+1}: {reason}")
    return len(issues) == 0, issues
