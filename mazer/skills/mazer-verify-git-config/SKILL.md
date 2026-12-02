---
name: mazer-verify-git-config
description: Verify and optionally patch a Claude account's settings.json so that git push is denied, delegated commits are not blocked, and no AI-authorship attribution (Co-Authored-By, session link) reaches commit messages or PR bodies. Defaults to the active $CLAUDE_CONFIG_DIR; accepts an explicit config dir as argument.
argument-hint: "[config-dir]"
disable-model-invocation: true
---
You are auditing a Claude account's `settings.json`. Follow these steps
strictly, in order.

## Step 1 — Resolve and confirm the target account

The user may pass an explicit config dir as `$1`. If they did not, use
the active account. **Never discover config dirs by globbing the
filesystem** — folder layout differs per machine, and a glob that
matches nothing would report a false "conforms".

Claude Code substitutes the **bare** token `$1`; it does not substitute
inside `${...}`. Capture it on its own line first, then apply the shell
default — never write `${1:-...}`, which would silently fall back to the
active account and audit the wrong file.

```bash
ARG="$1"
CLAUDE_DIR="${ARG:-${CLAUDE_CONFIG_DIR:-$HOME/.claude}}"

if [ -n "$ARG" ] && [ ! -d "$ARG" ]; then
    echo "Not a directory: $ARG" >&2
    exit 1
fi
if [ ! -d "$CLAUDE_DIR" ]; then
    echo "Config dir does not exist: $CLAUDE_DIR" >&2
    exit 1
fi

echo "Target Claude config dir: $CLAUDE_DIR"
```

Then ask the user verbatim: "Vou verificar o `settings.json` em
`$CLAUDE_DIR`. Confirma? (y/N)". If the user replies anything other
than `y` / `yes`, abort cleanly. This command audits an **account** config
directory, never a repository's `.claude/` — pointing it at a project
directory would strip that project's intentional per-repo `deny` rules.

To audit several accounts, the user runs the command once per dir with
an explicit argument. Do not attempt to enumerate accounts yourself.

## Step 2 — Load current settings.json

```bash
SETTINGS="$CLAUDE_DIR/settings.json"
if [ ! -f "$SETTINGS" ]; then
    echo "(does not exist) $SETTINGS"
elif ! jq empty "$SETTINGS" 2>/dev/null; then
    echo "INVALID JSON: $SETTINGS — aborting, fix by hand first." >&2
    exit 1
else
    echo "--- current settings.json ---"
    cat "$SETTINGS"
    echo "--- end ---"
fi
```

If the file does not exist, ask the user whether to create it with
sensible defaults. If yes, the canonical minimal content is:

```json
{
  "attribution": {
    "commit": "",
    "pr": "",
    "sessionUrl": false
  },
  "permissions": {
    "deny": [
      "Bash(git push:*)"
    ]
  }
}
```

## Step 3 — Compute the diff vs canonical target

Canonical expectations:

- `attribution.commit` must be `""` — hides the commit trailer.
- `attribution.pr` must be `""` — hides the PR-body attribution line.
- `attribution.sessionUrl` must be **boolean** `false` — omits the
  `Claude-Session: https://claude.ai/code/session_<id>` trailer that
  cloud and Remote Control sessions inject. This is a *separate*
  channel from the other two; setting `commit`/`pr` to `""` does not
  suppress it.
- `includeCoAuthoredBy` is **deprecated** in favour of `attribution`.
  Report it if present, but treat it as advisory — leaving it at
  `false` is harmless, and removing it is the user's call.
- `permissions.deny` must contain `Bash(git push:*)`. Publishing stays a
  user-only action.
- `permissions.deny` must **not** contain `Bash(git add:*)` or
  `Bash(git commit:*)`. A `deny` rule is not overridable in-session, so
  those entries would block the delegated commits this policy allows.
  Report them for removal.
- Any legacy space-syntax or bare variant of `git push` must be removed —
  `Bash(git push *)`, `Bash(git push)`, and so on.
- `Bash(git push:*)` must not appear in `permissions.allow`, which would
  contradict the deny intent. Report it if it does.
- `Bash(git add:*)` and `Bash(git commit:*)` in `permissions.allow` are the
  user's choice — present or absent, either is fine — and are not audited.
  Their absence is not a finding; do not report on them and do not patch
  them.

Use `jq` to inspect. **Read booleans with `has()`, never with `//`** —
in jq the `//` operator falls through on `false` just as it does on
`null`, so `.sessionUrl // "absent"` reports a correctly-set `false` as
missing:

