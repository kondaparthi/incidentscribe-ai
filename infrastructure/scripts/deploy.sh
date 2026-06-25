#!/usr/bin/env bash
# ============================================================
# deploy.sh — Jira Automation CFN Stack Deployer
# Usage: ./deploy.sh [deploy|destroy] [environment]
# Example: ./deploy.sh deploy prod
# ============================================================

set -euo pipefail

COMMAND="${1:-deploy}"
ENVIRONMENT="${2:-prod}"
PROJECT_NAME="jira-automation"
AWS_REGION="${AWS_REGION:-us-east-1}"

# ── Color output ─────────────────────────────────────────────
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

info()    { echo -e "${GREEN}[INFO]${NC} $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC} $*"; }
error()   { echo -e "${RED}[ERROR]${NC} $*"; exit 1; }

# ── Validate prerequisites ────────────────────────────────────
command -v aws >/dev/null 2>&1 || error "AWS CLI not found"
aws sts get-caller-identity >/dev/null 2>&1 || error "AWS credentials not configured"

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
info "Account: ${ACCOUNT_ID} | Region: ${AWS_REGION} | Environment: ${ENVIRONMENT}"

# ── Parameter collection (prompt if not set in env) ───────────
get_param() {
  local var_name="$1"
  local prompt="$2"
  local secret="${3:-false}"
  if [[ -z "${!var_name:-}" ]]; then
    if [[ "$secret" == "true" ]]; then
      read -rsp "${prompt}: " value && echo
    else
      read -rp "${prompt}: " value
    fi
    export "$var_name"="$value"
  fi
}

if [[ "$COMMAND" == "deploy" ]]; then
  get_param "JIRA_URL"            "Jira URL (e.g. https://company.atlassian.net)"
  get_param "JIRA_USERNAME"       "Jira username (email)"
  get_param "JIRA_API_TOKEN"      "Jira API token" true
  get_param "JIRA_PROJECT_KEY"    "Jira project key (e.g. OPS)"
  get_param "CONFLUENCE_URL"      "Confluence URL (e.g. https://company.atlassian.net/wiki)"
  get_param "CONFLUENCE_SPACE"    "Confluence space key"
  get_param "REVIEWER_EMAIL"      "Reviewer notification email"
  get_param "ECR_IMAGE_URI"       "ECR image URI for LangGraph agent"
  get_param "LAMBDA_CODE_BUCKET"  "S3 bucket containing finalizer Lambda artifacts"
  get_param "LAMBDA_CODE_KEY"     "S3 key for finalizer zip (e.g. lambda/finalizer.zip)"
fi

# ── Stack names ───────────────────────────────────────────────
STACK_NETWORKING="${PROJECT_NAME}-${ENVIRONMENT}-networking"
STACK_DATA="${PROJECT_NAME}-${ENVIRONMENT}-data"
STACK_EVENTING="${PROJECT_NAME}-${ENVIRONMENT}-eventing"
STACK_IAM="${PROJECT_NAME}-${ENVIRONMENT}-iam"
STACK_COMPUTE="${PROJECT_NAME}-${ENVIRONMENT}-compute"
STACK_FINALIZER="${PROJECT_NAME}-${ENVIRONMENT}-finalizer"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TEMPLATES_DIR="${SCRIPT_DIR}/../templates"

# ── Deploy function ───────────────────────────────────────────
deploy_stack() {
  local stack_name="$1"
  local template="$2"
  shift 2
  local params=("$@")

  info "Deploying stack: ${stack_name}"

  local param_overrides=""
  for p in "${params[@]}"; do
    param_overrides+=" ParameterKey=${p%%=*},ParameterValue=${p#*=}"
  done

  aws cloudformation deploy \
    --stack-name "$stack_name" \
    --template-file "$template" \
    --capabilities CAPABILITY_NAMED_IAM \
    --region "$AWS_REGION" \
    --parameter-overrides \
      "ProjectName=${PROJECT_NAME}" \
      "Environment=${ENVIRONMENT}" \
      ${param_overrides} \
    --tags \
      Project="${PROJECT_NAME}" \
      Environment="${ENVIRONMENT}" \
      ManagedBy="cloudformation" \
    --no-fail-on-empty-changeset

  info "Stack ${stack_name} deployed successfully"
}

