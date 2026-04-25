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

# Amplify app IDs
AMPLIFY_APP_ID_PROD="d3u68mfi5tse72"
AMPLIFY_APP_ID_STAGING="dc4ewfkd6jkaq"
if [ "$STAGE" = "prod" ]; then
    AMPLIFY_APP_ID="$AMPLIFY_APP_ID_PROD"
    AMPLIFY_BRANCH="main"
else
    AMPLIFY_APP_ID="$AMPLIFY_APP_ID_STAGING"
    AMPLIFY_BRANCH="staging"
fi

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
        --parameter-overrides Stage="$STAGE" AllowedOrigin="$ALLOWED_ORIGIN" \
            $([ "$STAGE" != "prod" ] && echo "ProdDataBucket=intension-data-$(aws sts get-caller-identity --query Account --output text)" || echo "")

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
    log "Deploying frontend to Amplify (stage=$STAGE)..."

    # Get API URL and Cognito outputs from CloudFormation
    if [ -f "$SCRIPT_DIR/.api-url" ]; then
        API_URL=$(cat "$SCRIPT_DIR/.api-url")
    else
        API_URL=$(aws cloudformation describe-stacks \
            --stack-name "$STACK_NAME" \
            --region "$REGION" \
            --query "Stacks[0].Outputs[?OutputKey=='ApiUrl'].OutputValue" \
            --output text 2>/dev/null || echo "")
    fi

    if [ -z "$API_URL" ]; then
        error "No API URL found. Deploy the backend first."
    fi

    COGNITO_POOL_ID=$(aws cloudformation describe-stacks \
        --stack-name "$STACK_NAME" \
        --region "$REGION" \
        --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" \
        --output text 2>/dev/null || echo "")
    COGNITO_CLIENT_ID=$(aws cloudformation describe-stacks \
        --stack-name "$STACK_NAME" \
        --region "$REGION" \
        --query "Stacks[0].Outputs[?OutputKey=='UserPoolClientId'].OutputValue" \
        --output text 2>/dev/null || echo "")

    log "API URL: $API_URL"
    log "Cognito Pool: $COGNITO_POOL_ID"

    # Update Amplify branch env vars to match current backend
    aws amplify update-branch \
        --app-id "$AMPLIFY_APP_ID" \
        --branch-name "$AMPLIFY_BRANCH" \
        --region "$REGION" \
        --environment-variables "{
            \"REACT_APP_API_URL\": \"${API_URL}api/chat\",
            \"REACT_APP_COGNITO_USER_POOL_ID\": \"$COGNITO_POOL_ID\",
            \"REACT_APP_COGNITO_CLIENT_ID\": \"$COGNITO_CLIENT_ID\"
        }" > /dev/null

    # Build the React app
    log "Building React app..."
    cd "$FRONTEND_DIR"
    REACT_APP_API_URL="${API_URL}api/chat" \
    REACT_APP_COGNITO_USER_POOL_ID="$COGNITO_POOL_ID" \
    REACT_APP_COGNITO_CLIENT_ID="$COGNITO_CLIENT_ID" \
    npm run build

    # Zip and deploy to Amplify
    log "Uploading to Amplify..."
    cd "$FRONTEND_DIR"
    ZIP_FILE="/tmp/intension-${STAGE}-build.zip"
    rm -f "$ZIP_FILE"
    (cd build && zip -rq "$ZIP_FILE" .)

    DEPLOY_RESULT=$(aws amplify create-deployment \
        --app-id "$AMPLIFY_APP_ID" \
        --branch-name "$AMPLIFY_BRANCH" \
        --region "$REGION" \
        --output json)

    UPLOAD_URL=$(echo "$DEPLOY_RESULT" | python3 -c "import sys,json; print(json.load(sys.stdin)['zipUploadUrl'])")
    JOB_ID=$(echo "$DEPLOY_RESULT" | python3 -c "import sys,json; print(json.load(sys.stdin)['jobId'])")

    curl -T "$ZIP_FILE" "$UPLOAD_URL" --silent --output /dev/null --fail

    aws amplify start-deployment \
        --app-id "$AMPLIFY_APP_ID" \
        --branch-name "$AMPLIFY_BRANCH" \
        --job-id "$JOB_ID" \
        --region "$REGION" > /dev/null

    # Wait for deployment to complete
    log "Waiting for Amplify deployment..."
    for i in $(seq 1 30); do
        STATUS=$(aws amplify get-job \
            --app-id "$AMPLIFY_APP_ID" \
            --branch-name "$AMPLIFY_BRANCH" \
            --job-id "$JOB_ID" \
            --region "$REGION" \
            --query 'job.summary.status' \
            --output text 2>/dev/null)
        if [ "$STATUS" = "SUCCEED" ]; then
            break
        elif [ "$STATUS" = "FAILED" ]; then
            error "Amplify deployment failed!"
        fi
        sleep 5
    done

    AMPLIFY_URL="https://${AMPLIFY_BRANCH}.${AMPLIFY_APP_ID}.amplifyapp.com"
    log "Frontend deployed!"
    log "Amplify URL: $AMPLIFY_URL"
    rm -f "$ZIP_FILE"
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
