#!/bin/bash
#
# Regenerates the dashboard and (optionally) uploads it. Meant to be called
# from cron/launchd -- see README.md for how to schedule it.
#
# cron runs jobs with a minimal PATH that may not include your python3 (e.g.
# conda/pyenv installs aren't on it), which would silently fall back to a
# system Python missing requests/dotenv. Set PYTHON3_BIN to the absolute
# path of your python3 if `python3` isn't already on cron's PATH -- either
# export it, or set it in secrets/atlas.env (sourced below).
#
# Uploading is optional: set DASHBOARD_SCP_DEST (e.g.
# "user@host:/path/to/dest/") in secrets/atlas.env to enable it. Leave it
# unset to just regenerate dashboard.html locally and skip uploading.

set -euo pipefail

dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$dir"

secrets_env="${ATLAS_SECRETS_PATH:-$dir/../secrets/atlas.env}"
if [ -f "$secrets_env" ]; then
    # shellcheck disable=SC1090
    source "$secrets_env"
fi

PYTHON3="${PYTHON3_BIN:-python3}"

"$PYTHON3" "$dir/atlas_dashboard.py"

if [ -n "${DASHBOARD_SCP_DEST:-}" ]; then
    scp "$dir/dashboard.html" "$DASHBOARD_SCP_DEST"
else
    echo "DASHBOARD_SCP_DEST not set -- dashboard.html generated locally only, nothing uploaded."
fi
