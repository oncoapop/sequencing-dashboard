"""
atlas_dashboard.py

Generates a local "airport terminal"-style HTML dashboard tracking samples
through the GSC sequencing pipeline (Received -> Sample QC -> Library
Construction -> Library -> Sequencing -> Data Review -> Dissemination),
for the projects listed in PROJECTS_TO_TRACK below.

Writes dashboard.html next to this script -- open it locally in a browser.
Re-run this script (e.g. via cron) to refresh it with current data.

This does NOT publish anywhere -- it's a local file only, since sample data
here can include patient-linked identifiers. The dashboard itself only
displays pool/tube-level IDs (e.g. "SEQ1320_AT35655"), not patient IDs.

Requires:
    pip install requests python-dotenv

Credentials come from secrets/atlas.env, next to wherever this repo is
cloned (see atlas_sample_lookup.py for details) -- copy
secrets/atlas.env.example to secrets/atlas.env and fill in real values, or
set ATLAS_SECRETS_PATH to point somewhere else entirely.
"""

import json
import os
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ATLAS_SECRETS_PATH = REPO_ROOT / "secrets" / "atlas.env"
ATLAS_SECRETS_PATH = Path(os.environ.get("ATLAS_SECRETS_PATH", str(DEFAULT_ATLAS_SECRETS_PATH))).expanduser()

load_dotenv()
if ATLAS_SECRETS_PATH.exists():
    load_dotenv(ATLAS_SECRETS_PATH)
else:
    print(f"WARNING: secrets file not found at {ATLAS_SECRETS_PATH} -- copy "
          f"secrets/atlas.env.example to secrets/atlas.env and fill in real "
          f"values, or set ATLAS_SECRETS_PATH. Relying on whatever is "
          f"already in the environment for now.", file=sys.stderr)

BASE_URL = os.environ["ATLAS_API_BASE"]
API_VERSION = os.environ.get("ATLAS_API_VERSION", "2")
LABGROUP = os.environ.get("ATLAS_LABGROUP", "1")
ATLAS_USERNAME = os.environ["ATLAS_USERNAME"]
ATLAS_PASSWORD = os.environ["ATLAS_PASSWORD"]

OUTPUT_PATH = Path(__file__).parent / "dashboard.html"
SNAPSHOT_PATH = Path(__file__).parent / ".dashboard_snapshot.json"
POST_SLACK_SCRIPT = Path(__file__).parent / "post_slack.sh"

# Add more project names here to track them too (see MEMORY.md / ask Damian
# for the full project list from the Atlas Submission Tracker filter panel).
PROJECTS_TO_TRACK = ["Collab-Osteosarcoma", "Structural Variation"]

# The 3 real sequencing-request "SEQUENCING_TYPE" tables confirmed to exist
# (matches the "Type" column values seen in Atlas's own Submission Tracker
# page: illumina, dlpsequencing, wholegenomesequencinglongread). Other names
# tried (wholegenomesequencing, exomesequencing, etc.) silently alias to
# "illumina" rather than 404ing, so don't add those -- they'd just re-fetch
# the same data redundantly.
SEQUENCING_TYPE_MODULES = ["illumina", "dlpsequencing", "wholegenomesequencinglongread"]

# Pipeline stages in process order, as (JSON status field, JSON date field, display label).
STAGES = [
    ("samplesReceivedStatus", "samplesReceived", "Received"),
    ("sampleQcStatus", "sampleQc", "Sample QC"),
    ("libraryConstructionStatus", "libraryConstruction", "Lib. Construction"),
    ("libraryStatus", None, "Library"),
    ("sequencingStatus", "sequencing", "Sequencing"),
    ("dataReviewStatus", "dataReview", "Data Review"),
    ("disseminationStatus", "dissemination", "Dissemination"),
]

DONE_STATUSES = {"Complete", "Skipped"}

session = requests.Session()
session.headers.update({"User-Agent": "curl/8.7.1"})  # see atlas_sample_lookup.py


def build_url(*path_parts, trailing_slash=True):
    base = BASE_URL.rstrip("/")
    version = str(API_VERSION).strip("/")
    prefix = base if base.split("/")[-1] == version else f"{base}/{version}"
    path = "/".join(str(p).strip("/") for p in path_parts if p not in (None, ""))
    if not path:
        return f"{prefix}/"
    return f"{prefix}/{path}/" if trailing_slash else f"{prefix}/{path}"


def login():
    resp = session.post(
        build_url("auth", "login"),
        json={"username": ATLAS_USERNAME, "password": ATLAS_PASSWORD},
        timeout=15,
    )
    resp.raise_for_status()
    return resp.json()["access"]


def fetch_sequencing_requests(access_token, module):
    url = build_url(LABGROUP, "sequencingrequests", module, trailing_slash=False)
    resp = session.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
    resp.raise_for_status()
    return resp.json().get("data", [])


