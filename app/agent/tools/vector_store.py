"""
vector_store.py — pgvector-backed store for past incident retrieval (RAG).

Schema (created on first run if not exists):
  incidents(
    id UUID PK,
    service TEXT,
    summary TEXT,
    root_cause TEXT,
    resolution TEXT,
    jira_key TEXT,
    error_fingerprint TEXT,         -- normalized error signature
    embedding VECTOR(384),          -- all-MiniLM-L6-v2 output
    created_at TIMESTAMPTZ
  )
"""
from __future__ import annotations

import json
import uuid
from typing import Optional

import structlog
from pgvector.psycopg2 import register_vector
from sentence_transformers import SentenceTransformer
import psycopg2
import psycopg2.extras

from agent.config import get_config
from agent.state import PastIncident

log = structlog.get_logger(__name__)

_model: Optional[SentenceTransformer] = None
_conn = None


def _get_model() -> SentenceTransformer:
    global _model
    if _model is None:
        cfg = get_config()
        log.info("loading_embedding_model", model=cfg.embedding_model)
        _model = SentenceTransformer(cfg.embedding_model)
    return _model


def _get_conn():
    global _conn
    if _conn is None or _conn.closed:
        cfg = get_config()
        _conn = psycopg2.connect(
            host=cfg.db_host,
            port=cfg.db_port,
            dbname=cfg.db_name,
            user=cfg.db_user,
            password=cfg.db_password,
            connect_timeout=10,
        )
        register_vector(_conn)
        _ensure_schema(_conn)
    return _conn


def _ensure_schema(conn) -> None:
    """Create pgvector extension and incidents table if not exists."""
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector;")
        cur.execute("""
            CREATE TABLE IF NOT EXISTS incidents (
                id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                service          TEXT NOT NULL,
                summary          TEXT NOT NULL,
                root_cause       TEXT,
                resolution       TEXT,
                jira_key         TEXT,
                error_fingerprint TEXT,
                embedding        VECTOR(384),
                created_at       TIMESTAMPTZ DEFAULT NOW()
            );
        """)
        cur.execute("""
            CREATE INDEX IF NOT EXISTS incidents_embedding_idx
            ON incidents USING ivfflat (embedding vector_cosine_ops)
            WITH (lists = 100);
        """)
        conn.commit()
    log.info("schema_ready")


def embed(text: str) -> list[float]:
    model = _get_model()
    return model.encode(text, normalize_embeddings=True).tolist()


def retrieve_similar_incidents(
    error_log: str,
    service: str,
    top_k: int | None = None,
) -> list[PastIncident]:
    """
    Find the most similar past incidents using cosine similarity on pgvector.
    Combines error log text with service name for better discrimination.
    """
    cfg = get_config()
    k = top_k or cfg.similarity_top_k

    query_text = f"Service: {service}\n\n{error_log}"
    query_embedding = embed(query_text)

    conn = _get_conn()
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT
                id::text            AS incident_id,
                summary,
                root_cause,
                resolution,
                jira_key,
                1 - (embedding <=> %s::vector) AS similarity_score
            FROM incidents
            WHERE 1 - (embedding <=> %s::vector) > 0.70   -- minimum relevance threshold
            ORDER BY embedding <=> %s::vector
            LIMIT %s;
            """,
            (query_embedding, query_embedding, query_embedding, k),
        )
        rows = cur.fetchall()

    results: list[PastIncident] = []
    for row in rows:
        results.append(
            PastIncident(
                incident_id=row["incident_id"],
                summary=row["summary"],
                root_cause=row["root_cause"] or "",
                resolution=row["resolution"] or "",
                jira_key=row.get("jira_key"),
                similarity_score=float(row["similarity_score"]),
            )
        )

    log.info("rag_results", count=len(results), service=service)
    return results


def store_incident(
    service: str,
    summary: str,
    error_log: str,
    root_cause: str,
    resolution: str,
    jira_key: str | None = None,
) -> str:
    """
    Persist a resolved incident to the vector store so future incidents can learn from it.
    Called by the Lambda finalizer after a Jira ticket is resolved/closed.
    Returns the new incident UUID.
    """
    text = f"Service: {service}\nSummary: {summary}\n\n{error_log}"
    embedding = embed(text)
    incident_id = str(uuid.uuid4())

    conn = _get_conn()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO incidents
                (id, service, summary, root_cause, resolution, jira_key, embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s::vector)
            """,
            (incident_id, service, summary, root_cause, resolution, jira_key, embedding),
        )
        conn.commit()

    log.info("incident_stored", incident_id=incident_id, jira_key=jira_key)
    return incident_id
