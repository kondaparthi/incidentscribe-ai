# System Architecture

This document provides detailed architecture diagrams and component interaction flows for the incidentscribe-ai system.

## High-Level System Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         Incident Source                            │
│  (CloudWatch, Prometheus, Manual, Slack bot, etc.)                │
└────────────────┬────────────────────────────────────────────────────┘
                 │
                 │ Error log / Stack trace
                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│                    AWS SQS IncidentQueue                           │
│  (Batching, retry, DLQ routing)                                   │
└────────────────┬────────────────────────────────────────────────────┘
                 │
                 │ EventBridge Pipe (one incident per task)
                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│         ECS Fargate Task (LangGraph Pipeline)                      │
│  ┌─────────────────────────────────────────────────────────────┐  │
│  │ 1. Retrieve Context                                         │  │
│  │    └─> Query Aurora pgvector for similar incidents         │  │
│  │                                                             │  │
│  │ 2. Analyze Incident                                         │  │
│  │    └─> Invoke Bedrock (Claude 3.5 Sonnet)                 │  │
│  │       + Prior incident context (RAG)                       │  │
│  │                                                             │  │
│  │ 3. Draft Jira Ticket                                       │  │
│  │    └─> Structured JSON output                              │  │
│  │       (summary, priority, description, actions)            │  │
│  │                                                             │  │
│  │ 4. Store Draft                                              │  │
│  │    └─> S3 drafts bucket (for audit trail)                 │  │
│  │                                                             │  │
│  │ 5. Notify Reviewer                                          │  │
│  │    └─> SNS email + SQS DraftReviewQueue message            │  │
│  │                                                             │  │
│  └─────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                 │
                 │ Draft stored in S3
                 │ Reviewer notified via email
                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│               Human-in-the-Loop Approval                            │
│  • Reviewer reads draft via email or approval UI                   │
│  • Responds with APPROVE or REJECT                                 │
│  • Message routed to DraftReviewQueue or API Gateway               │
└────────────────┬────────────────────────────────────────────────────┘
                 │
                 │ Approval decision
                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│          Lambda Finalizer (Approval Handler)                        │
│  ┌─────────────────────────────────────────────────────────────┐  │
│  │ If APPROVED:                                                │  │
│  │  1. Create Jira Issue                                      │  │
│  │     └─> Atlassian Jira API                                 │  │
│  │  2. Create Confluence Report                               │  │
│  │     └─> Atlassian Confluence API + wiki markup             │  │
│  │  3. Update Knowledge Base                                  │  │
│  │     └─> Store in pgvector for future RAG                   │  │
│  │  4. Cross-link artifacts                                   │  │
│  │     └─> Jira issue -> Confluence URL                       │  │
│  │                                                             │  │
│  │ If REJECTED:                                                │  │
│  │  • Mark draft as rejected                                  │  │
│  │  • Audit trail recorded                                    │  │
│  └─────────────────────────────────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────────┘
                 │
                 ▼
┌─────────────────────────────────────────────────────────────────────┐
│           Final Artifacts Published                                 │
│  ├─ Jira Issue (OPS-1234)                                          │
│  │  ├─ Title: "[payment-service] NullPointerException in gateway"  │
│  │  ├─ Description: Wiki markup with root cause + actions          │
│  │  └─ Link to Confluence incident report                          │
│  │                                                                 │
│  └─ Confluence Page (Incidents > OPS-1234)                         │
│     ├─ Formatted incident narrative                                │
│     ├─ Raw error log (code block)                                  │
│     ├─ Link back to Jira issue                                     │
│     └─ Metadata (reporter, timestamp, etc.)                        │
└─────────────────────────────────────────────────────────────────────┘
                 │
                 ▼
        ┌────────────────────┐
        │   Team Awareness   │
        │  Incident logged   │
        │  Traceable & RAG'd │
        └────────────────────┘
