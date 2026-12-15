# mazer-ai-plugin

Claude Code and Antigravity (AGY / Gemini CLI) plugins by Ademir Mazer Junior.

This repository is a **marketplace** with one plugin, `mazer`. It gives the assistant a consistent senior engineering conduct across workspaces: personas for requirements, implementation and code review, didactic explanations of changes, a language register for generated prose, a PHP comment discipline, and a git policy enforced by a hook.

## What `mazer` provides

| Skill you invoke | What it does |
|---|---|
| `/mazer-product-owner` | Senior PO / requirements engineer: technical spikes and product discovery, specs as user stories, epics, use cases, BDD or Jira cards, optionally created in Jira/Confluence |
| `/mazer-engineer` | Senior engineer: spec, plan, execution, and answering a received code review |
| `/mazer-code-reviewer` | Tech lead reviewing a PR (GitHub, Azure DevOps or local) against its ticket and the repository's pipeline rules, with triage one by one or as a group, and vote |
| `/mazer-explain` | Study document (text, diagrams, quiz, interaction) or narrated video about a PR, branch, spec, plan or ticket |
| `/mazer-language-review` | Audits a document's prose against the language register and applies approved rewrites |
| `/mazer-review-comments` | Audits comments and DocBlocks in PHP, Blade and Twig |
| `/mazer-verify-git-config` | Audits and patches an account's `settings.json` for the git policy |

Plus two skills that fire on their own (`git-discipline`, `writing-php-comments`), two read-only reviewer agents, and a `PreToolUse` hook that blocks `git push` and commit messages carrying AI-authorship marks.

Claude Code lists each skill under the plugin name, as `mazer:mazer-engineer`; typing `/mazer-engineer` is enough. The `mazer-` prefix stays in the skill names because Antigravity calls a skill by its bare name, with no plugin namespace.

The full documentation — purpose, every command with examples, hook behaviour, configuration, a step-by-step tutorial, limitations and troubleshooting — is in [`mazer/README.md`](mazer/README.md).

## Installation

### Claude Code

```bash
# 1. Register the marketplace (once per machine)
claude plugin marketplace add nunomazer/mazer-ai-plugin

# 2. Install mazer (user scope, all sessions)
claude plugin install mazer@mazer-ai-plugin
```

On Claude Code 2.1.275 or later, one command does both steps:

```text
/plugin install mazer --marketplace nunomazer/mazer-ai-plugin
```

Add `--scope project` to install it for the current project only.

### Antigravity (AGY / Gemini CLI)

Clone this repository and use the helper:

```bash
# Install mazer globally (recommended)
./tools/install-antigravity.sh --global

# Or into one workspace
./tools/install-antigravity.sh --workspace <dir>

# Show the install status
./tools/install-antigravity.sh --list
```

### First steps after installing

1. Run `/mazer-verify-git-config` and apply the patch it proposes, once per account config directory.
2. Restart Claude Code so the new settings and the hook take effect.
3. Check that `jq` is installed; the hook depends on it.

The plugin README describes the [complete onboarding](mazer/README.md#installation-and-onboarding), including the `CLAUDE.md` snippets for client workspaces and the `devops.json` used for Azure DevOps, Jira and Redmine.

## Updates

* **Claude Code:** run `claude plugin marketplace update mazer-ai-plugin`, then `claude plugin update mazer@mazer-ai-plugin`. The new version applies to sessions opened afterwards.
* **Antigravity:** run `git pull` in this repository. The install is a symlink to the clone, so the update is immediate.

## Upgrading from mazer-core

Up to version 1.2.3 the plugin was called `mazer-core` and lived in `plugins/mazer-core/`. Version 2.0.0 renames it to `mazer`, in `mazer/`.

* **Claude Code:** run `claude plugin marketplace update mazer-ai-plugin`, then `claude plugin install mazer@mazer-ai-plugin`. The marketplace declares the rename, so Claude Code replaces `mazer-core@mazer-ai-plugin` with `mazer@mazer-ai-plugin` in your settings. If you installed `mazer-core` with `--scope project`, run the install inside that project with `--scope project`; without it, the install goes to user scope and enables the plugin in every session.
* **Antigravity:** run `git pull`, then `./tools/install-antigravity.sh --global` (or `--workspace <dir>`). The installer removes the old `mazer-core` link that points to this clone and creates the `mazer` one.
* `/mazer-po` is now `/mazer-product-owner`. The other skill names did not change.

## Layout

```text
mazer-ai-plugin/
├── .claude-plugin/marketplace.json      <-- Claude Code marketplace manifest
├── CLAUDE.md                            <-- context for Claude when developing this repo
├── GEMINI.md                            <-- context for Antigravity when developing this repo
├── docs/                                <-- design documents and implementation plans
├── tools/
│   ├── check-public-terms.sh            <-- confirms no private term is tracked
│   ├── install-antigravity.sh           <-- Antigravity install / uninstall / list
│   ├── sync-personas-conduct.sh         <-- inlines the shared blocks of personas/ and generates agents/
│   └── tests/
└── mazer/                               <-- the plugin
    ├── .claude-plugin/plugin.json       <-- Claude Code manifest
    ├── plugin.json                      <-- Antigravity manifest
    ├── hooks/hooks.json                 <-- Claude Code hooks
    ├── hooks.json                       <-- Antigravity hooks
    ├── hooks/                           <-- hook scripts and their tests
    ├── skills/                          <-- skills, read by both Claude Code and Antigravity
    ├── claude-agents/                   <-- read-only reviewer agents, as Claude Code reads them
    ├── agents/                          <-- the same agents for Antigravity, generated from claude-agents/
    ├── personas/                        <-- shared source blocks, synced into skills and agents
    ├── scripts/                         <-- Python CLI helpers (Azure DevOps, Jira/Redmine, mazer-explain)
    ├── video/                           <-- assets and pinned dependencies of the mazer-explain video
    └── tests/                           <-- Python test suites and fixtures
```

## Contributing

- Read [`CLAUDE.md`](CLAUDE.md) (or [`GEMINI.md`](GEMINI.md)) first: it states the repository's conventions and hard rules.
- After editing a file in `personas/`, run `tools/sync-personas-conduct.sh`.
- Run the tests listed in the plugin README's [Maintenance](mazer/README.md#tests) section.
- The repository is public. Before committing examples or documentation, run `tools/check-public-terms.sh`; no secret, client name, host, repository, workspace path or ticket key goes into the repository.

## License

MIT. See [`LICENSE`](LICENSE). The fonts bundled under `mazer/video/fonts/` keep their own licenses, in the `LICENSE-*.txt` files beside them.
