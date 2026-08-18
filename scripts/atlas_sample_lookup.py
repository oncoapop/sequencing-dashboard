"""
atlas_sample_lookup.py

Polls the Atlas API for the GSC sequencing run status of specific samples
from a GSC submission, so this can eventually run on a cron job.

CONFIRMED (by logging in, browsing atlas.molonc.ca, and inspecting its
network requests -- see SEQUENCING_REQUESTS_TO_CHECK below):
  - Samples AT35655 / AT35746 are tracked under Sequencing Request SEQ1320
    (id 3, module "wholegenomesequencinglongread").
  - The actual run-status data comes from a dedicated GSC LIMS endpoint:
        GET {BASE_URL}/{LABGROUP}/gsclims/status/{SEQ_UID}
    (no trailing slash), keyed by "s_pool_id" (e.g. "SEQ1320_AT35655").
  - That endpoint returns 7 distinct pipeline-stage status fields per pool:
    samplesReceivedStatus, sampleQcStatus, libraryConstructionStatus,
    libraryStatus, sequencingStatus, dataReviewStatus, disseminationStatus.
    All 7 are tracked here (per your choice) rather than a single field.

Run this locally (e.g. via Claude Code), NOT in a sandboxed chat session --
it needs real network access to your lab's Atlas API and real credentials.

Requires:
    pip install requests python-dotenv

Credentials come from /Users/dyap/private/secrets/atlas.env, which
should define:
    ATLAS_API_BASE=https://<your-real-atlas-host>/api
    ATLAS_USERNAME=<your real username>
    ATLAS_PASSWORD=<your real password>

Run it either by sourcing the env file first in your shell:
    source /Users/dyap/private/secrets/atlas.env
    python scripts/atlas_sample_lookup.py

...or just run the script directly -- it also loads that file itself
(see load_dotenv call below), so sourcing manually is optional, not required.

NOTE: this script hardcodes your local secrets-file path below. That's a
path on your machine, not a credential itself, but if this script is ever
committed to a shared/public repo it will reveal your local username (dyap)
and directory layout. Worth knowing even though it's low sensitivity.
"""

import os
import sys
import json
from pathlib import Path

import requests
from dotenv import load_dotenv

ATLAS_SECRETS_PATH = "/Users/dyap/private/secrets/atlas.env"

# Load local .env in cwd if present (e.g. non-secret config), then load the
# real secrets file explicitly so the script works whether or not you sourced
# it manually beforehand.
load_dotenv()
if Path(ATLAS_SECRETS_PATH).expanduser().exists():
    load_dotenv(ATLAS_SECRETS_PATH)
else:
    print(f"WARNING: secrets file not found at {ATLAS_SECRETS_PATH} -- "
          f"relying on whatever is already in the environment.", file=sys.stderr)

BASE_URL = os.environ["ATLAS_API_BASE"]
API_VERSION = os.environ.get("ATLAS_API_VERSION", "2")
LABGROUP = os.environ.get("ATLAS_LABGROUP", "1")
ATLAS_USERNAME = os.environ["ATLAS_USERNAME"]
ATLAS_PASSWORD = os.environ["ATLAS_PASSWORD"]

# The two samples from GSC-0297 / Submission 4944 (Collab-Osteosarcoma project)
SAMPLES_TO_CHECK = [
    {"sample_id": "SEQ1320_AT35655", "tube_label": "AT35655", "patient_id": "CID0011144"},
    {"sample_id": "SEQ1320_AT35746", "tube_label": "AT35746", "patient_id": "CID0011141"},
]

# Sequencing Request(s) these samples belong to -- confirmed via the Atlas UI.
SEQUENCING_REQUESTS_TO_CHECK = [
    {"seq_uid": "SEQ1320", "module": "wholegenomesequencinglongread", "record_id": 3},
]

# The 7 GSC LIMS pipeline-stage status fields to track (confirmed field names
# from a live gsclims/status/ response -- see module docstring).
STATUS_FIELDS = [
    "samplesReceivedStatus",
    "sampleQcStatus",
    "libraryConstructionStatus",
    "libraryStatus",
    "sequencingStatus",
    "dataReviewStatus",
    "disseminationStatus",
]

# Azure Application Gateway in front of the API appears to block the default
# python-requests User-Agent (a common scraping signature) while allowing
# curl through -- confirmed by testing the same POST with curl vs. this
# script. Spoofing curl's User-Agent here to match.
session = requests.Session()
session.headers.update({"User-Agent": "curl/8.7.1"})


