# LangGraph Incident Analysis Application

Application layer for the incidentscribe-ai system.

## Overview

This directory contains the LangGraph-based agentic pipeline that analyzes incidents, retrieves historical context from a vector database, generates structured Jira drafts, and triggers human approval workflows.

## Architecture

```
main.py (ECS task entrypoint)
  ↓
agent/graph/graph.py (LangGraph StateGraph)
  ├─ Node 1: retrieve_context → Vector DB lookup
  ├─ Node 2: analyze_incident → Bedrock LLM
  ├─ Node 3: draft_jira_ticket → Bedrock LLM
  ├─ Node 4: store_draft → S3 storage
  ├─ Node 5: notify_reviewer → SNS + SQS
  └─ Error handler → CloudWatch + alerts
```

## Key Components

### `main.py` - ECS Task Entrypoint
- Parses incident payload from `INCIDENT_PAYLOAD` environment variable
- Validates required fields (service, environment, severity, error_log, timestamp)
- Invokes LangGraph pipeline
- Returns exit code 0 (success) or 1 (failure)

### `agent/graph/graph.py` - Pipeline Orchestration
- Defines LangGraph StateGraph with typed state (IncidentPayload, analysis, draft, etc.)
- Sequential node flow with error routing
- Conditional edge to error handler on failures

### `agent/nodes/nodes.py` - Node Implementations
1. **retrieve_context**: Query pgvector for similar incidents (RAG)
2. **analyze_incident**: Invoke Bedrock Claude with context
3. **draft_jira_ticket**: Generate structured Jira draft JSON
4. **store_draft**: Persist to S3 with audit trail
5. **notify_reviewer**: SNS email notification with explicit human approval step
6. **handle_error**: Log failure and alert ops

### `agent/tools/` - External Integrations
- `vector_store.py`: pgvector client with SentenceTransformers embedding (all-MiniLM-L6-v2) for incident similarity search
- `atlassian.py`: Jira/Confluence API wrappers (create issue, publish report)
- `config.py`: Environment variable configuration loader

### `lambda/handler.py` - Approval Finalizer
- Receives approval/rejection decisions
- Creates Jira issue and Confluence report if approved
- Updates vector store with resolved incident
- Updates draft status in S3

## Local Development

### Prerequisites

- Python 3.12+
- Docker (for local Aurora/Bedrock mocking)
- AWS CLI credentials (for testing with real AWS)

### Installation

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Running Locally

```bash
# Set environment variables
export AWS_REGION=us-east-1
export BEDROCK_MODEL_ID=anthropic.claude-3-5-sonnet-20241022-v2:0
export DB_HOST=localhost
export DB_USER=jiraagent
export DB_PASSWORD=password
export JIRA_URL=https://company.atlassian.net
# ... (all others)

# Run pipeline with test incident
python main.py
```

### Running Tests

```bash
pytest tests/ -v
pytest tests/ -v --cov=agent/ --cov-report=html
```

Tests use mocked AWS services and Bedrock to avoid external dependencies.

## Configuration

All configuration loaded from environment variables (see `agent/config.py`):

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| AWS_REGION | Yes | - | AWS region (us-east-1, etc.) |
| BEDROCK_MODEL_ID | No | anthropic.claude-3-5-sonnet-20241022-v2:0 | Bedrock model ID |
| DB_HOST | Yes | - | Aurora PostgreSQL endpoint |
| DB_PORT | No | 5432 | Database port |
| DB_NAME | No | jiraautomation | Database name |
| DB_USER | Yes | - | Database user |
| DB_PASSWORD | Yes | - | Database password |
| JIRA_URL | Yes | - | Jira Cloud base URL |
| JIRA_USERNAME | Yes | - | Jira username/email |
| JIRA_API_TOKEN | Yes | - | Jira API token |
| JIRA_PROJECT_KEY | Yes | - | Jira project (e.g., OPS) |
| CONFLUENCE_URL | Yes | - | Confluence base URL |
| CONFLUENCE_SPACE_KEY | Yes | - | Space key for reports |
| INCIDENT_QUEUE_URL | No | "" | SQS incident queue URL (optional for non-ingestion runtimes) |
| DRAFT_REVIEW_QUEUE_URL | No | "" | SQS review queue URL (optional) |
| REVIEWER_SNS_TOPIC_ARN | No | "" | SNS topic for reviewer notification (optional for finalizer runtime) |
| DRAFTS_BUCKET | Yes | - | S3 bucket for draft storage |
| SIMILARITY_TOP_K | No | 5 | Number of similar incidents to retrieve |

## Data Schemas

### IncidentPayload (Input)

```python
{
  "service": "payment-service",
  "environment": "prod",
  "severity": "critical|high|medium|low",
  "error_log": "raw stack trace or error message",
  "timestamp": "2026-06-17T18:00:00Z"
}
```

### JiraTicketDraft (Generated)

```python
{
  "summary": "[service] brief description",
  "description": "h2. Root Cause\n...",
  "priority": "Highest|High|Medium|Low",
  "labels": ["tag1", "tag2"],
  "components": ["component"],
  "root_cause_hypothesis": "...",
  "recommended_actions": ["action1", "action2"]
}
```

## Deployment

See [../infrastructure/README.md](../infrastructure/README.md) for full deployment instructions.

### Build Docker Image

```bash
docker build -t jira-automation:latest .
docker tag jira-automation:latest 123456789.dkr.ecr.us-east-1.amazonaws.com/jira-automation:latest
docker push 123456789.dkr.ecr.us-east-1.amazonaws.com/jira-automation:latest
```

### Deploy via CloudFormation

```bash
cd ../infrastructure
./scripts/deploy.sh deploy prod
```

## Troubleshooting

### Local Testing with Mock AWS

```bash
# Use moto for S3/SQS/SNS mocking
from moto import mock_s3, mock_sqs
# See tests/test_pipeline.py for examples
```

### Viewing Pipeline Logs

```bash
# CloudWatch Logs Insights
aws logs start-query \
  --log-group-name /ecs/jira-automation/prod/agent \
  --start-time $(date -d '1 hour ago' +%s) \
  --end-time $(date +%s) \
  --query-string 'fields @timestamp, @message | filter @message like /error/'
```

## Contributing

1. Create a feature branch: `git checkout -b feature/my-feature`
2. Make changes to `agent/` or `lambda/`
3. Add tests in `tests/`
4. Run test suite: `pytest tests/ -v`
5. Submit PR with test coverage >80%

## Known Issues

See [../docs/known-issues.md](../docs/known-issues.md) for current limitations and remediation steps.

- [x] Lambda finalizer config environment variable mismatch
- [x] Approval flow message type mismatch
- [x] API Gateway endpoints lack authentication (AWS_IAM enforced)