```bash
DENY_TARGET='["Bash(git push:*)"]'
PUSH_RX='^Bash\(git push'
ADDCOMMIT_RX='^Bash\(git (add|commit)'

jq --argjson target "$DENY_TARGET" --arg push "$PUSH_RX" --arg addcommit "$ADDCOMMIT_RX" '{
  attribution_commit: (if (.attribution // {}) | has("commit")
                       then .attribution.commit else "absent" end),
  attribution_pr: (if (.attribution // {}) | has("pr")
                   then .attribution.pr else "absent" end),
  attribution_sessionUrl: (if (.attribution // {}) | has("sessionUrl")
                           then .attribution.sessionUrl else "absent" end),
  deprecated_includeCoAuthoredBy: (if has("includeCoAuthoredBy")
                                   then .includeCoAuthoredBy else "absent" end),
  current_deny: (.permissions.deny // []),
  missing_deny: ($target - (.permissions.deny // [])),
  legacy_to_remove: (
    (.permissions.deny // [])
    | map(select(test($push) and (IN($target[]) | not)))
  ),
  deny_to_remove: (
    (.permissions.deny // []) | map(select(test($addcommit)))
  ),
  contradicting_allow: (
    (.permissions.allow // []) | map(select(test($push)))
  )
}' "$SETTINGS"
```

Present the result as a clear bullet-list summary:

- `attribution.commit`: currently `<value>` → must become `""`.
- `attribution.pr`: currently `<value>` → must become `""`.
- `attribution.sessionUrl`: currently `<value>` → must become `false`
  (boolean, not the string `"false"`).
- `includeCoAuthoredBy`: `<value>` — deprecated (advisory only).
- Missing deny entries: `<missing_deny>` (or "none").
- Deny entries to remove (they block delegated commits):
  `<deny_to_remove>` (or "none").
- Legacy push entries to remove: `<legacy_to_remove>` (or "none").
- Contradicting allow entries: `<contradicting_allow>` (or "none").

If everything is already correct, print:
`"settings.json already conforms — no changes needed."` and exit.

## Step 4 — Confirm and patch

Ask the user verbatim: "Aplicar patch? (y/N)". If anything other than
`y` / `yes`, abort without writing.

On confirmation:

1. Backup:
   ```bash
   STAMP="$(date +%Y%m%dT%H%M%S)"
   cp "$SETTINGS" "$SETTINGS.bak-$STAMP"
   echo "Backup: $SETTINGS.bak-$STAMP"
   ```

2. Apply the patch in-place using `jq`. Here `//` is safe: every
   fallback is for an absent key, never for a legitimate `false`.
   ```bash
   TMP="$(mktemp)"
   jq --argjson target "$DENY_TARGET" --arg push "$PUSH_RX" --arg addcommit "$ADDCOMMIT_RX" '
     .attribution = (
       (.attribution // {})
       | .commit = (.commit // "")
       | .pr = (.pr // "")
       | .sessionUrl = false
     )
     | .permissions = (.permissions // {})
     | .permissions.deny = (
         ((.permissions.deny // [])
           | map(select((test($push) or test($addcommit)) | not)))
         + $target | unique
     )
     | .permissions.allow = (
         (.permissions.allow // []) | map(select(test($push) | not))
     )
   ' "$SETTINGS" > "$TMP"

   if jq empty "$TMP" >/dev/null 2>&1; then
       mv "$TMP" "$SETTINGS"
       echo "Patch applied to $SETTINGS"
   else
       rm -f "$TMP"
       echo "Patch produced invalid JSON; aborted." >&2
       exit 1
   fi
   ```

3. Verify the patch touched only what it should:
   ```bash
   diff <(jq -S 'del(.attribution, .permissions)' "$SETTINGS.bak-$STAMP") \
        <(jq -S 'del(.attribution, .permissions)' "$SETTINGS") \
     && echo "rest of file unchanged"
   ```

4. Print a summary listing what changed and the backup path. Remind the
   user: "Restart Claude Code so the new settings take effect — a
   session already running may still hold the old values."

## Step 5 — Idempotency

Running this a second time on a now-correct file must print
`"settings.json already conforms — no changes needed."` at Step 3 and
must NOT prompt for confirmation at Step 4.

## Why `attribution.sessionUrl` exists

Cloud and Remote Control sessions receive a `remote_session_change`
attachment carrying the attribution text the model is told to append —
including `Claude-Session: <url>`. That channel is independent of the
commit trailer, so an account with `attribution.commit: ""` still leaks
the session link until `sessionUrl` is set to `false`. The
`check-git-discipline.sh` hook blocks such messages as a portable
backstop, but the settings key is the actual fix.
