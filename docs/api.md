# Incident Payload Schema & API Reference

## Incident Ingestion Endpoint

**Queue**: SQS `jira-automation-prod-incidents`

**Message Format**: JSON

## IncidentPayload Schema

```json
{
  "service": "string (required)",
  "environment": "string (required, e.g., prod, staging, dev)",
  "severity": "string (required, one of: critical, high, medium, low)",
  "error_log": "string (required, raw stack trace or error message)",
  "timestamp": "string (required, ISO-8601 format)"
}
```

### Field Descriptions

| Field | Type | Required | Example |
|-------|------|----------|---------|
| `service` | string | Yes | `payment-service`, `order-api` |
| `environment` | string | Yes | `prod`, `staging`, `dev` |
| `severity` | enum | Yes | `critical`, `high`, `medium`, `low` |
| `error_log` | string | Yes | Full stack trace or error message; newlines preserved |
| `timestamp` | ISO-8601 | Yes | `2026-06-17T18:30:45Z` |

## Example Payloads

### Java Exception

```json
{
  "service": "payment-service",
  "environment": "prod",
  "severity": "critical",
  "error_log": "java.lang.NullPointerException\n\tat com.example.payment.CheckoutService.processPayment(CheckoutService.java:142)\n\tat com.example.payment.OrderController.checkout(OrderController.java:87)",
  "timestamp": "2026-06-17T18:30:45Z"
}
```

### Python Exception

```json
{
  "service": "data-pipeline",
  "environment": "prod",
  "severity": "high",
  "error_log": "Traceback (most recent call last):\n  File \"/app/etl.py\", line 234, in extract\n    df = pd.read_parquet(s3_path)\n  File \"/opt/conda/lib/python3.10/site-packages/pandas/io/parquet.py\", line 123, in read_parquet\n    return engine.read(path, ...)\nFileNotFoundError: s3://bucket/path/file.parquet does not exist",
  "timestamp": "2026-06-17T18:35:10Z"
}
```

### Kubernetes Event

```json
{
  "service": "api-gateway",
  "environment": "prod",
  "severity": "high",
  "error_log": "OOMKilled: Container memory exceeded limit (1536 MB). Pod restarted 3 times in 5 min.",
  "timestamp": "2026-06-17T18:40:22Z"
}
```

## SQS Integration

### Publish to IncidentQueue (AWS CLI)

```bash
QUEUE_URL=$(aws cloudformation list-exports \
  --query "Exports[?Name=='jira-automation-prod-IncidentQueueUrl'].Value" \
  --output text)

aws sqs send-message \
  --queue-url "$QUEUE_URL" \
  --message-body "$(cat <<EOF
{
  "service": "api-gateway",
  "environment": "prod",
  "severity": "high",
  "error_log": "Request timeout after 30s\nHTTP 504 from downstream",
  "timestamp": "2026-06-17T19:00:00Z"
}
EOF
)"
```

### Publish via AWS SDK (Python)

```python
import json
import boto3
from datetime import datetime, timezone

sqs = boto3.client("sqs")

payload = {
    "service": "payment-service",
    "environment": "prod",
    "severity": "critical",
    "error_log": "Connection refused: Cannot connect to payment gateway",
    "timestamp": datetime.now(timezone.utc).isoformat(),
}

sqs.send_message(
    QueueUrl="https://sqs.us-east-1.amazonaws.com/123456789/jira-automation-prod-incidents",
    MessageBody=json.dumps(payload),
)
```

## Output: Generated Jira Draft

The pipeline generates a structured Jira draft (JSON):

```json
{
  "summary": "[payment-service] NullPointerException in checkout process",
  "description": "h2. Root Cause Hypothesis\nThe payment gateway client was not initialized during service startup, causing a null pointer when processing checkout requests.\n\nh2. Recommended Actions\n# Restart payment-service pod\n# Verify gateway configuration and credentials\n# Monitor error rate post-restart",
  "priority": "Highest",
  "labels": ["payment-service", "prod", "npe", "checkout"],
  "components": ["payments"],
  "suggested_assignee": "ops-team@company.com",
  "root_cause_hypothesis": "Uninitialized payment gateway client on service startup",
  "recommended_actions": [
    "Restart payment-service pods in prod",
    "Check gateway config and API credentials",
    "Monitor error rate for 5 min post-restart",
    "Review recent deployment changes"
  ]
}
```

## Validation

The pipeline validates incident payloads early:

- Missing required fields → error, no processing.
- Invalid severity value → error, no processing.
- Timestamp not ISO-8601 → error, no processing.
- Error log empty or too short → warning, continues with analysis.

If validation fails, the incident is routed to the DLQ and an ops alert is sent.
