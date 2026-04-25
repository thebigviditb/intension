#!/bin/bash
set -euo pipefail

#
# Intension deploy script
#
# Usage:
#   ./infrastructure/deploy.sh --stage prod                # deploy backend (prod)
#   ./infrastructure/deploy.sh --stage staging              # deploy backend (staging)
#   ./infrastructure/deploy.sh --stage prod --frontend      # deploy frontend to S3
#   ./infrastructure/deploy.sh --stage staging --all        # deploy both (staging)
#
# Prerequisites:
#   - AWS CLI configured (aws configure)
#   - SAM CLI installed (brew install aws-sam-cli)
#   - Bedrock model access enabled for Claude in your AWS region
#

# Parse flags
STAGE=""
ALLOWED_ORIGIN=""
ACTION=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --stage)
            STAGE="$2"
            shift 2
            ;;
        --origin)
            ALLOWED_ORIGIN="$2"
            shift 2
            ;;
        *)
            ACTION="$1"
            shift
            ;;
    esac
done

if [ -z "$STAGE" ]; then
    echo "Error: --stage is required (prod or staging)" >&2
    exit 1
fi

if [[ "$STAGE" != "prod" && "$STAGE" != "staging" ]]; then
    echo "Error: --stage must be 'prod' or 'staging'" >&2
    exit 1
fi

# Set defaults based on stage
if [ -z "$ALLOWED_ORIGIN" ]; then
    if [ "$STAGE" = "staging" ]; then
        ALLOWED_ORIGIN="https://staging.intensionapp.com"
    else
        ALLOWED_ORIGIN="https://www.intensionapp.com"
    fi
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
if [ "$STAGE" = "prod" ]; then
    STACK_NAME="intension"
else
    STACK_NAME="intension-${STAGE}"
fi
REGION="${AWS_REGION:-us-west-2}"
S3_BUCKET="intension-frontend-$(aws sts get-caller-identity --query Account --output text)"
FRONTEND_DIR="$PROJECT_DIR/frontend"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
NC='\033[0m'

# ---------- Helpers ----------

log()   { echo -e "${GREEN}[deploy]${NC} $1"; }
warn()  { echo -e "${YELLOW}[deploy]${NC} $1"; }
error() { echo -e "${RED}[deploy]${NC} $1" >&2; exit 1; }

check_prereqs() {
    command -v aws >/dev/null 2>&1 || error "AWS CLI not found. Install with: brew install awscli"
    command -v sam >/dev/null 2>&1 || error "SAM CLI not found. Install with: brew install aws-sam-cli"
    aws sts get-caller-identity >/dev/null 2>&1 || error "AWS not configured. Run: aws configure"
}

# ---------- Backend ----------

