"""
tests/test_pipeline.py — Integration test for the LangGraph pipeline.
Run locally with a .env file containing real or mock credentials.

Usage:
  pip install pytest python-dotenv
  pytest tests/test_pipeline.py -v -s
"""
from __future__ import annotations

import json
import os
import pytest
from unittest.mock import patch, MagicMock

# Load .env for local testing
from dotenv import load_dotenv
load_dotenv()


# ── Unit: state parsing ────────────────────────────────────────────────

def test_parse_valid_incident():
    from main import parse_incident
    raw = json.dumps({
        "service": "payment-service",
        "environment": "prod",
        "severity": "high",
        "error_log": "NullPointerException at line 42",
        "timestamp": "2026-06-17T12:00:00Z",
    })
    incident = parse_incident(raw)
    assert incident["service"] == "payment-service"
    assert incident["severity"] == "high"


def test_parse_missing_field():
    from main import parse_incident
    raw = json.dumps({"service": "x"})  # missing required fields
    with pytest.raises(ValueError, match="missing required fields"):
        parse_incident(raw)


def test_parse_invalid_severity():
    from main import parse_incident
    raw = json.dumps({
        "service": "x", "environment": "prod",
        "severity": "UNKNOWN", "error_log": "err",
        "timestamp": "2026-01-01T00:00:00Z",
    })
    with pytest.raises(ValueError, match="Invalid severity"):
        parse_incident(raw)


# ── Unit: prompt formatting ────────────────────────────────────────────

def test_format_similar_incidents_empty():
    from agent.prompts.templates import format_similar_incidents
    result = format_similar_incidents([])
    assert "No similar" in result


def test_format_similar_incidents_with_data():
    from agent.prompts.templates import format_similar_incidents
    incidents = [
        {
            "incident_id": "abc",
            "jira_key": "OPS-10",
            "summary": "DB connection pool exhausted",
            "root_cause": "Connection leak in ORM",
            "resolution": "Upgraded connection pool settings",
            "similarity_score": 0.92,
        }
    ]
    result = format_similar_incidents(incidents)
    assert "OPS-10" in result
    assert "92%" in result


# ── Integration: full pipeline with mocked AWS + Jira ─────────────────

@pytest.mark.integration
@patch("agent.tools.vector_store.retrieve_similar_incidents", return_value=[])
@patch("agent.nodes.nodes._get_llm")
@patch("boto3.client")
def test_pipeline_happy_path(mock_boto3, mock_llm_factory, mock_rag):
    """
    Runs the full graph with mocked LLM and AWS clients.
    Validates state transitions without hitting real services.
    """
    # Mock LLM responses
    mock_llm = MagicMock()
    mock_llm_factory.return_value = mock_llm

    mock_analysis_response = MagicMock()
    mock_analysis_response.content = (
        "Root Cause Hypothesis: NullPointerException caused by uninitialized payment gateway client.\n"
        "Severity Assessment: high\n"
        "Blast Radius: All payment transactions failing.\n"
        "Immediate Actions: 1. Restart payment-service pod. 2. Check gateway config."
    )

    draft_json = json.dumps({
        "summary": "[payment-service] NullPointerException in payment gateway",
        "description": "h2. Root Cause\nUninitialized client.",
        "priority": "High",
        "labels": ["payment-service", "prod", "npe"],
        "components": ["payments"],
        "suggested_assignee": None,
        "root_cause_hypothesis": "Uninitialized payment gateway client on startup",
        "recommended_actions": ["Restart pod", "Check gateway config"],
    })
    mock_draft_response = MagicMock()
    mock_draft_response.content = draft_json

    mock_llm.invoke.side_effect = [mock_analysis_response, mock_draft_response]

    # Mock S3 and SQS
    mock_s3 = MagicMock()
    mock_sqs = MagicMock()
    mock_sns = MagicMock()
    mock_sqs.send_message.return_value = {"MessageId": "test-msg-id"}
    mock_boto3.side_effect = lambda service, **kwargs: {
        "s3": mock_s3, "sqs": mock_sqs, "sns": mock_sns
    }.get(service, MagicMock())

    # Patch config
    with patch.dict(os.environ, {
        "AWS_REGION": "us-east-1",
        "BEDROCK_REGION": "us-east-1",
        "BEDROCK_MODEL_ID": "anthropic.claude-3-5-sonnet-20241022-v2:0",
        "DB_HOST": "localhost",
        "DB_PORT": "5432",
        "DB_NAME": "test",
        "DB_USER": "test",
        "DB_PASSWORD": "test",
        "JIRA_URL": "https://test.atlassian.net",
        "JIRA_USERNAME": "test@test.com",
        "JIRA_API_TOKEN": "test-token",
        "JIRA_PROJECT_KEY": "OPS",
        "CONFLUENCE_URL": "https://test.atlassian.net/wiki",
        "CONFLUENCE_SPACE_KEY": "INCIDENTS",
        "INCIDENT_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123/incidents",
        "DRAFT_REVIEW_QUEUE_URL": "https://sqs.us-east-1.amazonaws.com/123/draft-review",
        "REVIEWER_SNS_TOPIC_ARN": "arn:aws:sns:us-east-1:123:reviewer",
        "DRAFTS_BUCKET": "test-drafts-bucket",
        "ENVIRONMENT": "test",
    }):
        from agent.graph.graph import build_graph
        from agent.state import AgentState, IncidentPayload

        pipeline = build_graph()
        initial: AgentState = {
            "incident": IncidentPayload(
                service="payment-service",
                environment="prod",
                severity="high",
                error_log="java.lang.NullPointerException at PaymentService.java:42",
                timestamp="2026-06-17T12:00:00Z",
            ),
            "similar_incidents": [],
            "incident_analysis": "",
            "severity_assessment": "high",
            "jira_draft": None,
            "draft_s3_key": None,
            "draft_review_message_id": None,
            "jira_issue_key": None,
            "confluence_page_url": None,
            "error": None,
            "retry_count": 0,
        }

        final = pipeline.invoke(initial)

    assert final.get("error") is None
    assert final.get("jira_draft") is not None
    assert final["jira_draft"]["priority"] == "High"
    assert final.get("draft_s3_key") is not None
    assert final.get("draft_review_message_id") == "test-msg-id"

    # Verify LLM was called twice (analysis + draft)
    assert mock_llm.invoke.call_count == 2
    print(f"\n✓ Pipeline completed — draft_s3_key: {final['draft_s3_key']}")
