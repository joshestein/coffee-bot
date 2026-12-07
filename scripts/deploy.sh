#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

uv sync --frozen --no-dev --python /usr/bin/python3.12
.venv/bin/python -c 'import main, ortools'

sudo -n /usr/bin/systemctl restart coffee-bot.service
curl --fail --silent --show-error --output /dev/null \
  --retry 45 --retry-all-errors --retry-delay 2 --retry-max-time 90 --max-time 2 \
  http://127.0.0.1:8001/healthz
systemctl is-active --quiet coffee-bot.service
