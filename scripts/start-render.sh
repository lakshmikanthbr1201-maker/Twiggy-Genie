#!/bin/sh
set -eu

: "${PORT:?Render must provide PORT}"
: "${DATABASE_URL:?Set DATABASE_URL to the Render PostgreSQL connection URL}"
: "${JWT_SECRET:?Configure a production signing secret}"

python -m alembic upgrade head
exec uvicorn backend.main:app --host 0.0.0.0 --port "$PORT" --no-access-log
