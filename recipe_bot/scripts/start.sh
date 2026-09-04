#!/bin/sh
set -eu

READY_MARKER="${HEALTHCHECK_MARKER:-/tmp/foodbot-ready}"
rm -f "$READY_MARKER"

alembic upgrade head
touch "$READY_MARKER"

exec python -m app.main
