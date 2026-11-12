# GEMINI.md — mazer-ai-plugin

This file is loaded by Antigravity (AGY / Gemini CLI) when working **inside this repository** (developing/maintaining the plugin ecosystem). It is NOT shipped to the workspaces where the plugin is installed — those receive context via the plugin's skills and rules.

## What this repo is

A **public plugin repository** supporting both **Claude Code** and **Antigravity (AGY)**, with one plugin, `mazer-core` (under `plugins/mazer-core/`), installable per workspace or globally.

## Mental Model: This Repo Builds Tools, Not Local Configs

When a user request describes a desired BEHAVIOR (workflow rule, agent capability, hook, etc.), the DEFAULT classification is:
- "This is a tool/skill/hook to be built inside `plugins/<sub-plugin>/`"
- NOT "this is a tweak to ~/.gemini/* or ~/.claude/* on the user's machine"

Red flag: you are about to write a file outside `plugins/<name>/`, `docs/`, or `tools/`. Pause and reclassify.

## Dual-Harness Support (Claude Code + Antigravity)

Every sub-plugin maintains dual-harness compatibility:
1. **Manifests:**
   - Claude Code: `plugins/<name>/.claude-plugin/plugin.json` and root `.claude-plugin/marketplace.json`.
   - Antigravity: `plugins/<name>/plugin.json`.
2. **Skills:**
   - Stored in `plugins/<name>/skills/<skill-name>/SKILL.md`.
   - Shared 1:1 between both harnesses (identical YAML frontmatter `name:` and `description:`).
3. **Personas / Commands:**
   - Claude commands live in `plugins/<name>/commands/*.md`.
   - Antigravity skills live in `plugins/<name>/skills/<cmd-name>/SKILL.md`.
   - **Always run `tools/sync-personas-conduct.sh`** after editing commands or personas. It mirrors commands to skills and synchronizes shared conduct blocks.
4. **Hooks:**
   - Claude: `plugins/<name>/hooks/hooks.json` (events on `Bash`).
   - Antigravity: `plugins/<name>/hooks.json` (events on `run_command` with stdout JSON contract).

## Conventions

- **Skill triggers.** A skill is auto-discovered via `skills/**/SKILL.md` scanning. Its `description:` MUST describe **when** to use it.
- **READMEs are for humans.** Use `README.md` for human context (links, setup instructions). Model-facing instructions go in skills, rules, or GEMINI.md/CLAUDE.md.

## Hard rules

- **No secrets in the repo.** Credentials, tokens, API keys never go in skills, agents, or any file. The repo is public.
- **No client data.** Client and company names, hosts, repositories, workspace paths, ticket keys and excerpts of client code never enter the repository. Run `tools/check-public-terms.sh` before every commit that adds examples or docs.
- **Git is user-only.** No `git add` or `git commit` without an explicit, present-tense order from the user in the current turn. One commit offer is allowed once a task is finished; if refused, don't repeat it for the rest of the session. `git push` is never run by the assistant — it's blocked by both the hook and the account `deny` rule. Commit messages never carry `Co-Authored-By: ... Claude`, "Generated with Claude Code", the robot emoji, `Claude-Session:`, or a `claude.ai/code/session` link.
- **YAGNI.** Don't invent skills/agents until the user describes a real workflow that needs them.
