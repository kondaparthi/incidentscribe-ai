# Infrastructure as Code (CloudFormation)

Infrastructure layer for the incidentscribe-ai system on AWS.

## Overview

This directory contains CloudFormation templates that provision a complete serverless incident automation platform on AWS, including:

- **Networking**: VPC, subnets, NAT gateway, security groups, VPC endpoints
- **Data Layer**: Aurora PostgreSQL with pgvector extension
- **Event Bus**: SQS queues, SNS topics for notifications and alerts
- **IAM**: Least-privilege roles for ECS, Lambda, EventBridge
- **Compute**: ECS Fargate cluster, task definitions, EventBridge Pipe orchestration
- **Storage**: S3 bucket for draft artifacts (versioned, encrypted)
- **Finalizer**: Lambda function for approval handling and Jira/Confluence publishing

## Stack Architecture

```
01-networking.yaml
  └─> VPC, subnets, NAT, IGW, SG, VPC endpoints
       ↓
02-data.yaml
  └─> Aurora PostgreSQL + pgvector, Secrets Manager
       ↓
03-eventing.yaml
  └─> SQS queues (incident, review, DLQ), SNS topics
       ↓
04-iam.yaml
  └─> ECS task exec role, ECS task role, EventBridge role, Lambda role
       ↓
05-compute.yaml
  └─> ECS cluster, task def, EventBridge Pipe, S3 drafts, CloudWatch dashboard
       ↓
06-finalizer.yaml
  └─> Lambda function + IAM-authenticated API Gateway approval endpoints
```

Each stack exports CloudFormation outputs consumed by subsequent stacks via `!ImportValue`.

## Deployment

### Prerequisites

1. AWS account with appropriate permissions (CloudFormation, VPC, RDS, SQS, Lambda, etc.)
2. Docker image built and pushed to ECR: `123456789.dkr.ecr.us-east-1.amazonaws.com/jira-automation:latest`
3. Jira Cloud API token and Confluence credentials
4. Email address for incident review notifications

### Step 1: Prepare Environment Variables

```bash
export AWS_REGION=us-east-1
export ENVIRONMENT=prod
export JIRA_URL="https://company.atlassian.net"
export JIRA_USERNAME="ops@company.com"
export JIRA_API_TOKEN="<api-token>"
export JIRA_PROJECT_KEY="OPS"
export CONFLUENCE_URL="https://company.atlassian.net/wiki"
export CONFLUENCE_SPACE_KEY="INCIDENTS"
export REVIEWER_EMAIL="oncall@company.com"
export ECR_IMAGE_URI="123456789.dkr.ecr.us-east-1.amazonaws.com/jira-automation:latest"
```

### Step 2: Deploy Stacks

```bash
cd infrastructure/
chmod +x scripts/deploy.sh

# Deploy all stacks in order
./scripts/deploy.sh deploy prod

# Or deploy individually
aws cloudformation create-stack \
  --stack-name jira-automation-prod-networking \
  --template-body file://templates/01-networking.yaml \
  --region $AWS_REGION

# (repeat for each template)
```

### Step 3: Validate Deployment

```bash
./scripts/deploy.sh validate

# Manual validation:
aws cloudformation describe-stacks \
  --stack-name jira-automation-prod-networking \
  --region $AWS_REGION
```

### Step 4: Enable pgvector Extension

After Aurora is up, enable pgvector:

```bash
DB_HOST=$(aws cloudformation list-exports \
  --query "Exports[?Name=='jira-automation-prod-AuroraEndpoint'].Value" \
  --output text)

DB_PASS=$(aws secretsmanager get-secret-value \
  --secret-id /jira-automation/prod/db/password \
  --query SecretString --output text | jq -r .password)

PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -U jiraagent -d jiraautomation \
  -c "CREATE EXTENSION IF NOT EXISTS vector;"

# Verify
PGPASSWORD="$DB_PASS" psql -h "$DB_HOST" -U jiraagent -d jiraautomation \
  -c "CREATE TABLE test_vector (id serial, embedding vector(384));"
```

### Step 5: Test the Pipeline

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
    "error_log": "java.lang.NullPointerException at CheckoutService.java:42",
    "timestamp": "2026-06-17T18:00:00Z"
  }'

