"""
graph.py — LangGraph pipeline graph definition.

Flow:
  START
    └─► retrieve_context
          └─► analyze_incident
                └─► draft_jira_ticket
                      └─► store_draft
                            └─► notify_reviewer
                                  └─► END

Error routing: any node that sets state["error"] is routed to handle_error → END
"""
from __future__ import annotations

from langgraph.graph import StateGraph, START, END

from agent.state import AgentState
from agent.nodes.nodes import (
    retrieve_context,
    analyze_incident,
    draft_jira_ticket,
    store_draft,
    notify_reviewer,
    handle_error,
)


def _should_continue(state: AgentState) -> str:
    """Route to error handler if any node set state['error']."""
    if state.get("error"):
        return "handle_error"
    return "continue"


def build_graph() -> StateGraph:
    graph = StateGraph(AgentState)

    # ── Nodes ─────────────────────────────────────────────────
    graph.add_node("retrieve_context", retrieve_context)
    graph.add_node("analyze_incident", analyze_incident)
    graph.add_node("draft_jira_ticket", draft_jira_ticket)
    graph.add_node("store_draft", store_draft)
    graph.add_node("notify_reviewer", notify_reviewer)
    graph.add_node("handle_error", handle_error)

    # ── Edges ─────────────────────────────────────────────────
    graph.add_edge(START, "retrieve_context")

    # After each node, check for error before proceeding
    for src, dst in [
        ("retrieve_context",  "analyze_incident"),
        ("analyze_incident",  "draft_jira_ticket"),
        ("draft_jira_ticket", "store_draft"),
        ("store_draft",       "notify_reviewer"),
    ]:
        graph.add_conditional_edges(
            src,
            _should_continue,
            {"continue": dst, "handle_error": "handle_error"},
        )

    graph.add_edge("notify_reviewer", END)
    graph.add_edge("handle_error", END)

    return graph.compile()


# Singleton compiled graph — imported by main.py
pipeline = build_graph()
