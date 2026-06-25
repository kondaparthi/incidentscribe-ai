# Operations Runbook

Operational guidance for incidentscribe-ai infrastructure and incident pipeline behavior.

## Runtime Flow

1. Incident payload lands in IncidentQueue (SQS).
2. EventBridge Pipe launches an ECS Fargate task with payload.
3. LangGraph pipeline performs analysis, retrieval, and draft generation.
4. Draft artifacts are stored in S3 and reviewer is notified via email.
5. Reviewer approves/rejects via email link or approval API.
6. Lambda Finalizer creates Jira issue, Confluence page, and updates knowledge base.

## Monitoring Checklist

### Pre-Deployment

- [ ] Aurora cluster is up and pgvector extension is enabled.
- [ ] Jira/Confluence credentials are valid and stored in Secrets Manager.
- [ ] Bedrock access is enabled in your AWS region and account.
- [ ] Reviewer email is confirmed (SNS subscription).

### Post-Deployment

- [ ] Send a test incident payload.
- [ ] Confirm draft object appears in S3 drafts bucket.
- [ ] Confirm reviewer notification email arrives.
- [ ] Confirm approval path creates a Jira issue.
- [ ] Confirm Confluence page is published.
- [ ] Confirm incident is stored in Aurora pgvector table.

### Ongoing Operations

- **Incident Queue Depth**: CloudWatch metric — alert if >100 (indicates backlog).
- **DLQ Depth**: CloudWatch metric — alert if >0 (indicates failures).
- **ECS Task Logs**: CloudWatch Logs Insights — pattern search for `error` or `exception`.
- **Bedrock Errors**: Check for `ThrottlingException` (implement retry backoff).
- **Jira/Confluence API**: Monitor CloudWatch for HTTP error codes.
- **Aurora Metrics**: CPU >80%, connections >80%, replicate lag.
- **Draft Review Queue**: Monitor for stale messages (visibility timeout).

## Failure Handling

### Scenario: Incident in DLQ

```bash
# 1. Inspect the message
aws sqs receive-message \
  --queue-url $(aws cloudformation list-exports \
    --query "Exports[?Name=='jira-automation-prod-IncidentDLQ'].Value" \
    --output text)

# 2. Check ECS task logs
aws logs tail /ecs/jira-automation/prod/agent --follow --since 10m

# 3. Look for patterns: missing fields, schema mismatch, encoding issues
```

### Scenario: Draft Not Published

```bash
# 1. Check if draft is in S3
aws s3 ls s3://jira-automation-prod-drafts-<account-id>/

# 2. Verify reviewer notification was sent
aws sns list-subscriptions-by-topic \
  --topic-arn $(aws cloudformation list-exports \
    --query "Exports[?Name=='jira-automation-prod-ReviewerTopicArn'].Value" \
    --output text)

# 3. Check if message is stuck in DraftReviewQueue
aws sqs get-queue-attributes \
  --queue-url $(aws cloudformation list-exports \
    --query "Exports[?Name=='jira-automation-prod-DraftReviewQueueUrl'].Value" \
    --output text) \
  --attribute-names All
```

### Scenario: Bedrock Rate Limit

```bash
# 1. Bedrock implements exponential backoff (tenacity library).
# 2. Check CloudWatch for ThrottlingException.
# 3. If persistent, request quota increase or reduce task concurrency.

# Reduce EventBridge Pipe batch size (currently 1, minimum already).
# Increase visibility timeout for incident queue if tasks are timing out.
```

### Scenario: Jira/Confluence API Error

```bash
# 1. Check Lambda Finalizer logs
aws logs tail /aws/lambda/jira-automation-prod-finalizer --follow

# 2. Verify credentials in Secrets Manager
aws secretsmanager get-secret-value \
  --secret-id /jira-automation/prod/jira/credentials

# 3. Test Jira API directly
curl -u "ops@company.com:<token>" https://company.atlassian.net/rest/api/2/issue/
```

## Security and Access

- **Credentials**: All Jira/Confluence/DB secrets are in Secrets Manager.
- **Rotation**: DB password auto-rotates every 30 days (Lambda-based).
- **Least Privilege**: IAM roles grant only required permissions.
- **Network**: ECS tasks run in private subnets with NAT gateway outbound.
- **Approval Endpoints**: Lambda endpoints currently open (AUTHORIZATION: NONE) — add IAM or API key auth before prod.

## Change Control

For production changes:

1. **Validate templates**: `./scripts/deploy.sh validate`
2. **Deploy to non-prod first** (dev/staging environment).
3. **Run validation checklist** (send test incident, verify artifacts).
4. **Get sign-off** from incident team lead.
5. **Deploy to prod** with explicit approval.

## Scheduled Tasks

- **Daily**: Review CloudWatch dashboards for trend spikes.
- **Weekly**: Audit S3 draft bucket for old/large objects (lifecycle policy).
- **Monthly**: Review IAM permissions and Secrets Manager usage.
- **Quarterly**: Capacity planning (Aurora size, Bedrock quotas, Lambda concurrency).
