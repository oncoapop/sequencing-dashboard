#!/bin/bash
#
# NOTE: this duplicates run_dashboard_cron.sh (same thing, uploads as
# index.html instead of dashboard.html). Consider removing this one and
# just setting DASHBOARD_SCP_DEST accordingly in run_dashboard_cron.sh.

set -euo pipefail

dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$dir"

secrets_env="$dir/../secrets/atlas.env"
if [ -f "$secrets_env" ]; then
    # shellcheck disable=SC1090
    source "$secrets_env"
fi

PYTHON3="${PYTHON3_BIN:-python3}"

"$PYTHON3" "$dir/atlas_dashboard.py"

if [ -n "${DASHBOARD_SCP_DEST_INDEX:-}" ]; then
    scp "$dir/dashboard.html" "$DASHBOARD_SCP_DEST_INDEX"
else
    echo "DASHBOARD_SCP_DEST_INDEX not set -- dashboard.html generated locally only, nothing uploaded."
fi
