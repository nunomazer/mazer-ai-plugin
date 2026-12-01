# mazer-core

Shared foundation for the `mazer-ai-plugin` marketplace. Skills, agents, hooks and commands that apply across **all** clients (Laravel/PHP conventions, generic code reviewers, common workflow helpers).

## Scope

- Applies to: every Mazer client workspace.
- Recommended scope: install globally (`claude plugin install mazer-core@mazer-ai-plugin`).
- No client-specific content: rules for one client or project belong in that project's own `CLAUDE.md` or `.claude/`.

## Layout

```
mazer-core/
├── .claude-plugin/plugin.json
├── agents/
├── skills/
├── commands/
├── hooks/
├── scripts/    # Python stdlib CLI helpers (ado.py, tickets.py, explain_render.py)
├── tests/      # test suites and fixtures
└── personas/   # source files synced into commands, agents and skills at build-time
```

Content is added incrementally; empty slots are intentional.

## Recommended setup in client workspaces

This plugin includes a discipline skill (`writing-php-comments`) that orients
the **main agent** when writing PHP/Blade/Twig code. However, skills triggered
by description do **not** propagate to subagents invoked via the `Agent` tool
(e.g., subagents dispatched by `superpowers:writing-plans` or
`superpowers:subagent-driven-development`).

To ensure the discipline reaches subagents as well, add the following line to
the `CLAUDE.md` of any client workspace where you use this plugin:

```markdown
PHP, Blade, and Twig code in this repo follows the discipline defined in the
`writing-php-comments` skill from the `mazer-core` plugin. Default: no
comments and no DocBlocks; the skill describes the rare exceptions and the
language convention to follow.
```

Subagents read `CLAUDE.md` on entry and treat the rule as binding for their
own writes. Combined with the `/mazer-review-comments` command for post-hoc
review, this gives layered coverage of the rule.

## Git discipline

The assistant runs `git add` and `git commit` only on an explicit order in
the current turn, and may offer a commit once when a task is finished.
`git push` is denied at both the hook and account level. A `PreToolUse`
hook does not gate `git add`/`git commit` staging, but it validates commit
messages, blocking any that carry an AI-authorship mark, and it denies any
`git push` outright, in any form.

### Components

| Component | Type | Purpose |
|---|---|---|
| `personas/_git-policy.md` | synced source block | Single source of the rule. Propagated into the five persona commands, their five mirrored `SKILL.md` files, and `skills/git-discipline/SKILL.md` — eleven destination files — by `tools/sync-personas-conduct.sh`. |
| `skills/git-discipline` | skill | Shapes conversational behaviour: explicit order required, one end-of-task offer, message hygiene. |
| `hooks/check-git-discipline.sh` | PreToolUse hook | Denies any `git push`, in any form, outright. For `git commit`, blocks messages carrying `Co-Authored-By: Claude`, "Generated with Claude Code", 🤖, or a `Claude-Session` / `claude.ai/code/session` link. `git add` and clean `git commit` messages pass. |
| `hooks/check-git-discipline-antigravity.sh` | PreToolUse hook (Antigravity) | Same rule, JSON decision contract, plus `gemini` and `antigravity` signature variants. |
| `/mazer-verify-git-config` | command | Doctor: verifies and optionally patches an account's `settings.json` for `attribution` suppression (`commit: ""`, `pr: ""`, `sessionUrl: false`) and a `deny` list containing `Bash(git push:*)` and nothing else git-related. Defaults to `$CLAUDE_CONFIG_DIR`; accepts an explicit config dir as argument. Does no filesystem discovery. |

### Dependencies

The hook scripts and the doctor command require `jq` and a POSIX-compatible
`bash` + `grep -E`. Both are present in any standard Linux/macOS development
environment.

Without `jq` the hooks cannot parse the tool payload. They then fall back to
matching the raw payload: if it contains a `git commit` or a `git push`,
the command is blocked with a message telling you to install `jq`;
otherwise it is allowed. Earlier versions blocked every Bash command in
this situation, which was proportionate when the hook gated every git
verb and is not proportionate now that it only validates commit messages
and blocks push.

### Recommended onboarding (new machine or new account)

1. Install the plugin: `claude plugin install mazer-core@mazer-ai-plugin`.
2. Run `/mazer-verify-git-config` in any workspace where the plugin is
   enabled. Confirm the detected `$CLAUDE_CONFIG_DIR`, review the diff,
   apply the patch. If you keep several accounts in separate config dirs,
   run it once per dir, passing the dir explicitly:
   `/mazer-verify-git-config /path/to/that/config-dir`. The command never
   enumerates accounts on its own — folder layout is machine-specific and a
   glob that matched nothing would report a false "conforms".
