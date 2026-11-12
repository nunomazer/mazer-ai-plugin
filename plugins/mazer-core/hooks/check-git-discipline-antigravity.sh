#!/usr/bin/env bash
# check-git-discipline-antigravity.sh — fires PreToolUse on run_command in Antigravity
# Does NOT gate `git add`/`git commit` staging. Validates commit messages,
# and blocks any `git push` outright — publishing is never delegated.
# Emits JSON contract on stdout: {"decision": "allow"|"deny", "reason": "..."}

set -euo pipefail

GIT_COMMIT_RX='(^|[^a-zA-Z0-9_])git[[:space:]]+commit([^a-zA-Z0-9_-]|$)'
GIT_PUSH_RX='(^|[^a-zA-Z0-9_])git[[:space:]]+push([^a-zA-Z0-9_-]|$)'
AI_SIGNATURE_RX='co-authored-by[^[:cntrl:]]*(claude|gemini|antigravity)|generated with[^[:cntrl:]]*(claude|gemini|antigravity)|🤖|claude-session|claude\.ai/code/session'

INPUT="$(cat)"

# Fail closed only where it matters: without jq, object only if the raw
# payload even mentions a git commit.
if ! command -v jq >/dev/null 2>&1; then
    if printf '%s' "$INPUT" | grep -Eq "$GIT_COMMIT_RX|$GIT_PUSH_RX"; then
        printf '{"decision": "deny", "reason": "[mazer-core/git-discipline] Blocked: '\''jq'\'' not found on PATH; the payload appears to contain a git commit or push and cannot be verified. Install jq to proceed."}\n'
        exit 0
    fi
    printf '{"decision": "allow"}\n'
    exit 0
fi

COMMAND="$(printf '%s' "$INPUT" | jq -r '.toolCall.args.CommandLine // .tool_input.command // empty' 2>/dev/null || true)"

if [ -z "$COMMAND" ]; then
    printf '{"decision": "allow"}\n'
    exit 0
fi

if printf '%s' "$COMMAND" | grep -Eq "$GIT_PUSH_RX"; then
    REASON="[mazer-core/git-discipline] Blocked: 'git push' is the user's to run. Publishing is not delegated. Finish the work, report it, and let the user push."
    jq -n --arg reason "$REASON" '{"decision": "deny", "reason": $reason}'
    exit 0
fi

if printf '%s' "$COMMAND" | grep -Eq "$GIT_COMMIT_RX"; then
    if printf '%s' "$COMMAND" | grep -Eiq "$AI_SIGNATURE_RX"; then
        REASON="[mazer-core/git-discipline] Blocked: the commit message carries an AI-authorship mark. Rewrite it without Co-Authored-By, \"Generated with\", the robot emoji, or a session link."
        jq -n --arg reason "$REASON" '{"decision": "deny", "reason": $reason}'
        exit 0
    fi
fi

printf '{"decision": "allow"}\n'
exit 0
