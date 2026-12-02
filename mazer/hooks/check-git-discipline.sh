#!/usr/bin/env bash
# check-git-discipline.sh — fires PreToolUse on Bash
# Does NOT gate `git add`/`git commit` staging. Validates commit messages:
# blocks a `git commit` whose message carries an AI-authorship mark.
# Also blocks any `git push` outright — publishing is never delegated.

set -euo pipefail

GIT_COMMIT_RX='(^|[^a-zA-Z0-9_])git[[:space:]]+commit([^a-zA-Z0-9_-]|$)'
GIT_PUSH_RX='(^|[^a-zA-Z0-9_])git[[:space:]]+push([^a-zA-Z0-9_-]|$)'
# Two families of AI-authorship marks:
#   1. co-authorship / generation claims written by the model itself;
#   2. the session link the harness injects via a remote_session_change
#      attachment on Remote Control and cloud sessions. Settings
#      `attribution.sessionUrl: false` is the real fix for (2); this is
#      the backstop for accounts where that key is missing.
AI_SIGNATURE_RX='co-authored-by[^[:cntrl:]]*claude|generated with[^[:cntrl:]]*claude|🤖|claude-session|claude\.ai/code/session'

INPUT="$(cat)"

# Fail closed only where it matters. Without jq the payload cannot be
# parsed, so fall back to matching the raw JSON: if it does not even
# mention a git commit, there is nothing this hook could object to.
if ! command -v jq >/dev/null 2>&1; then
    if printf '%s' "$INPUT" | grep -Eq "$GIT_COMMIT_RX|$GIT_PUSH_RX"; then
        cat >&2 <<EOF
[mazer/git-discipline] Blocked: 'jq' not found on PATH.

This hook validates commit messages by parsing the tool payload with jq.
The payload appears to contain a git commit or push and cannot be
verified, so the command is blocked.

Install jq (e.g. 'sudo apt install jq' / 'brew install jq') and retry.
EOF
        exit 2
    fi
    exit 0
fi

COMMAND="$(printf '%s' "$INPUT" | jq -r '.tool_input.command // empty' 2>/dev/null || true)"

if [ -z "$COMMAND" ]; then
    exit 0
fi

if printf '%s' "$COMMAND" | grep -Eq "$GIT_PUSH_RX"; then
    cat >&2 <<EOF
[mazer/git-discipline] Blocked: 'git push' is the user's to run.

Publishing is not delegated. Finish the work, report it, and let the user
push. Do not retry via bash -c, command encoding, or a subshell.
EOF
    exit 2
fi

if printf '%s' "$COMMAND" | grep -Eq "$GIT_COMMIT_RX"; then
    if printf '%s' "$COMMAND" | grep -Eiq "$AI_SIGNATURE_RX"; then
        cat >&2 <<EOF
[mazer/git-discipline] Blocked: the commit message carries an
AI-authorship mark: Co-Authored-By: Claude, "Generated with Claude
Code", 🤖, or a Claude-Session / claude.ai session link.

Rewrite the message without those lines. If the session link came from a
harness attribution attachment (Remote Control / cloud sessions), the
durable fix is "attribution": { "sessionUrl": false } in this account's
settings.json — ask the user to run /mazer-verify-git-config.
EOF
        exit 2
    fi
fi

exit 0
