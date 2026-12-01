# Coffee Bot: spec

A Slack bot that pairs PIBBSS 2026–27 Winter Fellowship fellows and RMs for
30-minute in-person coffees at the Cape Town office (50 Kloof St).

## Participants

- Roster: about 25 fellows and 6 RMs, each marked `fellow` or `rm`. RMs have a
  list of the fellows they manage.
- The roster contains real names, so it is not committed. An admin loads it from
  a gitignored CSV (`name,email,role,rm_email`), and Slack IDs are looked up by
  email (`users.lookupByEmail`). Admins can add people later with a command.
- Joining is opt-in. One announcement in a fellowship channel has a **Join
  coffee** button, and only people on the roster can join.
- Admins are listed in `ADMIN_SLACK_IDS` (initially just Josh). They get the
  Friday preview, can edit the roster and RM→fellow mapping, can trigger runs,
  and can see everyone's availability.

## Availability

- One weekly pattern of 30-min slots, Mon–Fri 09:00–18:00 SAST (18 slots/day,
  90 total), plus a list of **away dates**.
- Set on a web page with a drag-to-select grid at `https://coffee.princint.ai`.
- **Auth:** `/coffee` or the Home tab's "Set availability" button DMs a personal
  link `…/a/<token>`. The token is signed (itsdangerous) and holds the Slack
  user ID with a 24h expiry. Possessing the link is the proof of identity, like
  a magic login link, so there's no Slack OAuth.
- After a save, the bot refreshes the user's Home tab with a summary
  ("14 slots, away 24 Dec–2 Jan"). No DM.
- **Late edits** only affect future rounds. If a change clashes with an existing
  booking (a removed slot or a new away date), the page lists the clashes and
  asks "Cancel Thu coffee with Anna?". If confirmed, the cancellation is posted
  in the pair's group DM and neither person loses their turn.

## Frequency

Each person picks one: `2 per week`, `every week`, `every 2 weeks`,
`once a month` (every 4 weeks), or `paused`. They can change it anytime.

Whether someone is due each week: `2/week` → 2 coffees, `weekly` → 1,
`biweekly` → 1 if at least 2 weeks have passed since their last booked coffee,
`monthly` → 1 if at least 4. Cancelled coffees don't count as their last one.

## Calendar

- Pairing weeks (the Monday each starts): Dec 7, Dec 14, then Jan 4 through
  Feb 8. Dec 21 and Dec 28 are skipped for the holiday break. Skip weeks live in
  config, and admins can add more.
- The run happens on the **Friday before** each pairing week:
  - **Fri 10:00 SAST:** admins get a DM preview of the pairs and slots, with
    **Send now / Re-roll / Hold** buttons.
  - **Fri 12:00 SAST:** if nobody acted, the pairs are sent.
- Slots are booked Mon–Fri of the following week, skipping each person's away
  dates.

## Matching rules

Hard constraints:
- Each person gets ≤ the number of coffees they're due that week.
- ≤ 1 coffee per person per day.
- Both people must be free in the booked slot (weekly pattern minus away
  dates), and no one is double-booked.
- An RM is never paired with a fellow they manage.

Soft (objective, highest first):
1. Match as many people as possible, weighted by **priority**. Priority goes up
   for each week someone was due but unmatched.
2. **Newness:** pairs who've never met score high. Repeats are allowed only as a
   last resort and score by how long ago they last met.
3. **RM↔RM penalty:** RMs already know each other.

Solver: an OR-Tools CP-SAT model choosing pairs and slots together, with booleans
only for pairs that share free slots. About 40 people solves in under a second.
Re-roll re-solves with a different random seed and small random weight noise.

## Delivery

- **Matches:** a **3-way group DM** (both people + the bot, via
  `conversations.open` with both user IDs, which Slack reuses for repeat
  pairs). It contains:
  - "☕ @A × @B — **Thu 10 Dec, 10:30–11:00**" and a suggestion to meet in
    the office kitchen or at a nearby café
  - **Reschedule** button: shows the next 3 slots both are free that week;
    either person picks one
  - **Can't do this week** button: cancels without losing either person's
    turn
  - **Update availability** button
- **Reminder** 15 min before, in the same group DM.
- **Individual DMs** only for: login links, "No match this week, you'll get
  first pick next week", and the admin preview.
- **Nudges** only when there's a reason:
  - someone was unmatched 2 weeks in a row
  - someone hasn't touched their settings in 3+ weeks
  - one message to everyone before the Jan 4 round: "Back from the break?
    Check your availability"

No routine weekly reminder.

## Commands

- `/coffee`: opens the Home tab and DMs an availability link.
- `/coffee pause` / `/coffee resume`
- `/coffee admin preview|send|reroll|hold|roster|add <email> <role> [rm_email]|skip <YYYY-MM-DD>`

## Architecture

- A single Python 3.12 container running:
  - Slack Bolt in **Socket Mode** (outbound only)
  - FastAPI (uvicorn) for the grid page and its JSON API
  - APScheduler for the Friday jobs and reminders
  - SQLite in a Docker volume, with nightly `VACUUM INTO` backups
- The grid page is vanilla HTML/JS with no build step.
- Deploy: Docker Compose, binding `127.0.0.1:8001`. CI runs tests, then
  deploys over SSH (`scripts/deploy.sh`) with a pre-deploy DB backup, the same
  pattern as breakout-scheduler.
- **Proxy:** Caddy installed natively on the VPS (apt, systemd), with a
  hand-edited `/etc/caddy/Caddyfile`:

  ```
  breakout.princint.ai { reverse_proxy 127.0.0.1:8000 }
  coffee.princint.ai   { reverse_proxy 127.0.0.1:8001 }
  ```

  Migrating breakout to it: remove `caddy` from breakout's `COMPOSE_PROFILES`,
  stop its Caddy container, and set breakout's `TRUSTED_PROXIES` to the Docker
  bridge gateway (`172.30.0.1`).
- DNS: an A record for `coffee.princint.ai` pointing at the VPS.

## Launch

1. Build and test end to end in a throwaway Slack workspace with fake users. Use
   `/coffee admin preview` plus a `NOW=` time override to simulate runs.
2. Install in PIBBSS on Wed Dec 2 (evening).
3. Announce Thu Dec 3 at 09:00.
4. First run Fri Dec 4: preview at 10:00, sent at 12:00.
