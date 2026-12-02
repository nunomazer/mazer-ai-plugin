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