def fetch_gsclims_status(access_token, seq_uid):
    url = build_url(LABGROUP, "gsclims", "status", seq_uid, trailing_slash=False)
    resp = session.get(url, headers={"Authorization": f"Bearer {access_token}"}, timeout=30)
    if resp.status_code != 200:
        return []
    return resp.json().get("data", [])


def parse_date(s):
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except ValueError:
        return None


def collect_rows(access_token):
    """
    Returns (active_rows, failed_rows, completed_rows, snapshot).
    snapshot is {pool_id: {"project", "seq_uid", "stages": {label: status}}}
    for EVERY sample seen (active, failed, or completed) -- used to diff
    against the previous run's snapshot and detect status changes.
    """
    active_rows = []
    failed_rows = []
    completed_rows = []
    snapshot = {}

    seen_seq_uids = set()

    for module in SEQUENCING_TYPE_MODULES:
        try:
            requests_list = fetch_sequencing_requests(access_token, module)
        except requests.RequestException as e:
            print(f"WARNING: failed to fetch sequencingrequests/{module}: {e}", file=sys.stderr)
            continue

        for req in requests_list:
            project = req.get("s_project")
            if project not in PROJECTS_TO_TRACK:
                continue
            seq_uid = req.get("s_sequencing_request_uid")
            if not seq_uid or seq_uid in seen_seq_uids:
                continue
            seen_seq_uids.add(seq_uid)

            submission_date = req.get("d_submission_date", "")

            tubes = fetch_gsclims_status(access_token, seq_uid)
            for tube in tubes:
                pool_id = tube.get("s_pool_id") or tube.get("sourceExternalIdentifier") or "?"
                dissem_status = tube.get("disseminationStatus", "")

                stage_data = {
                    label: (tube.get(status_field), tube.get(date_field) if date_field else None)
                    for status_field, date_field, label in STAGES
                }

                snapshot[pool_id] = {
                    "project": project,
                    "seq_uid": seq_uid,
                    "stages": {label: value[0] for label, value in stage_data.items()},
                }

                if dissem_status in DONE_STATUSES:
                    seq_date = parse_date(tube.get("sequencing"))
                    dissem_date = parse_date(tube.get("dissemination"))
                    received_date = parse_date(tube.get("samplesReceived"))
                    turnaround_seq_to_dissem = (dissem_date - seq_date).days if seq_date and dissem_date else None
                    turnaround_total = (dissem_date - received_date).days if received_date and dissem_date else None
                    completed_rows.append({
                        "project": project,
                        "seq_uid": seq_uid,
                        "pool_id": pool_id,
                        "submission_date": submission_date,
                        "received": tube.get("samplesReceived", ""),
                        "sequenced": tube.get("sequencing", ""),
                        "disseminated": tube.get("dissemination", ""),
                        "turnaround_seq_to_dissem": turnaround_seq_to_dissem,
                        "turnaround_total": turnaround_total,
                    })
                else:
                    current_stage = None
                    has_failed = False
                    for status_field, _date_field, label in STAGES:
                        status_val = tube.get(status_field)
                        if status_val == "Failed":
                            has_failed = True
                        if status_val not in DONE_STATUSES and current_stage is None:
                            current_stage = label

                    row = {
                        "project": project,
                        "seq_uid": seq_uid,
                        "pool_id": pool_id,
                        "submission_date": submission_date,
                        "current_stage": current_stage or "?",
                        "stages": stage_data,
                    }
                    if has_failed:
                        failed_rows.append(row)
                    else:
                        active_rows.append(row)

    active_rows.sort(key=lambda r: (r["project"], r["seq_uid"], r["pool_id"]))
    failed_rows.sort(key=lambda r: (r["project"], r["seq_uid"], r["pool_id"]))
    completed_rows.sort(key=lambda r: (r["disseminated"] or ""), reverse=True)
    return active_rows, failed_rows, completed_rows, snapshot


STATUS_COLORS = {
    "Complete": "#2ecc71",
    "Skipped": "#7f8c8d",
    "N/A": "#4a4a4a",
    "In Production": "#3498db",
    "Pending": "#f1c40f",
    "Failed": "#e74c3c",
    "": "#4a4a4a",
    None: "#4a4a4a",
}


def status_badge(status):
    color = STATUS_COLORS.get(status, "#e67e22")
    label = status if status else "—"
    return f'<span class="badge" style="background:{color}">{label}</span>'


