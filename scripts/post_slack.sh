#!/bin/bash
# Posts a plain-text message to Slack via an Incoming Webhook.
#
# Usage:
#   ./post_slack.sh "message text"
#   echo "message text" | ./post_slack.sh
#
# Requires SLACK_WEBHOOK_URL in secrets/slack.env, next to wherever this
# repo is cloned (see secrets/slack.env.example for how to create the
# webhook). Set SLACK_SECRETS_PATH to point somewhere else instead.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
SLACK_SECRETS_PATH="${SLACK_SECRETS_PATH:-$REPO_ROOT/secrets/slack.env}"

if [ -f "$SLACK_SECRETS_PATH" ]; then
    # shellcheck disable=SC1090
    source "$SLACK_SECRETS_PATH"
fi

if [ -z "${SLACK_WEBHOOK_URL:-}" ]; then
    echo "ERROR: SLACK_WEBHOOK_URL not set (expected in $SLACK_SECRETS_PATH)" >&2
    exit 1
fi

if [ "$#" -ge 1 ]; then
    MESSAGE="$1"
else
    MESSAGE="$(cat)"
fi

if [ -z "$MESSAGE" ]; then
    echo "Nothing to post (empty message) -- skipping." >&2
    exit 0
fi

# Build the JSON payload with python so newlines/quotes are escaped correctly
# rather than hand-rolling shell string escaping.
PAYLOAD=$(python3 -c "import json,sys; print(json.dumps({'text': sys.argv[1]}))" "$MESSAGE")

HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" -X POST \
    -H 'Content-type: application/json' \
    --data "$PAYLOAD" \
    "$SLACK_WEBHOOK_URL")

if [ "$HTTP_CODE" != "200" ]; then
    echo "ERROR: Slack webhook returned HTTP $HTTP_CODE" >&2
    exit 1
fi
