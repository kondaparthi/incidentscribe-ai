"""
state.py — LangGraph state schema for the incident automation pipeline.

Each node reads from and writes to this TypedDict.
LangGraph merges partial updates; fields not returned by a node are preserved.
"""
from __future__ import annotations

from typing import Any, Optional
from typing_extensions import TypedDict, Annotated
import operator


class IncidentPayload(TypedDict):
    """Raw input from the SQS message."""
    service: str
    environment: str
    severity: str          # critical | high | medium | low
    error_log: str         # raw stack trace / error log text
    timestamp: str         # ISO-8601


class PastIncident(TypedDict):
    """A similar past incident retrieved from pgvector."""
    incident_id: str
    summary: str
    root_cause: str
    resolution: str
    jira_key: Optional[str]
    similarity_score: float


class JiraTicketDraft(TypedDict):
    """Structured draft for human review before Jira issue creation."""
    summary: str
    description: str       # Jira wiki markup / ADF
    priority: str          # Highest | High | Medium | Low
    labels: list[str]
    components: list[str]
    suggested_assignee: Optional[str]
    root_cause_hypothesis: str
    recommended_actions: list[str]


class AgentState(TypedDict):
    """Full pipeline state — passed between every LangGraph node."""

    # ── Input ─────────────────────────────────────────────────
    incident: IncidentPayload

    # ── Analysis ──────────────────────────────────────────────
    similar_incidents: Annotated[list[PastIncident], operator.add]  # accumulates across retries
    incident_analysis: str          # LLM narrative analysis
    severity_assessment: str        # confirmed/escalated severity

    # ── Draft ─────────────────────────────────────────────────
    jira_draft: Optional[JiraTicketDraft]
    draft_s3_key: Optional[str]     # S3 key where full draft JSON is stored
    draft_review_message_id: Optional[str]  # SQS message ID for the review queue

    # ── Final (post-approval, populated by Lambda finalizer) ──
    jira_issue_key: Optional[str]
    confluence_page_url: Optional[str]

    # ── Control ───────────────────────────────────────────────
    error: Optional[str]            # set by any node on unrecoverable failure
    retry_count: int
