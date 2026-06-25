"""
config.py — Centralized configuration loader.
Reads env vars injected by ECS task definition (secrets via Secrets Manager,
plain values from task environment block).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache


@dataclass(frozen=True)
class Config:
    # ── AWS ──────────────────────────────────────────────────
    aws_region: str = field(default_factory=lambda: os.environ["AWS_REGION"])
    bedrock_region: str = field(default_factory=lambda: os.environ.get("BEDROCK_REGION", "us-east-1"))
    bedrock_model_id: str = field(
        default_factory=lambda: os.environ.get(
            "BEDROCK_MODEL_ID", "anthropic.claude-3-5-sonnet-20241022-v2:0"
        )
    )

    # ── Database (Aurora pgvector) ────────────────────────────
    db_host: str = field(default_factory=lambda: os.environ["DB_HOST"])
    db_port: int = field(default_factory=lambda: int(os.environ.get("DB_PORT", "5432")))
    db_name: str = field(default_factory=lambda: os.environ["DB_NAME"])
    db_user: str = field(default_factory=lambda: os.environ.get("DB_USER", "jiraagent"))
    db_password: str = field(default_factory=lambda: os.environ["DB_PASSWORD"])

    # ── Jira ─────────────────────────────────────────────────
    jira_url: str = field(default_factory=lambda: os.environ["JIRA_URL"])
    jira_username: str = field(default_factory=lambda: os.environ["JIRA_USERNAME"])
    jira_api_token: str = field(default_factory=lambda: os.environ["JIRA_API_TOKEN"])
    jira_project_key: str = field(default_factory=lambda: os.environ["JIRA_PROJECT_KEY"])

    # ── Confluence ────────────────────────────────────────────
    confluence_url: str = field(default_factory=lambda: os.environ["CONFLUENCE_URL"])
    confluence_space_key: str = field(default_factory=lambda: os.environ["CONFLUENCE_SPACE_KEY"])

    # ── Queues / Topics ───────────────────────────────────────
    incident_queue_url: str = field(default_factory=lambda: os.environ.get("INCIDENT_QUEUE_URL", ""))
    draft_review_queue_url: str = field(default_factory=lambda: os.environ.get("DRAFT_REVIEW_QUEUE_URL", ""))
    reviewer_sns_topic_arn: str = field(default_factory=lambda: os.environ.get("REVIEWER_SNS_TOPIC_ARN", ""))
    drafts_bucket: str = field(default_factory=lambda: os.environ["DRAFTS_BUCKET"])

    # ── Tuning ────────────────────────────────────────────────
    embedding_model: str = field(
        default_factory=lambda: os.environ.get(
            "EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2"
        )
    )
    similarity_top_k: int = field(
        default_factory=lambda: int(os.environ.get("SIMILARITY_TOP_K", "5"))
    )
    environment: str = field(default_factory=lambda: os.environ.get("ENVIRONMENT", "prod"))


@lru_cache(maxsize=1)
def get_config() -> Config:
    return Config()
