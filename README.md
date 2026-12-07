# Coffee Bot

Slack bot for 30-minute coffees. See
[docs/spec.md](docs/spec.md) and [CONTEXT.md](CONTEXT.md).

## Run locally

1. Create a Slack app from [slack-manifest.yaml](slack-manifest.yaml), install
   it, and create an app-level token with `connections:write`.
2. `cp .env.example .env` and fill it in.
3. Load the roster (`name,email,role,rm_email`):
   `uv run --env-file .env python -m coffee.roster roster.csv`.
   For other office participants, set `role` to `other` and leave `rm_email` blank.
4. `uv run --env-file .env python main.py`. This starts the Slack bot and the
   availability page on port 8001 (`PORT` to change it), at the `BASE_URL` links point to.

Tests: `uv run pytest`. Deploying: [docs/deploy.md](docs/deploy.md).

Admins receive a preview Friday at 10:00 SAST. Select **Send now** to book the round.
If the DM is missing, run `/coffee admin preview` to get the saved preview.

To try a round against a test database before Friday, run `/coffee admin preview 2026-12-14`,
then **Send now**.
