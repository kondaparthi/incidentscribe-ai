"""
main.py — Fargate task entrypoint.

ECS task receives the SQS message body as INCIDENT_PAYLOAD env var
(injected by EventBridge Pipe container override).
Parses it, runs the LangGraph pipeline, exits 0 on success or 1 on failure.
SQS message deletion is handled by EventBridge Pipe on exit 0.
"""
from __future__ import annotations

import json
import os
import sys

import structlog
import boto3

from agent.graph.graph import pipeline
from agent.state import AgentState, IncidentPayload

# Configure structured JSON logging (CloudWatch Logs Insights compatible)
structlog.configure(
    processors=[
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ]
)
log = structlog.get_logger(__name__)


def parse_incident(raw: str) -> IncidentPayload:
    """Parse and validate the SQS message body."""
    data = json.loads(raw)

    required = {"service", "environment", "severity", "error_log", "timestamp"}
    missing = required - set(data.keys())
    if missing:
        raise ValueError(f"Incident payload missing required fields: {missing}")

    if data["severity"] not in {"critical", "high", "medium", "low"}:
        raise ValueError(f"Invalid severity: {data['severity']}")

    return IncidentPayload(
        service=data["service"],
        environment=data["environment"],
        severity=data["severity"],
        error_log=data["error_log"],
        timestamp=data["timestamp"],
    )


def main() -> int:
    raw_payload = os.environ.get("INCIDENT_PAYLOAD")
    if not raw_payload:
        log.error("missing_incident_payload", msg="INCIDENT_PAYLOAD env var not set")
        return 1

    try:
        incident = parse_incident(raw_payload)
    except (json.JSONDecodeError, ValueError, KeyError) as e:
        log.error("invalid_incident_payload", error=str(e), raw=raw_payload[:500])
        return 1

    structlog.contextvars.bind_contextvars(
        service=incident["service"],
        environment=incident["environment"],
        severity=incident["severity"],
    )
    log.info("pipeline_start", incident=incident)

    initial_state: AgentState = {
        "incident": incident,
        "similar_incidents": [],
        "incident_analysis": "",
        "severity_assessment": incident["severity"],
        "jira_draft": None,
        "draft_s3_key": None,
        "draft_review_message_id": None,
        "jira_issue_key": None,
        "confluence_page_url": None,
        "error": None,
        "retry_count": 0,
    }

    try:
        final_state = pipeline.invoke(initial_state)
    except Exception as e:
        log.error("pipeline_unhandled_exception", error=str(e), exc_info=True)
        return 1

    if final_state.get("error"):
        log.error("pipeline_completed_with_error", error=final_state["error"])
        return 1

    log.info(
        "pipeline_success",
        draft_s3_key=final_state.get("draft_s3_key"),
        review_message_id=final_state.get("draft_review_message_id"),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
