"""
MCP Client: connects to all MCP servers via subprocess stdio transport
and converts their tools into LangChain-compatible BaseTool instances.

Each MCP server runs as a subprocess; the client communicates over stdin/stdout.
Falls back to direct LangChain @tool functions if MCP servers are unavailable.
"""
import sys
import logging
import asyncio
from pathlib import Path
from typing import Optional
from langchain_core.tools import BaseTool, StructuredTool
from langchain_core.tools import tool as lc_tool

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).parent.parent

# Registry of MCP server scripts
MCP_SERVERS = {
    "k8s": _PROJECT_ROOT / "mcp_servers" / "k8s_mcp_server.py",
    "observability": _PROJECT_ROOT / "mcp_servers" / "observability_mcp_server.py",
    "runbook": _PROJECT_ROOT / "mcp_servers" / "runbook_mcp_server.py",
}


async def _load_mcp_tools_from_server(server_name: str, script_path: Path) -> list[BaseTool]:
    """Launch an MCP server subprocess and load its tools as LangChain tools."""
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from langchain_mcp_adapters.tools import load_mcp_tools

        server_params = StdioServerParameters(
            command=sys.executable,
            args=[str(script_path)],
        )
        async with stdio_client(server_params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await load_mcp_tools(session)
                logger.info(f"[MCP] Loaded {len(tools)} tools from '{server_name}' server")
                return tools
    except ImportError:
        logger.warning(f"[MCP] langchain-mcp-adapters not installed, falling back for '{server_name}'")
        return []
    except Exception as e:
        logger.warning(f"[MCP] Failed to load tools from '{server_name}': {e}")
        return []


async def get_mcp_tools() -> list[BaseTool]:
    """
    Load tools from all MCP servers concurrently.
    Falls back to direct LangChain tools if any server fails.
    """
    results = await asyncio.gather(
        *[_load_mcp_tools_from_server(name, path) for name, path in MCP_SERVERS.items()],
        return_exceptions=True,
    )

    all_tools: list[BaseTool] = []
    for result in results:
        if isinstance(result, list):
            all_tools.extend(result)

    if all_tools:
        logger.info(f"[MCP] Total tools loaded via MCP: {len(all_tools)}")
        return all_tools

    # Fallback: use direct LangChain tools
    logger.warning("[MCP] All MCP servers unavailable — using direct LangChain tool fallback")
    return _get_fallback_tools()


def _get_fallback_tools() -> list[BaseTool]:
    """Direct LangChain @tool fallback when MCP servers are not reachable."""
    from tools.infra_tools import (
        get_pod_logs, get_deployment_status,
        get_cloudwatch_metrics, search_runbooks, get_service_dependencies,
    )
    return [get_pod_logs, get_deployment_status, get_cloudwatch_metrics,
            search_runbooks, get_service_dependencies]


# Synchronous wrapper for use in non-async contexts
def get_mcp_tools_sync() -> list[BaseTool]:
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Already in async context — caller should use await get_mcp_tools()
            return _get_fallback_tools()
        return loop.run_until_complete(get_mcp_tools())
    except Exception as e:
        logger.warning(f"[MCP] Sync tool load failed: {e}")
        return _get_fallback_tools()
