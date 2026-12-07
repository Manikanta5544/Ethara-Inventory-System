#!/bin/sh
# Container entrypoint: optionally migrate, then run the API as PID 1 (via exec)
# so it receives SIGTERM and shuts down cleanly on every deploy.
set -eu

if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
  echo "Applying database migrations..."
  alembic upgrade head
fi

# --proxy-headers: trust X-Forwarded-For from the platform's load balancer so the
# write rate limiter sees real client IPs. Safe because the container is only
# reachable through that load balancer.
exec uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "${PORT:-8000}" \
  --proxy-headers \
  --forwarded-allow-ips='*'
