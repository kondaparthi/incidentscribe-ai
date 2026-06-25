#!/usr/bin/env bash
# build-push.sh — Build Docker image and push to ECR
# Usage: ./docker/build-push.sh [tag]

set -euo pipefail

TAG="${1:-latest}"
AWS_REGION="${AWS_REGION:-us-east-1}"
PROJECT_NAME="jira-automation"

ACCOUNT_ID=$(aws sts get-caller-identity --query Account --output text)
ECR_REPO="${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com/${PROJECT_NAME}"

echo "Building image: ${ECR_REPO}:${TAG}"

# Create ECR repo if it doesn't exist
aws ecr describe-repositories --repository-names "${PROJECT_NAME}" \
    --region "${AWS_REGION}" 2>/dev/null || \
aws ecr create-repository \
    --repository-name "${PROJECT_NAME}" \
    --image-scanning-configuration scanOnPush=true \
    --region "${AWS_REGION}"

# Auth
aws ecr get-login-password --region "${AWS_REGION}" | \
    docker login --username AWS --password-stdin "${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"

# Build (from repo root)
docker build \
    -f docker/Dockerfile \
    -t "${PROJECT_NAME}:${TAG}" \
    -t "${ECR_REPO}:${TAG}" \
    .

# Push
docker push "${ECR_REPO}:${TAG}"

echo "Pushed: ${ECR_REPO}:${TAG}"
echo "Use this as ECR_IMAGE_URI in deploy.sh"
