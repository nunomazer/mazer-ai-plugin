# CLAUDE.md — mazer-ai-plugin

This file is loaded by Claude Code when working **inside this repository** (developing/maintaining the plugin marketplace). It is NOT shipped to the workspaces where the plugin is installed — those receive context via the plugin's skills.

## What this repo is

A **public Claude Code marketplace** with one plugin, `mazer` (under `mazer/`), installable per user or per workspace.

## Mental Model: This Repo Builds Tools, Not Local Configs

When a user request describes a desired BEHAVIOR (workflow rule, agent
capability, hook, etc.), the DEFAULT classification is:
- "This is a tool to be built inside `mazer/`"
- NOT "this is a tweak to ~/.claude/* on the user's machine"

Only touch user-account config (`~/.claude/CLAUDE.md`, `settings.json`)
when:
1. The user explicitly says "na minha conta", "no settings.json", or similar.
2. The behaviour literally cannot be expressed as a plugin component.
3. A plugin "doctor" skill (like `/mazer-verify-git-config`) needs to
   verify/sync user-level state — in which case the skill lives in the
   plugin and asks for confirmation before writing.

Red flag: you are about to write a file outside `mazer/`, `tools/` or
`docs/`. Pause and reclassify.

The user uses multiple Claude Code accounts in custom config directories.
Never hardcode `~/.claude` — always read `$CLAUDE_CONFIG_DIR` with
fallback to `$HOME/.claude`, and print the detected dir before any write.

### Always Read Up-to-Date Docs Before Building Harness Tools

Before designing or implementing any tool that integrates with a Claude
Code (or other agent harness — Codex CLI, Gemini CLI) feature — hooks,
permissions, settings, plugins, MCP, skills, slash commands — you MUST
read the current official documentation first, not rely on prior
knowledge or memory.

Use the skill `superpowers-developing-for-claude-code:working-with-claude-code`
(or the harness-specific equivalent) to consult the docs.claude.com
mirrors stored in the skill's `references/`. Update them with
`scripts/update_docs.js` when in doubt about freshness.

Red flag: you are about to write parsing/validation logic for something
that "should be" a built-in toggle. Stop and search the docs first.
Real example from this repo's history: nearly built regex validation
for `Co-Authored-By` signatures when `includeCoAuthoredBy: false` is an
official `settings.json` flag.

## Conventions

- **Naming.** Skills the user invokes and agents carry the `mazer-` prefix: Antigravity calls a skill by its bare name, with no plugin namespace, so the prefix prevents collisions. Skills only the model triggers don't need it.
- **No commands.** There is no `commands/` folder: a skill the user invokes is a skill with `argument-hint` and `disable-model-invocation: true` in its frontmatter. Leave `disable-model-invocation` out when another skill calls it (today, `mazer-explain`).
- **Script paths in skills.** Call a bundled script as `MAZER_ROOT="${CLAUDE_PLUGIN_ROOT}"; python3 "${MAZER_ROOT:-$HOME/.gemini/config/plugins/mazer}/scripts/<script>"`. Claude Code replaces only the exact token `${CLAUDE_PLUGIN_ROOT}` in skill text and does not export it to the Bash shell, so `${CLAUDE_PLUGIN_ROOT:-…}` always falls back; Antigravity replaces nothing, so the shell default applies there.
- **Skill triggers.** A skill is auto-discovered via `skills/**/SKILL.md` scanning. Its `description:` MUST describe **when** to use it.
- **Hooks.** A plugin may declare `hooks/hooks.json`. Hooks only fire when that plugin is enabled in the active workspace.
- **READMEs are for humans.** Use `README.md` (root and per plugin) for human context (installation, layout, links). Do NOT put model-facing instructions there — those go in skills/agents/CLAUDE.md.

## Adding a skill / agent / hook

Prefer the installed `plugin-dev:*` skills:
- `plugin-dev:skill-development` for skills
- `plugin-dev:agent-development` for agents
- `plugin-dev:hook-development` for hooks
- `plugin-dev:plugin-structure` for layout questions

After changes, run `claude plugin validate mazer`, `agy plugin validate mazer` and the `plugin-dev:plugin-validator` agent on `mazer`.

## Hard rules

- **No secrets in the repo.** Credentials, tokens, API keys never go in skills, agents, or any file. The repo is public.
- **No client data.** Client and company names, hosts, repositories, workspace paths, ticket keys and excerpts of client code never enter the repository. Run `tools/check-public-terms.sh` before every commit that adds examples or docs.
- **Push is user-only.** `git push` is never run by Claude — it's blocked by both the hook and the account `deny` rule.
- **No AI authorship in messages.** Commit messages never carry `Co-Authored-By: ... Claude`, "Generated with Claude Code", the robot emoji, `Claude-Session:`, or a `claude.ai/code/session` link.
- **YAGNI.** Don't invent skills/agents until the user describes a real workflow that needs them. Empty `.gitkeep` slots are fine.

## Future portability

Structure currently follows Claude Code conventions (`.claude-plugin/`, `marketplace.json`, `plugin.json`). When porting to Codex CLI / Gemini CLI, plan to add `tools/port-to-<harness>.sh` scripts that read the same source-of-truth. No abstraction layer needed today.
