# Coffee Bot

Pairs people sharing the PIBBSS Winter Fellowship workspace for 30-min coffees at the Cape
Town office. All times SAST.

## People

- About 25 fellows, 6 RMs, and others who spend time in the office, loaded from a gitignored CSV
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
  Directly below the booked time, a text link labeled **Add to my Google Calendar**
  opens a prefilled 30-minute event for that slot with no guests.
  The title includes both participants’ names, e.g. **Coffee: Aisha & Ben**.
  The event description links back to the pair’s coffee DM. Leave the location blank.
  Each participant can save their own copy independently.
  When a coffee moves, the link in the match DM uses the new time. The
  reschedule message reminds anyone who saved a copy to move it. When a
  coffee is cancelled, the bot removes the link and the cancellation message
  reminds participants to delete any saved copy.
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

One systemd service runs Slack Bolt in Socket Mode, FastAPI, and APScheduler.
SQLite lives in /var/lib/coffee-bot. See the [deployment guide](deploy.md).

## Launch

1. Test in a private Slack workspace.
2. Install in PIBBSS and announce by Wed Dec 9.
3. First run Fri Dec 11 (for the week of Dec 14).
