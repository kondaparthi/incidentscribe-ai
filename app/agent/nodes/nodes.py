"""
nodes.py — LangGraph node functions for the incident automation pipeline.

Each function:
  - Receives the full AgentState
  - Returns a partial dict with only the fields it updates
  - Raises on unrecoverable errors (caught by graph error handler)

Pipeline:
  retrieve_context → analyze_incident → draft_jira_ticket → store_draft → notify_reviewer
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import boto3
import structlog
from langchain_aws import ChatBedrock
from langchain_core.messages import HumanMessage, SystemMessage

from agent.config import get_config
from agent.prompts.templates import (
    INCIDENT_ANALYSIS_SYSTEM,
    INCIDENT_ANALYSIS_HUMAN,
    JIRA_DRAFT_SYSTEM,
    JIRA_DRAFT_HUMAN,
    format_similar_incidents,
)
from agent.state import AgentState, JiraTicketDraft
from agent.tools.vector_store import retrieve_similar_incidents

log = structlog.get_logger(__name__)


def _get_llm() -> ChatBedrock:
    cfg = get_config()
    return ChatBedrock(
        model_id=cfg.bedrock_model_id,
        region_name=cfg.bedrock_region,
        model_kwargs={
            "max_tokens": 4096,
            "temperature": 0.1,   # low temp for structured, consistent output
        },
    )


# ── Node 1: Retrieve similar past incidents ────────────────────────────

def retrieve_context(state: AgentState) -> dict:
    """RAG lookup — find similar past incidents from pgvector."""
    incident = state["incident"]
    log.info("node_retrieve_context", service=incident["service"])

    similar = retrieve_similar_incidents(
        error_log=incident["error_log"],
        service=incident["service"],
    )

    log.info("retrieved_incidents", count=len(similar))
    return {"similar_incidents": similar}


# ── Node 2: Analyze the incident ───────────────────────────────────────

def analyze_incident(state: AgentState) -> dict:
    """LLM analysis of the incident + past context."""
    incident = state["incident"]
    similar = state.get("similar_incidents", [])
    log.info("node_analyze_incident", service=incident["service"])

    llm = _get_llm()
    similar_block = format_similar_incidents(
        [dict(s) for s in similar]
    )

    messages = [
        SystemMessage(content=INCIDENT_ANALYSIS_SYSTEM),
        HumanMessage(
            content=INCIDENT_ANALYSIS_HUMAN.format(
                service=incident["service"],
                environment=incident["environment"],
                severity=incident["severity"],
                timestamp=incident["timestamp"],
                error_log=incident["error_log"],
                similar_incidents_block=similar_block,
            )
        ),
    ]

    response = llm.invoke(messages)
    analysis = response.content

    # Extract severity assessment (look for the header in the response)
    severity_assessment = incident["severity"]
    for line in analysis.splitlines():
        if "severity assessment" in line.lower() and ":" in line:
            parts = line.split(":", 1)
            if len(parts) > 1:
                severity_assessment = parts[1].strip().split()[0].lower()
            break

    log.info("analysis_complete", chars=len(analysis))
    return {
        "incident_analysis": analysis,
        "severity_assessment": severity_assessment,
    }


# ── Node 3: Draft the Jira ticket ─────────────────────────────────────

def draft_jira_ticket(state: AgentState) -> dict:
    """Generate a structured Jira ticket draft via LLM."""
    incident = state["incident"]
    similar = state.get("similar_incidents", [])
    log.info("node_draft_jira_ticket", service=incident["service"])

    llm = _get_llm()
    past_refs = "\n".join(
        f"- [{s.get('jira_key', 'N/A')}] {s['summary']}" for s in similar
    ) or "None"

    messages = [
        SystemMessage(content=JIRA_DRAFT_SYSTEM),
        HumanMessage(
            content=JIRA_DRAFT_HUMAN.format(
                incident_analysis=state["incident_analysis"],
                service=incident["service"],
                environment=incident["environment"],
                severity_assessment=state["severity_assessment"],
                timestamp=incident["timestamp"],
                error_log=incident["error_log"],
                past_references=past_refs,
            )
        ),
    ]

    response = llm.invoke(messages)
    raw = response.content.strip()

    # Strip any accidental markdown fences
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    raw = raw.strip().rstrip("```").strip()

    draft_dict = json.loads(raw)
    draft = JiraTicketDraft(**draft_dict)

    log.info("draft_generated", summary=draft["summary"], priority=draft["priority"])
    return {"jira_draft": draft}


# ── Node 4: Persist draft to S3 ───────────────────────────────────────

def store_draft(state: AgentState) -> dict:
    """Save the full draft (incident + analysis + ticket) to S3 for the reviewer."""
    cfg = get_config()
    incident = state["incident"]
    draft = state["jira_draft"]
    log.info("node_store_draft")

    draft_id = str(uuid.uuid4())
    s3_key = (
        f"drafts/{incident['environment']}/{incident['service']}/"
        f"{datetime.now(timezone.utc).strftime('%Y/%m/%d')}/{draft_id}.json"
    )

    payload = {
        "draft_id": draft_id,
        "incident": incident,
        "similar_incidents": [dict(s) for s in state.get("similar_incidents", [])],
        "incident_analysis": state["incident_analysis"],
        "severity_assessment": state["severity_assessment"],
        "jira_draft": dict(draft),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "status": "pending_review",
    }

    s3 = boto3.client("s3", region_name=cfg.aws_region)
    s3.put_object(
        Bucket=cfg.drafts_bucket,
        Key=s3_key,
        Body=json.dumps(payload, indent=2),
        ContentType="application/json",
        Metadata={
            "service": incident["service"],
            "environment": incident["environment"],
            "severity": state["severity_assessment"],
        },
    )

    log.info("draft_stored", s3_key=s3_key, draft_id=draft_id)
    return {"draft_s3_key": s3_key}


# ── Node 5: Notify reviewer (human-in-the-loop) ───────────────────────

def notify_reviewer(state: AgentState) -> dict:
    """
    Send SNS email notification to reviewer with draft summary.
    Human reviewer must explicitly call the approval API.
    """
    cfg = get_config()
    incident = state["incident"]
    draft = state["jira_draft"]
    s3_key = state["draft_s3_key"]
    log.info("node_notify_reviewer")

    # ── SNS: email notification ───────────────────────────────
    sns = boto3.client("sns", region_name=cfg.aws_region)
    email_subject = (
        f"[{state['severity_assessment'].upper()}] Incident Draft Ready: "
        f"{incident['service']} — Review Required"
    )
    email_body = _build_review_email(incident, draft, state, s3_key, cfg)
    sns.publish(
        TopicArn=cfg.reviewer_sns_topic_arn,
        Subject=email_subject[:100],  # SNS subject limit
        Message=email_body,
    )

    # No queue side effect here: approval is explicit and authenticated via API.
    log.info("reviewer_notified", s3_key=s3_key)
    return {"draft_review_message_id": None}


def _build_review_email(incident, draft, state, s3_key, cfg) -> str:
    actions = "\n".join(
        f"  {i}. {a}" for i, a in enumerate(draft.get("recommended_actions", []), 1)
    )
    return f"""\
