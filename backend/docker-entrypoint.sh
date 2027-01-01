#!/bin/sh
set -e
# Wait for Postgres when DATABASE_URL points at it (compose healthcheck also gates).
if echo "$DATABASE_URL" | grep -q "postgres"; then
  echo "Waiting for database..."
  python - <<'PY'
import os, time
import psycopg
url = os.environ["DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
for i in range(60):
    try:
        psycopg.connect(url, connect_timeout=2).close(); print("Database ready"); break
    except Exception as e:
        if i == 59: raise
        time.sleep(2)
PY
fi
if [ "$RUN_MIGRATIONS" = "true" ]; then
  echo "Running migrations..."
  alembic upgrade head
fi
# Deployment NEVER seeds or deletes data. First run only, manually:
#   python -m app.bootstrap   (owner + businesses + defaults, no samples)
exec "$@"