# Monitor CloudWatch logs
aws logs tail /ecs/jira-automation/prod/agent --follow --since 5m
```

## Stack Details

### 01-networking.yaml
- **VPC**: 10.10.0.0/16
- **Subnets**: 2 public, 2 private (across 2 AZs)
- **NAT Gateway**: For ECS outbound internet access
- **VPC Endpoints**: Bedrock, SQS, SecretsManager, CloudWatch Logs (private)
- **Security Groups**: ECS (allow HTTPS egress), Aurora (allow inbound from ECS on 5432)

**Exports**:
- VpcId, PublicSubnet1, PublicSubnet2, PrivateSubnet1, PrivateSubnet2
- EcsSecurityGroup, AuroraSecurityGroup

### 02-data.yaml
- **Aurora PostgreSQL 16**: db.t4g.medium (2 instances, multi-AZ)
- **pgvector Extension**: Enabled post-deploy
- **Secrets Manager**: Auto-rotated DB password (30-day rotation)
- **Jira/Confluence Credentials**: Stored in Secrets Manager

**Exports**:
- AuroraEndpoint, AuroraPort, JiraSecretArn, ConfluenceSecretArn

### 03-eventing.yaml
- **IncidentQueue**: SQS (24-hour retention, 3 max receive count, DLQ)
- **DraftReviewQueue**: SQS (1-hour visibility timeout)
- **ReviewerTopic**: SNS (email subscription)
- **OpsAlertTopic**: SNS (operational failures)
- **CloudWatch Alarm**: Alert on DLQ message count >0

**Exports**:
- IncidentQueueUrl, IncidentDLQUrl, DraftReviewQueueUrl
- ReviewerTopicArn, OpsAlertTopicArn

### 04-iam.yaml
- **EcsTaskExecutionRole**: Pull secrets, write CloudWatch logs
- **EcsTaskRole**: Invoke Bedrock, read/write SQS, read Secrets Manager, write CloudWatch
- **EventBridgePipeRole**: Read SQS, launch ECS tasks
- **LambdaFinalizerRole**: Read S3, write SQS, invoke Jira/Confluence, write CloudWatch

**Exports**:
- EcsTaskExecutionRoleArn, EcsTaskRoleArn, EventBridgePipeRoleArn, LambdaRoleArn

### 05-compute.yaml
- **ECS Cluster**: jira-automation-prod
- **Task Definition**: 1024 CPU, 2048 MB memory, log routing to CloudWatch
- **EventBridge Pipe**: SQS → ECS (BatchSize=1, one incident per task)
- **S3 Drafts Bucket**: Versioned, KMS encrypted, 90-day lifecycle
- **CloudWatch Dashboard**: Queue depth, error metrics, task status

**Exports**:
- EcsClusterArn, TaskDefinitionArn, DraftsBucketName, DraftsBucketArn

### 06-finalizer.yaml
- **Lambda Function**: Approval/rejection handler
- **API Gateway HTTP API**: `/approve`, `/reject` endpoints
- **Auth**: `AWS_IAM` required for both routes

**Exports**:
- LambdaFunctionArn, ApiEndpoint

## Configuration

### CloudFormation Parameters

Each template accepts parameters. Key ones:

| Parameter | Example | Description |
|-----------|---------|-------------|
| Environment | prod | Environment name (affects naming) |
| JiraUrl | https://company.atlassian.net | Jira Cloud base URL |
| JiraApiToken | <token> | Jira API token (stored in Secrets Manager) |
| JiraProjectKey | OPS | Jira project key for incidents |
| EcrImageUri | 123456789.dkr.ecr.us-east-1.amazonaws.com/jira-automation:latest | Container image URI |
| ReviewerEmail | oncall@company.com | Email for incident notifications |

### Environment Variables (ECS Task)

Passed to ECS task via task definition `containerDefinitions[0].environment`:

```
AWS_REGION=us-east-1
BEDROCK_MODEL_ID=anthropic.claude-3-5-sonnet-20241022-v2:0
DB_HOST=<aurora-endpoint>
DB_NAME=jiraautomation
DB_USER=jiraagent
... (all config from agent/config.py)
```

## Monitoring & Alerts

### CloudWatch Metrics

- **SQS IncidentQueue**: ApproximateNumberOfMessagesVisible, ApproximateAgeOfOldestMessage
- **SQS DLQ**: ApproximateNumberOfMessagesVisible (alert if >0)
- **ECS Tasks**: RunningCount, DesiredCount, FailedInvocations
- **Lambda**: Invocations, Errors, Duration

### CloudWatch Alarms

- DLQ depth >0 → SNS OpsAlertTopic
- IncidentQueue depth >100 → SNS OpsAlertTopic (optional)
- ECS task failures → CloudWatch Logs Insights pattern

### CloudWatch Dashboard

Located at CloudWatch → Dashboards → jira-automation-prod

Shows:
- Queue depth over time
- Error counts
- Task status
- Bedrock invocation metrics

## Teardown

To destroy all infrastructure (WARNING: deletes Aurora, S3, etc.):

```bash
./scripts/deploy.sh destroy prod

# Or manually
for stack in 06-finalizer 05-compute 04-iam 03-eventing 02-data 01-networking; do
  aws cloudformation delete-stack \
    --stack-name jira-automation-prod-$stack \
    --region $AWS_REGION
done

# Wait for deletion
aws cloudformation wait stack-delete-complete \
  --stack-name jira-automation-prod-networking \
  --region $AWS_REGION
```

Note: S3 and Aurora are retained by policy; delete manually if needed.

## Troubleshooting

### Template Validation Fails

```bash
aws cloudformation validate-template \
  --template-body file://templates/01-networking.yaml
```

### Stack Creation Hangs

Check CloudFormation events:

```bash
aws cloudformation describe-stack-events \
  --stack-name jira-automation-prod-networking
```

### VPC Endpoint Issues

Verify endpoints are created and accessible:

```bash
aws ec2 describe-vpc-endpoints \
  --filters "Name=vpc-id,Values=<vpc-id>"
```

### Aurora Connection Issues

```bash
# Check security group
aws ec2 describe-security-groups \
  --group-ids sg-xxxxxxxxx

# Test connection from EC2 in private subnet
psql -h <aurora-endpoint> -U jiraagent -d jiraautomation
```

## Known Issues

See [../docs/known-issues.md](../docs/known-issues.md) for infrastructure-specific issues.

- [x] Deploy script template path fixed
- [x] Finalizer stack added to deployment pipeline
- [x] Approval endpoints enforce AWS IAM authentication
