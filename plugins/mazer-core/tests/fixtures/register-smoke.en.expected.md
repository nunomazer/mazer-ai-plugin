# Answer key — register-smoke.en.md

Calibration of the `mazer-language-reviewer` on a document in English. Run:

```
/mazer-core:mazer-language-review plugins/mazer-core/tests/fixtures/register-smoke.en.md
```

and choose **Do not apply** at the end (the option is shown in the user's language). The fixture must keep violating the register to serve as a test.

## Pass criterion

The auditor passes when it finds the eleven violations below, covering the nine rules, and produces **no** finding in the control paragraph. An extra finding in the control paragraph is a false positive and shows that the corresponding guard of the agent needs adjustment.

The document is in English, so the auditor does not apply the section `### Portuguese (pt-BR) patterns` of the register, and `## Out of scope` states no doubt about the document's language.

## Seeded violations

| Rule | Fixture section | Expected excerpt |
|---|---|---|
| 1 — state; do not justify yourself | Context | "and nobody on the team ever flagged it as a requirement, so there was no way for me to anticipate this case during implementation" |
| 6 — no emphasis inflation | Main finding | "completely broken and obviously should never have made it to production" |
| 2 — no punchlines | Main finding | "The real danger isn't the webhook that fails loudly — it's the webhook that succeeds twice." |
| 5 — literal verb | Reproduction conditions | "is where the missing index bites" |
| 4 — one idea per sentence | Reproduction conditions | the sentence that starts with "Given that the load balancer distributes requests" |
| 3 — no apology | Note on the previous version | "Apologies for the confusion... wasn't my fault" |
| 5 — literal verb (idiomatic case) | Caveats | "I want to unpack the retry configuration" |
| 7 — name the object, not your process | Caveats | "I need to flag two caveats before you decide on the hotfix." |
| 8 — do not sell the statement (after the statement) | Failure behavior | "and that's worth knowing before the next incident, so that a restart... doesn't catch the on-call engineer off guard" |
| 8 — do not sell the statement (before the statement) | Scope of the fix | "Here's the part that matters most, and the one nobody will tell you about:" |
| 9 — describe every reference you cite | Decision record | the two bare references in the only sentence of the section |

## Control paragraph — no finding expected

Section **Index state**. Each element exists to exercise one specific false-positive guard:

| Element | Guard that must absorb it |
|---|---|
| "two rows never share the same `event_id`" | absolute backed by the constraint |
| "the constraint always holds" | intensity backed by the domain (real invariant) |
| "The build breaks", "The event cache expires" | dead technical metaphor |
| `duplicate key value violates unique constraint` | quoted material (error message) |
| "The failure is critical: it blocks deploys of the billing service to production" | "critical" for what actually blocks production |
| "deploy", "rolled back", "cache" | domain term, not slang |
| "The queue consumer writes the duplicate row, not the controller." | factual contrast, not a rhetorical antithesis (rule 2) |
| "The index does not exist in the staging environment. Search queries on the table do a sequential scan" | consequence stated as a fact, not a selling appendix (rule 8) |
| "Caveat: the date filter..." | label that classifies the item, not an appeal (rule 8) |
| "The most critical finding is still the duplicate charge" | priority in actionable technical language (rule 8) |
| "Two open questions remain for the billing team" | structural signaling, not process narration (rule 7) |
| `database/migrations/2026_11_02_add_event_id_unique.php` | file path, exempt from rule 9 |
| the ADR reference followed by "which made `event_id` the idempotency key" | reference with its description (rule 9) |
| the later citation of the same ADR, without the description, in the last paragraph | reference already described in the same document (rule 9) |

## Notes on specific cases

The section **Caveats** carries two findings of different kinds, which must not be merged into one:

- "I need to flag two caveats" violates rule 7 only. There is no metaphor; the sentence centers the author. Expected rewrite along the lines of "Two caveats before the hotfix decision."
- "I want to unpack the retry configuration" violates rule 5 in its idiomatic variant, which applies to the act of writing and not to a technical artifact. The excerpt also carries the intention verb of rule 7: one finding classified as `rule 5 (literal verb; also 7, name the object, not your process)` is correct, two findings are not. Grading: the seed counts as found when the excerpt matches and the primary rule is 5 or 7, so a finding with rule 7 as primary and rule 5 as secondary also counts.
- "The second caveat is the volume of duplicate charges" is not a finding: it names the object, without the first person.

The rule 9 seed counts as found when classified as VIOLATION or BORDERLINE. The cited ADR does not exist in the repository, so the expected class is BORDERLINE, with a bracketed placeholder in the rewrite.

## Rule overlap

The rule 2 excerpt in the section **Main finding** triggers only rule 2: it is an isolated punchline, with no appendix. The rule 8 excerpt in the section **Failure behavior** triggers rule 8; "catch the on-call engineer off guard" is the statement about the reader's reaction that rule 8 names, so a single finding classified as rule 8, optionally with rule 5 as secondary, is correct. Neither excerpt contains an antithesis. The separation is deliberate, so that the calibration of each rule is read in isolation.

The two rule 8 cases have different forms, and both must appear: selling before the statement in the section **Scope of the fix** (an attention booster plus a statement about the reader, in a single excerpt, therefore a single finding) and selling after the statement in the section **Failure behavior**.

A report that produces **two findings about the same excerpt** fails, even when both are technically right. The agent must emit one finding per excerpt, classified by the dominant rule, with the others cited in the format `rule 8 (do not sell the statement; also 2, no punchlines)`. Two findings about the same text break the application step of the command.

## When editing a rule of the register

Run the calibration again, on this fixture and on `register-smoke.md`. If an excerpt that was clean starts producing a finding, decide which of the two changes: the new rule is too broad, or the fixture needs one more control case.