# ── Destroy function (reverse order) ─────────────────────────
destroy_stack() {
  local stack_name="$1"
  warn "Deleting stack: ${stack_name}"
  aws cloudformation delete-stack \
    --stack-name "$stack_name" \
    --region "$AWS_REGION"
  aws cloudformation wait stack-delete-complete \
    --stack-name "$stack_name" \
    --region "$AWS_REGION"
  info "Stack ${stack_name} deleted"
}

# ── Main execution ────────────────────────────────────────────
case "$COMMAND" in

  deploy)
    info "Starting deployment — 6 stacks in dependency order"

    deploy_stack "$STACK_NETWORKING" \
      "${TEMPLATES_DIR}/01-networking.yaml"

    deploy_stack "$STACK_DATA" \
      "${TEMPLATES_DIR}/02-data.yaml" \
      "JiraUrl=${JIRA_URL}" \
      "JiraUsername=${JIRA_USERNAME}" \
      "JiraApiToken=${JIRA_API_TOKEN}" \
      "JiraProjectKey=${JIRA_PROJECT_KEY}" \
      "ConfluenceUrl=${CONFLUENCE_URL}" \
      "ConfluenceSpaceKey=${CONFLUENCE_SPACE}"

    deploy_stack "$STACK_EVENTING" \
      "${TEMPLATES_DIR}/03-eventing.yaml" \
      "ReviewerEmail=${REVIEWER_EMAIL}"

    deploy_stack "$STACK_IAM" \
      "${TEMPLATES_DIR}/04-iam.yaml"

    deploy_stack "$STACK_COMPUTE" \
      "${TEMPLATES_DIR}/05-compute.yaml" \
      "ECRImageUri=${ECR_IMAGE_URI}"

    deploy_stack "$STACK_FINALIZER" \
      "${TEMPLATES_DIR}/06-finalizer.yaml" \
      "LambdaCodeBucket=${LAMBDA_CODE_BUCKET}" \
      "LambdaCodeKey=${LAMBDA_CODE_KEY}"

    info "=============================================="
    info "All stacks deployed successfully!"
    info "Next steps:"
    info "  1. Confirm SNS subscription in reviewer email"
    info "  2. Run DB init: psql to enable pgvector extension"
    info "     CREATE EXTENSION IF NOT EXISTS vector;"
    info "  3. Send a test incident to SQS:"
    info "     aws sqs send-message \\"
    info "       --queue-url \$(aws cloudformation list-exports --query \"Exports[?Name=='${PROJECT_NAME}-${ENVIRONMENT}-IncidentQueueUrl'].Value\" --output text) \\"
    info "       --message-body '{\"service\": \"payment-service\", \"environment\": \"prod\", \"severity\": \"high\", \"error_log\": \"NullPointerException at line 42\", \"timestamp\": \"2026-06-17T18:00:00Z\"}'"
    info "=============================================="
    ;;

  destroy)
    warn "Destroying all stacks for ${ENVIRONMENT} — this is irreversible"
    read -rp "Type '${ENVIRONMENT}' to confirm: " confirm
    [[ "$confirm" == "$ENVIRONMENT" ]] || error "Aborted"

    # Reverse order — compute first, networking last
    for stack in "$STACK_FINALIZER" "$STACK_COMPUTE" "$STACK_IAM" "$STACK_EVENTING" "$STACK_DATA" "$STACK_NETWORKING"; do
      destroy_stack "$stack" || warn "Stack ${stack} may not exist, continuing"
    done

    info "All stacks destroyed"
    ;;

  validate)
    info "Validating all templates"
    for template in "${TEMPLATES_DIR}"/*.yaml; do
      info "Validating: $(basename "$template")"
      aws cloudformation validate-template \
        --template-body "file://${template}" \
        --region "$AWS_REGION" >/dev/null
      info "  ✓ Valid"
    done
    info "All templates valid"
    ;;

  *)
    error "Unknown command: ${COMMAND}. Use: deploy | destroy | validate"
    ;;
esac