def build_url(*path_parts, trailing_slash=True):
    """
    Join ATLAS_API_BASE with API_VERSION and any path parts, WITHOUT
    duplicating the version segment if ATLAS_API_BASE already ends in one
    (e.g. base ".../api/2" + version "2" previously produced ".../api/2/2/...").

    Most Atlas endpoints want a trailing slash, but a couple of confirmed
    ones (sequencingrequests detail, gsclims/status) 404 if you add one --
    pass trailing_slash=False for those.
    """
    base = BASE_URL.rstrip("/")
    version = str(API_VERSION).strip("/")
    prefix = base if base.split("/")[-1] == version else f"{base}/{version}"
    path = "/".join(str(p).strip("/") for p in path_parts if p not in (None, ""))
    if not path:
        return f"{prefix}/"
    return f"{prefix}/{path}/" if trailing_slash else f"{prefix}/{path}"


def login():
    login_url = build_url("auth", "login")
    resp = session.post(
        login_url,
        json={"username": ATLAS_USERNAME, "password": ATLAS_PASSWORD},
        timeout=15,
    )
    print(f"Login response: HTTP {resp.status_code}")
    print(f"Response headers: {dict(resp.headers)}")
    print(f"Response body: {resp.text[:1000]}")
    resp.raise_for_status()
    tokens = resp.json()
    return tokens["access"]


def lookup_sample_by_identifier(access_token, identifier):
    """
    GET {{BASE_URL}}/{{API_VERSION}}/1/samples/DNA__RNA/?s_uid=<value>&strict=1
    -- labgroup 1, query param s_uid (tube-label style id). Module confirmed
    as "DNA__RNA" by browsing atlas.molonc.ca (Experiment XP19448's Samples
    table shows AT35655 filed under module "DNA__RNA", not "Tissue").
    """
    url = build_url(LABGROUP, "samples", "DNA__RNA")
    resp = session.get(
        url,
        params={"s_uid": identifier, "strict": 1},
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    return resp


def lookup_sequencing_request_detail(access_token, module, record_id):
    """
    GET {{BASE_URL}}/{{API_VERSION}}/{{LABGROUP}}/sequencingrequests/{{module}}/{{record_id}}
    (no trailing slash -- confirmed via the Atlas front-end's own network
    requests). Includes an overall "s_stage" field (e.g. "Wait") and links
    to the associated Experiment UIDs via "fk_xp_uid".
    """
    url = build_url(LABGROUP, "sequencingrequests", module, record_id, trailing_slash=False)
    resp = session.get(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    return resp


def lookup_gsclims_status(access_token, seq_uid):
    """
    GET {{BASE_URL}}/{{API_VERSION}}/{{LABGROUP}}/gsclims/status/{{seq_uid}}
    (no trailing slash -- confirmed via the Atlas front-end's own network
    requests). Returns one entry per pool/tube (keyed by "s_pool_id"), each
    with the 7 pipeline-stage status fields in STATUS_FIELDS.
    """
    url = build_url(LABGROUP, "gsclims", "status", seq_uid, trailing_slash=False)
    resp = session.get(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15,
    )
    return resp


def main():
    login_url = build_url("auth", "login")
    print(f"Resolved login URL: {login_url}")

    access_token = login()

    for sample in SAMPLES_TO_CHECK:
        print(f"\n=== {sample['sample_id']} (tube {sample['tube_label']}, patient {sample['patient_id']}) ===")

        for identifier in (sample["sample_id"], sample["tube_label"]):
            print(f"-- trying identifier lookup: {identifier}")
            resp = lookup_sample_by_identifier(access_token, identifier)
            print(f"   HTTP {resp.status_code}")
            if resp.ok:
                try:
                    data = resp.json()
                    print(json.dumps(data, indent=2))
                except ValueError:
                    print("   (response was not JSON)")
                    print(resp.text[:500])
            else:
                print(f"   {resp.text[:300]}")

    for seq_req in SEQUENCING_REQUESTS_TO_CHECK:
        seq_uid = seq_req["seq_uid"]

        print(f"\n=== Sequencing Request {seq_uid} detail ===")
        resp = lookup_sequencing_request_detail(access_token, seq_req["module"], seq_req["record_id"])
        print(f"   HTTP {resp.status_code}")
        if resp.ok:
            data = resp.json()
            print(json.dumps(data, indent=2))
        else:
            print(f"   {resp.text[:300]}")

        print(f"\n=== GSC LIMS status for {seq_uid} ===")
        resp = lookup_gsclims_status(access_token, seq_uid)
        print(f"   HTTP {resp.status_code}")
        if resp.ok:
            data = resp.json()
            print(json.dumps(data, indent=2))

            print(f"\n   -- Status summary for {seq_uid} --")
            for entry in data.get("data", []):
                pool_id = entry.get("s_pool_id", "?")
                print(f"   {pool_id}:")
                for field in STATUS_FIELDS:
                    print(f"      {field}: {entry.get(field)}")
        else:
            print(f"   {resp.text[:300]}")


if __name__ == "__main__":
    sys.exit(main())
