# Deploy Coffee Bot

Push to `main` to deploy. Once the tests and Docker build pass, GitHub Actions
updates the VPS checkout over SSH and runs `scripts/deploy.sh`. The script
backs up SQLite, rebuilds the container, and waits for its health check.

Check the public endpoint with `curl -fsS https://coffee.princint.ai/healthz`.
Run `/coffee` in Slack to verify the workspace connection.

## First-time setup

1. Create a Slack app from the [manifest](../slack-manifest.yaml) and install it
   in the workspace. Copy the bot token from **OAuth & Permissions**. Under
   **Basic Information**, create an app-level token with `connections:write`.
   Under **Basic Information → Display Information**, upload the [coffee cup icon](../assets/coffee-bot.png)
   and save. The artwork is OpenMoji’s [Hot Beverage](https://openmoji.org/library/emoji-2615/),
   used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/).
2. On the VPS, clone the repository and copy `.env.example` to `.env`. Set
   `SLACK_BOT_TOKEN`, `SLACK_APP_TOKEN`, `BASE_URL=https://coffee.princint.ai`,
   and the comma-separated member IDs in `ADMIN_SLACK_IDS`. Generate
   `SECRET_KEY` with `openssl rand -hex 32`.
3. Point the DNS A record for `coffee.princint.ai` at the VPS. Add this site
   block to the host’s `/etc/caddy/Caddyfile` and run `sudo systemctl reload caddy`.
   Access logs are discarded because availability URLs contain login tokens.

   ```caddyfile
   coffee.princint.ai {
       reverse_proxy 127.0.0.1:8001
       log {
           output discard
       }
   }
   ```

4. From the VPS checkout, start the app and import the roster:

   ```sh
   ./scripts/deploy.sh
   docker compose cp roster.csv app:/tmp/roster.csv
   docker compose exec app python -m coffee.roster /tmp/roster.csv
   ```

5. In the GitHub `production` environment, set the secrets `VPS_SSH_KEY` (deploy
   key) and `VPS_KNOWN_HOSTS` (verified SSH host key entry). Set the variables
   `VPS_HOST`, `VPS_USER`, and `VPS_PATH` (absolute path to the checkout).

## Backups

The `coffee-data` volume contains `/data/coffee.db` and `/data/backups/`.
The bot retains the latest 14 daily backups (03:17 SAST) and 14 pre-deploy
backups. To restore, stop the app, restore the selected backup as
`/data/coffee.db` with any old SQLite `-wal` and `-shm` files moved aside,
then start the app.