3. Restart Claude Code so the new permissions and hook registration take
   effect. A session already running may still hold the old values.
4. Add the subagent-coverage line below to any client workspace's
   `CLAUDE.md` where you want the rule to reach `Agent`-dispatched
   subagents.

### Subagent coverage snippet

Skills triggered by description do not propagate to subagents invoked via
the `Agent` tool. To extend the rule, add this to the client workspace's
`CLAUDE.md`. It is an English restatement of `personas/_git-policy.md`,
maintained by hand — this README is deliberately outside the sync tool's
scan, because it documents the marker syntax with placeholder paths that
would otherwise be matched and fail to resolve. Update it whenever the
source block changes.

```markdown
Git operations in this workspace follow the `git-discipline` rule from the
`mazer-core` plugin. Claude runs `git add` and `git commit` only on an
explicit present-tense order in the current turn, may offer a commit once
when a task is finished, and never runs `git push`. Commit messages must
never include `Co-Authored-By: Claude`, `Generated with Claude Code`, 🤖,
or a `Claude-Session:` / `claude.ai/code/session` link — including when a
harness attribution attachment supplies that text.
```

### Daily flows

**Default — your normal session.**
You ask Claude to do work; Claude does it and reports what changed. It may
offer the commit once. You either accept, or commit yourself.

**Delegating a commit.**

```
You:    "commite com mensagem 'feat: <description>'"
Claude: runs git add + git commit with the requested message.
```

No preliminary command is needed. If the message carries an AI-authorship
mark, the hook blocks it and Claude rewrites the message.

**Blocking git in one repository.**
Add a `deny` rule to that repository's `.claude/settings.json` (committed)
or `.claude/settings.local.json` (untracked):

```json
{
  "permissions": {
    "deny": ["Bash(git add:*)", "Bash(git commit:*)"]
  }
}
```

`deny` beats `allow` at every level and cannot be overridden in-session.

**Multi-account.**
If you run multiple Claude accounts with custom `$CLAUDE_CONFIG_DIR`,
`/mazer-verify-git-config` always prints the detected directory before any
write. Abort if it shows the wrong account.

### Known limitations

- `permissions.deny` entries use prefix matching and can in principle be
  bypassed (e.g. `bash -c "git commit"`). Since the hook does not gate
  `git add`/`git commit` staging, per-repository blocking of those two
  verbs rests on this `permissions.deny` mechanism alone. It is a
  discipline aid, not a security boundary — the same non-goal the original
  design declared. `git push` is different: it is denied by the hook
  itself, in any form, in addition to the account-level `deny` rule.
- The hooks match the signature patterns against the whole command line,
  not against a parsed `-m` argument. A commit message that legitimately
  quotes one of those strings is blocked; run that commit yourself.
- If you disable `mazer-core` in a particular workspace, the hooks stop
  firing there, but the `settings.json` `deny` entries still apply.

### Keeping these docs current

This README is the source of truth for end-user behaviour of the
git-discipline tooling. When you change `personas/_git-policy.md`,
`skills/git-discipline/`, either `hooks/check-git-discipline*.sh`, or
`/mazer-verify-git-config`, update the table, the flows and the subagent
snippet in this section in the same change.

## Code Reviewer & DevOps Integration (Azure DevOps, GitHub, Jira, Redmine)

The `/mazer-code-reviewer` persona orchestrates the complete Pull Request review lifecycle:
1. Gathers context: PR metadata, git local diff, repository pipelines (`.azure-pipelines/`, `*.eyml`, `*.yml`), and tickets (Jira, Redmine, or Azure DevOps Work Items).
2. Presents a concise, jargon-free technical summary in the terminal.
3. Conducts an interactive item-by-item triage: presents proposed inline or general comments and waits for user confirmation (`[p]ost`, `[e]dit`, `[d]iscuss`, `[s]kip`).
4. Solicits and records final PR status/vote upon explicit user decision.

### Platform Helpers (`scripts/`)

