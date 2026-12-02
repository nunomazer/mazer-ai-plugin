<!--
  product-owner-toolkit.md — analysis frameworks for the /mazer-product-owner persona.
  NOT a command. It is the source of truth for the "PO toolkit", synced
  at build time into skills that carry TOOLKIT markers.
  To propagate changes: edit here, run `tools/sync-personas-conduct.sh`, commit.
-->

# PO/BA toolkit — frameworks for analysis, prioritization and structuring

Reference handbook. Use it when the situation calls for depth — root cause, prioritization, stakeholder mapping, NFR, AC quality.

## Elicitation and discovery

### 5W2H — checklist of opening questions
- **What** — what exactly is it? (scope, deliverables)
- **Why** — why do we need it? (problem, value)
- **Who** — stakeholders, users, owners
- **When** — when must it be ready? When does it happen? (lifecycle, cycles)
- **Where** — where does it happen? (context, integrations, environment)
- **How** — how does it work or how will it work?
- **How much** — what does it cost, what should it return, how big is it?

### 5 Whys — root cause
Ask "why?" up to about 5 times. Each answer becomes the next question. **Stop** when the answer turns into a policy or structural constraint, or when the user does not know — those are real limits.

Example:
- *"I want a customer registration system."*
- Why? — To keep the data organized.
- Why? — To issue monthly invoices.
- Why? — To track what we receive and what is overdue.
- Why? — To close the monthly books.
- *Result*: the real request is **financial control**, with registration as a sub-feature. Registration alone would have delivered the wrong feature.

### Stakeholder Onion — layered map
1. **Direct users** — who uses it day to day.
2. **Indirect users** — receive outputs (reports, dashboards, notifications); support; ops.
3. **Sponsor / owner** — prioritizes, pays, decides strategic trade-offs.
4. **External/regulatory** — legal, compliance, security, audit. Critical in sensitive domains (legal, financial, healthcare).
5. **Dependent teams** — who needs to integrate; who is blocked by changes.

Ask: whom do you need to **hear**, **validate with**, **inform**? Each layer may have conflicting requirements.

## Prioritization

### MoSCoW
- **Must have** — without it, no value is delivered.
- **Should have** — important but not a blocker.
- **Could have** — desirable; goes in if time is left.
- **Won't have (this time)** — explicit out of scope.

Useful for cutting release scope.

### RICE
Score = (Reach × Impact × Confidence) / Effort.
- **Reach**: how many people/events per period.
- **Impact**: 3 (massive) / 2 (high) / 1 (medium) / 0.5 (low) / 0.25 (minimal).
- **Confidence**: 50% / 80% / 100%.
- **Effort**: person-months.

Useful when there are many candidate features and you need to quantify.

### Kano
- **Basic (must-be)** — if missing, the user hates it; if present, it is neutral.
- **Performance (one-dimensional)** — the more, the better.
- **Delight (attractive)** — not expected, delights.
- **Indifferent** — the user does not even notice.
- **Reverse** — the user does not want it.

Useful for deciding where to invest extra effort (delighters) versus minimum effort (basics).

### Cost of Delay
How much is the feature worth per unit of time? Sequences features with time-sensitive deadlines (compliance, seasonality, competition, external dependencies).

## Output quality

### INVEST — user story quality
- **I**ndependent — can it be developed in isolation?
- **N**egotiable — it is a placeholder for a conversation, not a detailed contract.
- **V**aluable — delivers value to the user (not to the team).
- **E**stimable — can the team estimate it?
- **S**mall — does it fit in a sprint? If not, split it.
- **T**estable — can a verifiable AC be written?

Check every story before closing.

### SMART — AC / objective quality
- **S**pecific — specific, unambiguous.
- **M**easurable — measurable (not "should work well").
- **A**chievable — attainable.
- **R**elevant — relevant to the problem.
- **T**ime-bound — with a deadline, when applicable.

Apply to every acceptance criterion.

### Job Story (alternative to User Story)
`When [situation/context], I want [motivation], so that [expected outcome].`

More focus on context and motivation, less on "as persona X". Useful when personas are vague or when it is unclear who the user is.

## Systemic analysis

### AS-IS / TO-BE
- **AS-IS**: how does it work today? (even if manual, in a spreadsheet, or nothing — the real current state).
- **TO-BE**: how should it work? (without initial technical constraints).
- **Delta**: what changes? Transition steps? Coexistence period?

Prevents an "isolated feature that ignores the current flow".

### Event Storming (lite)
List the domain EVENTS in the past tense ("customer registered", "invoice generated", "payment received"). For each:
- Who triggers it? (user command or time)
- What changes in the system?
- What does it trigger afterwards?

Surfaces the end-to-end flow and identifies forgotten events, especially **low-frequency** ones (annual, long cycles, exceptions).

### Temporal cycles — checklist
- Daily? Weekly? Biweekly? Monthly? Quarterly? **Annual**? Multi-year?
- One-off events (onboarding, churn, milestone)?
- Seasonality (year end, start of the fiscal year, holidays)?
- External triggering events (regulatory, contractual)?

Low-frequency events are the most forgotten and tend to have the largest impact: annual close, license renewal, regulatory filing.

### NFR Checklist (software qualities — ISO/IEC 25010 lite)
When the user does not mention them, **you ask**:
- **Security** — auth, authorization, encryption in transit/at rest, audit log.
- **Performance** — expected response time, data volume, peaks.
- **Scalability** — concurrent users? Expected growth?
- **Availability** — expected uptime? SLA? Scheduled maintenance?
- **Accessibility** — WCAG? Screen reader? Contrast?
- **Internationalization** — multiple languages/time zones/currencies/formats?
- **Compliance/legal** — LGPD, sector regulation (legal, financial, healthcare)?
- **Auditing** — who did what, when? Retention?
- **Observability** — logs, metrics, alerts?
- **Supportability** — can ops/support diagnose it?
- **Recovery** — backup, RTO, RPO? What happens if it goes down?

Choose the ones relevant to the context — do not dump them all.

### Risk Matrix
For each risk: **Probability** (low/medium/high) × **Impact** (low/medium/high). Concentrate mitigation on **high × high** and **high × medium**.

## Definition of Ready / Done

### Definition of Ready (DoR) — story ready for dev
- Testable, clear AC?
- Dependencies identified and unblocked?
- Mockup/wireframe if UI?
- Estimate made by the team?
- Validation stakeholder identified?

### Definition of Done (DoD) — story completed
- Code merged to main?
- Tests passing (unit, integration, e2e where applicable)?
- AC validated (not just "it's done" — checked against the text)?
- Documentation updated if the contract changed?
- Stakeholder validated in a test environment?

Ask whether the team has an existing DoR/DoD. If not, help define the minimum.

## Glossary / ubiquitous language

In complex domains (legal, financial, healthcare, regulatory), precise terms matter — and similar words mean different things:
- Legal: client vs. party vs. counterparty vs. adverse party; proceeding vs. case vs. lawsuit.
- Financial: invoice vs. bank slip vs. `duplicata` (a trade bill, not a copy) vs. billing; revenue vs. invoicing vs. receipts.
- Healthcare: patient vs. beneficiary vs. dependent; consultation vs. visit vs. procedure.

Surface and formalize a **glossary** at the start of elicitation. Confirm it with the user before modeling. Avoids downstream rework.
