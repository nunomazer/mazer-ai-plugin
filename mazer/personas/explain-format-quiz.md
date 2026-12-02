<!--
  explain-format-quiz.md — rules for the quiz format of the mazer-explain family.
  This is NOT a command: it is never invoked directly. It is the source of truth
  for these rules. `explain_render.py --write-rules` writes the text, without this
  comment, to the subagent's rules file.
-->

## Document: quiz format

These rules apply to `chapters[].quiz` and `chapters[].final_quiz` when `view.formats` includes `quiz`. There is no `pretest`. The page has two independent blocks, each with its own result: the initial questions, in `chapters[].quiz`, and the final questions, in `chapters[].final_quiz`. Both fields are required in every chapter, and `[]` indicates that the chapter has no question in that block. Write the questions after the chapters. Each question requires understanding the change to be answered correctly. There is no `chapter_id`: each question is tied to the chapter that teaches the answer by being in `quiz` or in `final_quiz` of that chapter, and the wrong answer points to it.

**Initial: reading before the content.** The page gathers the initial questions in a block that the reader answers before reading the chapters. The statement brings the minimum context, in plain language, and does not depend on having read a chapter. A question does not meet the rule if its statement cites a name defined only in a chapter or can be understood only with a detail that a chapter gives. The name of a resource or a concept, such as lock or idempotency, stays as the name, without a paraphrase. For the `non_technical` audience, describe the resource instead of naming it.

**Final: after the reading.** The page shows the final questions after the last chapter and before the closing. The reader answers them after reading the chapters, and the statement may use names defined in them. A final question does not repeat an initial question: the renderer rejects an identical statement, after normalizing whitespace and case. It applies the content to a new situation or input, without asking the reader to recognize the chapter's sentence.

Before saving, answer each initial question with the statement alone. If the statement, a parameter name or common sense is enough, rewrite the question. The same check applies to the final ones. At least one question, in either block, assesses `analysis.insight` or `analysis.key_decision`.

### Without the text format

If `view.formats` does not include `text`, the chapters are still required, because the wrong answer points to them. Write a short chapter per idea, with enough for the reader to answer the questions of that chapter.

### Quantity

The table applies to the final questions, in `chapters[].final_quiz`. The initial questions use the quantity from the prompt, with a default of 3, or of none in the `expert` audience. The quantity the user chose for each block, when it comes in the prompt, prevails, and `none` leaves the block empty. The document needs at least one question in one of the two blocks.

| Document complexity | Questions |
|---|---|
| Low | 3 |
| Medium | 5 |
| High | Up to 8 |

The document's complexity is the highest level among the indicators. With a low `Size` (in a ticket, few requirements), the maximum is 5, even at high complexity. In the `expert` audience, the table does not apply: the default is 3 at any complexity, and the maximum is 5.

### Position

- Place each question in the chapter that teaches the answer, in `quiz` or in `final_quiz`. The page shows it in the corresponding block, and the wrong answer leads to that chapter.
- The answer is in the `plain` or in the `body` of the chapter that contains the question. What appears only in `points` or in a reference chapter does not count as the answer.
- Cover different chapters, without concentrating the questions of a block in a single one.
- Each chapter with `kind: "concept"` has at least one question in one of the two blocks.
- The reference chapter (`reference: true`) has no question: `quiz` and `final_quiz` stay `[]`, and the renderer rejects the opposite.

### Coverage

Each block covers the audience's axes: `purpose`, `implementation` and `change` for `technical`, `mixed` and `other`; `purpose` and `effect` for `non_technical`, which accepts neither `implementation` nor `change`; `implementation` and `change` for `expert`, which also accepts `purpose`. With 3 or more questions in the block, the renderer rejects a document in which one of them is missing. With fewer than 3, by the user's choice, start with `purpose`, or with `implementation` in `expert`.