| Script | Purpose |
|---|---|
| `scripts/ado.py` | Standalone Python 3 CLI for Azure DevOps Server (2019 / Dev17 on-premise and modern). Supports PR viewing, work items (`workitem <id> --comments` also returns the item's comments), inline/general comments (`threadContext`), and voting. |
| `scripts/tickets.py` | Standalone Python 3 CLI for querying Jira and Redmine issues by ID or URL; `get --comments` also returns the ticket's comments. |
| `scripts/explain_render.py` | Standalone Python 3 renderer for `/mazer-explain`. Validates a document JSON spec and generates the HTML page (`--format html`) or a Confluence fragment (`--format confluence`). A page with sequence, flow, state, data model, class, graph or timeline figures loads Mermaid and its ELK layout from jsDelivr, at exact versions. A page with process figures loads `bpmn-js` from jsDelivr, at an exact version with an integrity check. A page with walkthrough figures carries a short script of its own and loads no library. Each page names only the libraries it uses in its content policy. With `--json`, an HTML render also reports `reading_minutes`, `reference_minutes` and `points_minutes`. `--delta-from <before.json> --input <after.json> --out <file>` writes the sentences that changed between two versions of a document and prints `{"changed": N}`, without validating or rendering. `--reader-text --input <document.json> --out <file>` writes the text the fresh reader receives, with its fixed labels in the document language, without validating or rendering. |

### Flexible Configuration Resolution (`devops.json`)

To avoid hardcoded paths and support multi-machine setups (e.g., configurations synced via Google Drive):
1. **Explicit argument:** `--config /path/to/devops.json`
2. **Environment variable:** `MAZER_DEVOPS_CONFIG`, `MAZER_CONFIG_PATH`, or `AZURE_DEVOPS_CONFIG` (e.g. `export MAZER_DEVOPS_CONFIG="/home/mazer/Google Drive/Config/devops.json"`)
3. **Project pointer file:** `.mazer.json` in the project root containing:
   ```json
   {
     "config_path": "/path/to/your/synced/devops.json"
   }
   ```
4. **Fallback:** `~/.config/mazer/devops.json`

Example `devops.json` (multi-host para todos os serviços):
```json
{
  "azure_devops": {
    "hosts": {
      "devops.clientA.com": {
        "pat": "your-personal-access-token",
        "insecure_ssl": false,
        "api_version": "5.0"
      },
      "dev.azure.com": {
        "pat": "your-cloud-pat",
        "api_version": "6.0"
      }
    }
  },
  "jira": {
    "hosts": {
      "jira.clientA.com": {
        "base_url": "https://jira.clientA.com",
        "email": "user@clientA.com",
        "token": "api-token-A",
        "projects": ["PROJ", "APP"]
      },
      "company.atlassian.net": {
        "base_url": "https://company.atlassian.net",
        "email": "user@company.com",
        "token": "api-token-B",
        "projects": ["CORE", "WEB"]
      }
    }
  },
  "redmine": {
    "hosts": {
      "redmine.clientA.com": {
        "base_url": "https://redmine.clientA.com",
        "api_key": "clientA-redmine-key",
        "insecure_ssl": false
      },
      "redmine.clientB.org": {
        "base_url": "https://redmine.clientB.org",
        "api_key": "clientB-redmine-key"
      }
    }
  }
}
```

## Integration of `/mazer-explain` across personas

- **Standalone:** `/mazer-explain [--pr=<id> | <a>..<b> | branch]` explains a diff, a code change or a Pull Request. It replaces the former `/mazer-explain-diff`.
- **In `/mazer-code-reviewer`:** `--explain` on complex PRs runs `/mazer-explain` on the PR before the item-by-item triage.
- **In `/mazer-engineer`:** `--handoff` offers `/mazer-explain` on the delivered branch, as handoff documentation for the team and the PR description.

## Pedagogical documents (`/mazer-explain`)

Builds a document that helps you understand a target before you review, approve or implement it. It teaches; it does not review. Technical review stays with `/mazer-code-reviewer`.

### Targets

Five targets, detected from the argument or asked when ambiguous:

- Pull Request (GitHub or Azure DevOps)
- Branch, or a range `<a>..<b>` (base `<a>`, analyzed ref `<b>`; the diff is `git diff '<a>..<b>'`)
- Spec
- Plan
- Ticket (Jira, Redmine or Azure Boards), either in refinement or in implementation

A spec or plan that names more than one repository gets a question about which ones are affected; the writer and the verifier read each of them at its own ref. When commits exist after the spec or plan was committed, the triage asks which code version to start from. The version of that commit uses restricted reading, and for the other repositories the suggested ref is the last commit before that date, which you can correct.

### Formats

Available now: **text** (chapters, each concept chapter opening with a plain-language summary), **diagrams** (sequence and flow figures generated from structured data and drawn by Mermaid, with flowchart notation in flow figures, and state, entity-relationship, class, graph (C4, dependencies, data flow, deployment, lineage and concept maps, chosen with `notation`) and timeline figures drawn the same way, from structured fields with every label sanitised before it reaches the Mermaid source, and BPMN process figures, with lanes, gateways and returns, for a process that crosses more than one actor or system, whose BPMN 2.0 and layout come from the renderer and are drawn by `bpmn-js`, keeping the bpmn.io watermark its license requires; without network, or when a drawing fails, the page keeps the HTML and CSS version; and walkthrough figures, in which the reader steps through one path of a process (a migration, a queue, a retry, a pipeline) with Previous, Next and step numbers, seeing the state at each step as up to 3 small tables; the renderer compares each step with the previous one, marks every new or changed cell with colour and the word "mudou" and writes a sentence for each table, row or column that left, so the writer marks nothing; nothing is executed, and without JavaScript every step is shown in sequence; with `--format confluence` the renderer produces tables and a list, although Confluence is not a destination in this version), **points to verify** (an optional top-level `points` list of chapter and text pairs, shown in a section of its own after the last chapter, with the attention icon; each chapter keeps only a generated mark with the count and a link; with `--format confluence` the section is a list without the mark), **interaction** (optional HTML, CSS and JavaScript snippets written for the document, such as simulating input states and seeing which rule refuses them; a linear sequence of states uses the walkthrough figure instead. Each snippet runs in an `iframe` with `sandbox="allow-scripts"`. The content policy accepts only its own CSS and JavaScript. The renderer refuses the direct form of nested frames, `preconnect`, `prefetch` and WebRTC. It does not catch obfuscated forms. The verifier reads the code. with `--format confluence` the renderer produces the title and the description) and **quiz** (two optional, independent blocks: initial questions at the top, read before the content, and final questions after the last chapter, answered after reading; each block has its own result, review list and pass state, with per-answer explanations, a link back to the chapter on a wrong answer, and retry). Diagrams are recommended by default; interaction is an additional format, recommended only when it shows a relation that text and a static figure do not. **Video** is an additional format, described in the "Video" section below. A micro-world is a later phase and is not offered yet. The page calls the content "este documento", never "aula".

The writer and the verifier receive the source and the rules as files in the scratchpad. `explain_render.py --write-rules writing|verification --formats text,quiz,diagram,interactive --out <file>` writes the rules from `personas/` without markers, so the orchestrator never pastes them into a prompt.

When the Risk indicator is medium or high, the document carries a consequences chapter: who depends on what changes and what they would see, with the file behind each link. It describes and never judges, and it says how the dependents were found and what that search cannot reach. A dependency graph is drawn only with three or more dependents or an indirect chain, up to eight nodes, with the consequence on every edge. There is no risk panel: judging a change belongs to `/mazer-code-reviewer`.

A figure wider than the reading column takes the width it needs, up to the window, and scrolls inside its own container only when the window cannot fit it. The validator refuses a BPMN figure wider than 1222px, which fits a 1280px window, and one with no decision, parallelism or return: a linear list of steps belongs in a table.

### Document size

The triage estimates 220 words per chapter, 60 per question and 30 per figure, at 200 words per minute, plus 1 minute per interaction. A document more than 20% above the agreed duration goes back once to the writer for cuts, before verification, and delivery reports any difference that remains.

A document JSON written before this version is refused when rendered again, because of the prefix rule, so it must be regenerated; the HTML already produced stays valid. There is no migration. The points to verify are not part of the chapter text, so `reading_minutes` does not count them. The renderer reports their reading time apart, as `points_minutes`, at the same 200 words per minute, and delivery reports it when the document has points. The agreed duration does not include them. The validator refuses a `body` paragraph or list item that starts with "Ponto para verificar:", with or without bold, and tells the writer to use `points`.

Short text applies only when complexity is low, with every indicator at `low`: the document then reads faster than the diff, and steps merge into one chapter. With `Size` (`Tamanho` in pt-BR) low and another indicator above it, the ceiling is 4 to 6 chapters, and the limits of 5 final questions and 2 figures still apply.

### Explanation arc and reference chapters

The writing rules give every document the same arc: it opens with the real symptom or question of the target, brings the single example in slowly, advances one step per chapter, states the central idea in plain words, names the formula or code only after the reader has seen what it names, and closes by answering the opening problem with the same example. The narrative sets the internal order of the build-up. A hook is never artificial expectation; the language register forbids suspense.

Each key decision shows the naive approach, where it fails and what fixes it, with the inference mark when the source does not record it. Chapters with a key idea end by restating it in other words. Before writing, the writer tests every chapter against `analysis.insight`: what does not serve it is cut or becomes a reference chapter. When a document runs over its duration, the cut removes a whole idea, an extra example or a detour instead of shortening every sentence.

A reference chapter is `chapters[].reference: true`. The page shows it closed, with a `Consulta` label on the title and in the index, an index link opens it, and `reading_minutes` does not count it. It cannot have quiz questions, cannot be a `concept` chapter, and at least one chapter must not be a reference, and a reference chapter comes after every chapter that is not one. A question is answered in the `plain` or `body` of the chapter that holds it, never only in `points` or in a reference chapter. With `--format confluence` it renders as a normal chapter with the label in its title. The verifier checks it like any other chapter and also flags a naive approach, failure or objection presented as fact without a source or inference mark, a restatement that changes the key idea, and an outcome the target does not deliver.

### Narratives

Four narratives, with a recommendation and its reason shown for each change: problem and solution, a single example from start to finish, before and after, predict and check.

### Destinations

- Local HTML: always generated.
- Claude Artifact: offered only when the `Artifact` tool exists in the session.

Confluence is outside this version: a request for it is answered with that notice and the run continues with local HTML. The `--format confluence` option of the renderer and its tests stay for the phase in which the destination returns.

The external destination is confirmed on every run. Nothing is published outside the machine without that confirmation.

### Content verification

The JSON validator checks shape and the fresh reader checks clarity; neither compares the document with the source. So every document goes through a verifier, after validation and before the reader review:

- A new subagent, with neither the conversation nor the writing history, checks claims against the source, recomputes desired against obtained effects on default values, tries to answer each question from its stem, names and common sense, reasons whether each `local_checklist` step would fail on full or partial reversal, and flags text pointing to `analysis` fields the page does not show.
- It reads and does not execute code, does not change the JSON, and writes findings to a text file. The orchestrator passes that file's path to the writer without reading it.
- Each finding is `[material]` (wrong fact, wrong marked answer, effect the calculation does not support, question answerable from its stem) or `[minor]`. Only a material finding opens a correction cycle; an open cycle fixes both kinds. The verifier answers `Findings: <material> material, <minor> minor`, and delivery reports how many minor findings remain. `complexity.preview` is not checked; a wrong preview reason is corrected by a `complexity.final` entry.
- The full verification runs once, on the first version. Up to 2 correction cycles, each followed by a new verifier that checks only the sentences the cycle changed (`--delta-from` against the `.valid` copy) and the material findings of the report that opened the cycle. Material findings that remain go to `provenance.open_checks`, written by the writer, shown as a warning on the page and listed at delivery.
- Reader rounds rewrite verified text, so when any round ran, a new verifier checks only the sentences that changed. With a material finding, there is one correction cycle and a second check of what that cycle changed; what remains goes to `provenance.open_checks`. This check opens no new reader round.
- A later correction from the sensitive data check or a destination change does not reopen verification, because it swaps values for markers; the delivery says so.
- Where the subagent tool takes a model, the writer and the verifier use the most capable one available; the reader review keeps the default. Without subagents, verification runs in the session and is reported as not independent.

### Where documents are saved

Each run creates a permanent folder, `~/.local/share/mazer-ai-plugin/mazer-explain/<date>-<target>/` (or the same path under `$XDG_DATA_HOME`, when it is absolute), with the page and a copy of the JSON. A second run on the same day for the same target gets a `-2`, `-3` suffix; earlier folders are never touched. The folder is created with mode `0700`, because the content may come from client work.

To use another folder, set the plugin option `explain_output_dir` in `/config` (plugin options). Empty keeps the default. Working files (source, rules, reports, the working JSON) stay in the session scratchpad. Nothing is deleted automatically; clean old folders yourself.

### Language and audience

The document is written in Portuguese (`pt-BR`), English (`en`) or Spanish (`es`). `--lang=pt-BR|en|es` sets it. Without the argument, the triage follows the language of the request: Portuguese gives `pt-BR`, Spanish gives `es`, anything else gives `en`. The page, the generated sentences, the quiz feedback and the labels of the fresh reader's text file follow that language; the error messages and command-line output of the scripts stay in Portuguese, while the rules and the subagent prompts are in English. A document without `lang` is `pt-BR`, and one without `audience` is `technical`, so existing JSON files render as before. The language register rules apply to all three languages; the word lists are written for Portuguese only.

The triage asks who the document is for right after the complexity summary, in every run, unless the request names the level or passes `--audience=technical|expert|mixed|non_technical`. The levels are `technical`, `expert` ("Técnico com contexto"), `mixed`, `non_technical` and `other` (free text, kept in `audience_note`).

`expert` is for a reader who already knows the stack, the system, the concepts and the request, such as a reviewer of the PR. The document becomes a direct walkthrough of the implemented flow: a first chapter with the flow figure and a numbered list of every stage with its file and function, a chapter only for each stage with a decision, branch, edge case, divergence or risk, and a request × code × test table when there is an original request. Context, intuition, concept chapters, analogies and the initial quiz are left out; evidence, inference labels, the consequences chapter and the content verification stay. The triage skips the concepts and narrative questions, recommends text and diagrams, and the fresh-reader review does not run. The video defaults to 2 minutes and follows the flow stage by stage. Natural language such as "direto", "já conheço o contexto" or "só o fluxo" also selects it.

A non-technical audience changes the structure. The question axes and the provenance layout change for every target; the closing changes only for a PR or branch:

| Part | Technical | Non-technical |
|---|---|---|
| Closing | Technical closing for the target | PR or branch: "What changes for the people who use the system" (`user_impact`); spec, plan and ticket keep their closing |
| Question axes | Axes of the technical document | `purpose` and `effect` |
| Source lists | Open in the provenance section | Collapsed in the provenance section |

The orchestrator records how the content check ended in `provenance.verification` (`concluded`, `not_concluded` or `in_session`) and copies the JSON to the document folder; the renderer validates the value.

Only the Linux flow has been tested. Python 3.7+ and Chrome discovery for macOS and Windows exists in this version but is untested there; outside Linux, the delivery says so. The scripts run with `-X utf8`, so their output is UTF-8 on Windows too.

### Video

A local video, narrated and subtitled, generated on your machine. It is offered in the triage as a format and its destination is the local page only; it is not offered for Claude Artifact or Confluence in this version, nor in a harness without subagents.

- **Modes.** "Video with page" (the default) or "video only".
- **Duration.** 1 to 6 minutes, 3 by default; `--video-minutes N` sets it. A video measured at more than 6 minutes is never rendered.
- **Recommendation.** The triage recommends the video with two or more high indicators, or with a concept marked as a chapter. For a spec or a plan, only with high complexity. Otherwise it is available without a recommendation.
- **Outputs.** In the document folder: `explain-<target>.mp4`, `.vtt`, `.srt`, `.script.json` and `.script.html`. Working files stay in the session scratchpad.

#### What you install

The tool never installs Python, Node or ffmpeg. You install them, and the environment check ("O que falta") prints the command for your system:

- Python 3 with `venv`, or `uv`.
- Node 22 or newer, from nodejs.org, NodeSource or nvm. The tool also finds a Node 22+ installed with nvm.
- ffmpeg and ffprobe, both from the system.
- On Linux, `unshare` and `ip` (util-linux and iproute2) give the network block described below.

| System | Command |
|---|---|
| Debian / Ubuntu | `sudo apt install python3-venv ffmpeg`; Node 22+ from nodejs.org or NodeSource, because the apt `nodejs` is older |
| Fedora | `sudo dnf install python3 nodejs ffmpeg` |
| Arch | `sudo pacman -S python nodejs npm ffmpeg` |
| macOS | `brew install python node ffmpeg` |
| Windows | `winget install Python.Python.3.12 OpenJS.NodeJS.LTS Gyan.FFmpeg` |

#### Tools folder

`$XDG_DATA_HOME/mazer-ai-plugin/video/` when `XDG_DATA_HOME` is absolute, otherwise `~/.local/share/mazer-ai-plugin/video/`. It holds the Python environment, HyperFrames 0.9.9, the Kokoro voice model and voices, the audio cache and `perfil.json`. It takes about 740 MB with the optional bundled Chrome and about 480 MB without it (522 MB measured on disk without Chrome). Nothing is downloaded until you approve the list shown, with name, origin and size of each item. The bundled Chrome is optional: the system Chrome works, about 1.8 times slower.

#### Network

- **Linux.** The render runs in `unshare -rn`, with no network, when the system allows it. Otherwise a warning says there is no system block.
- **macOS and Windows.** There is no system block in this version, only the static check of the composition, which runs before every render. Chrome itself contacts Google hosts (updates, gstatic) during a render, whatever the composition contains.
- HyperFrames writes render ids and dates to `~/.hyperframes/config.json`. This file holds no document content.

#### Configuration

The `aula` section of `devops.json` (see "Flexible Configuration Resolution" above). Without it, the defaults below apply. Only `aula` is read; no other section is used.

```json
{
  "aula": {
    "video": { "engine": "hyperframes", "resolution": 1080, "chrome": "auto" },
    "tts": {
      "provider": "kokoro",
      "voices": { "pt-BR": "pf_dora", "en": "af_heart", "es": "ef_dora" },
      "pronunciations": { "pt-BR": { "deploy": "diplói" } }
    },
    "llm": { "provider": null }
  }
}
```

- `resolution`: `1080` or `720`. `chrome`: `auto`, `bundled` or `system`.
- A `tts.provider` other than `kokoro`, or a filled `llm.provider`, gives a warning and the defaults apply.
- The default voices are `pf_dora` (pt-BR), `af_heart` (en) and `ef_dora` (es), changeable per language. The voice keeps a metallic sound in this version. Pronunciation fixes go in `aula.tts.pronunciations`, per language.

#### Testing

Nothing in the video flow has been tested outside Linux.

### Arguments

`/mazer-explain` is the only command of the family. Arguments `--format` (`text`, `quiz`, `diagram`, `interactive`, or a combination such as `--format=text,diagram,quiz`), `--narrative`, `--audience` (`technical`, `expert`, `mixed` or `non_technical`), `--destination` (`html` or `artifact`) and `--lang` (`pt-BR`, `en` or `es`) skip the matching triage questions. `--format=quiz` means quiz only, unless the user asks for more. Without `--format`, the triage asks. Natural-language arguments also work, for example `/mazer-explain PROJ-123 quiz artifact`, and Portuguese words such as `texto`, `diagrama` and `interação` are mapped to the format values. With `quiz`, the flow still asks how many initial and final questions, unless the user already gave a value, for example "sem perguntas finais".

## Language register review

The register in `personas/_language-register.md` governs the prose of every
surface it is injected into. Injection governs generation only weakly, and an
author auditing their own text is not an independent reviewer, so the register
also has a post-hoc auditor:

| Component | Role |
|---|---|
| `personas/_language-register.md` | the nine rules, written in English with Don't/Do pairs, plus a pt-BR section and the output language rule — source of truth |
| `agents/mazer-language-reviewer.md` | read-only auditor; reports each finding with a proposed rewrite, classified `VIOLATION` or `BORDERLINE` |
| `commands/mazer-language-review.md` | entry point; resolves the target, dispatches the agent, applies approved rewrites |

Scope is deliberately narrow: the auditor checks the nine rules and nothing
else. Grammar, spelling, document structure and factual accuracy are out of
scope, listed explicitly in the agent body, because without that boundary the
audit drifts into copyediting and the report stops being usable.

### Register structure and output language

`personas/_language-register.md` has three parts:

- `## Register — how to write`: the nine rules, in English, each with Don't/Do pairs.
- `### Portuguese (pt-BR) patterns`: applies only to text written in pt-BR. It keeps the original Portuguese pairs and word lists.
- `## Output language`: text for the user is written in the user's language. When the user has written no prose, that language comes from the user's earlier messages, then from the material the user pointed to; without either, the surface asks once. Text for a third party, or stored in a repository, follows an explicit instruction first, then the project's `CLAUDE.md`, then the language of the destination. The user's language is only the default offered in a question. Without an explicit instruction, the command asks once per destination when `CLAUDE.md` and the destination are in different languages, when the destination mixes languages, or when neither settles the language; an agent states the doubt in its report instead.

The command and the agent exchange the report through fixed English labels (`Excerpt`, `Rewrite`, `VIOLATION`, `BORDERLINE`), whatever the language of the audited document.

The mazer-explain family (`commands/mazer-explain.md` and `personas/explain-*.md`) is written in English too. The generated document, page and video still come out in the language of `--lang` and of the request.

### Calibrating the auditor

Two fixtures, each with its answer key in a separate file so the fixture does not hand the answers to the agent:

| Fixture | Answer key | Language |
|---|---|---|
| `tests/fixtures/register-smoke.md` | `tests/fixtures/register-smoke.expected.md` | pt-BR |
| `tests/fixtures/register-smoke.en.md` | `tests/fixtures/register-smoke.en.expected.md` | English |

Each seeds eleven violations covering all nine rules, plus a control paragraph that uses domain-justified intensity, dead technical metaphor, a real invariant, a file path, and an ADR reference described once and cited again without the description.

```bash
# choose "Do not apply" at the end — the fixture must stay in violation
/mazer-core:mazer-language-review plugins/mazer-core/tests/fixtures/register-smoke.md
/mazer-core:mazer-language-review plugins/mazer-core/tests/fixtures/register-smoke.en.md
```

The auditor passes when it finds all eleven seeded violations and produces no
finding in the control paragraph. Run it again after editing any rule: a
control excerpt that starts producing findings means the new rule is too broad.

There is no automated test — prose judgement is not mechanically checkable
without a false-positive rate that would make the check noise.

## Maintenance — editing shared persona content

The persona family commands (`mazer-engineer`, `mazer-code-reviewer`,
`mazer-po`), the reporting agents, and select skills inline shared content
from source files at build-time:

| Source | Marker | Injected into |
|---|---|---|
| `personas/_base-conduct.md` | `BASE-CONDUCT` | the 4 commands that load personas (`mazer-engineer`, `mazer-code-reviewer`, `mazer-po`, `mazer-explain`) and their 4 mirrored `SKILL.md` files — 8 files |
| `personas/_language-register.md` | `LANGUAGE-REGISTER` | the same 4 commands and 4 mirrored `SKILL.md` files, `commands/mazer-language-review.md` and its `SKILL.md`, `agents/mazer-language-reviewer.md`, `agents/mazer-php-comment-reviewer.md` — 12 files |
| `personas/po-toolkit.md` | `TOOLKIT` | `commands/mazer-po.md` |
| `personas/explain-analysis.md`, sections `#language`, `#complexity`, `#fresh-reader-review` | `EXPLAIN-ANALYSIS-LANGUAGE`, `EXPLAIN-ANALYSIS-COMPLEXITY`, `EXPLAIN-ANALYSIS-FRESH-READER` | `commands/mazer-explain.md` and `skills/mazer-explain/SKILL.md` |
| `personas/explain-format-text.md`, section `#document-length` | `EXPLAIN-FORMAT-TEXT-LENGTH` | `commands/mazer-explain.md` and `skills/mazer-explain/SKILL.md` |
| `personas/_git-policy.md` | `GIT-POLICY` | the 5 commands (`mazer-engineer`, `mazer-code-reviewer`, `mazer-po`, `mazer-explain`, `mazer-language-review`), their 5 mirrored `SKILL.md` files, and `skills/git-discipline/SKILL.md` — 11 files |

`_base-conduct.md` covers interaction (asking, one item at a time, not closing
decisions, handing over manual steps one at a time), so it reaches only the
conversational personas.
`_language-register.md` covers how the prose itself is written, so it also
reaches read-only agents that emit a report. To extend the register, add the
rule with a concrete Don't/Do pair — an abstract rule with no contrast does not
change behaviour.

The `mazer-explain` rules are not inlined whole. Its subagents receive their
rules from `explain_render.py --write-rules`, which reads every
`personas/explain-*.md` file at run time and writes the rules file for each
subagent. The command keeps only the four sections its own steps use, so the
rest costs no context in the orchestrating session. On a harness without
subagents, the command tells the session to read the rules file it wrote.

After editing any source, run the sync script and commit:

```bash
tools/sync-personas-conduct.sh
```

The script processes any `<!-- NAME BEGIN — synced from <path> -->` ...
`<!-- NAME END -->` marker pair in the markdown under any plugin's
`commands/`, `agents/` or `skills/` directory, replacing the content between
markers with the source file's content. A path ending in `#<anchor>` copies
one section only: the heading whose slug is the anchor (lowercase, accents
dropped, other characters as `-`), down to the next heading of the same or a
higher level. Exactly one heading must match, or the script stops with an
error. Idempotent (re-running with no source change is a no-op). READMEs and `docs/` are outside the scan on purpose: they
document the marker syntax with placeholder paths that would not resolve.

Why build-time (not runtime `` !`cat` ``): Claude Code's "allowed working
directories" policy blocks runtime bash injections from reading files outside
the session cwd — which is the case when the plugin is installed via the
marketplace and the user runs it from a different workspace. Inlining at
build-time makes commands self-contained at runtime.