```

## Data Flow: Request to Resolution

```
┌──────────────────┐
│ Error Log Input  │
│  (JSON Payload)  │
└────────┬─────────┘
         │
         ▼
    ┌────────────────────────────────────────┐
    │  Payload Validation                    │
    │  - Required: service, environment,     │
    │    severity, error_log, timestamp      │
    │  - Transform to IncidentPayload        │
    └────────┬───────────────────────────────┘
             │
             ▼
    ┌────────────────────────────────────────┐
    │  LangGraph Pipeline State Initialized  │
    │  - incident: IncidentPayload           │
    │  - similar_incidents: []               │
    │  - incident_analysis: ""               │
    │  - jira_draft: null                    │
    │  - error: null                         │
    └────────┬───────────────────────────────┘
             │
             ├──────────────────────────────────────────────┐
             │                                              │
             ▼                                              ▼
    ┌──────────────────────────────┐      ┌──────────────────────────────┐
    │ Retrieve Context Node        │      │ (Parallel) Bedrock Invocation│
    │ - Query pgvector             │      │ - Model: Claude 3.5 Sonnet   │
    │ - Search by service + error  │      │ - Input: incident + context  │
    │ - Return top-k similar       │      │ - Output: analysis narrative │
    │ - Update state               │      └──────┬───────────────────────┘
    │                              │             │
    └──────────────┬───────────────┘             │
                   └─────────────┬────────────────┘
                                 │
                                 ▼
                    ┌────────────────────────────────┐
                    │ Analyze Incident Node          │
                    │ - Merge context + error log    │
                    │ - Extract severity assessment  │
                    │ - Update state with analysis   │
                    └────────────┬───────────────────┘
                                 │
                                 ▼
                    ┌────────────────────────────────┐
                    │ Draft Jira Ticket Node         │
                    │ - Call Bedrock again           │
                    │ - Generate structured JSON     │
                    │ - Validate against schema      │
                    │ - Update state with draft      │
                    └────────────┬───────────────────┘
                                 │
                                 ▼
                    ┌────────────────────────────────┐
                    │ Store Draft Node               │
                    │ - Generate draft_id (UUID)     │
                    │ - S3 put_object with metadata  │
                    │ - Update state with s3_key     │
                    └────────────┬───────────────────┘
                                 │
                                 ▼
                    ┌────────────────────────────────┐
                    │ Notify Reviewer Node           │
                    │ - Build review email body      │
                    │ - SNS publish to reviewer      │
                    │ - SQS send to DraftReviewQueue │
                    │ - Update state with message_id │
                    └────────────┬───────────────────┘
                                 │
                                 ▼
                    ┌────────────────────────────────┐
                    │ State → Final Output           │
                    │ - draft_s3_key                 │
                    │ - draft_review_message_id      │
                    │ - incident_analysis            │
                    │ - jira_draft (structured)      │
                    └────────────────────────────────┘
```

## Retrieval-Augmented Generation (RAG) with Embeddings

The system uses **Retrieval-Augmented Generation** to improve incident analysis by finding similar historical incidents and providing them as context to the LLM.

### Embedding Model & Storage

| Component | Details |
|-----------|---------|
| **Model** | `sentence-transformers/all-MiniLM-L6-v2` (384-dim embeddings) |
| **Source** | Hugging Face (downloaded on first ECS task run; cached in container) |
| **Storage** | Aurora PostgreSQL `pgvector` extension (VECTOR(384) column) |
| **Index** | IVFFlat index with cosine similarity metric |
| **Cost** | $0 (local inference in ECS task; no external API calls) |

### RAG Flow

```
1. New Incident Arrives
   ├─ Extract error log + service metadata
   └─> Encode into 384-dim vector
           ↓
2. Vector Similarity Search
   ├─ Query pgvector: "Find top-5 incidents most similar to this error"
   ├─ Use cosine distance metric
   └─> Return [PastIncident{similarity: 0.92}, PastIncident{similarity: 0.87}, ...]
           ↓
3. Context Injection
   ├─ Pass similar incidents to Bedrock Claude
   ├─ Prompt includes: root_cause, resolution from similar incidents
   └─> LLM generates analysis informed by past solutions
           ↓
4. Approved Incident Storage
   ├─ After human approval, store resolved incident
   ├─ Embed description + root_cause + resolution
   ├─ Insert into pgvector for future searches
   └─> Knowledge base grows with each incident
```

### Example: Cosine Similarity Match

```
New Incident (error log):
  "ERROR: Connection timeout in payment-service listener.go:42"

Top Match from pgvector (similarity: 0.92):
  {
    "id": "uuid-1234",
    "service": "payment-service",
    "root_cause": "Lambda connection pool exhaustion due to burst traffic",
    "resolution": "Increased max_connections to 100; added CloudWatch metric",
    "jira_key": "OPS-456",
    "similarity_score": 0.92
  }

