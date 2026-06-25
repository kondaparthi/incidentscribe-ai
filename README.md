# Enterprise-grade agentic pipeline for automated incident reporting across Jira and Confluence

Given an error log or stack trace, the system analyzes the incident with prior knowledge, drafts a structured Jira ticket for human review, and after approval creates a formatted Jira issue plus a linked Confluence incident report.


## High-Level System Architecture

```
┌─────────────────────────────────────────────────────────────────────┐
│                         Incident Source                            │
│  (CloudWatch, Prometheus, Manual, etc.)                │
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

## Overview

This is a complete end-to-end incident automation system consisting of:

- **Application Layer** (`app/`): LangGraph pipeline, analysis nodes, vector store integration, approval handler.
- **Infrastructure Layer** (`infrastructure/`): CloudFormation templates, networking, data layer, event bus, compute orchestration on AWS.
- **Shared Documentation** (`docs/`): Architecture, deployment, operations, and API reference.

## What the System Does

1. **Ingest** error logs/stack traces via SQS.
2. **Analyze** with Bedrock LLMs and retrieve similar historical incidents.
3. **Generate** structured Jira draft for human review.
4. **Notify** reviewer and await approval.
5. **Publish** approved incident to Jira + Confluence with cross-linking.
6. **Persist** resolved incident in vector knowledge base for future reference.

## Core Capabilities

- Incident analysis from raw stack traces/error logs.
- Retrieval-augmented context from prior incidents (pgvector).
- Structured Jira draft generation (summary, priority, labels, actions).
- **Human-in-the-loop approval** before ticket/report publication.
- Richly formatted Jira description and Confluence incident report.
- Persistent incident knowledge base for future similarity lookup.

## Quick Start

### For Application Development

1. Clone and install dependencies.
2. See `app/README.md` for local testing and contribution guidelines.

### For Infrastructure Deployment

1. Build the application container image.
2. See `docs/aws-deployment.md` for stack deployment instructions.
3. See `docs/operations.md` for post-deploy validation and monitoring.

## Technology Stack

| Component | Technology | Purpose |
|-----------|-----------|---------|
| **Orchestration** | LangGraph | Agentic workflow engine |
| **LLM** | AWS Bedrock (Claude 3.5 Sonnet) | Incident analysis & draft generation |
| **Embeddings** | SentenceTransformers (all-MiniLM-L6-v2) | Local vector encoding for incident similarity search |
| **Vector Store** | Aurora PostgreSQL + pgvector | Historical incident retrieval (RAG) |
| **Infrastructure** | AWS ECS Fargate, Lambda, SQS, SNS | Serverless compute & messaging |
| **Ticketing** | Jira Cloud API | Issue creation |
| **Documentation** | Confluence Cloud API | Report publishing |
| **IaC** | CloudFormation | Infrastructure provisioning |

## Estimated AWS Cost

Estimated monthly cost for `us-east-1` with this default setup:

- Aurora PostgreSQL: `db.t4g.medium` (single instance)
- ECS Fargate task size: `1 vCPU / 2 GB`
- NAT gateway enabled
- Bedrock model: Claude 3.5 Sonnet
- Average load: about `10 incidents/day` (about `300 incidents/month`)

### 1) Base Infrastructure (mostly fixed)

| Component | Est. Monthly Cost (USD) | Notes |
|-----------|--------------------------|-------|
| Aurora instance (`db.t4g.medium`) | 95-110 | 24x7 runtime |
| Aurora storage + I/O | 3-12 | Depends on retention and query volume |
| NAT Gateway | 33-38 | Hourly + light data processing |
| Secrets Manager | 1-3 | 2 secrets + API calls/rotation overhead |
| CloudWatch logs/metrics | 3-10 | Depends on log volume |
| S3 drafts storage | 1-3 | Low volume assumption |
| SQS/SNS/EventBridge/Pipes | 1-4 | Low volume assumption |

**Estimated base total:** **137-180 USD/month**

### 2) Variable Cost for ~10 Incidents/Day

| Component | Est. Monthly Cost (USD) | Notes |
|-----------|--------------------------|-------|
| Bedrock (Claude 3.5 Sonnet) | 12-30 | Dominant variable cost; depends on token size per incident |
| ECS Fargate execution | 1-3 | One short task per incident |
| Lambda finalizer | <1 | Approval/rejection invocations |
| SQS/SNS request delta | <1 | Additional messages/notifications |

**Estimated variable total (10 incidents/day):** **14-34 USD/month**

### 3) Combined Estimate

- **Base only (near-idle):** **137-180 USD/month**
- **Base + 10 incidents/day:** **151-214 USD/month**

Notes:

- Estimate excludes Jira/Confluence subscription costs.
- Bedrock token usage is the largest uncertainty. Long stack traces and large RAG context increase cost.
- Use AWS Pricing Calculator with your expected token counts and data transfer for a tighter forecast.


---

## License

MIT - Use freely in your organization
