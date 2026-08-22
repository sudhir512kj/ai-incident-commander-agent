"""Telemetry: Langfuse tracing wrapper for agent invocations."""
import os
import logging
from functools import wraps
from typing import Callable, Any

logger = logging.getLogger(__name__)

_langfuse = None


def get_langfuse():
    global _langfuse
    if _langfuse is None:
        pk = os.getenv("LANGFUSE_PUBLIC_KEY", "")
        sk = os.getenv("LANGFUSE_SECRET_KEY", "")
        host = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com")
        if pk and not pk.startswith("pk-lf-..."):
            try:
                from langfuse import Langfuse
                _langfuse = Langfuse(public_key=pk, secret_key=sk, host=host)
            except Exception as e:
                logger.warning(f"Langfuse init failed: {e}")
    return _langfuse


def trace_agent(name: str):
    """Decorator to wrap async agent nodes with Langfuse tracing."""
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
