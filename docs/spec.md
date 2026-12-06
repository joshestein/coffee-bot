# Coffee Bot

Pairs PIBBSS Winter Fellowship fellows and RMs for 30-min coffees at the Cape
Town office. All times SAST.

## People

- About 25 fellows and 6 RMs, loaded from a gitignored CSV
  (`name,email,role,rm_email`). Slack IDs are looked up by email.
- People join from a **Join coffee** button in one channel announcement.
- Admins (`ADMIN_SLACK_IDS`) see the Friday preview and all availability.

## Settings (per person)

- **Availability:** a weekly grid of 30-min slots, Mon–Fri 09:00–18:00, plus
  away dates.
  - Set on a web page (`coffee.princint.ai`).
  - It's reached by a link the bot DMs, signed with a 24h expiry. The link is
    the login.
- **Frequency:** 2/week, weekly, every 2 weeks, or monthly. Pausing preserves the selected frequency.
  - Weeks are counted in pairing weeks, so skipped weeks don't count.

Edits apply to future rounds. After saving, the page lists any booked coffees outside
the new availability. Participants can reschedule or cancel those in the coffee DM.

## Weekly run

- Pairing weeks: Dec 14, then Jan 4 – Feb 8. The break weeks (Dec 21,
  Dec 28) are skipped.
- Each run books the following week:
  - **Fri 10:00:** admins get a preview with Send / Re-roll.
  - An admin sends the reviewed round with **Send now** or `/coffee admin send`. If the preview DM is missing, `/coffee admin preview` shows the saved proposal.

Hard rules:
- nobody gets more coffees than they're due
- at most 1 coffee per person per day
- both people are free in the booked slot
- RMs are never paired with their own fellows

Preferences, strictly in this order (each one only breaks ties in the ones
above it):
1. Most coffees booked.
2. People who missed out recently: score `priority²` per coffee they get.
3. Pairs who haven't met. Fewest repeats first, then the repeats that met
   longest ago.
4. Fewest RM↔RM pairs.
5. Random tie-break (varies per seed).

Matching uses CP-SAT over (pair, day). The exact slot within the day is picked
afterwards. Re-roll uses a new seed and treats the last proposal's pairs as
repeats.

## Messages

- **Each match:** a group DM with the pair and the bot. It shows the slot,
  with **Reschedule** (next 3 slots both are free), **Can't do this week**
  (cancels, nobody loses their turn) and **Update availability** buttons. A
  reminder goes in the same chat 15 min before.
- **Individual DMs:** only for login links, "no match this week" and the admin
  preview.
- **Nudges, only when needed:**
  - unmatched 2 weeks in a row
  - settings untouched for 3+ weeks
  - once before Jan 4: "back from the break?"

## Commands

`/coffee` (link + Home tab), `/coffee pause|resume`,
`/coffee admin preview|send|reroll|add|skip`.

## Deploy

- One Python container running:
  - Slack Bolt (Socket Mode)
  - FastAPI for the grid page
  - APScheduler for the Friday jobs and reminders
  - SQLite in a volume
- It runs with Docker Compose on `127.0.0.1:8001`. CI tests, then deploys over
  SSH.
- Caddy runs natively on the VPS, configured in `/etc/caddy/Caddyfile`:

  ```
  coffee.princint.ai { reverse_proxy 127.0.0.1:8001 }
  ```

- Moving breakout-scheduler onto that Caddy:
  - drop its `caddy` compose profile
  - set its `TRUSTED_PROXIES=172.30.0.1`

## Launch

1. Test in a private Slack workspace.
2. Install in PIBBSS and announce by Wed Dec 9.
3. First run Fri Dec 11 (for the week of Dec 14).
