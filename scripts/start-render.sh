#!/bin/sh
set -eu

: "${PORT:?Render must provide PORT}"
: "${DATABASE_URL:?Set DATABASE_URL to the Render PostgreSQL connection URL}"
: "${JWT_SECRET:?Configure a production signing secret}"

python -m alembic upgrade head

if [ "${SEED_CATALOG_ON_STARTUP:-false}" = true ]; then
    python -m backend.seed_dataset --data-dir /etc/secrets
fi

if [ -z "${GENIE_LLM_API_KEY:-}" ] && [ -r /etc/secrets/genie-llm-api-key ]; then
    GENIE_LLM_API_KEY=$(cat /etc/secrets/genie-llm-api-key)
    export GENIE_LLM_API_KEY
fi

exec uvicorn backend.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
