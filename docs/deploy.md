# Deploy Coffee Bot

Pushes to `main` run tests, then deploy over SSH. The [deploy script](../scripts/deploy.sh)
syncs the locked dependencies, restarts [coffee-bot.service](../deploy/coffee-bot.service),
and checks `/healthz`. Caddy proxies to `127.0.0.1:8001`.

## One-time VPS setup

Pause automatic deploys before merging the systemd change. The deploy user needs
Git, curl (7.71+), uv on its SSH PATH, and Python at `/usr/bin/python3.12`.

1. Create the service account:

   ```sh
   sudo useradd --system --user-group --home-dir /var/lib/coffee-bot --no-create-home --shell /usr/sbin/nologin coffee-bot
   ```

2. From the existing VPS checkout, preserve the production secrets:

   ```sh
   sudo install -m 0600 .env /etc/coffee-bot.env
   sudoedit /etc/coffee-bot.env
   ```

   Remove `DB_PATH` and `PORT` from the copy to use the production defaults
   (`/var/lib/coffee-bot/coffee.db` and `8001`). For a fresh install, fill in
   [.env.example](../.env.example) following the [Slack setup](../README.md#run-locally).

3. **Existing Docker deployment only.** Before updating the checkout, run this
   block in Bash. The first command requires a new destination. The copy includes
   the database, SQLite sidecar files, and backup history.

   ```bash
   (
     set -eu
     sudo mkdir -m 0700 /var/lib/coffee-bot
     container=$(docker compose ps -q app)
     test -n "$container"
     docker compose exec -T app python -m coffee.backup predeploy
     docker compose stop app
     sudo docker cp "$container:/data/." /var/lib/coffee-bot/
     sudo chown -R coffee-bot:coffee-bot /var/lib/coffee-bot
     sudo chmod 0700 /var/lib/coffee-bot
   )
   ```

   Keep the stopped container and volume for rollback. Record the container ID
   with `docker compose ps --all -q app` before switching revisions.

4. Put the updated checkout at `/opt/coffee-bot`, owned by the deploy user and
   readable by `coffee-bot`. If it already lives there, update it in place.
   Install the unit (repeat both commands when the unit changes):

   ```sh
   cd /opt/coffee-bot
   sudo install -m 0644 deploy/coffee-bot.service /etc/systemd/system/
   sudo systemctl daemon-reload
   ```

   With `sudo visudo -f /etc/sudoers.d/coffee-bot-deploy`, grant the SSH deploy
   login this rule, replacing `DEPLOY_USER`:

   ```sudoers
   DEPLOY_USER ALL=(root) NOPASSWD: /usr/bin/systemctl restart coffee-bot.service
   ```

5. Start the bot, check the public route, and enable it at boot:

   ```sh
   ./scripts/deploy.sh
   curl -fsS https://coffee.princint.ai/healthz
   sudo systemctl enable coffee-bot.service
   ```

   Run `/coffee` in Slack to verify Socket Mode. Set `VPS_PATH=/opt/coffee-bot`
   in the GitHub `production` environment. The checkout path in the SSH key's
   forced command (`/usr/local/bin/coffee-deploy-gate`) must match `VPS_PATH`
   before you resume deploys. Keep the existing
   `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`, and `VPS_KNOWN_HOSTS`.

**Cutover rollback.** Stop the new service with `sudo systemctl disable --now coffee-bot`,
then run `docker start <saved-container-id>`. If the bot accepted changes after
cutover, copy a current SQLite backup back to the old volume before restarting
the container. Keep Docker while Breakout Scheduler uses it.

## Operations

- **Logs.** `sudo journalctl -u coffee-bot -n 100`.
- **Backups.** The service backs up SQLite before each start and daily at 03:17
  SAST. It retains 14 copies per label in `/var/lib/coffee-bot/backups/`.
  To restore, stop the service, move `coffee.db` and any `-wal` and `-shm`
  sidecars aside, install the backup as `coffee.db` owned by `coffee-bot:coffee-bot`
  with mode 0600, then start the service.
- **Roster import.** Give the service user read access to the CSV, then run:

  ```sh
  sudo systemd-run --wait --pipe --collect --uid=coffee-bot \
    --working-directory=/opt/coffee-bot -p EnvironmentFile=/etc/coffee-bot.env \
    /opt/coffee-bot/.venv/bin/python -m coffee.roster /path/to/roster.csv
  ```

For a fresh VPS, point the DNS A record at the host, add this Caddy block, and
reload Caddy. Availability links contain login tokens, so discard access logs.

```caddyfile
coffee.princint.ai {
    reverse_proxy 127.0.0.1:8001
    log {
        output discard
    }
}
```
