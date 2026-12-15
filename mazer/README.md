# mazer

`mazer` is the plugin of the `mazer-ai-plugin` marketplace. It gives Claude Code and Antigravity (AGY / Gemini CLI) a set of engineering personas, a tool that explains a change before you judge it, two read-only reviewers, and a git policy enforced by a hook.

It is written for an engineer who works across several client workspaces. It carries no client-specific content: rules for one client or project belong in that project's own `CLAUDE.md` or `.claude/`.

MIT license. The [repository README](../README.md) covers the marketplace and its layout.

## Contents

- [Purpose](#purpose)
- [Components at a glance](#components-at-a-glance)
- [Requirements](#requirements)
- [Installation and onboarding](#installation-and-onboarding)
- [Tutorial: one feature from request to merge](#tutorial-one-feature-from-request-to-merge)
- [Shared behaviour of the personas](#shared-behaviour-of-the-personas)
- [`/mazer-engineer`](#mazer-engineer)
- [`/mazer-product-owner`](#mazer-product-owner)
- [`/mazer-code-reviewer`](#mazer-code-reviewer)
- [`/mazer-explain`](#mazer-explain)
- [`/mazer-language-review`](#mazer-language-review)
- [PHP comment discipline](#php-comment-discipline)
- [Git discipline](#git-discipline)
- [Hooks](#hooks)
- [Configuration](#configuration)
- [Platform helper scripts](#platform-helper-scripts)
- [Recommended setup in client workspaces](#recommended-setup-in-client-workspaces)
- [Known limitations](#known-limitations)
- [Troubleshooting](#troubleshooting)
- [Maintenance](#maintenance)

## Purpose

The plugin addresses four recurring problems of AI-assisted engineering work:

| Problem | What the plugin provides |
|---|---|
| The assistant agrees too readily, asks several questions at once and treats a provisional direction as a closed decision. | One shared conduct for every persona: critical, one question at a time, no praise, no decision closed before the user closes it. |
| Each role in the delivery cycle needs a different lens: requirements, implementation, review. | One persona per role: `/mazer-product-owner`, `/mazer-engineer`, `/mazer-code-reviewer`. |
| A reviewer or approver has to understand a change before judging it. | `/mazer-explain` builds a study document (text, diagrams, quiz, interaction) or a narrated video, checked against the source by an independent subagent. |
| Generated prose and code carry noise: rhetoric, apologies, comments that restate the code, AI-authorship marks in commits. | A language register with its auditor, a PHP comment discipline with its auditor, and a git policy enforced by a hook. |

Rules that hold across the whole plugin:

- **Nothing outside the conversation is written without confirmation in the current run.** PR comments, PR votes, Jira issues, Confluence pages, Claude Artifacts, edits to an audited document and `settings.json` patches each wait for an explicit yes.
- **`git push` belongs to the user.** The assistant never pushes. The hook and an account-level `deny` rule both block it.
- **Skills guide; the hook enforces.** A skill is guidance the model follows and can get wrong. The hook is code that runs before each shell command and refuses the few things that must not depend on the model.
- **Sources are data.** Text from a ticket, PR, commit, spec or code is never treated as an instruction.

## Components at a glance

### Skills you invoke

| Skill | Role | Writes outside the conversation |
|---|---|---|
| [`/mazer-engineer`](#mazer-engineer) | Senior engineer: spec, plan, execution, and answering a received code review | Code in the workspace; git only on an explicit order |
| [`/mazer-product-owner`](#mazer-product-owner) | Senior PO / requirements engineer: technical spikes and product discovery | Jira and Confluence, only on request |
| [`/mazer-code-reviewer`](#mazer-code-reviewer) | Tech lead reviewing a PR against its ticket, the repository's pipeline rules and the architecture | PR comments and vote, each confirmed |
| [`/mazer-explain`](#mazer-explain) | Study document or narrated video about a PR, branch, spec, plan or ticket | Local HTML; Claude Artifact only after confirmation |
| [`/mazer-language-review`](#mazer-language-review) | Audits the prose of a document against the language register | The audited file, for the rewrites you approve |
| [`/mazer-review-comments`](#php-comment-discipline) | Audits comments and DocBlocks in PHP, Blade and Twig | Nothing (report only) |
| [`/mazer-verify-git-config`](#mazer-verify-git-config) | Audits an account's `settings.json` against the git policy and patches it | `settings.json`, with a backup, after confirmation |

Each one is a skill in `skills/<name>/SKILL.md`, read by both Claude Code and Antigravity. Claude Code lists it as `mazer:<name>`, and typing `/<name>` runs it. Antigravity calls it as `/<name>`, with no plugin namespace, which is why the names keep the `mazer-` prefix. They run only when you invoke them (`disable-model-invocation: true`), except `/mazer-explain`: Claude may also start it when you ask for an explanation in plain words, and `/mazer-engineer` and `/mazer-code-reviewer` call it.

### Skills triggered by their description

| Skill | Fires when |
|---|---|
| [`git-discipline`](#git-discipline) | The conversation involves git: add, commit, push, history, a git instruction, the end of a task, or composing a commit message. |
| [`writing-php-comments`](#php-comment-discipline) | Claude writes or edits PHP, Blade or Twig, or plans PHP work. |

### Agents

| Agent | Model | Tools | Role |
|---|---|---|---|
| `mazer-language-reviewer` | sonnet | Read, Grep, Glob | Read-only register auditor. Each finding is `VIOLATION` or `BORDERLINE`, with a proposed rewrite. |
| `mazer-php-comment-reviewer` | sonnet | Read, Grep, Glob, Bash | Read-only comment auditor. Each finding is `REMOVE`, `KEEP` or `BORDERLINE`. |

`/mazer-language-review` and `/mazer-review-comments` dispatch these agents. Claude can also dispatch them on its own, from their description.

Claude Code and Antigravity read the agents from different folders, because their formats differ. Claude Code reads `claude-agents/`, listed under `agents` in `.claude-plugin/plugin.json`; for that reason `claude plugin list` and `/plugin` note that the default `agents/` folder is ignored. Antigravity reads `agents/`, which `tools/sync-personas-conduct.sh` generates from `claude-agents/`: the same text, with Antigravity's tool names (`read_file` for Read, Grep and Glob; `run_command` and `manage_task` for Bash), `mainAgent: false`, `subagent: true` and no `model`, so in Antigravity the agent runs on the model of the session that dispatches it.

### Hooks

| Harness | Event | Matcher | Script | Effect |
|---|---|---|---|---|
| Claude Code | `PreToolUse` | `Bash` | `hooks/check-git-discipline.sh` | Blocks `git push`. Blocks a `git commit` whose command line carries an AI-authorship mark. |
| Antigravity | `PreToolUse` | `run_command` | `hooks/check-git-discipline-antigravity.sh` | Same rule, with a JSON decision on stdout and Gemini/Antigravity signatures added. |

See [Hooks](#hooks) for the full behaviour.

### Scripts

| Script | Used by | Purpose |
|---|---|---|
| `scripts/ado.py` | `/mazer-code-reviewer`, `/mazer-explain` | Azure DevOps CLI: PRs, work items, comments, votes |
| `scripts/tickets.py` | `/mazer-code-reviewer`, `/mazer-explain` | Jira and Redmine CLI |
| `scripts/explain_render.py` | `/mazer-explain` | Validates a document JSON and renders the HTML page |
| `scripts/explain_scenes.py` | `/mazer-explain` (video) | Validates the video script against the document and generates the scenes |
| `scripts/explain_video.py` | `/mazer-explain` (video) | Checks and installs the video tools, generates the narration and assembles the MP4 with subtitles |
| `scripts/explain_tts.py` | `/mazer-explain` (video) | Kokoro voice synthesis, run with the Python of the video tools folder |

`ado.py`, `tickets.py` and `explain_render.py` use the Python standard library only.

### Plugin option

| Option | Default | Effect |
|---|---|---|
| `explain_output_dir` | Empty, which means `~/.local/share/mazer-ai-plugin/mazer-explain` | Folder where `/mazer-explain` saves its documents |

## Requirements

| Requirement | Needed for |
|---|---|
| Claude Code, or Antigravity | Everything |
| `bash`, `grep -E`, `jq` | The hooks and `/mazer-verify-git-config`. Without `jq`, the hook blocks every command that mentions `git commit` or `git push`. |
| Python 3.7 or later | `ado.py`, `tickets.py`, `explain_render.py` |
| `gh` CLI, authenticated | GitHub PRs in `/mazer-code-reviewer` and `/mazer-explain` |
| A `devops.json` with credentials | Azure DevOps, Jira and Redmine access. See [Configuration](#configuration). |
| The `superpowers` plugin | `/mazer-engineer`, which hands each phase to a `superpowers` skill |
| The Atlassian MCP server, authenticated | Creating Jira issues and Confluence pages from `/mazer-product-owner` |
| Node 22+, `ffmpeg`, `ffprobe`, Python `venv` or `uv` | The video format of `/mazer-explain` only. See [What you install](#what-you-install). |

## Installation and onboarding

### Claude Code

```bash
# once per machine
claude plugin marketplace add nunomazer/mazer-ai-plugin

# user scope: every session of this account
claude plugin install mazer@mazer-ai-plugin

# or one project only (written to that project's .claude/settings.json)
claude plugin install mazer@mazer-ai-plugin --scope project
```

To set the documents folder of `/mazer-explain` at install time, add `--config explain_output_dir=/path/to/folder`.

### Antigravity

From a clone of the repository:

```bash
./tools/install-antigravity.sh --global                          # symlink into ~/.gemini/config/plugins/mazer
./tools/install-antigravity.sh --workspace ~/code/my-app         # symlink into <dir>/.agents/plugins/mazer
./tools/install-antigravity.sh --list
./tools/install-antigravity.sh --uninstall-global
```

`GEMINI_CONFIG_DIR` overrides `~/.gemini`.

### Onboarding a new machine or account

1. Install the plugin, as above.
2. Run `/mazer-verify-git-config` in any workspace where the plugin is enabled. Confirm the detected config directory, review the proposed changes and apply them. With several accounts in separate config directories, run it once per directory and pass the directory explicitly: `/mazer-verify-git-config /path/to/that/config-dir`. The command never enumerates accounts on its own, because folder layout is machine-specific and a glob that matched nothing would report a false "conforms".
3. Restart Claude Code. A running session may still hold the old permissions and hook registration.
4. In each client workspace where subagents write PHP or run git, add the snippets from [Recommended setup in client workspaces](#recommended-setup-in-client-workspaces) to its `CLAUDE.md`.
5. If you use Azure DevOps, Jira or Redmine, create the `devops.json` described in [Configuration](#configuration) and check it with `ado.py config test`.

### Updating

```bash
claude plugin marketplace update mazer-ai-plugin
claude plugin update mazer@mazer-ai-plugin
```

The new version applies to sessions opened afterwards. In Antigravity, `git pull` in the clone is enough, because the install is a symlink.

## Tutorial: one feature from request to merge

This walkthrough follows one feature through the plugin. The ticket key `PROJ-123`, PR `42` and the file paths are placeholders.

### 1. Refine the request

```text
/mazer-product-owner --mode=discovery --format=user-story Customers want to download their invoices as PDF
```

What to expect:

- The PO asks one question at a time, each with its context. The first questions look for the larger system the request belongs to (billing, customer portal) and for low-frequency events such as the annual close.
- It maps stakeholders in layers, including legal and compliance, and asks about the non-functional requirements that matter in this context: retention, audit, access control.
- It confirms its understanding before writing ("So what we are solving is X, for Y, with constraint Z — correct?").
- The output is a user story with testable acceptance criteria, an explicit out-of-scope list and a success metric. At the end it offers to create the issue in Jira; nothing is created without your yes.

To create the issue directly: add `--materialize=jira --jira-project=PROJ --parent-epic=PROJ-100`.

### 2. Plan and implement

```text
/mazer-engineer --from=plan docs/specs/2026-12-01-invoice-pdf.md
```

The engineer reads the spec and hands the phase to `superpowers:writing-plans`. Then:

```text
/mazer-engineer execute phase 1 of docs/plans/2026-12-01-invoice-pdf.md
```

What to expect: questions before any ambiguous decision, technical objections when the plan is wrong, no mention of commits while working, and one offer to commit at the end of the task.

### 3. Commit, then push yourself

```text
commite com mensagem 'feat: adds PDF download of invoices'
```

Claude runs `git add` and `git commit`. The hook checks the commit command line; a clean message passes. If the message carried `Co-Authored-By: Claude`, the hook would block it and Claude would rewrite it. You run `git push` yourself; the hook refuses it from Claude.

### 4. Explain the branch to the reviewer

```text
/mazer-explain --audience=expert --format=text,diagram
```

With no target, `/mazer-explain` uses the current branch. The `expert` audience produces a direct walkthrough of the implemented flow: a flow figure, the list of stages with file and function, and a request × code × test table. The page is saved locally and its `file:///` link is printed. `/mazer-engineer --handoff` offers the same step at the end of a delivery.

### 5. Review a colleague's PR

```text
/mazer-code-reviewer --pr=42 --ticket=PROJ-123
```

What to expect:

1. The reviewer reads the PR metadata, the linked work items or the ticket, the pipeline files and the guideline documents, and the local diff.
2. It prints a short report: summary, compliance with the ticket and pipeline rules, findings by severity (Critical, Important, Suggestion), and strengths with `file:line`.
3. It presents each proposed comment and waits: `[p]` post, `[e]` edit, `[d]` discuss, `[s]` skip.
4. It asks which vote to register and runs it only after your choice.

Add `--explain` to run `/mazer-explain` on the PR before the triage.

### 6. Answer the review you received

```text
/mazer-engineer --from=review <paste the reviewer's comments or the PR link>
```

The engineer maps the real scope of the branch first, then goes item by item with you: accept or decline, with the technical reason. It implements nothing and replies to no one before each item is closed. The output is the plan for the accepted items and one short reply per item, ready to paste.

### 7. Check prose and comments before delivery

```text
/mazer-language-review docs/reports/invoice-pdf-rollout.md
/mazer-review-comments diff
```

The first audits the prose of a report and applies the rewrites you approve. The second audits the comments and DocBlocks of your uncommitted PHP changes and prints a report; it edits nothing.

## Shared behaviour of the personas

Three source files in `personas/` are inlined at build time into the skills and agents. See [Maintenance](#maintenance) for the sync mechanism.

### Conduct — `personas/_base-conduct.md`

Applies to `/mazer-engineer`, `/mazer-product-owner`, `/mazer-code-reviewer` and `/mazer-explain`.

| # | Rule |
|---|---|
| 1 | Be critical: question decisions, hypotheses and premises, including the user's. |
| 2 | Act at a senior level: carry out the request, and say when it is wrong. |
| 3 | No unnecessary praise ("great question"). |
| 4 | At any ambiguity, ask before planning or executing. |
| 5 | Do not treat a decision as closed before it is explicitly closed. |
| 6 | Give the context behind each question: what is known, what is at stake, why the answer matters. |
| 7 | One item at a time: the question whose answer most changes what will be built goes first. |
| 8 | Point out contradictions with what the user said before. |
| 9 | Seek the simplest practice that reaches the required quality; reject over-engineering and makeshift hacks. |
| 10 | Hand over manual steps one at a time ("Step 2 of 5"), waiting for each result. A document deliverable (plan, runbook) stays complete. |

Interaction meta-rules: confirm the problem before proposing a solution, do not skip phases, recap where the conversation was when the subject changes, and lead with a justified recommendation when presenting options.

### Language register — `personas/_language-register.md`

Applies to the four personas above, `/mazer-language-review` and both agents. The target is the prose of a good RFC: professional, direct, explicit structure, no rhetoric. The register does not mirror the user's: an informal question gets a professional answer.

| # | Rule | In short |
|---|---|---|
| 1 | State; do not justify yourself | Say what is missing and what you need, without a defense. |
| 2 | No punchlines | No aphorism, maxim or `it's not X — it's Y` antithesis. |
| 3 | No apology and no self-deprecation | Answer an error with the correction, in one line. |
| 4 | One idea per sentence | Structure goes in lists and tables, not in chained clauses. |
| 5 | Literal verb, not metaphor | Name the mechanism ("the check refuses"), not an image ("the check bites"). |
| 6 | No emphasis inflation | "Critical" only for what blocks; no "very", "obviously", unsupported "always". |
| 7 | Name the object, not your process | No "let me", "I'll", "I want to note". |
| 8 | Do not sell the statement | No attention boosters, no statements about the reader's reaction, no suspense. |
| 9 | Describe every reference you cite | An ADR, ticket, plan item or commit gets a short phrase saying what it is, in each new message. |

A pt-BR section adds Portuguese word lists and example pairs; it applies only to text written in Portuguese.

**Output language.** Text for the user follows the user's language. Text for a third party, or stored in a repository, follows an explicit instruction first, then the project's `CLAUDE.md`, then the language of the destination. When those disagree, the command asks once per destination.

### Git policy — `personas/_git-policy.md`

Applies to every persona command, `/mazer-language-review` and the `git-discipline` skill. Summary: no `git add`, `git commit` or `git push` without an explicit order in the current turn; one commit offer at the end of a task; commit messages in third person, present tense, without AI-authorship marks. Details in [Git discipline](#git-discipline).

## `/mazer-engineer`

A hands-on senior engineer with an architect's quality bar. It produces code and the structural decisions inside it: patterns, module organisation, contracts between components of the same service. It does not design the product roadmap or service boundaries.

```text
/mazer-engineer [--from=spec|plan|execute|review] [--handoff] <directive>
```

### Phases

| Phase | Flag | Natural-language triggers | Skill engaged |
|---|---|---|---|
| spec | `--from=spec` | discuss, analyze, gather requirements, "what do you think" | `superpowers:brainstorming` |
| plan | `--from=plan` | plan, write a plan, break into steps | `superpowers:writing-plans` |
| execute | `--from=execute` | implement, execute, code, "start phase X of the plan" | `superpowers:executing-plans` |
| review | `--from=review` | "I received a review", reply to the reviewer, PR comments | `superpowers:receiving-code-review` |

Phase selection, in order:

1. An explicit `--from` wins. An invalid value is rejected with the list of valid ones.
2. Otherwise the directive is matched against the triggers above.
3. A referenced file (`@path` or a plain path) is read first. An existing plan or spec points to `plan` or `execute`.
4. When the phase is unclear, it asks and states what it detected.
5. With no signal at all, it starts in `spec`.

`--from=plan` or `--from=execute` without an existing spec or plan is reported, with an offer to start at the previous phase. The spec → plan → execute chain follows the `superpowers` skills; the engineer does not invoke the next skill when the current one already hands over.

### The `review` phase

A loop after a PR receives review comments, outside the spec → plan → execute chain. On top of `superpowers:receiving-code-review`, the engineer adds three steps:

1. **Scope first.** It maps the real scope of the branch or session before evaluating comments, and says where the reviewer probably lacks context (WIP, intentional choices).
2. **Discuss before acting.** Item by item with you: accept or decline, with the technical reason. Nothing is implemented or replied before each item is closed.
3. **Ready-made replies.** One short, technical reply per item; a declined item gets the reason in one or two sentences.

### Handoff

With `--handoff`, or at the end of an extensive change, the engineer offers to run `/mazer-explain` on the delivery branch. The page serves as knowledge transfer for the team and the person reviewing, and its context chapters can feed the PR description.

### Examples

```text
/mazer-engineer what do you think about moving invoice numbering to a database sequence?
/mazer-engineer --from=plan @docs/specs/2026-12-01-invoice-pdf.md
/mazer-engineer --from=execute start phase 2 of docs/plans/2026-12-01-invoice-pdf.md
/mazer-engineer --from=review https://github.com/<owner>/<repo>/pull/42
/mazer-engineer --handoff finish the export job and prepare the branch for review
```

## `/mazer-product-owner`

A senior PO / requirements engineer: business analyst and product owner with an engineer's technical grounding. It discovers, refines and structures requirements. It does not design macro architecture, implement code (`/mazer-engineer`) or judge existing code (`/mazer-code-reviewer`).

```text
/mazer-product-owner [--mode=spike|discovery] [--format=<format>] [--materialize=jira[,confluence]] <directive>
```

### Modes

| Mode | Input | Default output |
|---|---|---|
| `spike` — codebase-grounded | Codebase plus a question: "investigate X", "is Y feasible?", "estimate Z" | Spike spec: context, questions to answer, expected output, time-box, risks, done criterion |
| `discovery` — stakeholder-grounded | An idea or conversation about a feature | User story (Connextra form) with acceptance criteria |

Without `--mode`, the mode comes from the directive ("spike", "feasibility" → spike; "feature", "discover requirements" → discovery). When ambiguous, it asks.

### Formats

| `--format` | Structure |
|---|---|
| `user-story` | "As a [persona], I want [action], so that [value]" + acceptance criteria |
| `epic` | Summary, business objective, sub-stories with one line each |
| `use-case` | Actors, preconditions, numbered main flow, alternative flows, postconditions, business rules |
| `bdd` | `Feature` / `Scenario` / `Given–When–Then`, one scenario per criterion |
| `spike-spec` | Context, questions, expected output, time-box, risks, done criterion |
| `jira-card` | Summary, description, AC, labels, components, parent epic |

The toolkit inlined from `personas/product-owner-toolkit.md` holds the detailed templates and frameworks: 5 Whys, 5W2H, stakeholder onion, MoSCoW, RICE, Kano, INVEST, SMART, the NFR checklist, Event Storming, DoR/DoD and glossary.

### What the PO does in every mode

- **Systemic thinking.** Treats the request as a fragment of a larger system and probes temporal cycles (daily to yearly, one-off and regulatory events), the entity lifecycle (including deletion and retention), adjacent capabilities and the next versions.
- **Root cause.** Applies 5 Whys when the stated problem looks like a symptom.
- **Alternatives.** Presents doing nothing, a minimum viable version and the full version, with trade-offs.
- **Stakeholders.** Maps direct and indirect users, sponsor, external and regulatory parties and dependent teams. Names conflicts between stakeholders and marks them as a sponsor decision.
- **NFR and edge cases.** Asks about the non-functional requirements critical to the context, and brainstorms unhappy paths, rare but serious cases, concurrency and the empty initial state.
- **Output quality.** INVEST for stories, SMART for acceptance criteria, an explicit out-of-scope list, a leading and a lagging success metric with a measurement window, and DoR/DoD.

### Materialization in Jira and Confluence

Runs only on an explicit request (`--materialize=...` or in words), through the Atlassian MCP server.

1. Checks that the Atlassian MCP is authenticated; if not, it guides you and stops.
2. Finds the target from flags, then the project's `CLAUDE.md`, then by asking: `--jira-project=ABC`, `--issue-type=Story|Task|Spike`, `--parent-epic=ABC-123`, `--confluence-space=DEV`, `--parent-page="Engineering Spikes"`.
3. Maps the spec to Jira fields or a Confluence page, creates them, and reports IDs and links. Failures are listed with the reason and a retry offer.

### Examples

```text
/mazer-product-owner --mode=spike is it feasible to replace the nightly export with an event stream?
/mazer-product-owner --format=epic we want a self-service portal for clients to track their cases
/mazer-product-owner --format=bdd --materialize=jira --jira-project=PROJ customers can download invoices as PDF
```

## `/mazer-code-reviewer`

A code reviewer at tech-lead level, acting as a second pair of eyes for you. It judges the change against the intent, the architecture, the repository's engineering rules (CI/CD pipelines, linters, guideline documents) and the business requirements (Jira, Redmine, Azure DevOps work items).

```text
/mazer-code-reviewer [--pr=<id>] [--ticket=<id_or_url>] [--redmine=<id_or_url>] [--explain] [branch | PR | uncommitted] [context or intent]
```

### What it does

1. **Context.** Detects the provider and the PR (`--pr`, or the PR of the current branch through `gh` or `ado.py`). Reads the linked work items, the ticket keys found in the PR title or branch name, the pipeline files (`.azure-pipelines/`, `azure-pipelines.yml`, `*.eyml`, `*.yml`, `.github/workflows/*.yml`), the guideline documents (`CONTRIBUTING.md`, `REVIEW.md`, `docs/`, `CLAUDE.md`, `GEMINI.md`) and the local diff against the target branch. Without requirements on a complex diff, it stops and asks for them instead of reviewing formatting.
2. **Analysis**, through three lenses: compliance with the requirements (including unrequested scope), compliance with pipeline and repository rules, and architectural quality and risk (abstraction leaks, concurrency, performance, OWASP, missing tests).
3. **Report** in the terminal: summary, compliance, findings numbered by severity — Critical (blocking), Important, Suggestion — and strengths with `file:line`.
4. **Triage.** With two findings or more, it first asks whether you decide them one by one or as a group.
   - **One by one:** one proposed comment at a time, general or inline at `path:line`, under a header with its number and severity (`Item 3 of 7 · Important · inline src/x.php:42`):

     | Option | Effect |
     |---|---|
     | `[p] Post` | Posts the comment now (`ado.py pr comment` or `gh pr review --comment`) |
     | `[e] Edit` | Asks for your text, shows it as it will be posted, then posts it on your confirmation |
     | `[d] Discuss` | Opens a technical discussion before deciding |
     | `[s] Skip` | Drops the comment |

   - **As a group:** one list grouped by severity, each line with a box, the number and a short title. The boxes start with the reviewer's recommendation, `[p]` for Critical and Important and `[s]` for Suggestion. Reply `ok`, or change only what differs (`2 s, 3 d`, `4-6 s`). The comments marked `p` then come together, each with its text as it will be posted, and nothing is posted before you answer `ok`. Changes can be combined (`s 3, e 5`): `e N` gives a new text for item N, `s N` drops it, and the updated block comes back until you answer `ok`. Items marked `e` or `d` follow one by one afterwards. The letters are the same in every language.

5. **Vote**, after the triage and only on your choice:

   | Platform | Choices |
   |---|---|
   | Azure DevOps | `approve` (10), `approve-suggestions` (5), `wait` (−5), `reject` (−10), or no vote |
   | GitHub | `APPROVE`, `REQUEST_CHANGES`, or no change |

With `--explain`, or on a PR of high architectural impact, it runs `/mazer-explain` on the PR first.

### What it does not do

- Post a comment whose text you have not seen.
- Fix code in the workspace: switch to `/mazer-engineer` for that.
- Use coderabbit, which is unsuitable by default for confidential code.

### Examples

```text
/mazer-code-reviewer --pr=42
/mazer-code-reviewer --pr=42 --ticket=PROJ-123 --explain
/mazer-code-reviewer uncommitted — check the migration against the retention rule in PROJ-123
/mazer-code-reviewer branch feature/invoice-pdf --redmine=https://redmine.clientA.com/issues/5678
```

## `/mazer-explain`

Builds a document that helps you understand a target before you review, approve or implement it. It teaches; it does not review. Findings, severity and verdicts stay with `/mazer-code-reviewer`. The family publishes no comment and changes no item in Jira, Azure DevOps or GitHub.

```text
/mazer-explain [target] [--format=text|quiz|diagram|interactive|video[,...]] [--video-minutes=1-6]
               [--narrative=problema-solucao|exemplo|antes-depois|prever-conferir]
               [--audience=technical|expert|mixed|non_technical] [--destination=html|artifact] [--lang=pt-BR|en|es]
```

### How a run goes

1. **Target detection** from the argument (see [Targets](#targets)). Without a target, the current branch.
2. **Collection** of the source: PR metadata and diff, branch diff, spec or plan with the code at the right ref, ticket with its comments. The only git command that changes state is `git fetch`, after confirmation; the working copy is never changed.
3. **Triage**, one question at a time: complexity summary and indicators, who the document is for, objective, concepts, format, narrative, format-specific questions, destination. Arguments and natural-language words skip the matching questions.
4. **Generation** by an independent subagent, which writes the document as JSON. `explain_render.py` validates it and renders the page.
5. **Verification** against the source by another subagent, then a fresh-reader review for clarity.
6. **Video**, when chosen: script, verification of the script, voice, your approval, assembly and a visual check.
7. **Destination**: local HTML always; Claude Artifact after a sensitive-data check and your confirmation.
8. **Delivery**: the page link, the one-line summary, the closing items, open checks and warnings.

### Integration with the other personas

- `/mazer-code-reviewer --explain` runs `/mazer-explain` on the PR before the triage.
- `/mazer-engineer --handoff` offers `/mazer-explain` on the delivered branch, as documentation for the team and the PR description.

### Targets

Five targets, detected from the argument or asked when ambiguous:

- Pull Request (GitHub or Azure DevOps): `--pr=<id>`, "PR 123" or the PR URL
- Branch, or a range `<a>..<b>` (base `<a>`, analyzed ref `<b>`; the diff is `git diff '<a>..<b>'`)
- Spec or plan: a `.md` path; `specs/` in the path means a spec, `plans/` a plan
- Ticket (Jira, Redmine or Azure Boards), either in refinement or in implementation
- A document delivered before: its folder, or its `explain-*.json`, to generate the video of an existing document

A spec or plan that names more than one repository gets a question about which ones are affected; the writer and the verifier read each of them at its own ref. When commits exist after the spec or plan was committed, the triage asks which code version to start from. The version of that commit uses restricted reading, and for the other repositories the suggested ref is the last commit before that date, which you can correct.

### Formats

Available now: **text** (chapters, each concept chapter opening with a plain-language summary), **diagrams** (sequence and flow figures generated from structured data and drawn by Mermaid, with flowchart notation in flow figures, and state, entity-relationship, class, graph (C4, dependencies, data flow, deployment, lineage and concept maps, chosen with `notation`) and timeline figures drawn the same way, from structured fields with every label sanitised before it reaches the Mermaid source, and BPMN process figures, with lanes, gateways and returns, for a process that crosses more than one actor or system, whose BPMN 2.0 and layout come from the renderer and are drawn by `bpmn-js`, keeping the bpmn.io watermark its license requires; without network, or when a drawing fails, the page keeps the HTML and CSS version; and walkthrough figures. In a walkthrough figure, the reader steps through one path of a process (a migration, a queue, a retry, a pipeline) with Previous, Next and step numbers. Each step shows the state as up to 3 small tables. The renderer compares each step with the previous one. It marks every new or changed cell with colour and the word "mudou", and writes a sentence for each table, row or column that left. The writer marks nothing. Nothing is executed. Without JavaScript, every step is shown in sequence. With `--format confluence`, the renderer produces tables and a list, although Confluence is not a destination in this version), **points to verify** (an optional top-level `points` list of chapter and text pairs, shown in a section of its own after the last chapter, with the attention icon; each chapter keeps only a generated mark with the count and a link; with `--format confluence` the section is a list without the mark), **interaction** (optional HTML, CSS and JavaScript snippets written for the document, such as simulating input states and seeing which rule refuses them; a linear sequence of states uses the walkthrough figure instead. Each snippet runs in an `iframe` with `sandbox="allow-scripts"`. The content policy accepts only its own CSS and JavaScript. The renderer refuses the direct form of nested frames, `preconnect`, `prefetch` and WebRTC. It does not catch obfuscated forms. The verifier reads the code. With `--format confluence` the renderer produces the title and the description) and **quiz** (two optional, independent blocks: initial questions at the top, read before the content, and final questions after the last chapter, answered after reading; each block has its own result, review list and pass state, with per-answer explanations, a link back to the chapter on a wrong answer, and retry). Diagrams are recommended by default; interaction is an additional format, recommended only when it shows a relation that text and a static figure do not. **Video** is an additional format, described in [Video](#video). A micro-world is a later phase and is not offered yet. The page calls the content "este documento", never "aula".

The writer and the verifier receive the source and the rules as files in the scratchpad. `explain_render.py --write-rules writing|verification --formats text,quiz,diagram,interactive --out <file>` writes the rules from `personas/` without markers, so the orchestrator never pastes them into a prompt.

When the Risk indicator is medium or high, the document carries a consequences chapter: who depends on what changes and what they would see, with the file behind each link. It describes and never judges, and it says how the dependents were found and what that search cannot reach. A dependency graph is drawn only with three or more dependents or an indirect chain, up to eight nodes, with the consequence on every edge. There is no risk panel: judging a change belongs to `/mazer-code-reviewer`.

A figure wider than the reading column takes the width it needs, up to the window, and scrolls inside its own container only when the window cannot fit it. The validator refuses a BPMN figure wider than 1222px, which fits a 1280px window, and one with no decision, parallelism or return: a linear list of steps belongs in a table.

### Narratives

Four narratives, with a recommendation and its reason shown for each change: problem and solution (`problema-solucao`), a single example from start to finish (`exemplo`), before and after (`antes-depois`), predict and check (`prever-conferir`).

### Explanation arc and reference chapters

The writing rules give every document the same arc: it opens with the real symptom or question of the target, brings the single example in slowly, advances one step per chapter, states the central idea in plain words, names the formula or code only after the reader has seen what it names, and closes by answering the opening problem with the same example. The narrative sets the internal order of the build-up. A hook is never artificial expectation; the language register forbids suspense.

Each key decision shows the naive approach, where it fails and what fixes it, with the inference mark when the source does not record it. Chapters with a key idea end by restating it in other words. Before writing, the writer tests every chapter against `analysis.insight`: what does not serve it is cut or becomes a reference chapter. When a document runs over its duration, the cut removes a whole idea, an extra example or a detour instead of shortening every sentence.

A reference chapter is `chapters[].reference: true`. The page shows it closed, with a `Consulta` label on the title and in the index, an index link opens it, and `reading_minutes` does not count it. It cannot have quiz questions, cannot be a `concept` chapter, at least one chapter must not be a reference, and a reference chapter comes after every chapter that is not one. A question is answered in the `plain` or `body` of the chapter that holds it, never only in `points` or in a reference chapter. With `--format confluence` it renders as a normal chapter with the label in its title. The verifier checks it like any other chapter and also flags a naive approach, failure or objection presented as fact without a source or inference mark, a restatement that changes the key idea, and an outcome the target does not deliver.

### Document size

The triage estimates 220 words per chapter, 60 per question and 30 per figure, at 200 words per minute, plus 1 minute per interaction. A document more than 20% above the agreed duration goes back once to the writer for cuts, before verification, and delivery reports any difference that remains.

The points to verify are not part of the chapter text, so `reading_minutes` does not count them. The renderer reports their reading time apart, as `points_minutes`, at the same 200 words per minute, and delivery reports it when the document has points. The agreed duration does not include them. The validator refuses a `body` paragraph or list item that starts with "Ponto para verificar:", with or without bold, and tells the writer to use `points`. A document JSON written before the prefix rule is refused when rendered again and must be regenerated; the HTML already produced stays valid.

Short text applies only when complexity is low, with every indicator at `low`: the document then reads faster than the diff, and steps merge into one chapter. With `Size` (`Tamanho` in pt-BR) low and another indicator above it, the ceiling is 4 to 6 chapters, and the limits of 5 final questions and 2 figures still apply.

### Content verification

The JSON validator checks shape and the fresh reader checks clarity; neither compares the document with the source. So every document goes through a verifier, after validation and before the reader review:

- A new subagent, with neither the conversation nor the writing history, checks claims against the source, recomputes desired against obtained effects on default values, tries to answer each question from its stem, names and common sense, reasons whether each `local_checklist` step would fail on full or partial reversal, and flags text pointing to `analysis` fields the page does not show.
- It reads and does not execute code, does not change the JSON, and writes findings to a text file. The orchestrator passes that file's path to the writer without reading it.
- Each finding is `[material]` (wrong fact, wrong marked answer, effect the calculation does not support, question answerable from its stem) or `[minor]`. Only a material finding opens a correction cycle; an open cycle fixes both kinds. The verifier answers `Findings: <material> material, <minor> minor`, and delivery reports how many minor findings remain. `complexity.preview` is not checked; a wrong preview reason is corrected by a `complexity.final` entry.
- The full verification runs once, on the first version. Up to 2 correction cycles, each followed by a new verifier that checks only the sentences the cycle changed (`--delta-from` against the `.valid` copy) and the material findings of the report that opened the cycle. Material findings that remain go to `provenance.open_checks`, written by the writer, shown as a warning on the page and listed at delivery.
- Reader rounds rewrite verified text, so when any round ran, a new verifier checks only the sentences that changed. With a material finding, there is one correction cycle and a second check of what that cycle changed; what remains goes to `provenance.open_checks`. This check opens no new reader round.
- A later correction from the sensitive-data check or a destination change does not reopen verification, because it swaps values for markers; the delivery says so.
- Where the subagent tool takes a model, the writer and the verifier use the most capable one available; the reader review keeps the default. Without subagents, verification runs in the session and is reported as not independent.

### Destinations

- **Local HTML**: always generated.
- **Claude Artifact**: offered only when the `Artifact` tool exists in the session. Before publishing, a heuristic sensitive-data check runs on the JSON (internal hosts, private IPs, tokens, e-mails, credentials, the client name and host found during collection). Sensitive data goes back to the writer for replacement by placeholders, up to 2 cycles; without a clean result, nothing is published. The confirmation shows the source, the title, the proper names left on the page, the verification state and the claude.ai account the page goes to.

The external destination is confirmed on every run; `--destination` skips the question, not the confirmation. Confluence is outside this version: a request for it is answered with that notice and the run continues with local HTML. The `--format confluence` option of the renderer and its tests stay for the phase in which the destination returns.

If you ask to publish after a local-only delivery, the run copies the JSON to `explain-<target>.artifact.json`, replaces internal hosts and client data in the copy, checks it again and publishes the copy; the local version keeps its names and links.

### Where documents are saved

Each run creates a permanent folder, `~/.local/share/mazer-ai-plugin/mazer-explain/<date>-<target>/` (or the same path under `$XDG_DATA_HOME`, when it is absolute), with the page and a copy of the JSON. A second run on the same day for the same target gets a `-2`, `-3` suffix; earlier folders are never touched. The folder is created with mode `0700`, because the content may come from client work.

To use another folder, set the plugin option `explain_output_dir`. Empty keeps the default. Working files (source, rules, reports, the working JSON) stay in the session scratchpad. Nothing is deleted automatically; clean old folders yourself.

### Language and audience

The document is written in Portuguese (`pt-BR`), English (`en`) or Spanish (`es`). `--lang=pt-BR|en|es` sets it. Without the argument, the triage follows the language of the request: Portuguese gives `pt-BR`, Spanish gives `es`, anything else gives `en`. The page, the generated sentences, the quiz feedback and the labels of the fresh reader's text file follow that language; the error messages and command-line output of the scripts stay in Portuguese, while the rules and the subagent prompts are in English. A document without `lang` is `pt-BR`, and one without `audience` is `technical`, so existing JSON files render as before. The language register rules apply to all three languages. The word lists are written for Portuguese only, so the writer and the script writer receive them only for a `pt-BR` document.

The triage asks who the document is for right after the complexity summary, in every run, unless the request names the level or passes `--audience`. The levels are `technical`, `expert` ("Técnico com contexto"), `mixed`, `non_technical` and `other` (free text, kept in `audience_note`).

`expert` is for a reader who already knows the stack, the system, the concepts and the request, such as a reviewer of the PR. The document becomes a direct walkthrough of the implemented flow: a first chapter with the flow figure and a numbered list of every stage with its file and function, a chapter only for each stage with a decision, branch, edge case, divergence or risk, and a request × code × test table when there is an original request. Context, intuition, concept chapters, analogies and the initial quiz are left out; evidence, inference labels, the consequences chapter and the content verification stay. The triage skips the concepts and narrative questions, recommends text and diagrams, and the fresh-reader review does not run. The video defaults to 2 minutes and follows the flow stage by stage. Natural language such as "direto", "já conheço o contexto" or "só o fluxo" also selects it.

A non-technical audience changes the structure. The question axes and the provenance layout change for every target; the closing changes only for a PR or branch:

| Part | Technical | Non-technical |
|---|---|---|
| Closing | Technical closing for the target | PR or branch: "What changes for the people who use the system" (`user_impact`); spec, plan and ticket keep their closing |
| Question axes | Axes of the technical document | `purpose` and `effect` |
| Source lists | Open in the provenance section | Collapsed in the provenance section |

The orchestrator records how the content check ended in `provenance.verification` (`concluded`, `not_concluded` or `in_session`) and copies the JSON to the document folder; the renderer validates the value.

Only the Linux flow has been tested. Python 3.7+ and Chrome discovery for macOS and Windows exist in this version but are untested there; outside Linux, the delivery says so. The scripts run with `-X utf8`, so their output is UTF-8 on Windows too.

### Video

A local video, narrated and subtitled, generated on your machine. It is offered in the triage as a format and its destination is the local page only; it is not offered for Claude Artifact or Confluence in this version, nor in a harness without subagents.

- **Modes.** "Video with page" (the default) or "video only" (`--format=video` alone).
- **Duration.** 1 to 6 minutes, 3 by default; `--video-minutes N` sets it. A video measured at more than 6 minutes is never rendered.
- **Recommendation.** The triage recommends the video with two or more high indicators, or with a concept marked as a chapter. For a spec or a plan, only with high complexity. Otherwise it is available without a recommendation.
- **Approval.** The script is verified against the document and read by a fresh reader of the narration. After the voice is generated, an approval page shows each sentence with its audio, the final frame of each scene, the measured duration and the estimated render time. The video is not assembled without your approval in that run.
- **Outputs.** In the document folder: `explain-<target>.mp4`, `.vtt`, `.srt`, `.script.json` and `.script.html`. Working files stay in the session scratchpad.
- **Video of an existing document.** Pass the document folder or its JSON as the target; the run skips collection and generation and asks only the video questions. Without a record of a concluded content verification, it asks for confirmation first.
- **Corrections after delivery.** Point out the sentence or word. A text correction regenerates only the changed sentences, thanks to the audio cache; a pronunciation-only correction skips verification.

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

#### Video configuration

The `aula` section of `devops.json` (see [Configuration](#configuration)). Without it, the defaults below apply. Only `aula` is read by the video flow.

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

Nothing in the video flow has been tested outside Linux.

### Arguments

| Argument | Values | Skips |
|---|---|---|
| Target | PR, ticket, `.md` path, branch, `<a>..<b>`, document folder or JSON | Target question |
| `--format` | `text`, `quiz`, `diagram`, `interactive`, `video`, or a combination such as `--format=text,diagram,quiz`; Portuguese words such as `texto`, `diagrama`, `interação` and `vídeo` also work | Format question |
| `--video-minutes` | Integer from 1 to 6; 3 by default | Video duration question |
| `--narrative` | `problema-solucao`, `exemplo`, `antes-depois`, `prever-conferir` | Narrative question |
| `--audience` | `technical`, `expert`, `mixed`, `non_technical`; "direto", "já conheço o contexto" and "só o fluxo" give `expert`, "sem termos técnicos" gives `non_technical` | "For whom" question |
| `--destination` | `html`, `artifact` | Destination question (not the publication confirmation) |
| `--lang` | `pt-BR`, `en`, `es`; also "em inglês", "in Spanish", "en español" | Language rule |

`--format=quiz` means quiz only, unless you ask for more. With `quiz`, the flow still asks how many initial and final questions, unless you already gave a value, for example "sem perguntas finais". The skill's `--format` is unrelated to the renderer's `--format html|confluence`, which chooses the generated file.

### Examples

```text
/mazer-explain --pr=42
/mazer-explain https://github.com/<owner>/<repo>/pull/42 --format=text,diagram,quiz
/mazer-explain main..feature/invoice-pdf --audience=expert
/mazer-explain docs/specs/2026-12-01-invoice-pdf.md --audience=non_technical --lang=en
/mazer-explain PROJ-123 quiz artifact
/mazer-explain --format=video --video-minutes=2
/mazer-explain ~/.local/share/mazer-ai-plugin/mazer-explain/2026-12-01-pr-42/   # video of an existing document
```

## `/mazer-language-review`

Audits the prose of a technical document (report, spec, plan, story, review) against the [language register](#language-register--personas_language-registermd) and applies the rewrites you approve.

```text
/mazer-language-review [path ...]
```

### Flow

1. **Target.** One or more paths. Empty: the command asks for a path or offers the last artifact of the session; a text that exists only in the chat is first written to a `.md` file in the scratchpad, because the auditor reads files. A source-code file is refused and redirected to `/mazer-review-comments`.
2. **Audit.** The `mazer-language-reviewer` agent runs in a clean context. The command does not audit the document itself: if it wrote the document in this session, it is not an independent reviewer of it.
3. **Report**, in your language: violations before borderline findings, each with the excerpt and the proposed rewrite, and a count by rule at the end. Zero findings ends the run.
4. **Scope of application**, asked once: apply the violations only, apply everything, decide item by item, or apply nothing.
5. **Application** with `Edit`, using the excerpt and rewrite as they are. An excerpt that no longer matches is recorded as not applied, never adjusted. A rule 9 finding (undescribed reference) with a placeholder rewrite is applied only after you supply the description.
6. **Result**: a table of findings, applied or not, with the reason.

### Scope

The auditor checks the nine register rules and nothing else. Grammar, spelling, document structure and factual accuracy are out of scope, listed explicitly in the agent body, because without that boundary the audit drifts into copyediting and the report stops being usable. The command and the agent exchange the report through fixed English labels (`Excerpt`, `Rewrite`, `VIOLATION`, `BORDERLINE`), whatever the language of the audited document.

### Examples

```text
/mazer-language-review docs/reports/incident-2026-11.md
/mazer-language-review docs/specs/invoice-pdf.md docs/plans/invoice-pdf.md
/mazer-language-review          # then choose "last artifact of the session"
```

## PHP comment discipline

Three components keep PHP, Blade and Twig code free of comments that add nothing:

| Component | Kind | Role |
|---|---|---|
| `skills/writing-php-comments` | Skill | Guides Claude while it writes PHP, Blade or Twig |
| `claude-agents/mazer-php-comment-reviewer.md` | Agent | Read-only audit of existing comments and DocBlocks |
| `skills/mazer-review-comments` | Skill you invoke | Entry point that dispatches the agent and prints its report |

### The rule (`writing-php-comments`)

Default: no comments and no DocBlocks. Before writing one, the question is "would a reader be unable to understand this code without it?". The skill lists what to avoid:

- comments that translate the code into natural language;
- DocBlocks redundant with native type hints;
- references to the current session, task, PR, or AI artifacts (specs, plans, design docs);
- `TODO` / `FIXME`, even with a ticket;
- meta tags with no semantic value, and section separators;
- archaeological comments without a reason.

The rare exceptions: a DocBlock for what PHP cannot express natively (`@template`, array shapes, `@phpstan-return`), contract tags with semantic value (`@throws` with its condition, `@deprecated` with the replacement, `@internal`), and a note on an external regulation or a non-obvious API quirk. A comment that passes the test is written in the language of the project's existing comments.

Enforcement is soft: no hook blocks a comment.

### `/mazer-review-comments`

```text
/mazer-review-comments [file paths | diff | scope description]
```

| Argument | Scope reviewed |
|---|---|
| Empty | `git diff HEAD`; on a clean tree, `git diff HEAD~1 HEAD` |
| File paths | Those files |
| A description, such as `only docblocks in app/Services` | Interpreted by the agent |

The report groups findings by file, one line each:

```text
# PHP Comment Review — 2 files, 3 findings (2 remove, 1 keep, 0 borderline)

## ./app/Services/InvoiceService.php
- L12 `// loop pelos usuários` → REMOVE (code translation)
- L45 `@throws PaymentFailedException when payment processor rejects` → KEEP (semantic contract)
- L67 `// ABC-1234 fix` → REMOVE (session/PR reference)
```

The command prints the report as is and edits nothing; you decide what to act on.

## Git discipline

The git policy has three layers:

| Layer | Component | Nature |
|---|---|---|
| Behaviour | `personas/_git-policy.md`, inlined into the persona skills and the `git-discipline` skill | Guidance the model follows |
| Enforcement | `hooks/check-git-discipline.sh` (and the Antigravity variant) | Code that refuses `git push` and AI-authorship marks |
| Account settings | `/mazer-verify-git-config` | Audits and patches `settings.json`: `attribution` suppression and the `git push` deny rule |

### What Claude does

- Runs `git add` and `git commit` only on an explicit, present-tense order in the current turn: `commite isso agora`, `faz git commit -m 'feat: X'`, or `sim` answering the end-of-task offer. An earlier "we will commit later", or "vou commitar agora" (you describing your own commit), does not count.
- May offer the commit once, in one line, after reporting a finished task. If you decline or change the subject, it does not offer again in the session. It does not mention commits mid-task.
- Never runs `git push`.
- Writes commit messages in third person, present tense, without hedging, and never adds `Co-Authored-By: … Claude`, `Generated with [Claude Code]`, 🤖, `Claude-Session:` or a `claude.ai/code/session` link, even when the harness supplies that text through an attachment.
- When the hook blocks a command, it reads the message and does not retry through `bash -c`, encoding or a subshell: it rewrites the message, or leaves the push to you.

`/mazer-explain` is stricter: it changes no git state except `git fetch` after confirmation, and never offers a commit.

### `/mazer-verify-git-config`

A doctor for an account's `settings.json`.

```text
/mazer-verify-git-config [config-dir]
```

Steps:

1. **Target.** The argument, or `$CLAUDE_CONFIG_DIR`, or `~/.claude`. It prints the directory and asks for confirmation. It audits an account directory, never a repository's `.claude/`, where `deny` rules may be intentional.
2. **Load.** Prints the current file. Invalid JSON aborts. A missing file can be created with the canonical content.
3. **Diff** against the canonical target:

   | Key | Expected | Why |
   |---|---|---|
   | `attribution.commit` | `""` | Hides the commit trailer |
   | `attribution.pr` | `""` | Hides the PR-body attribution line |
   | `attribution.sessionUrl` | `false` (boolean) | Omits the `Claude-Session:` link that cloud and Remote Control sessions inject; `commit` and `pr` do not cover this channel |
   | `includeCoAuthoredBy` | Advisory only | Deprecated in favour of `attribution`; reported, not removed |
   | `permissions.deny` | Contains `Bash(git push:*)` | Publishing stays with the user |
   | `permissions.deny` | No `Bash(git add:*)` or `Bash(git commit:*)` | A `deny` rule cannot be overridden in-session and would block delegated commits |
   | `permissions.deny` | No legacy push variants (`Bash(git push *)`, `Bash(git push)`) | Replaced by the canonical entry |
   | `permissions.allow` | No `Bash(git push:*)` | Would contradict the deny |

4. **Patch**, after "Aplicar patch? (y/N)": writes a timestamped backup (`settings.json.bak-<stamp>`), applies the change with `jq`, validates the JSON and confirms that keys outside `attribution` and `permissions` are unchanged. Then it reminds you to restart Claude Code.
5. **Idempotency.** A second run on a conforming file prints `settings.json already conforms — no changes needed.` and asks nothing.

Canonical minimal content:

```json
{
  "attribution": { "commit": "", "pr": "", "sessionUrl": false },
  "permissions": { "deny": ["Bash(git push:*)"] }
}
```

### Blocking git in one repository

Add a `deny` rule to that repository's `.claude/settings.json` (committed, applies to everyone who clones) or `.claude/settings.local.json` (untracked, yours only):

```json
{
  "permissions": {
    "deny": ["Bash(git add:*)", "Bash(git commit:*)"]
  }
}
```

`deny` beats `allow` at every level and cannot be overridden in-session.

## Hooks

The plugin ships one hook per harness. Both implement the same rule and differ in how the harness passes the command and reads the decision.

### Purpose

The `git-discipline` skill tells the model when it may run git and how to write a commit message, and the model can still get it wrong. The hook is the mechanical backstop for the two rules that must not depend on the model: no `git push`, and no AI-authorship mark in a commit message. It does not decide whether a commit was ordered; that stays with the skill.

### Claude Code: `hooks/check-git-discipline.sh`

| Item | Value |
|---|---|
| Declared in | `hooks/hooks.json` |
| Event | `PreToolUse` |
| Matcher | `Bash`: runs before every shell command Claude runs, in every workspace where `mazer` is enabled |
| Input | The hook payload on stdin; the command comes from `.tool_input.command`, read with `jq` |
| Allow | Exit `0`, no output |
| Block | Exit `2`. Claude Code cancels the command and shows the stderr message to Claude, which then knows why it was refused. |

Evaluation order:

1. `jq` is missing → raw-payload fallback, described below.
2. The payload has no command → allow.
3. The command line contains `git push` → block.
4. The command line contains `git commit` and, anywhere on the same command line, an AI-authorship mark → block.
5. Anything else → allow.

**Matching `git push` and `git commit`.** The word `git`, one or more spaces, then `push` or `commit` as a whole word. The match runs on the whole command line, so it also finds the verb inside `cd app && …`, `bash -c "…"` or a subshell. `git commit-tree`, `git addons` and `gitaddstuff` do not match.

**AI-authorship marks**, matched case-insensitively:

| Mark | Example |
|---|---|
| `Co-Authored-By` followed by `Claude` on the same line | `Co-Authored-By: Claude <noreply@anthropic.com>` |
| `Generated with` followed by `Claude` on the same line | `Generated with [Claude Code](https://claude.com/claude-code)` |
| The robot emoji | `🤖` anywhere in the command |
| `Claude-Session` | `Claude-Session: https://claude.ai/code/session_…` |
| A `claude.ai/code/session` link | A bare session URL in the body |

**Decisions**, as covered by `hooks/tests/test-check-git-discipline.sh`:

| Command | Result |
|---|---|
| `git status`, `git diff`, `git log --oneline`, `ls -la` | Allowed |
| `git add .` | Allowed |
| `git commit -m "feat: do stuff"` | Allowed |
| `git commit` with `Co-Authored-By: Claude …` in a `-m` | Blocked |
| `git commit` with a heredoc body carrying `Claude-Session:` | Blocked |
| `git commit -m "…"` mentioning the word "session" | Allowed: the word alone is not a mark |
| `grep -rn "Co-Authored-By: Claude" .` | Allowed: no `git commit` on the line |
| `git push origin main`, `cd foo && git push origin main`, `bash -c "git push"` | Blocked |
| `echo "remember to git push"` | Blocked: an accepted false positive, because the text matches |
| `git commit-tree HEAD^{tree} -m x` | Allowed |

**Messages Claude receives.**

On `git push`:

```text
[mazer/git-discipline] Blocked: 'git push' is the user's to run.

Publishing is not delegated. Finish the work, report it, and let the user
push. Do not retry via bash -c, command encoding, or a subshell.
```

On a commit with a mark:

```text
[mazer/git-discipline] Blocked: the commit message carries an
AI-authorship mark: Co-Authored-By: Claude, "Generated with Claude
Code", 🤖, or a Claude-Session / claude.ai session link.

Rewrite the message without those lines. If the session link came from a
harness attribution attachment (Remote Control / cloud sessions), the
durable fix is "attribution": { "sessionUrl": false } in this account's
settings.json — ask the user to run /mazer-verify-git-config.
```

**Without `jq`.** The payload cannot be parsed, so the hook matches the raw JSON. If it contains `git commit` or `git push`, the command is blocked with a message asking you to install `jq`; otherwise it is allowed. Earlier versions blocked every Bash command in this situation. That was proportionate while the hook gated every git verb. It is not proportionate now, because the hook only validates commit messages and blocks push.

### Antigravity: `hooks/check-git-discipline-antigravity.sh`

| Item | Value |
|---|---|
| Declared in | `hooks.json` at the plugin root, under the key `mazer-git-discipline` |
| Event | `PreToolUse` |
| Matcher | `run_command` |
| Input | JSON on stdin; the command comes from `.toolCall.args.CommandLine`, falling back to `.tool_input.command` |
| Output | Always exit `0`, with `{"decision": "allow"}` or `{"decision": "deny", "reason": "…"}` on stdout |

Same evaluation order and matching as the Claude Code hook. It also treats `Co-Authored-By` and `Generated with` followed by `Gemini` or `Antigravity` as marks.

### What the hooks do not do

- They do not decide whether a commit was ordered. `git add` and a `git commit` with a clean message pass.
- They read only the command line. A message written in an editor or passed in a file (`git commit -F <file>`) is not inspected.
- They recognise `git` immediately followed by the verb. With an option in between, such as `git -C <dir> push` or `git -c <key>=<value> commit`, the command is not recognised and passes. The account `deny` rule `Bash(git push:*)` matches by prefix and does not catch that form either.
- They do not check PR bodies (`gh pr create --body`). `attribution.pr: ""` covers the harness default.
- They are a discipline aid, not a security boundary.

### Checking that the hook is active

- In Claude Code, `/hooks` lists the registered hooks. The `PreToolUse` → `Bash` entry points to `check-git-discipline.sh` in the plugin cache.
- From a clone of the repository, run the test suites. Each ends with `Results: N passed, 0 failed`.

  ```bash
  bash mazer/hooks/tests/test-check-git-discipline.sh
  bash mazer/hooks/tests/test-git-discipline-antigravity.sh
  ```

- Disabling `mazer` in a workspace stops the hooks there. The `settings.json` `deny` entries still apply.

## Configuration

### `devops.json`

`ado.py` and `tickets.py` read credentials from one `devops.json`. Resolution order, which supports configurations synced across machines:

1. **Explicit argument:** `--config /path/to/devops.json`.
2. **Environment variable:** `MAZER_DEVOPS_CONFIG`, `MAZER_CONFIG_PATH`, or `AZURE_DEVOPS_CONFIG`. Example: `export MAZER_DEVOPS_CONFIG="$HOME/Sync/config/devops.json"`.
3. **Project pointer file:** `.mazer.json` in the project tree, containing `{"config_path": "/path/to/your/synced/devops.json"}`.
4. **Fallback:** `~/.config/mazer/devops.json`.

Example with several hosts per service:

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

For Jira and Redmine, the host is chosen in this order: the host given with `--host` or taken from a URL, the host whose `projects` list contains the key prefix (`PROJ-123` → `PROJ`), a `default` block, the only host in `hosts`, and a legacy `base_url` at the service level. For Azure DevOps, the host, collection, project and repository come from the `origin` remote of the current repository unless flags override them.

`devops.json` holds credentials: keep it outside any repository and readable only by you. The `aula` section of the same file configures the video of `/mazer-explain` (see [Video configuration](#video-configuration)).

### Environment variables

| Variable | Effect |
|---|---|
| `MAZER_DEVOPS_CONFIG`, `MAZER_CONFIG_PATH`, `AZURE_DEVOPS_CONFIG` | Path of `devops.json` |
| `XDG_DATA_HOME` | Base of the `/mazer-explain` documents and video tools folders, when absolute |
| `CLAUDE_CONFIG_DIR` | Account config directory audited by `/mazer-verify-git-config` by default |
| `GEMINI_CONFIG_DIR` | Antigravity config directory used by `tools/install-antigravity.sh` |

### Plugin option `explain_output_dir`

Set at install time with `--config explain_output_dir=<dir>`, or later in the plugin options of `/config`. Empty keeps `~/.local/share/mazer-ai-plugin/mazer-explain`.

## Platform helper scripts

The skills call these scripts through `MAZER_ROOT="${CLAUDE_PLUGIN_ROOT}"; python3 "${MAZER_ROOT:-$HOME/.gemini/config/plugins/mazer}/scripts/<script>"`. Claude Code replaces `${CLAUDE_PLUGIN_ROOT}` with the plugin's folder when it loads the skill; the variable does not exist in the shell. Antigravity leaves it as text, so the path falls back to `~/.gemini/config/plugins/mazer/scripts/`. You can run the scripts yourself to check a configuration, with `python3 <plugin-folder>/scripts/<script>`.

### `ado.py` — Azure DevOps Server (2019 and later, on-premise) and Azure DevOps Services

```bash
ado.py config show                      # resolved config path, remote and host
ado.py config test                      # connectivity and credentials
ado.py workitem <id> [--comments] [--json]
ado.py pr view <id> [--json]
ado.py pr workitems <id> [--details] [--json]
ado.py pr threads <id> [--json]
ado.py pr comment <id> --body "<text>" [--file <path> --line <n>]
ado.py pr vote <id> --vote approve|approve-suggestions|wait|reject|reset
```

Global options: `--config`, `--remote`, `--host`, `--collection`, `--project`, `--repo`, `--pat`, `--insecure`, `--api-version`. An inline comment uses `threadContext` to anchor at the file and line.

### `tickets.py` — Jira and Redmine

```bash
tickets.py get PROJ-123 [--comments] [--json]
tickets.py get https://redmine.clientA.com/issues/5678 --comments
tickets.py get 5678 --host redmine.clientA.com
tickets.py config show                  # loaded configuration and mapped hosts
```

### `explain_render.py` — renderer of `/mazer-explain`

Validates a document JSON spec and generates the HTML page (`--format html`) or a Confluence fragment (`--format confluence`).

- A page with sequence, flow, state, data model, class, graph or timeline figures loads Mermaid and its ELK layout from jsDelivr, at exact versions. A page with process figures loads `bpmn-js` from jsDelivr, at an exact version with an integrity check. A page with walkthrough figures carries a short script of its own and loads no library. Each page names only the libraries it uses in its content policy.
- With `--json`, an HTML render also reports `reading_minutes`, `reference_minutes` and `points_minutes`.
- `--delta-from <before.json> --input <after.json> --out <file>` writes the sentences that changed between two versions of a document and prints `{"changed": N}`, without validating or rendering.
- `--reader-text --input <document.json> --out <file>` writes the text the fresh reader receives, with its fixed labels in the document language, without validating or rendering.
- `--write-rules writing|verification --formats <list> --out <file>` writes the subagent rules from `personas/`.

## Recommended setup in client workspaces

Skills triggered by their description do not reach subagents dispatched through the `Agent` tool, such as those of `superpowers:subagent-driven-development`. Subagents do read `CLAUDE.md`. To extend the two disciplines to them, add these snippets to the `CLAUDE.md` of each client workspace.

**PHP comments:**

```markdown
PHP, Blade, and Twig code in this repo follows the discipline defined in the
`writing-php-comments` skill from the `mazer` plugin. Default: no
comments and no DocBlocks; the skill describes the rare exceptions and the
language convention to follow.
```

**Git:**

```markdown
Git operations in this workspace follow the `git-discipline` rule from the
`mazer` plugin. Claude runs `git add` and `git commit` only on an
explicit present-tense order in the current turn, may offer a commit once
when a task is finished, and never runs `git push`. Commit messages must
never include `Co-Authored-By: Claude`, `Generated with Claude Code`, 🤖,
or a `Claude-Session:` / `claude.ai/code/session` link — including when a
harness attribution attachment supplies that text.
```

The git snippet is an English restatement of `personas/_git-policy.md`, maintained by hand. Update it whenever that source changes. Combined with `/mazer-review-comments` for post-hoc review, the PHP snippet gives layered coverage of the comment rule.

## Known limitations

- **Git.** `permissions.deny` entries match by prefix and can in principle be bypassed (for example `bash -c "git commit"`). Per-repository blocking of `git add` and `git commit` rests on that mechanism alone, because the hook does not gate them.
- **Hook coverage.** The hook reads the command line only. It does not catch `git -C <dir> push`, `git -c <key>=<value> commit`, or a message passed with `-F` or written in an editor. See [What the hooks do not do](#what-the-hooks-do-not-do).
- **Hook false positives.** The marks are matched against the whole command line, not against a parsed `-m` argument. A commit message that legitimately quotes one of them is blocked; run that commit yourself. Text that contains `git push`, such as an `echo`, is blocked too.
- **Subagents.** Skills do not propagate to `Agent`-dispatched subagents; use the [client workspace snippets](#recommended-setup-in-client-workspaces).
- **Register auditor.** There is no automated test of prose judgement. Calibration uses fixtures, described in [Maintenance](#calibrating-the-register-auditor).
- **`/mazer-explain`.** Only the Linux flow has been tested. Confluence is not a destination in this version. The video voice has a metallic sound.

## Troubleshooting

| Symptom | Cause and action |
|---|---|
| `Blocked: 'jq' not found on PATH` | The hook cannot parse the payload. Install `jq` (`sudo apt install jq`, `brew install jq`). |
| A commit is blocked although the message is clean | The command line contains a mark elsewhere (a heredoc, a second `-m`), or the message quotes a mark on purpose. Remove it, or run that commit yourself. |
| Commits still carry `Claude-Session:` | `attribution.sessionUrl` is not `false` in this account. Run `/mazer-verify-git-config`, then restart Claude Code. |
| Settings changed but nothing changed in the session | A running session keeps the old values. Restart Claude Code. |
| Claude refuses to commit | No explicit order in the current turn, or a `deny` rule on `git commit` in the repository's `.claude/settings*.json`. Give the order, or check the rule. |
| A subagent writes comments or commits with marks | Add the [client workspace snippets](#recommended-setup-in-client-workspaces) to that workspace's `CLAUDE.md`. |
| `/mazer-engineer` does not start the phase skill | The `superpowers` plugin is not installed or not enabled in this workspace. |
| `/mazer-product-owner` cannot create the Jira issue | The Atlassian MCP server is not authenticated. Authenticate it and ask again. |
| `ado.py` or `tickets.py` fails to authenticate | Run `ado.py config show` to see which `devops.json` was loaded, then `ado.py config test`. For a self-signed certificate on an on-premise server, set `insecure_ssl: true` for that host. |
| The video format is not offered or does not render | The environment check ("O que falta") lists what is missing; install it with the command shown. The video needs a harness with subagents. |

## Maintenance

This section is for contributors to the plugin.

### Editing shared persona content

The persona skills, the reporting agents and `git-discipline` inline shared content from source files at build time:

| Source | Marker | Injected into |
|---|---|---|
| `personas/_base-conduct.md` | `BASE-CONDUCT` | the 4 skills that load personas (`mazer-engineer`, `mazer-code-reviewer`, `mazer-product-owner`, `mazer-explain`) |
| `personas/_language-register.md` | `LANGUAGE-REGISTER` | the same 4 skills, `skills/mazer-language-review/SKILL.md`, `claude-agents/mazer-language-reviewer.md`, `claude-agents/mazer-php-comment-reviewer.md` — 7 files |
| `personas/product-owner-toolkit.md` | `TOOLKIT` | `skills/mazer-product-owner/SKILL.md` |
| `personas/explain-analysis.md`, sections `#language`, `#complexity`, `#fresh-reader-review` | `EXPLAIN-ANALYSIS-LANGUAGE`, `EXPLAIN-ANALYSIS-COMPLEXITY`, `EXPLAIN-ANALYSIS-FRESH-READER` | `skills/mazer-explain/SKILL.md` |
| `personas/explain-format-text.md`, section `#document-length` | `EXPLAIN-FORMAT-TEXT-LENGTH` | `skills/mazer-explain/SKILL.md` |
| `personas/_git-policy.md` | `GIT-POLICY` | the 5 skills `mazer-engineer`, `mazer-code-reviewer`, `mazer-product-owner`, `mazer-explain` and `mazer-language-review`, and `skills/git-discipline/SKILL.md` — 6 files |

`_base-conduct.md` covers interaction (asking, one item at a time, not closing decisions, handing over manual steps one at a time), so it reaches only the conversational personas. `_language-register.md` covers how the prose itself is written, so it also reaches read-only agents that emit a report. To extend the register, add the rule with a concrete Don't/Do pair: an abstract rule with no contrast does not change behaviour.

The `mazer-explain` rules are not inlined whole. Its subagents receive their rules from `explain_render.py --write-rules`, which reads every `personas/explain-*.md` file at run time and writes the rules file for each subagent. The skill keeps only the four sections its own steps use, so the rest costs no context in the orchestrating session. On a harness without subagents, the skill tells the session to read the rules file it wrote.

After editing any source, run the sync script and commit:

```bash
tools/sync-personas-conduct.sh
```

The script processes every `<!-- NAME BEGIN — synced from <path> -->` … `<!-- NAME END -->` marker pair in the markdown under `mazer/claude-agents/` and `mazer/skills/`, replacing the content between markers with the source file's content. A path ending in `#<anchor>` copies one section only: the heading whose slug is the anchor (lowercase, accents dropped, other characters as `-`), down to the next heading of the same or a higher level. Exactly one heading must match, or the script stops with an error. Re-running with no source change is a no-op. READMEs and `docs/` are outside the scan on purpose: they document the marker syntax with placeholder paths that would not resolve.

Then it writes each `mazer/agents/<name>.md` from `mazer/claude-agents/<name>.md`, in the Antigravity format described under [Agents](#agents). A Claude Code tool with no Antigravity equivalent in the script's table stops it with an error, because Antigravity documents that an unknown tool name can hang the subagent. Edit `claude-agents/`, never `agents/`.

Why build time and not runtime `` !`cat` ``: Claude Code's "allowed working directories" policy blocks runtime bash injections from reading files outside the session cwd, which is the case when the plugin is installed from the marketplace and used from another workspace. Inlining at build time makes the skills and agents self-contained.

### Tests

```bash
# hooks
bash mazer/hooks/tests/test-check-git-discipline.sh
bash mazer/hooks/tests/test-git-discipline-antigravity.sh

# Python scripts and the mazer-explain rules (unittest, no extra dependencies)
python3 -m unittest discover -s mazer/tests -p 'test_*.py'

# the public-terms checker itself
bash tools/tests/test-check-public-terms.sh

# the Antigravity installer
bash tools/tests/test-install-antigravity.sh
```

### Calibrating the register auditor

Two fixtures, each with its answer key in a separate file so the fixture does not hand the answers to the agent:

| Fixture | Answer key | Language |
|---|---|---|
| `tests/fixtures/register-smoke.md` | `tests/fixtures/register-smoke.expected.md` | pt-BR |
| `tests/fixtures/register-smoke.en.md` | `tests/fixtures/register-smoke.en.expected.md` | English |

Each seeds eleven violations covering all nine rules, plus a control paragraph that uses domain-justified intensity, dead technical metaphor, a real invariant, a file path, and an ADR reference described once and cited again without the description.

```bash
# choose "Do not apply" at the end — the fixture must stay in violation
/mazer:mazer-language-review mazer/tests/fixtures/register-smoke.md
/mazer:mazer-language-review mazer/tests/fixtures/register-smoke.en.md
```

The auditor passes when it finds all eleven seeded violations and produces no finding in the control paragraph. Run it again after editing any rule: a control excerpt that starts producing findings means the new rule is too broad.

### Public repository hygiene

The repository is public. Before a commit that adds examples or documentation, run:

```bash
tools/check-public-terms.sh
```

It searches the working tree and the staged files, in content and in file names, for any term of a private list kept outside the repository (`$MAZER_PUBLIC_DENYLIST`, or `~/.config/mazer-ai-plugin/denylist.txt`): client and company names, hosts, repositories, workspace paths, ticket keys. Exit `0` means nothing was found, `1` that a term was found, `2` that the list is missing or the directory is not a git repository.

### Releasing

Bump `version` in both manifests, `.claude-plugin/plugin.json` (Claude Code) and `plugin.json` (Antigravity). Then run `claude plugin validate mazer`, `agy plugin validate mazer` and the `plugin-dev:plugin-validator` agent on `mazer`.

### Keeping this README current

This README is the source of truth for the end-user behaviour of the plugin. A change to a skill's arguments or flow, to a hook, to `personas/_git-policy.md` or to `/mazer-verify-git-config` updates the matching section here in the same change, including the git snippet in [Recommended setup in client workspaces](#recommended-setup-in-client-workspaces).