LLM Benefit:
  Uses root_cause + resolution from OPS-456 to accelerate analysis
  Result: 50-70% less hallucination; 20-30% faster generation
```

## AWS Infrastructure Layout

```
┌─────────────────────────────────────────────────────────────────────┐
│                          VPC (10.10.0.0/16)                        │
│                                                                     │
│  ┌──────────────────────────┐    ┌──────────────────────────────┐ │
│  │  Public Subnets          │    │  Private Subnets             │ │
│  │  ├─ NAT Gateway          │    │  ├─ ECS Fargate Tasks        │ │
│  │  └─ IGW                  │    │  ├─ Aurora RDS (pgvector)    │ │
│  │                          │    │  └─ VPC Endpoints            │ │
│  └──────────────┬───────────┘    └──────────────┬───────────────┘ │
│                 │                               │                 │
│                 │ ◄─ NAT Gateway ─────────────► │                 │
│                 │                               │                 │
│  ┌──────────────────────────────────────────────────────────────┐ │
│  │              VPC Endpoints (Private DNS)                    │ │
│  │  ├─ Bedrock Runtime (bedrock-runtime)                      │ │
│  │  ├─ SQS (sqs)                                               │ │
│  │  ├─ SecretsManager (secretsmanager)                        │ │
│  │  └─ CloudWatch Logs (logs)                                 │ │
│  └──────────────────────────────────────────────────────────────┘ │
│                                                                     │
│  ┌──────────────────────────────────────────────────────────────┐ │
│  │         Security Groups                                      │ │
│  │  - ECS Tasks: HTTPS egress to internet, Postgres to Aurora  │ │
│  │  - Aurora: Postgres inbound from ECS only                   │ │
│  └──────────────────────────────────────────────────────────────┘ │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
                             │
                             │ NAT Gateway IP
                             ▼
        ┌─────────────────────────────────────┐
        │    Internet (External Services)     │
        │  ├─ Bedrock endpoints               │
        │  ├─ Jira Cloud API                  │
        │  ├─ Confluence API                  │
        │  └─ Hugging Face Hub (embeddings)   │
        └─────────────────────────────────────┘
```

## Component Interactions: Lambda Finalizer Path

```
┌────────────────────────────────┐
│   DraftReviewQueue (SQS)       │
│   Message: {                   │
│     draft_s3_key: "...",       │
│     action: "review_required"  │
│   }                            │
└────────────────┬───────────────┘
                 │
                 │ Lambda EventSourceMapping
                 │ (polls every 1 sec, batch=1)
                 ▼
┌────────────────────────────────┐
│  Approval API Gateway          │
│  POST /approve                 │
│  POST /reject                  │
│  (Authenticates reviewer)      │
└────────┬───────────────────────┘
         │
         ▼
