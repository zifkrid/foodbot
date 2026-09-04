#!/bin/sh
set -eu

CONNECT_TIMEOUT="${PREFLIGHT_CONNECT_TIMEOUT:-5}"
REQUEST_TIMEOUT="${PREFLIGHT_REQUEST_TIMEOUT:-15}"
TELEGRAM_API_HOST="${TELEGRAM_API_HOST:-api.telegram.org}"

require_env() {
    var_name="$1"
    eval "var_value=\${$var_name:-}"
    if [ -z "$var_value" ]; then
        echo "Required environment variable is missing: $var_name" >&2
        exit 2
    fi
}

require_command() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Required command is missing: $1" >&2
        exit 2
    fi
}

echo "[1/4] Checking DNS and Telegram Bot API..."
require_env BOT_TOKEN
require_command getent
require_command curl
getent ahosts "$TELEGRAM_API_HOST" >/dev/null
if ! curl --fail --silent --show-error \
    --connect-timeout "$CONNECT_TIMEOUT" \
    --max-time "$REQUEST_TIMEOUT" \
    "https://${TELEGRAM_API_HOST}/bot${BOT_TOKEN}/getMe" >/dev/null; then
    echo "Telegram API is unavailable from this VM. Stop the rollout and record the Cloud.ru/RF connectivity risk." >&2
    exit 10
fi

echo "[2/4] Checking PostgreSQL when configured..."
if [ -n "${PGHOST:-}" ]; then
    require_command pg_isready
    pg_isready -h "$PGHOST" -p "${PGPORT:-5432}" -U "${PGUSER:-foodbot}" -t "$REQUEST_TIMEOUT" >/dev/null
else
    echo "PGHOST is empty; PostgreSQL check skipped."
fi

echo "[3/4] Checking Cloud.ru Object Storage when configured..."
if [ -n "${S3_BUCKET:-}" ]; then
    require_env S3_ACCESS_KEY_ID
    require_env S3_SECRET_ACCESS_KEY
    require_command aws
    AWS_ACCESS_KEY_ID="$S3_ACCESS_KEY_ID" \
    AWS_SECRET_ACCESS_KEY="$S3_SECRET_ACCESS_KEY" \
    AWS_DEFAULT_REGION="${S3_REGION:-ru-central-1}" \
        aws --endpoint-url "${S3_ENDPOINT_URL:-https://s3.cloud.ru}" \
        s3api head-bucket --bucket "$S3_BUCKET" >/dev/null
else
    echo "S3_BUCKET is empty; Object Storage check skipped."
fi

echo "[4/4] Checking the LLM intermediary when enabled..."
if [ "${USE_LLM_PARSER:-false}" = "true" ]; then
    require_env OPENAI_BASE_URL
    require_env OPENAI_API_KEY
    curl --fail --silent --show-error \
        --connect-timeout "$CONNECT_TIMEOUT" \
        --max-time "$REQUEST_TIMEOUT" \
        --header "Authorization: Bearer ${OPENAI_API_KEY}" \
        "${OPENAI_BASE_URL%/}/models" >/dev/null
else
    echo "USE_LLM_PARSER is not true; LLM check skipped."
fi

echo "Preflight passed."
