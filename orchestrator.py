"""
LangGraph Orchestrator: TriageNode → DiagnosticsNode → PlannerNode
                         → HumanApprovalWait (interrupt) → ExecutionNode → PostMortemNode
"""
import os
from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver
from agents.state import IncidentState
from agents.triage_agent import triage_agent
from agents.diagnostics_agent import diagnostics_agent
from agents.remediation_planner import remediation_planner_agent
from hitl.slack_hitl import human_approval_node
from agents.post_mortem import post_mortem_generator
from telemetry.tracing import trace_agent

# SANDBOX_MODE=modal  → Modal ephemeral sandboxes (production)
# SANDBOX_MODE=dry_run → validate only, no execution
# SANDBOX_MODE=local   → local simulation (default, demo)
_SANDBOX_MODE = os.getenv("SANDBOX_MODE", "local")
if _SANDBOX_MODE in ("modal", "dry_run"):
    from sandbox.engine import sandboxed_execution_engine as execution_engine
else:
    from execution.engine import execution_engine


def _should_execute(state: IncidentState) -> str:
    """Route after HITL: execute if approved, else go to post-mortem."""
    return "execute" if state.human_decision == "approved" else "post_mortem"


def build_graph(checkpointer=None):
    graph = StateGraph(IncidentState)

    # Register nodes with telemetry tracing
    graph.add_node("triage", trace_agent("triage")(triage_agent))
    graph.add_node("diagnostics", trace_agent("diagnostics")(diagnostics_agent))
    graph.add_node("planner", trace_agent("planner")(remediation_planner_agent))
    graph.add_node("human_approval", human_approval_node)
    graph.add_node("execute", trace_agent("execution")(execution_engine))
    graph.add_node("post_mortem", trace_agent("post_mortem")(post_mortem_generator))

    # Edges
    graph.set_entry_point("triage")
    graph.add_edge("triage", "diagnostics")
    graph.add_edge("diagnostics", "planner")
    graph.add_edge("planner", "human_approval")
    graph.add_conditional_edges("human_approval", _should_execute, {
        "execute": "execute",
        "post_mortem": "post_mortem",
    })
    graph.add_edge("execute", "post_mortem")
    graph.add_edge("post_mortem", END)

    cp = checkpointer or MemorySaver()
    return graph.compile(
        checkpointer=cp,
        interrupt_before=["human_approval"],  # Pause before HITL node
    )


# Singleton graph instance
_graph = None


def get_graph():
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph
