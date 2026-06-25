# Multi-stage build — keeps final image lean
FROM python:3.12-slim AS builder

WORKDIR /build

# Install build deps (needed for psycopg2, sentence-transformers)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

# CPU-only torch — ~600MB smaller than default
RUN pip install --no-cache-dir --user \
    --extra-index-url https://download.pytorch.org/whl/cpu \
    -r requirements.txt

# Pre-download embedding model so it's baked into the image
# (avoids cold-start download on every Fargate task launch)
RUN python -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/all-MiniLM-L6-v2')"

# ── Runtime image ────────────────────────────────────────────
FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    && rm -rf /var/lib/apt/lists/*

# Copy installed packages from builder
COPY --from=builder /root/.local /root/.local
COPY --from=builder /root/.cache/huggingface /root/.cache/huggingface

# Copy application code
COPY agent/ ./agent/
COPY main.py .

# Non-root user (ECS best practice)
RUN useradd -m -u 1000 appuser && chown -R appuser:appuser /app /root/.cache
USER appuser

ENV PATH=/root/.local/bin:$PATH
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# ECS runs this as a one-shot task — no EXPOSE needed
ENTRYPOINT ["python", "main.py"]
