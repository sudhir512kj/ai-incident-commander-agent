"""
Diagnostics Agent: queries logs, metrics, and runbooks via MCP servers.
Falls back to direct LangChain tools if MCP servers are unavailable.
"""
import json
import logging
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage, ToolMessage
from langchain_core.tools import BaseTool
from agents.state import IncidentState
from agents.llm_factory import get_llm

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a Diagnostics Agent for a production SRE team.
Use the available tools to investigate the incident. Call tools to:
- Fetch pod logs and deployment status for affected services
- Query CloudWatch metrics and error rates for anomalies
- Search runbooks for known remediation patterns
- Check service dependencies for blast radius

After investigation, provide:
1. Root cause (concise, technical)
2. Logs/metrics summary
3. Relevant runbook titles

Be systematic. Use tools before concluding."""


async def _get_tools() -> list[BaseTool]:
    """Load tools from MCP servers with fallback to direct tools."""
    try:
        from mcp_servers.mcp_client import get_mcp_tools
        tools = await get_mcp_tools()
        if tools:
            return tools
    except Exception as e:
        logger.warning(f"MCP tool load failed: {e}")
    # Fallback
    from tools.infra_tools import (
        get_pod_logs, get_deployment_status,
        get_cloudwatch_metrics, search_runbooks, get_service_dependencies,
    )
    return [get_pod_logs, get_deployment_status, get_cloudwatch_metrics,
            search_runbooks, get_service_dependencies]


async def diagnostics_agent(state: IncidentState) -> dict:
    tools = await _get_tools()
    llm = get_llm().bind_tools(tools)
    services = state.affected_services or ["unknown-service"]

    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=(
            f"Incident: {state.incident_id} | Severity: {state.severity}\n"
            f"Affected services: {', '.join(services)}\n"
            f"Alert: {state.alert_payload}\n\n"
            "Investigate and identify the root cause."
        )),
    ]

    tool_map = {t.name: t for t in tools}
    max_iterations = 6

    for _ in range(max_iterations):
        response: AIMessage = await llm.ainvoke(messages)
        messages.append(response)

        if not response.tool_calls:
            break

        for tc in response.tool_calls:
            tool_fn = tool_map.get(tc["name"])
            if tool_fn:
                try:
                    result = await tool_fn.ainvoke(tc["args"])
                    messages.append(ToolMessage(content=str(result), tool_call_id=tc["id"]))
                except Exception as e:
                    messages.append(ToolMessage(content=f"Tool error: {e}", tool_call_id=tc["id"]))

    final_text = response.content if response.content else "Diagnostics complete."

    # Extract runbook titles from tool results
    runbook_titles = []
    for msg in messages:
        if isinstance(msg, ToolMessage):
            try:
                data = json.loads(msg.content.replace("'", '"'))
                if isinstance(data, list) and data and "title" in data[0]:
                    runbook_titles = [r["title"] for r in data]
            except Exception:
                pass

    return {
        "root_cause": final_text,
        "logs_summary": final_text,
        "relevant_runbooks": runbook_titles,
        "messages": messages[2:],
    }
