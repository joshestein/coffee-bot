# Deploy

The bot runs in Docker on the VPS, listening on `127.0.0.1:8001`. Caddy, installed
on the host, serves `https://coffee.princint.ai` and proxies to it. Pushing to
`main` runs CI, which deploys over SSH with `scripts/deploy.sh`.

## 1. Slack app

1. Go to api.slack.com/apps, then **Create New App**, then **From a manifest**,
   and paste [`slack-manifest.yaml`](../slack-manifest.yaml). Install it to the
   workspace.
2. Under **Basic Information**, go to **App-Level Tokens** and create a token
   with the `connections:write` scope. This is `SLACK_APP_TOKEN`.
3. Under **OAuth & Permissions**, copy the **Bot User OAuth Token**. This is
   `SLACK_BOT_TOKEN`.

## 2. DNS

Add an A record for `coffee.princint.ai` pointing at the VPS IP.

## 3. Caddy (once per VPS, shared with breakout-scheduler)

Install Caddy on the host
([official apt repo](https://caddyserver.com/docs/install#debian-ubuntu-raspbian)),
then move breakout-scheduler off its own Caddy container. Only one process can
hold ports 80 and 443.

1. In breakout-scheduler's checkout:
   - Remove `caddy` from `COMPOSE_PROFILES` in `.env`.
   - In `docker-compose.yml`, change `TRUSTED_PROXIES` to `172.30.0.1` (the Docker
     bridge gateway, which is where host Caddy's requests now come from).
   - Run `docker compose --profile caddy down` to stop its Caddy, then
     `docker compose up -d`.
2. Write `/etc/caddy/Caddyfile`:

   ```
   breakout.princint.ai {
       reverse_proxy 127.0.0.1:8000 {
           header_up CF-Connecting-IP {remote_host}
       }
   }

   coffee.princint.ai {
       reverse_proxy 127.0.0.1:8001
       log {
           output discard  # URLs carry login tokens
       }
   }
   ```

   Use breakout's real hostname in place of `breakout.princint.ai`. The
   `header_up` line keeps its rate limiting working, as its old Caddyfile did.
3. Run `sudo systemctl reload caddy`. Caddy gets both certificates automatically.

## 4. The app

```bash
git clone https://github.com/joshestein/coffee-bot ~/coffee-bot && cd ~/coffee-bot
cp .env.example .env   # fill in the tokens, SECRET_KEY, BASE_URL, ADMIN_SLACK_IDS
./scripts/deploy.sh
```

Then load the roster (the CSV holds real names, so it isn't committed):

```bash
docker compose cp roster.csv app:/tmp/roster.csv
docker compose exec app python -m coffee.roster /tmp/roster.csv
```

Check `https://coffee.princint.ai/healthz`, then run `/coffee` in Slack.

## 5. Automatic deploys

In the GitHub repo settings, create an environment called `production` and set:

- Secrets:
  - `VPS_SSH_KEY`: a deploy key that can SSH in as the user below.
  - `VPS_KNOWN_HOSTS`: the output of `ssh-keyscan <vps-host>`.
- Variables:
  - `VPS_USER`, `VPS_HOST`
  - `VPS_PATH`: e.g. `/home/<user>/coffee-bot`

## Backups

The DB is in the `coffee-data` volume. The bot copies it to `/data/backups`
every night at 03:17, and `deploy.sh` copies it before each deploy. The newest
14 of each are kept. To restore one, stop the app and copy a backup over
`/data/coffee.db`.
