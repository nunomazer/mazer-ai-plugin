# CLAUDE.md — mazer-ai-plugin

This file is loaded by Claude Code when working **inside this repository** (developing/maintaining the plugin marketplace). It is NOT shipped to the workspaces where the plugin is installed — those receive context via the plugin's skills.

## What this repo is

A **public Claude Code marketplace** with one plugin, `mazer-core` (under `plugins/mazer-core/`), installable per user or per workspace.

## Mental Model: This Repo Builds Tools, Not Local Configs

When a user request describes a desired BEHAVIOR (workflow rule, agent
capability, hook, etc.), the DEFAULT classification is:
- "This is a tool to be built inside `plugins/<sub-plugin>/`"
- NOT "this is a tweak to ~/.claude/* on the user's machine"

Only touch user-account config (`~/.claude/CLAUDE.md`, `settings.json`)
when:
1. The user explicitly says "na minha conta", "no settings.json", or similar.
2. The behaviour literally cannot be expressed as a plugin component.
3. A plugin "doctor" command (like `/mazer-verify-git-config`) needs to
   verify/sync user-level state — in which case the command lives in the
   plugin and asks for confirmation before writing.

Red flag: you are about to write a file outside `plugins/<name>/` or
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

- **Naming.** Prefix commands and agents with `mazer-`. Skills don't need the prefix because they live under unique paths and are gated by their `description:` frontmatter.
- **Skill triggers.** A skill is auto-discovered via `skills/**/SKILL.md` scanning. Its `description:` MUST describe **when** to use it.
- **Hooks.** A plugin may declare `hooks/hooks.json`. Hooks only fire when that plugin is enabled in the active workspace.
- **READMEs are for humans.** Use `README.md` (root and per plugin) for human context (installation, layout, links). Do NOT put model-facing instructions there — those go in skills/agents/CLAUDE.md.

## Adding a skill / agent / hook / command

Prefer the installed `plugin-dev:*` skills:
- `plugin-dev:skill-development` for skills
- `plugin-dev:agent-development` for agents
- `plugin-dev:hook-development` for hooks
- `plugin-dev:command-development` for commands
- `plugin-dev:plugin-structure` for layout questions

After changes, run the `plugin-dev:plugin-validator` agent on `mazer-core`.

## Hard rules

- **No secrets in the repo.** Credentials, tokens, API keys never go in skills, agents, or any file. The repo is public.
- **No client data.** Client and company names, hosts, repositories, workspace paths, ticket keys and excerpts of client code never enter the repository. Run `tools/check-public-terms.sh` before every commit that adds examples or docs.
- **Git is user-only.** No `git add` or `git commit` without an explicit, present-tense order from the user in the current turn. One commit offer is allowed once a task is finished; if refused, don't repeat it for the rest of the session. `git push` is never run by Claude — it's blocked by both the hook and the account `deny` rule. Commit messages never carry `Co-Authored-By: ... Claude`, "Generated with Claude Code", the robot emoji, `Claude-Session:`, or a `claude.ai/code/session` link.
- **YAGNI.** Don't invent skills/agents until the user describes a real workflow that needs them. Empty `.gitkeep` slots are fine.

## Future portability

Structure currently follows Claude Code conventions (`.claude-plugin/`, `marketplace.json`, `plugin.json`). When porting to Codex CLI / Gemini CLI, plan to add `tools/port-to-<harness>.sh` scripts that read the same source-of-truth. No abstraction layer needed today.