def render_stage_rows(rows, stage_labels):
    html = []
    for r in rows:
        cells = "".join(f"<td>{status_badge(r['stages'][label][0])}</td>" for label in stage_labels)
        blocking_status = r["stages"].get(r["current_stage"], (None, None))[0]
        stage_class = "current-stage-failed" if blocking_status == "Failed" else "current-stage"
        html.append(f"""
        <tr>
          <td class="mono">{r['project']}</td>
          <td class="mono">{r['seq_uid']}</td>
          <td class="mono">{r['pool_id']}</td>
          <td class="mono">{r['submission_date']}</td>
          <td class="{stage_class}">{r['current_stage']}</td>
          {cells}
        </tr>""")
    return html


def render_html(active_rows, failed_rows, completed_rows, generated_at):
    stage_labels = [label for _, _, label in STAGES]

    active_html = render_stage_rows(active_rows, stage_labels)
    failed_html = render_stage_rows(failed_rows, stage_labels)

    completed_html = []
    for r in completed_rows:
        ttd = r["turnaround_seq_to_dissem"]
        tot = r["turnaround_total"]
        completed_html.append(f"""
        <tr>
          <td class="mono">{r['project']}</td>
          <td class="mono">{r['seq_uid']}</td>
          <td class="mono">{r['pool_id']}</td>
          <td class="mono">{r['received']}</td>
          <td class="mono">{r['sequenced']}</td>
          <td class="mono">{r['disseminated']}</td>
          <td class="mono num">{ttd if ttd is not None else '—'}</td>
          <td class="mono num">{tot if tot is not None else '—'}</td>
        </tr>""")

    active_count = len(active_rows)
    failed_count = len(failed_rows)
    completed_count = len(completed_rows)
    valid_ttd = [r["turnaround_seq_to_dissem"] for r in completed_rows if r["turnaround_seq_to_dissem"] is not None]
    avg_ttd = round(sum(valid_ttd) / len(valid_ttd), 1) if valid_ttd else None

    stage_header_cells = "".join(f"<th>{label}</th>" for label in stage_labels)

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Atlas Sequencing Tracker</title>
<style>
  :root {{
    --bg: #0a0e14;
    --panel: #10151f;
    --amber: #ffb000;
    --green: #2ecc71;
    --text-dim: #6b7684;
    --border: #232b38;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    background: var(--bg);
    color: var(--amber);
    font-family: 'Courier New', Courier, monospace;
    margin: 0;
    padding: 32px;
  }}
  h1 {{
    letter-spacing: 4px;
    font-size: 28px;
    margin: 0 0 4px 0;
    text-shadow: 0 0 8px rgba(255,176,0,0.5);
  }}
  .subtitle {{
    color: var(--text-dim);
    font-size: 13px;
    margin-bottom: 24px;
    letter-spacing: 1px;
  }}
  .stats {{
    display: flex;
    gap: 24px;
    margin-bottom: 28px;
  }}
  .stat-box {{
    background: var(--panel);
    border: 1px solid var(--border);
    padding: 12px 20px;
    min-width: 140px;
  }}
  .stat-box .value {{
    font-size: 26px;
    color: var(--green);
    text-shadow: 0 0 6px rgba(46,204,113,0.5);
  }}
  .stat-box-failed .value {{
    color: #e74c3c;
    text-shadow: 0 0 6px rgba(231,76,60,0.5);
  }}
  .stat-box .label {{
    font-size: 11px;
    color: var(--text-dim);
    letter-spacing: 1px;
    text-transform: uppercase;
  }}
  section {{
    margin-bottom: 40px;
  }}
  section h2 {{
    font-size: 16px;
    letter-spacing: 3px;
    border-bottom: 2px solid var(--border);
    padding-bottom: 8px;
    color: var(--amber);
  }}
  section h2.h2-failed {{
    color: #e74c3c;
    border-bottom-color: #4a2020;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }}
  th {{
    text-align: left;
    color: var(--text-dim);
    font-weight: normal;
    font-size: 11px;
    letter-spacing: 1px;
    text-transform: uppercase;
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }}
  td {{
    padding: 8px 10px;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }}
  tr:hover td {{
    background: rgba(255,176,0,0.05);
  }}
  .mono {{ color: #d8dee9; }}
  .num {{ text-align: right; color: var(--green); }}
  .current-stage {{
    color: var(--bg);
    background: var(--amber);
    font-weight: bold;
    padding: 3px 8px;
    border-radius: 3px;
    font-size: 12px;
  }}
  .current-stage-failed {{
    color: #fff;
    background: #e74c3c;
    font-weight: bold;
    padding: 3px 8px;
    border-radius: 3px;
    font-size: 12px;
  }}
  .badge {{
    display: inline-block;
    color: #0a0e14;
    font-weight: bold;
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 3px;
    min-width: 60px;
    text-align: center;
  }}
  .empty {{
    color: var(--text-dim);
    padding: 20px 10px;
    font-style: italic;
  }}
</style>
</head>
<body>
  <h1>ATLAS SEQUENCING TRACKER</h1>
  <div class="subtitle">Generated {generated_at} &middot; Projects: {', '.join(PROJECTS_TO_TRACK)}</div>

  <div class="stats">
    <div class="stat-box"><div class="value">{active_count}</div><div class="label">In Progress</div></div>
    <div class="stat-box stat-box-failed"><div class="value">{failed_count}</div><div class="label">Failed</div></div>
    <div class="stat-box"><div class="value">{completed_count}</div><div class="label">Completed</div></div>
    <div class="stat-box"><div class="value">{avg_ttd if avg_ttd is not None else '—'}</div><div class="label">Avg Days Seq&rarr;Dissem</div></div>
  </div>

  <section>
    <h2>IN PROGRESS</h2>
    <table>
      <thead>
        <tr>
          <th>Project</th><th>Submission</th><th>Sample</th><th>Submitted</th><th>Current Stage</th>
          {stage_header_cells}
        </tr>
      </thead>
      <tbody>
        {"".join(active_html) if active_html else '<tr><td colspan="12" class="empty">No in-progress samples for tracked projects.</td></tr>'}
      </tbody>
    </table>
  </section>

  <section>
    <h2 class="h2-failed">FAILED</h2>
    <table>
      <thead>
        <tr>
          <th>Project</th><th>Submission</th><th>Sample</th><th>Submitted</th><th>Current Stage</th>
          {stage_header_cells}
        </tr>
      </thead>
      <tbody>
        {"".join(failed_html) if failed_html else '<tr><td colspan="12" class="empty">No failed samples for tracked projects.</td></tr>'}
      </tbody>
    </table>
  </section>

  <section>
    <h2>COMPLETED &mdash; HISTORY</h2>
    <table>
      <thead>
        <tr>
          <th>Project</th><th>Submission</th><th>Sample</th><th>Received</th><th>Sequenced</th><th>Disseminated</th>
          <th>Days (Seq&rarr;Dissem)</th><th>Days (Received&rarr;Dissem)</th>
        </tr>
      </thead>
      <tbody>
        {"".join(completed_html) if completed_html else '<tr><td colspan="8" class="empty">No completed samples for tracked projects.</td></tr>'}
      </tbody>
    </table>
  </section>
</body>
</html>
"""


def load_snapshot():
    if not SNAPSHOT_PATH.exists():
        return {}
    try:
        return json.loads(SNAPSHOT_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def save_snapshot(snapshot):
    SNAPSHOT_PATH.write_text(json.dumps(snapshot, indent=2, sort_keys=True))


def diff_snapshots(old_snapshot, new_snapshot):
    """
    Returns a list of human-readable change lines: one per (sample, stage)
    whose status differs from the previous snapshot. Samples not present in
    old_snapshot (i.e. seen for the first time -- including on the very
    first-ever run) are treated as a new baseline, not a change, so we don't
    spam Slack with every sample the first time this runs.
    """
    changes = []
    for pool_id, cur in new_snapshot.items():
        old = old_snapshot.get(pool_id)
        if old is None:
            continue
        old_stages = old.get("stages", {})
        for label, new_val in cur["stages"].items():
            old_val = old_stages.get(label)
            if new_val != old_val:
                changes.append(
                    f"[{cur['project']}] {cur['seq_uid']} / {pool_id}: "
                    f"{label} changed \"{old_val or '—'}\" -> \"{new_val or '—'}\""
                )
    return changes


def post_to_slack(message):
    if not POST_SLACK_SCRIPT.exists():
        print(f"WARNING: {POST_SLACK_SCRIPT} not found -- skipping Slack post.", file=sys.stderr)
        return
    try:
        subprocess.run([str(POST_SLACK_SCRIPT)], input=message, text=True, check=True)
    except subprocess.CalledProcessError as e:
        print(f"WARNING: post_slack.sh failed: {e}", file=sys.stderr)


def main():
    access_token = login()
    active_rows, failed_rows, completed_rows, snapshot = collect_rows(access_token)
    generated_at = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    html = render_html(active_rows, failed_rows, completed_rows, generated_at)
    OUTPUT_PATH.write_text(html)
    print(f"Wrote {OUTPUT_PATH}")
    print(f"In progress: {len(active_rows)}, Failed: {len(failed_rows)}, Completed: {len(completed_rows)}")

    old_snapshot = load_snapshot()
    changes = diff_snapshots(old_snapshot, snapshot)
    save_snapshot(snapshot)

    if changes:
        print(f"{len(changes)} status change(s) since last run:")
        for line in changes:
            print(f"  {line}")
        message = "*Atlas sequencing status updates:*\n" + "\n".join(f"- {line}" for line in changes)
        post_to_slack(message)
    else:
        print("No status changes since last run -- nothing posted to Slack.")


if __name__ == "__main__":
    sys.exit(main())
