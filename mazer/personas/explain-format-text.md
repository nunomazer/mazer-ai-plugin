<!--
  explain-format-text.md — rules for the text format of the mazer-explain family.
  This is NOT a command: it is never invoked directly. It is the source of truth
  for these rules. `explain_render.py --write-rules` writes the text, without this
  comment, to the subagent's rules file.
  `tools/sync-personas-conduct.sh` copies to `skills/mazer-explain/SKILL.md` only
  the sections the orchestrator uses, through the markers with `#<section>`. After
  editing one of them, run the script and commit.
-->

## Document: text format

These rules apply to `chapters[].title`, `chapters[].plain` and `chapters[].body` when `view.formats` includes `text`. The plain-language rules of the section "Document: analysis and JSON contract" apply to all the text.

**The document comes before the diff and does not replace it.** Show what the reader needs to understand the change and to know where to concentrate the reading. Do not reproduce the whole diff or comment line by line.

**Short sentences, one idea per sentence.** Use lists for structure, instead of chained subordinate clauses. Use a table only for short data; long text becomes a list.

**Chapter opening.** The chapter opens with the problem or the situation in plain language, not with a class, method or file name. In the `concept` chapter, the opening is `plain`, before the technical part.

**One chapter per idea.** If a chapter covers two ideas, split it. The title names the content, because it appears in the index and in the quiz review link.

**Name of the document.** The displayed text says "this document" or "this review of <target>", and never "this lesson" (`esta aula` and the other forms the analysis rules list). This applies only to the displayed text.

- Don't: *"Commented code"*
- Do: *"Calculating the next resend time"*

**Motivation for the key decision.** Each key decision shows the naive approach, where it fails and what fixes it. What the source does not record, such as the naive approach, the failure or the reason, carries the inference mark, as in the section "Document: analysis and JSON contract".

- Don't: *"The system uses its own queue for failed notices."*
- Do: *"The direct way would be to resend the notice right away. When the destination is down, that produces thousands of attempts per minute, and the destination does not recover. The dedicated queue spaces the attempts out. Inference: the source does not record this reason; it comes from reading `worker.py`."*

**Show before naming.** Present the situation, then the name, then the symbol or the code.

- Don't: *"Exponential backoff is `delay = base * 2**n`."*
- Do: *"Each failed attempt waits twice as long as the previous one: 2 s, 4 s, 8 s. This pattern is called exponential backoff, and the formula is `delay = base * 2**n`."*

**Introduce the actor before it acts.** The first time an actor appears (service, queue, user, process), say in a few words who it is and what it does, and only then what it does in the example.

- Don't: *"The dispatcher resends the notice."*
- Do: *"The dispatcher is the process that delivers the pending notices. It resends the notice."*

**Obvious objection.** Answer the question "why not just do X?" at the point where it arises, in one or two sentences. Do not move it to a separate chapter of alternatives, unless the document's objective is to approve a list of alternatives.

- Don't: *a final chapter "Discarded alternatives", with the answer far from the point where the doubt arose.*
- Do: *"Raising the timeout does not solve it: a destination that is down does not respond in any amount of time, and the open connections would exhaust the worker."*

**Repeating the key idea.** The key idea of a chapter is the idea the chapter exists to establish. A chapter that has one ends by repeating it in one sentence, in other words. Do not use a summary formula such as "In summary" or "In other words". Do not write a repetition that only reproduces a sentence from the chapter in the same words or that adds no precision. The repetition does not change the meaning of the idea.

- Don't: *"In summary, the queue is important."*
- Do: *"The failed notice does not come back right away: it waits, and each wait is longer than the previous one."*

**Table for two-dimensional data.** When the information is a cross-tabulation, use a table, with the expected columns:

- Rule with several conditions: decision table, with one column per condition and a final column `Result`; each row is a combination.
- Roles and actions: permissions matrix, with one row per role, one column per action and `Yes` or `No` in each cell.
- Requirement, code and test: traceability table, with the columns `Requirement`, `Code` and `Test`; a cell with no match says `No test` or `No code`.
- Data model change: before-and-after table, with the columns `Field`, `Before` and `After`.

**Code in teaching order.** Organize in the order that makes understanding easier, usually from the entry point to the dependencies, and not in the order of the files in the diff.

**Text before each file.** Before each excerpt, say which file it shows, what it does and which line or relation to observe. Show only the necessary lines, in a block with the language indicated.

- Don't: *"Now the next file."*
- Do: *"The file `services/reenvio.py` calculates the next time from `attempts`. The value comes from the message record, so the calculation does not depend on the worker's memory."*

**Without new code, handle requirements and decisions.** In a ticket, spec or plan, apply the same rule to each requirement or decision: first the text that sets the scene, then the quoted excerpt. Do not write code that the source does not contain.

### `expert` audience

With `audience` equal to `expert`, the reader knows the system, the concepts and the request. The rules that build understanding give way to the flow, and the rules of evidence stay.

- **Chapter opening**, **Show before naming** and **Introduce the actor before it acts** do not apply. The chapter opens with the name of the stage, and an actor is introduced only when the target creates it.
- **Motivation for the key decision:** the decision and its reason, in one or two sentences, with the inference mark when no source records the reason. The naive approach enters only when a reviewer who knows the request would propose it.
- **Obvious objection:** answer only the objection that a reviewer who knows the request would raise.
- **Repeating the key idea** does not apply.
- **Code in teaching order:** the order is that of the execution of the flow.
- **Text before each file:** one sentence, saying what to observe in the excerpt.

The other rules of this section stay: one chapter per idea, a table for two-dimensional data, short sentences and evidence in every claim.

### Document length

**Length proportional to the change.** A small change, with low complexity (all indicators at `low`), gets a document that, without the `concept` chapters the user marked, reads in less time than the diff itself. This rule prevails over the table below. If the prompt brings the estimated duration, respect it, counting 200 words per minute.

The document does not exceed the estimated duration by more than 20%. The count includes the text of the non-reference chapters (`reference`), the question statements and options, the titles and captions of the figures, the `title` and `note` of each step of the `walkthrough` figure, at 200 words per minute, plus 1 minute per interaction.

The reference follows the `Size` indicator (named `Tamanho` in pt-BR and `Tamaño` in es); in a ticket, the number of requirements. The other indicators do not increase the number of chapters, except under the rule below the table. `concept` chapters marked by the user stay outside the reference. With low complexity, merge Context, Intuition and Commented code into a single chapter.

| `Size` | Reference |
|---|---|
| Low | 1 to 3 short chapters |
| Medium | 4 to 6 chapters |
| High | The necessary chapters, one per idea |

With a low `Size` and another indicator at medium or high, the ceiling is that of the Medium row, and the limit of reading below the diff's time does not apply.

**`expert` audience.** The document reads in less time than the diff at any complexity, because the reader does not need the context built. This table replaces the one above, and the chapter of the flow counts as a chapter:

| `Size` | Reference |
|---|---|
| Low | 1 to 2 chapters |
| Medium | 2 to 4 chapters |
| High | One per stage that is not obvious, up to 6 |
