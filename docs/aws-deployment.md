# AWS CloudFormation Deployment Guide

This document contains deployment-focused instructions for the infrastructure that supports incidentscribe-ai.

## Stack Deployment Order

Deploy stacks in this order:

1. 01-networking.yaml
2. 02-data.yaml
3. 03-eventing.yaml
4. 04-iam.yaml
5. 05-compute.yaml

Each stack exports values consumed by the next via `!ImportValue` — deploy in order.

## Prerequisites

- AWS CLI configured with permissions to deploy CloudFormation stacks.
- Docker image for the LangGraph automation service pushed to ECR.
- Jira Cloud API token (generate at https://id.atlassian.com/manage-profile/security/api-tokens).
- Confluence API access (same token).

## Required Environment Variables

```bash
export JIRA_URL="https://company.atlassian.net"
export JIRA_USERNAME="ops@company.com"
export JIRA_API_TOKEN="<token>"
export JIRA_PROJECT_KEY="OPS"
export CONFLUENCE_URL="https://company.atlassian.net/wiki"
export CONFLUENCE_SPACE="INCIDENTS"
export REVIEWER_EMAIL="oncall@company.com"
export ECR_IMAGE_URI="123456789.dkr.ecr.us-east-1.amazonaws.com/jira-automation:latest"
```

## Deploy Infrastructure

```bash
cd infrastructure/
chmod +x scripts/deploy.sh
./scripts/deploy.sh deploy prod
```

## Validate Templates

```bash
./scripts/deploy.sh validate
```

## Post-Deploy: Enable pgvector

Run once after Aurora is up:

```bash
DB_HOST=$(aws cloudformation list-exports \
  --query "Exports[?Name=='jira-automation-prod-AuroraEndpoint'].Value" \
  --output text)

DB_PASS=$(aws secretsmanager get-secret-value \
  --secret-id /jira-automation/prod/db/password \
  --query SecretString --output text | jq -r .password)

PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -U jiraagent -d jiraautomation -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

## Send a Test Incident

```bash
QUEUE_URL=$(aws cloudformation list-exports \
  --query "Exports[?Name=='jira-automation-prod-IncidentQueueUrl'].Value" \
  --output text)

aws sqs send-message \
  --queue-url "$QUEUE_URL" \
  --message-body '{
    "service": "payment-service",
    "environment": "prod",
    "severity": "high",
    "error_log": "java.lang.NullPointerException at PaymentService.java:42",
    "timestamp": "2026-06-17T18:00:00Z"
  }'
```

## Teardown

```bash
./scripts/deploy.sh destroy prod
```

## Notes

- Aurora and S3 drafts have `DeletionPolicy: Retain` — delete manually after confirming data is no longer needed.
- Confirm SNS subscription in reviewer email after deploy.
