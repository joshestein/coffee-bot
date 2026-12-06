# Coffee Bot

Slack bot that pairs PIBBSS fellows and RMs for 30-min coffees. See
[docs/spec.md](docs/spec.md) and [CONTEXT.md](CONTEXT.md).

## Run locally

1. Create a Slack app from [slack-manifest.yaml](slack-manifest.yaml), install
   it, and create an app-level token with `connections:write`.
2. `cp .env.example .env` and fill it in.
3. Load the roster (`name,email,role,rm_email`):
   `uv run --env-file .env python -m coffee.roster roster.csv`
4. `uv run --env-file .env python main.py`

Tests: `uv run pytest`.

Try a round without waiting for Friday: `/coffee admin preview 2026-12-14`,
then **Send now**.