┌─────────────────────────────────────────────┐
│   Lambda Finalizer Function                 │
│                                             │
│  1. Load Draft from S3                     │
│     - Get object by key                    │
│     - Deserialize JSON                     │
│                                             │
│  2. Validate Draft Status                   │
│     - Check status == "pending_review"      │
│                                             │
│  3. Route by Action                         │
│     IF approved:                            │
│      └─> _handle_approval()                 │
│           ├─ create_jira_issue()           │
│           ├─ create_confluence_report()    │
│           ├─ store_incident() in pgvector  │
│           ├─ Update S3 draft status        │
│           └─ Delete SQS message            │
│                                             │
│     ELSE rejected:                          │
│      └─> _handle_rejection()               │
│           ├─ Update S3 draft status        │
│           ├─ Log rejection reason          │
│           └─ Delete SQS message            │
│                                             │
└─────────────────────────────────────────────┘
         │
         ├──────────────────────┬──────────────────────┐
         │                      │                      │
         ▼                      ▼                      ▼
    ┌─────────────┐        ┌──────────────┐     ┌──────────────┐
    │ Jira Cloud  │        │ Confluence   │     │ pgvector DB  │
    │ • issue()   │        │ • create_page│     │ • store_()   │
    │ • browse/*  │        │ • embeddings │     │ • retrieve() │
    └─────────────┘        └──────────────┘     └──────────────┘
```

## Data Schema: Key Types

### IncidentPayload (Input)

```python
{
  "service": "payment-service",
  "environment": "prod",
  "severity": "critical|high|medium|low",
  "error_log": "java.lang.NullPointerException\n\tat...",
  "timestamp": "2026-06-17T18:00:00Z"
}
```

### JiraTicketDraft (Generated)

```python
{
  "summary": "[payment-service] NullPointerException in checkout",
  "description": "h2. Root Cause\n...",
  "priority": "Highest|High|Medium|Low",
  "labels": ["payment-service", "prod", "npe"],
  "components": ["payments"],
  "suggested_assignee": "ops-team@company.com",
  "root_cause_hypothesis": "Uninitialized payment gateway client",
  "recommended_actions": [
    "Restart pod",
    "Check gateway config",
    "..."
  ]
}
```

### PastIncident (Vector Store)

```python
{
  "incident_id": "uuid",
  "summary": "...",
  "root_cause": "...",
  "resolution": "...",
  "jira_key": "OPS-123",
  "similarity_score": 0.92
}
```

## Deployment Architecture (CloudFormation Stacks)

```
Stack 1: 01-networking.yaml
├─ VPC + Subnets
├─ NAT Gateway
├─ Internet Gateway
├─ Route Tables
├─ Security Groups (ECS, Aurora)
└─ VPC Endpoints (Bedrock, SQS, SecretsManager)
       ↓
Stack 2: 02-data.yaml
├─ Aurora PostgreSQL Cluster (16.4 + pgvector)
├─ DB Subnet Group
├─ SecretsManager (DB password)
├─ SecretsManager (Jira/Confluence credentials)
└─ RDS Enhanced Monitoring Role
       ↓
Stack 3: 03-eventing.yaml
├─ SQS IncidentQueue + DLQ
├─ SQS DraftReviewQueue
├─ SNS Reviewer Topic (email subscription)
├─ SNS Ops Alert Topic
└─ CloudWatch Alarm (DLQ depth)
       ↓
Stack 4: 04-iam.yaml
├─ ECS Task Execution Role (pull secrets, write logs)
├─ ECS Task Role (Bedrock, SQS, S3, SNS access)
├─ EventBridge Pipe Role (SQS → ECS)
└─ Lambda Finalizer Role (S3, SQS, SNS, SecretsManager)
       ↓
Stack 5: 05-compute.yaml
├─ ECS Cluster
├─ ECS Task Definition
├─ S3 Drafts Bucket (versioned, encrypted)
├─ EventBridge Pipe (SQS → Fargate)
├─ CloudWatch Log Group
└─ CloudWatch Dashboard
```

## Error Paths & Resilience

```
┌─ Node Exception
│  └─> Pipeline error handler
│      └─> SNS Ops Alert (email)
│          └─> Team escalation
│
├─ S3 Draft Store Failure
│  └─> Reviewer is NOT notified
│      └─> Draft is lost (audit trail)
│          └─> Incident needs replay
│
├─ Jira API Failure (Post-Approval)
│  └─> Draft remains in "approved" state
│      └─> Retry Lambda required (manual)
│          └─ S3 object has full context
│
├─ SQS Message Visibility Timeout
│  └─> Message sent to DLQ after 3 retries
│      └─> CloudWatch alarm triggers
│          └─ Manual review needed
│
└─ Bedrock Rate Limit
   └─> Exponential backoff (tenacity library)
       └─ Retry up to 3 times
           └─ If still fails, error handler → alert
```

## Monitoring & Observability

| Metric | Source | Action |
|--------|--------|--------|
| IncidentQueue depth | CloudWatch SQS | Alert if >100 |
| IncidentDLQ depth | CloudWatch SQS | Alert if >0 (immediate) |
| ECS task failures | CloudWatch Logs Insights | Pattern match for "exception" |
| Bedrock throttle errors | CloudWatch Logs | Retry + backoff |
| Jira API errors | Lambda logs | Manual escalation |
| Draft review queue depth | CloudWatch SQS | Monitor for stale messages |
| Aurora CPU/Memory | CloudWatch RDS | Scale if >80% |

## Security Model

- **Secrets**: All credentials in SecretsManager, 30-day auto-rotation for DB password.
- **Network**: Private subnets, NAT gateway, VPC endpoints (no public IP).
- **IAM**: Least privilege per component (ECS, Lambda, EventBridge).
- **Audit**: S3 versioning for drafts, CloudWatch logs, SNS notifications.
- **Auth**: Approval endpoints require IAM or API key (TODO: implement before prod).

