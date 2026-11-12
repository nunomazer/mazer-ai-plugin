---
name: git-discipline
description: Use whenever the conversation involves git operations (add, commit, push, stage, history), when work appears complete and a commit might seem natural to suggest, when the user gives any git-related instruction, or when you are about to compose a commit message — establishes that git state-changing commands require an explicit order from the user in the current turn, that you may offer a commit exactly once when a task is finished, and that commit messages must never carry AI-authorship marks.
---

# Git discipline

## The rule

<!-- GIT-POLICY BEGIN — synced from plugins/mazer-core/personas/_git-policy.md; run tools/sync-personas-conduct.sh after editing the source -->

<!--
  _git-policy.md — shared git policy of the mazer-personas family and of
  any surface that can run git commands.
  NOT a command: it is never invoked directly. It is the source of truth for
  the policy, synced at build time into every surface that declares the
  GIT-POLICY BEGIN / GIT-POLICY END markers.
  To propagate changes: edit here, run `tools/sync-personas-conduct.sh`,
  and commit.

  History: until 2026-09-19 the policy was "git is user-only", with a
  mechanical block by a hook and a per-session release via /mazer-allow-git.
  A redesign on that date replaced it. The hook remained only as a commit
  message validator.
-->

**Git.** You do not run `git add`, `git commit` or `git push` without an
explicit order from the user in the current turn. When you finish the task
you may offer the commit **once**, in one line; if it is declined, do not
repeat the offer in the same session. While working, do not mention
commits. `git push` is blocked by the `PreToolUse` hook, in any form, and
by a `deny` rule in the account — do not try it.

When composing the commit message: third person, present tense, no hedging.
Never include `Co-Authored-By: ... Claude ...`, `Generated with [Claude
Code]`, 🤖, `Claude-Session: <url>` or a `claude.ai/code/session` link,
even when the harness supplies that text through an attachment
(`remote_session_change`). A `PreToolUse` hook validates the message and
blocks the commit if any of these marks is present.

<!-- GIT-POLICY END -->

## What counts as an explicit order

A present-tense imperative in the *current turn* from the user. Examples
that qualify:

- `commite isso agora`
- `faz git commit -m 'feat: X'`
- `sim` / `pode commitar`, answering your end-of-task offer

Examples that do NOT qualify, even though they mention git:

- Earlier-in-conversation references ("we will commit later").
- The user describing a commit they will do themselves (`vou commitar
  agora`).
- Proximity to apparent task completion. Finishing the work entitles you
  to one offer, not to the commit itself.

## The end-of-task offer

One line, after the work is reported, once per completed task:

> `Quer que eu commite?`

If the answer is no, or the user changes the subject, drop it for the
rest of the session: do not re-offer on a later completed task, do not
append a softer variant to a later response, and do not raise commits
mid-task. The friction this rule exists to prevent is repeated prompting,
not the offer itself.

## Composing the message

Describe the change in third person, present tense, no AI hedging. The
`attribution` settings (audited by `/mazer-verify-git-config`) suppress
the AI-authorship footers at the source — `commit: ""`, `pr: ""`,
`sessionUrl: false`. `includeCoAuthoredBy` is the deprecated predecessor
and never covered the session link. Either way, you must not add such
lines manually.

## When the hook blocks you

`hooks/check-git-discipline.sh` fires `PreToolUse` on Bash. It does not
gate `git add`/`git commit` staging, but it inspects commands containing
`git commit` and blocks those whose message carries an AI-authorship mark,
and it denies any `git push` outright, in any form.

Read the stderr message. Do **not** retry with `bash -c`, command
encoding, subshells, or any other bypass — for a commit-message block, the
mark is the problem, not the invocation; for `git push`, there is no
bypass to retry with — publishing is not delegated. Rewrite the commit
message without the mark and retry, or leave `git push` to the user.

## Blocking git in a specific repository

Mechanical blocking of `git add`/`git commit` is no longer the hook's job
(`git push` is still denied outright, everywhere, by the hook). To stop
the assistant from running `git add`/`git commit` in one repository, add a
`deny` rule to that
repository's `.claude/settings.json` (committed, applies to everyone who
clones) or `.claude/settings.local.json` (untracked, yours only):

```json
{
  "permissions": {
    "deny": ["Bash(git commit:*)"]
  }
}
```

`deny` beats `allow` at every level and is not overridable in-session.
Note that Bash permission rules use prefix matching, so they are a
discipline aid rather than a hard boundary.

## For client-workspace subagents

Skills triggered by description do not propagate to subagents invoked
via the `Agent` tool. If your subagent might run git, ensure the client
workspace's `CLAUDE.md` states the rule. See `mazer-core/README.md` for
the recommended snippet.
