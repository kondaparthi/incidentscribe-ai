"""
lambda_finalizer/handler.py — Lambda function for human-in-the-loop approval.

Triggered by:
    a) API Gateway POST /approve or /reject
         Body: { "draft_s3_key": "...", "action": "approve"|"reject", "reviewer": "..." }

On APPROVE:
  1. Load draft from S3
  2. Create Jira issue via atlassian API
  3. Publish Confluence incident report
  4. Store resolved incident in pgvector (for future RAG)
  5. Update draft S3 object status to "approved"

On REJECT:
  1. Update draft S3 object status to "rejected"
  2. Log rejection reason
"""
from __future__ import annotations

import json
import os
import sys

# Allow importing shared agent code (Lambda layer or same package)
sys.path.insert(0, "/opt/python")  # Lambda layer path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import boto3
import structlog

from agent.config import get_config
from agent.state import JiraTicketDraft
from agent.tools.atlassian import create_jira_issue, create_confluence_incident_report, get_issue_url
from agent.tools.vector_store import store_incident

structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.JSONRenderer(),
    ]
)
log = structlog.get_logger(__name__)


def handler(event: dict, context) -> dict:
    """
    Lambda handler for API Gateway approvals/rejections.
    Expected event body: {"draft_s3_key": "...", "action": "approve|reject", "reviewer": "optional"}
    """
    log.info("finalizer_invoked", event_keys=list(event.keys()))

    if "body" in event:
        body = json.loads(event["body"]) if isinstance(event["body"], str) else event["body"]
        reviewer_from_identity = _extract_reviewer(event)
        if reviewer_from_identity and not body.get("reviewer"):
            body["reviewer"] = reviewer_from_identity
        result = _process_review(body)
        status_code = 200 if result.get("success") else 400
        return {
            "statusCode": status_code,
            "headers": {"Content-Type": "application/json"},
            "body": json.dumps(result),
        }

    else:
        return {
            "statusCode": 400,
            "body": json.dumps({"error": "Only API Gateway invocation is supported"}),
        }


def _extract_reviewer(event: dict) -> str | None:
    request_context = event.get("requestContext", {})
    authorizer = request_context.get("authorizer", {})
    iam_ctx = authorizer.get("iam", {})
    return iam_ctx.get("userArn") or iam_ctx.get("principalId")


def _process_review(body: dict) -> dict:
    cfg = get_config()
    action = body.get("action", "").lower()
    draft_s3_key = body.get("draft_s3_key")
    reviewer = body.get("reviewer", "unknown")

    if not draft_s3_key:
        return {"success": False, "error": "draft_s3_key required"}

    if action not in ("approve", "reject"):
        return {"success": False, "error": f"action must be approve or reject, got: {action}"}

    # ── Load draft from S3 ────────────────────────────────────
    s3 = boto3.client("s3", region_name=cfg.aws_region)
    try:
        obj = s3.get_object(Bucket=cfg.drafts_bucket, Key=draft_s3_key)
        draft_data = json.loads(obj["Body"].read())
    except s3.exceptions.NoSuchKey:
        log.error("draft_not_found", s3_key=draft_s3_key)
        return {"success": False, "error": "Draft not found in S3"}

    if draft_data.get("status") != "pending_review":
        log.warning("draft_already_processed", status=draft_data.get("status"))
        return {"success": False, "error": f"Draft already {draft_data.get('status')}"}

    if action == "reject":
        return _handle_rejection(
            s3, cfg, draft_s3_key, draft_data, reviewer,
            reason=body.get("reason", "No reason provided"),
        )

    return _handle_approval(s3, cfg, draft_s3_key, draft_data, reviewer)


def _handle_approval(s3, cfg, draft_s3_key, draft_data, reviewer) -> dict:
    incident = draft_data["incident"]
    draft = JiraTicketDraft(**draft_data["jira_draft"])

    log.info("processing_approval", service=incident["service"], reviewer=reviewer)

    try:
        # ── Create Jira issue ─────────────────────────────────
        jira_key = create_jira_issue(draft, incident["timestamp"])
        jira_url = get_issue_url(jira_key)
        log.info("jira_issue_created", key=jira_key)

        # ── Create Confluence page ────────────────────────────
        confluence_url = create_confluence_incident_report(draft, jira_key, incident)
        log.info("confluence_page_created", url=confluence_url)

        # ── Store in pgvector for future RAG ──────────────────
        store_incident(
            service=incident["service"],
            summary=draft["summary"],
            error_log=incident["error_log"],
            root_cause=draft["root_cause_hypothesis"],
            resolution="Pending — ticket created, resolution TBD",
            jira_key=jira_key,
        )

        # ── Update S3 draft status ────────────────────────────
        draft_data["status"] = "approved"
        draft_data["jira_issue_key"] = jira_key
        draft_data["jira_url"] = jira_url
        draft_data["confluence_url"] = confluence_url
        draft_data["reviewed_by"] = reviewer
        s3.put_object(
            Bucket=cfg.drafts_bucket,
            Key=draft_s3_key,
            Body=json.dumps(draft_data, indent=2),
            ContentType="application/json",
        )

        log.info("approval_complete", jira_key=jira_key, confluence_url=confluence_url)
        return {
            "success": True,
            "action": "approved",
            "jira_key": jira_key,
            "jira_url": jira_url,
            "confluence_url": confluence_url,
        }

    except Exception as e:
        log.error("approval_failed", error=str(e), exc_info=True)
        return {"success": False, "error": str(e)}


def _handle_rejection(s3, cfg, draft_s3_key, draft_data, reviewer, reason) -> dict:
    log.info("processing_rejection", reviewer=reviewer, reason=reason)

    draft_data["status"] = "rejected"
    draft_data["reviewed_by"] = reviewer
    draft_data["rejection_reason"] = reason
    s3.put_object(
        Bucket=cfg.drafts_bucket,
        Key=draft_s3_key,
        Body=json.dumps(draft_data, indent=2),
        ContentType="application/json",
    )

    log.info("rejection_complete", reason=reason)
    return {"success": True, "action": "rejected", "reason": reason}
