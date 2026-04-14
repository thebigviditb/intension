#!/bin/bash
set -euo pipefail

#
# Upload transcripts and index to S3.
#
# Usage:
#   ./infrastructure/upload-data.sh
#
# Run this after preprocess.py to push new content to production.
# Lambda will pick up new data on next cold start.
#

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
STACK_NAME="intension"
REGION="${AWS_REGION:-us-west-2}"

GREEN='\033[0;32m'
NC='\033[0m'
log() { echo -e "${GREEN}[upload]${NC} $1"; }

# Get bucket name from stack
BUCKET=$(aws cloudformation describe-stacks \
    --stack-name "$STACK_NAME" \
    --region "$REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='DataBucketName'].OutputValue" \
    --output text)

if [ -z "$BUCKET" ] || [ "$BUCKET" = "None" ]; then
    echo "Error: Could not find DataBucketName in stack outputs. Deploy the backend first."
    exit 1
fi

log "Uploading to s3://$BUCKET"

# Upload index
log "Uploading index.json..."
aws s3 cp "$PROJECT_DIR/data/index.json" "s3://$BUCKET/index.json"

# Upload transcripts
log "Syncing transcripts..."
aws s3 sync "$PROJECT_DIR/data/transcripts/" "s3://$BUCKET/transcripts/" --delete

# Count files
TRANSCRIPT_COUNT=$(aws s3 ls "s3://$BUCKET/transcripts/" | wc -l | xargs)
log "Done. $TRANSCRIPT_COUNT transcripts in S3."
log "Lambda will pick up changes on next cold start."