deploy_backend() {
    log "Deploying backend..."

    cd "$PROJECT_DIR"

    # Assemble a clean Lambda package directory (code only, no data)
    log "Assembling Lambda package..."
    rm -rf lambda_pkg
    mkdir -p lambda_pkg/backend

    cp backend/__init__.py lambda_pkg/backend/
    cp backend/coach.py lambda_pkg/backend/
    cp backend/lambda_handler.py lambda_pkg/backend/
    cp backend/memory.py lambda_pkg/backend/
    cp backend/analytics.py lambda_pkg/backend/
    cp backend/requirements.txt lambda_pkg/requirements.txt

    cd "$SCRIPT_DIR"

    log "Building SAM application..."
    sam build \
        --template-file template.yaml \
        --build-dir .aws-sam/build

    log "Deploying to AWS ($REGION) [stage=$STAGE]..."
    sam deploy \
        --template-file .aws-sam/build/template.yaml \
        --stack-name "$STACK_NAME" \
        --region "$REGION" \
        --capabilities CAPABILITY_IAM \
        --resolve-s3 \
        --no-confirm-changeset \
        --parameter-overrides Stage="$STAGE" AllowedOrigin="$ALLOWED_ORIGIN"

    # Enable termination protection and stack policy for prod
    if [ "$STAGE" = "prod" ]; then
        log "Enabling termination protection..."
        aws cloudformation update-termination-protection \
            --enable-termination-protection \
            --stack-name "$STACK_NAME" \
            --region "$REGION"

        log "Setting stack policy (blocks Replace/Delete on stateful resources)..."
        aws cloudformation set-stack-policy \
            --stack-name "$STACK_NAME" \
            --region "$REGION" \
            --stack-policy-body file://"$SCRIPT_DIR/stack-policy.json"
    fi

    # Get the API URL from stack outputs
    API_URL=$(aws cloudformation describe-stacks \
        --stack-name "$STACK_NAME" \
        --region "$REGION" \
        --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" \
        --output text)

    log "Backend deployed!"
    log "API URL: $API_URL"
    echo "$API_URL" > "$SCRIPT_DIR/.api-url"
}

# ---------- Frontend ----------

deploy_frontend() {
    log "Deploying frontend..."

    # Read API URL from last backend deploy
    if [ -f "$SCRIPT_DIR/.api-url" ]; then
        API_URL=$(cat "$SCRIPT_DIR/.api-url")
    else
        # Try to get it from CloudFormation
        API_URL=$(aws cloudformation describe-stacks \
            --stack-name "$STACK_NAME" \
            --region "$REGION" \
            --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" \
            --output text 2>/dev/null || echo "")
    fi

    if [ -z "$API_URL" ]; then
        error "No API URL found. Deploy the backend first."
    fi

    log "API URL: $API_URL"

    # Build the React app with the production API URL
    log "Building React app..."
    cd "$FRONTEND_DIR"
    REACT_APP_API_URL="$API_URL" npm run build
    TEMP_DIR="$FRONTEND_DIR/build"

    # Create S3 bucket if it doesn't exist
    if ! aws s3 ls "s3://$S3_BUCKET" 2>/dev/null; then
        log "Creating S3 bucket: $S3_BUCKET"
        aws s3 mb "s3://$S3_BUCKET" --region "$REGION"

        # Enable static website hosting
        aws s3 website "s3://$S3_BUCKET" --index-document index.html

        # Set bucket policy for public read
        aws s3api put-bucket-policy --bucket "$S3_BUCKET" --policy "{
            \"Version\": \"2012-10-17\",
            \"Statement\": [{
                \"Sid\": \"PublicReadGetObject\",
                \"Effect\": \"Allow\",
                \"Principal\": \"*\",
                \"Action\": \"s3:GetObject\",
                \"Resource\": \"arn:aws:s3:::$S3_BUCKET/*\"
            }]
        }"
    fi

    # Upload
    aws s3 sync "$TEMP_DIR" "s3://$S3_BUCKET" \
        --delete \
        --cache-control "max-age=300"

    WEBSITE_URL="http://$S3_BUCKET.s3-website-$REGION.amazonaws.com"
    log "Frontend deployed!"
    log "S3 website: $WEBSITE_URL"
    warn "Point intensionapp.com at this bucket or use CloudFront for HTTPS."
}

# ---------- Teardown ----------

teardown() {
    log "Tearing down stack '$STACK_NAME'..."
    warn "This will delete Lambda and the CloudFormation stack."
    warn "DynamoDB tables, S3 bucket, and Cognito user pool will be RETAINED (DeletionPolicy: Retain)."
    if [ "$STAGE" = "prod" ]; then
        warn "Prod has termination protection enabled. Disabling it first..."
        aws cloudformation update-termination-protection \
            --no-enable-termination-protection \
            --stack-name "$STACK_NAME" \
            --region "$REGION"
    fi
    read -p "Are you sure? (y/N) " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        aws cloudformation delete-stack --stack-name "$STACK_NAME" --region "$REGION"
        log "Stack deletion initiated. Monitor in CloudFormation console."
    else
        log "Cancelled."
    fi
}

# ---------- Main ----------

check_prereqs

case "${ACTION:-}" in
    --frontend)
        deploy_frontend
        ;;
    --all)
        deploy_backend
        deploy_frontend
        ;;
    --teardown)
        teardown
        ;;
    *)
        deploy_backend
        ;;
esac

log "Done!"
