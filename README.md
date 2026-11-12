# mazer-ai-plugin

Claude Code and Antigravity (AGY / Gemini CLI) plugins by Ademir Mazer Junior.

This repository is a **marketplace** with one plugin, `mazer-core`. It ships skills, agents/personas, hooks and commands for engineering work.

## Plugins

| Plugin | Purpose |
|---|---|
| `mazer-core` | Engineering personas (engineer, PO, code reviewer), didactic explanations of changes (`/mazer-explain`), language register review, PHP comment discipline and git discipline. See [`plugins/mazer-core/README.md`](plugins/mazer-core/README.md) |

---

## Installation

### A. In Antigravity (AGY / Gemini CLI)

Clone this repository and use the built-in helper:

```bash
# 1. Install mazer-core globally (recommended for all sessions):
./tools/install-antigravity.sh --global

# 2. List installed and available plugins:
./tools/install-antigravity.sh --list
```

### B. In Claude Code

```bash
# 1. Register the marketplace (once per machine)
claude plugin marketplace add nunomazer/mazer-ai-plugin

# 2. Install mazer-core (user scope, all sessions)
claude plugin install mazer-core@mazer-ai-plugin
```

---

## Updates

* **For Antigravity:** Run `git pull` in this repository. Symlinks point directly to the cloned repository, so updates are immediate.
* **For Claude Code:** Run `claude plugin marketplace update mazer-ai-plugin`, then `claude plugin update mazer-core@mazer-ai-plugin`. The new version applies to sessions opened afterwards.

---

## Layout

```text
mazer-ai-plugin/
├── .claude-plugin/marketplace.json
├── CLAUDE.md
├── GEMINI.md
├── tools/
│   ├── check-public-terms.sh         <-- confirms no private term is tracked
│   ├── install-antigravity.sh
│   ├── sync-personas-conduct.sh
│   └── tests/
└── plugins/
    └── mazer-core/
        ├── plugin.json               <-- Antigravity manifest
        ├── .claude-plugin/plugin.json <-- Claude manifest
        ├── hooks.json                <-- Antigravity hooks
        ├── hooks/hooks.json          <-- Claude hooks
        ├── commands/                 <-- Claude slash commands
        └── skills/                   <-- Shared skills & personas
```

## License

MIT. See [`LICENSE`](LICENSE). The fonts bundled under `plugins/mazer-core/video/fonts/` keep their own licenses, in the `LICENSE-*.txt` files beside them.