A new incident ticket draft is ready for your review.

SERVICE:     {incident['service']}
ENVIRONMENT: {incident['environment']}
SEVERITY:    {state['severity_assessment'].upper()}
TIMESTAMP:   {incident['timestamp']}

PROPOSED JIRA TICKET
─────────────────────────────────────────────
Summary:  {draft['summary']}
Priority: {draft['priority']}
Labels:   {', '.join(draft.get('labels', []))}

Root Cause Hypothesis:
{draft['root_cause_hypothesis']}

Recommended Actions:
{actions}
─────────────────────────────────────────────

Draft stored at: s3://{cfg.drafts_bucket}/{s3_key}

To APPROVE: Call the approval API endpoint (AWS_IAM auth):
            {{"draft_s3_key":"{s3_key}","action":"approve"}}

To REJECT:  Call the rejection API endpoint (AWS_IAM auth):
            {{"draft_s3_key":"{s3_key}","action":"reject","reason":"<reason>"}}

— LangGraph Incident Agent
"""


# ── Error handler node ─────────────────────────────────────────────────

def handle_error(state: AgentState) -> dict:
    """Terminal error node — logs failure and publishes ops alert."""
    cfg = get_config()
    error_msg = state.get("error", "Unknown error")
    incident = state.get("incident", {})

    log.error(
        "pipeline_failed",
        error=error_msg,
        service=incident.get("service"),
        retry_count=state.get("retry_count", 0),
    )

    try:
        sns = boto3.client("sns", region_name=cfg.aws_region)
        # OpsAlertTopic ARN is not in state — derive from reviewer topic
        # (in production, add OPS_ALERT_TOPIC_ARN as a separate env var)
        sns.publish(
            TopicArn=cfg.reviewer_sns_topic_arn,
            Subject=f"[PIPELINE FAILURE] {incident.get('service', 'unknown')} incident not processed",
            Message=f"Pipeline error: {error_msg}\n\nIncident: {json.dumps(incident, indent=2)}",
        )
    except Exception as e:
        log.error("ops_alert_failed", exc=str(e))

    return {}
