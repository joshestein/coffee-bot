#!/usr/bin/env bash
# Redeploy on the VPS: back up the DB, rebuild, start, wait until healthy.
# CI runs this over SSH after fast-forwarding the checkout.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> Pre-deploy backup"
# `run`, not `exec`, so this works even when the app is down.
docker compose run --rm --no-deps -T app python -m coffee.backup predeploy

echo "==> Build and start"
if ! docker compose up -d --build --wait --wait-timeout 90; then
  docker compose logs --tail=100 app >&2
  echo "Deploy failed. Backups are in the coffee-data volume under /data/backups." >&2
  exit 1
fi
docker image prune -f >/dev/null
echo "==> Deployed"
