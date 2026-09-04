#!/bin/sh
set -eu

STATE_FILE="${1:?Usage: backup-terraform-state.sh STATE_FILE BACKUP_BUCKET [PREFIX]}"
BACKUP_BUCKET="${2:?Usage: backup-terraform-state.sh STATE_FILE BACKUP_BUCKET [PREFIX]}"
BACKUP_PREFIX="${3:-foodbot/terraform-state}"
S3_ENDPOINT_URL="${S3_ENDPOINT_URL:-https://s3.cloud.ru}"
S3_REGION="${S3_REGION:-ru-central-1}"

if [ ! -f "$STATE_FILE" ]; then
    echo "Terraform state file does not exist: $STATE_FILE" >&2
    exit 2
fi
if ! command -v aws >/dev/null 2>&1; then
    echo "AWS CLI is required on the bastion." >&2
    exit 2
fi

timestamp="$(date -u +%Y%m%dT%H%M%SZ)"
destination="s3://${BACKUP_BUCKET}/${BACKUP_PREFIX}/${timestamp}-terraform.tfstate"

AWS_DEFAULT_REGION="$S3_REGION" aws --endpoint-url "$S3_ENDPOINT_URL" \
    s3 cp "$STATE_FILE" "$destination" --only-show-errors
echo "Terraform state backup uploaded to $destination"