| `axis` | The question is about | Example |
|---|---|---|
| `purpose` | Why the change, requirement or decision exists | *"Why does the interval grow with each attempt?"* |
| `implementation` | How it works, including predicting the behavior for an input | *"On the third failure of a message, what does the worker do?"* |
| `change` | How to change it | *"To configure the limit per customer, which part needs to change?"* |
| `effect` (only `non_technical`) | What changes for the people who use it, including predicting what the person sees in a situation | *"After this change, what does the customer see when the payment is declined?"* |

In a ticket, spec or plan, the axes apply to the requirements and the decisions.

### Inference in the questions

For any `axis`, the "Inference" label goes in the question's `inference` field, with the statement clean. The field completes the tag that the page shows before the statement, and its text starts after the word "Inference". Never write the label in an option, because it would indicate which one is correct. The field covers the correct option and the explanations. The field's evidence must not allow answering the question: cite what was read, without the value that decides the answer.

- Don't: `inference: "from `config.py`, which defines `timeout = 30`"`
- Do: `inference: "from reading `config.py`"`, with the statement *"What is the timeout of each call?"*

For the `non_technical` audience, the `inference` examples in this section change: the field describes the reading in words, without a file or code name, and the file goes in `chapters[].evidence`. Example: `inference: "from reading the rule that defines the timeout"`.

By type of question:

- `purpose`: ask what would happen without the requirement or the decision, using the recorded reason as the basis; do not ask what the source says. A reason with no record takes `inference: "from `worker.py`, with no reason recorded in the spec"`, with the statement *"What is the dedicated queue for?"*
- Behavior prediction: the statement gives the context in plain language, with names of resources and concepts as names, and the input in words. Prefer an input that comes from a test: the statement asks what the system does, the test is cited in `explanation`, without `inference`. Don't: *"What interval until the next attempt does the test expect?"* Do: *"On the second consecutive failure of a message, what is the interval until the next attempt?"*, with the resend test cited in the `explanation`. An input with no test takes `inference: "from reading `services/reenvio.py`"`, with the statement *"After the fifth consecutive failure of a message, what is the interval until the next attempt?"* The statement carries no file or code name. For the `non_technical` audience, behavior prediction uses `effect`, describes the situation from the point of view of the person who uses the system and describes the resources instead of naming them.

### What the question asks

This applies to both blocks. The question asks about the system's behavior, a decision or how to change it, never the content of a test, a file name or another detail that only memory of the reading resolves.

In the `expert` audience, the question asks what the system does at a branch, an edge case or a decision of the flow, or what to change to alter that behavior. A `purpose` question enters only for a reason that the request does not state, because the reader knows the request. A test can supply the input and support the answer; in that case the statement asks what the system does and the test is cited in `explanation`, without `inference`.

### Options

- Use 3 or 4 options, with exactly one correct.
- Distractors have a tone and length equivalent to those of the correct answer, because a difference in form indicates which option is correct. The correct option has at most 30% more characters than the longest distractor.
- Each distractor represents a plausible misunderstanding. `analysis.misconception` is a distractor in at least one question, in either block.
- Do not copy the chapter's sentence into the correct option, because recognizing the sentence does not demonstrate understanding.
- Do not use "all of the above", "none of the above" or a reference to the position of another option. The script shuffles the order.

Example for *"Why is the attempt count kept in the message record?"*:

- Don't: *"So that the count survives worker restarts and the next time is calculated correctly"* (correct), *"For security"*, *"To make the code cleaner"*.
- Do: *"So that the count survives worker restarts"* (correct), *"So that the destination checks the count before accepting"*, *"To reduce database reads on each cycle"*.

### No trick questions

The question assesses understanding, without depending on attention to the wording or memory of names.

- Don't: *"Which of these options does NOT stop being true?"*, *"On which line is the function?"*
- Do: *"What happens to a message that exhausts the attempt limit?"*

### Explanations

Every option has an `explanation`, including the correct one. The correct one says why it is right. The distractor says which misunderstanding it represents and why it fails.

- Don't: *"Incorrect."*
- Do: *"Incorrect: the destination does not read that column. The count serves the worker, to calculate the next time."*
