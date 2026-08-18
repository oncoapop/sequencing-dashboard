# Sequencing Dashboard

Polls the Atlas API (`atlas.molonc.ca`) for GSC sequencing pipeline status and
generates a local "airport terminal"-style HTML dashboard: samples move
through **Received → Sample QC → Library Construction → Library →
Sequencing → Data Review → Dissemination**, shown in three sections
(**In Progress**, **Failed**, **Completed**) with turnaround times for
completed samples. Detects status changes between runs and posts only the
changed lines to Slack (never the whole board).

## Setup

1. Clone this repo anywhere on your machine.
2. Install dependencies:
   ```
   pip install requests python-dotenv
   ```
3. Copy the secret templates and fill in real values:
   ```
   cp secrets/atlas.env.example secrets/atlas.env
   cp secrets/slack.env.example secrets/slack.env
   ```
   These files are gitignored — your real credentials never get committed or
   pushed. Fill in:
   - `secrets/atlas.env`: `ATLAS_API_BASE`, `ATLAS_USERNAME`, `ATLAS_PASSWORD`
     (ask your Atlas developer for the base URL if unsure), and optionally
     `ATLAS_LABGROUP` if `1` isn't your real labgroup ID.
   - `secrets/slack.env`: `SLACK_WEBHOOK_URL` — create one at
     [api.slack.com/apps](https://api.slack.com/apps) → your app → Incoming
     Webhooks → Activate → Add New Webhook to Workspace → pick a channel →
     copy the URL.

   If you'd rather keep your real secrets outside this repo entirely (e.g. in
   a private, non-git-tracked folder), set the `ATLAS_SECRETS_PATH` and
   `SLACK_SECRETS_PATH` environment variables to point there instead — every
   script here checks those env vars first before falling back to
   `secrets/atlas.env` / `secrets/slack.env` next to the repo.

4. Edit `scripts/atlas_dashboard.py`'s `PROJECTS_TO_TRACK` list near the top
   to the Atlas project name(s) you want tracked (must match the project
   names exactly as they appear in Atlas's Submission Tracker filter panel).

5. Generate the dashboard once to confirm it works:
   ```
   python3 scripts/atlas_dashboard.py
   ```
   Then open `scripts/dashboard.html` in a browser. First run just
   establishes a baseline (no Slack post, even if this is the very first
   time samples are seen) — subsequent runs only post to Slack when a
   sample's stage status actually changes.

## Scheduling it (cron)

`scripts/run_dashboard_cron.sh` is the entry point for cron/launchd: it
regenerates the dashboard and, if `DASHBOARD_SCP_DEST` is set (see below),
uploads it via `scp`.

```
crontab -e
```
Add a line like (daily at 9am, weekdays):
```
0 9 * * 1-5 /absolute/path/to/sequencing-dashboard/scripts/run_dashboard_cron.sh >> /tmp/dashboard_cron.log 2>&1
```

**Two gotchas cron setups commonly hit:**

- **cron's PATH is minimal** and may not include your `python3` (common with
  conda/pyenv installs) — it'll silently fall back to a system Python
  missing `requests`/`dotenv`. If `python3 -c "import requests"` fails when
  run via `env -i PATH=/usr/bin:/bin your-shell`, set `PYTHON3_BIN` in
  `secrets/atlas.env` to your python3's absolute path (find it with
  `which python3`).
- **macOS TCC/Full Disk Access** can block cron from executing scripts under
  `~/Documents` (and some other protected folders) with a silent
  `Operation not permitted` error, even though the same script runs fine
  interactively. If that happens, move this repo (and your secrets, if kept
  separately) somewhere outside `~/Documents`, e.g. `~/scripts/`.

If you want your real secrets outside this repo (see step 3), set
`ATLAS_SECRETS_PATH`/`SLACK_SECRETS_PATH` as environment variables at the top
of your crontab so the whole chain (bash → Python → post_slack.sh) picks
them up consistently:
```
ATLAS_SECRETS_PATH=/absolute/path/to/your/atlas.env
SLACK_SECRETS_PATH=/absolute/path/to/your/slack.env
0 9 * * 1-5 /absolute/path/to/sequencing-dashboard/scripts/run_dashboard_cron.sh >> /tmp/dashboard_cron.log 2>&1
```

## Uploading the dashboard somewhere viewable

Set `DASHBOARD_SCP_DEST` in `secrets/atlas.env` to an `scp` destination, e.g.
`user@host:/var/www/dashboard/`. Leave it unset to just regenerate
`dashboard.html` locally and skip uploading.

**If you upload it anywhere web-served, put it behind authentication** (e.g.
nginx `auth_basic`) — the dashboard contains real sample/tube identifiers
tied to patient-derived research samples, not just anonymous test data.

## How the Slack change-detection works

Each run compares the freshly-fetched status of every sample against
`scripts/.dashboard_snapshot.json` (gitignored, holds each sample's last-seen
per-stage status). Only samples whose status differs from that snapshot get
reported — the message posted to Slack lists just those changed lines, not
the whole board. The snapshot is overwritten with the latest state after
every run, so each run only diffs against the *previous* run, not full
history. A sample seen for the first time (no prior snapshot entry —
including the very first run ever) is treated as a new baseline, not a
change, so you won't get flooded with "changes" the first time this runs.

## Files

| File | Purpose |
|---|---|
| `scripts/atlas_dashboard.py` | Main script: fetches data, generates `dashboard.html`, diffs against the snapshot, posts changes to Slack |
| `scripts/atlas_sample_lookup.py` | Earlier exploratory script for looking up individual samples by identifier — mostly superseded by `atlas_dashboard.py` |
| `scripts/post_slack.sh` | Posts a plain-text message to a Slack Incoming Webhook |
| `scripts/run_dashboard_cron.sh` | Entry point for cron/launchd — regenerates the dashboard and optionally uploads it |
| `scripts/update_dashboard.sh` | Duplicate of `run_dashboard_cron.sh` (uploads as `index.html` instead) — candidate for removal |
| `secrets/*.env.example` | Templates showing which variables each secrets file needs — copy to `*.env` and fill in real values |
| `postman/` | Sanitized Postman collection for the Atlas API, for manual exploration |

## Sensitivity note

Data pulled from Atlas includes pool/tube-level sample identifiers (e.g.
`SEQ1320_AT35655`) tied to real patient-derived research samples. The
dashboard does not display patient IDs directly, but treat the generated
`dashboard.html` and `.dashboard_snapshot.json` as sensitive — both are
gitignored and should stay that way.
