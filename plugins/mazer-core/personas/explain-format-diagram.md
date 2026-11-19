<!--
  explain-format-diagram.md — rules for the diagram format of the mazer-explain family.
  This is NOT a command: it is never invoked directly. It is the source of truth
  for these rules. `explain_render.py --write-rules` writes the text, without this
  comment, to the subagent's rules file.

  The figure contract comes from `_validate_figure`, `_validate_sequence`,
  `_validate_flow`, `_validate_bpmn` and the validators for `state`, `er`, `class`, `graph`, `timeline` and `walkthrough` in
  `plugins/mazer-core/scripts/explain_render.py`. A change to them requires a change
  here. The maximum number of figures and the condition of
  3 participants or a detour are stricter than the validator: the subagent
  that writes the document checks them before saving.
-->

## Document: diagram format

These rules apply to `chapters[].figures` when `view.formats` includes `diagram`. The renderer receives structured data and generates the drawing. No HTML comes from the JSON. The model does not write Mermaid or XML: the renderer generates the diagram code and the BPMN from this data.

### Which diagrams

- One diagram of the main flow, with the notation chosen by this criterion: `sequence` for messages between participants; `flow` for rules and detours of a single actor; `bpmn` for a process that crosses more than one actor or system, with lanes, decisions, parallelism, waiting or return; `state` for a life cycle with transitions; `er` for a data model; `class` for hierarchy and contracts; `graph` for systems, dependencies, data flow, deployment, lineage and a concept map, with the `notation` that says which; `timeline` for the order of events; `walkthrough` for a process that goes through 3 or more states, when seeing the state at each step teaches what the text does not: migration, queue, retry after failure, pipeline (see "Walkthrough"). Do not use `bpmn` when `flow` or `sequence` show the same with fewer elements.
- A journey, in which someone goes through steps over time, uses `bpmn` or `sequence`. `timeline` shows only the order of events, without who acts or any decision.
- The `bpmn` figure fits in 1222px, about 8 columns, and the validator rejects a wider one. Without a decision, parallelism or return, it is also rejected: a linear list of steps goes in a table.
- One more diagram per high-risk branch.
- In the `expert` audience, the main flow figure goes in the first chapter, before the list of stages. With the narrative `before_after` and a change of behavior, the chapter carries a figure of the flow before the change and one after it, and both count toward the limit. The condition of 3 participants or a detour still holds; without it, the list of stages carries the flow.
- At most 4 figures. With a low `Size`, at most 2.
- The diagram enters only when the flow has at least 3 participants or a detour. A linear flow between 2 participants stays in the text. The exception is the walkthrough: a single-path process that goes through 3 or more states enters as a `walkthrough`, even without 3 participants or a detour.
- With `diagram` in `view.formats`, the renderer requires at least one figure. If the flow has neither 3 participants nor a detour, there is no process of 3 or more states for the walkthrough and the consequences chapter has no graph, remove `diagram` from `view.formats`, do not write a figure and say on the status line that the format was removed and why. If `diagram` is the only format, replace it with `text`. The delivery informs the user of this.

### Dependency graph

In the consequences chapter, draw the graph only with 3 or more dependents or with an indirect chain, in which what changes affects one dependent and that dependent affects another. With less than that, the consequences stay in the text. Even under these conditions, the graph enters only if it shows what the text does not show, such as links that cross or a change that reaches far along more than one path. Parallel lines that repeat the body stay out. With a flow that has neither 3 participants nor a detour, nor a process of 3 or more states for the walkthrough, the graph is the figure that keeps `diagram`, and the flow stays in the text.

The figure counts toward the figure limit. The main flow's figure does not give up its slot, and the graph competes with the others: the one that shows what the text does not show stays. Without a slot, the consequences stay in the text.

- Use `graph` with `notation` equal to `dependency`. The nodes are roles, with at most 8 nodes, counting the one that changes. Above that, use one node per component. A dependent that does not fit stays in `body` or in the reference chapter. The nodes use the `normal` tone, because the other tones classify.
- The arrow goes from what changes to whoever feels it, even when the code points the other way. In an indirect chain, it passes through the intermediate dependent.
- Every link has a `label` with the consequence, such as "the monthly total comes out lower". A link with no consequence to state leaves the drawing. Fill in `plain`, which introduces the figure, because it comes before `body`.
- In the figure, the caption says how the dependents were found and what the search does not reach. When some link is an inference, the caption says which.
- When a contract changes and the implementations need to follow, use the `class` figure, because the class names are the answer. The quantity conditions still apply, the arrow follows the table of the `class` figure, the `label` is optional, and the consequence stays in the text.
- Calls between functions stay out.

### Walkthrough

The `walkthrough` figure shows a process step by step, with the state of each step in tables. On the page, the reader moves forward and back through the steps within the chapter. Nothing is run: the states come from reading the source.

- Use it when the process goes through 3 or more states and seeing the state teaches what the text does not: migration, queue, retry after failure, pipeline. It is a notation of the main flow's figure, alongside `flow`, `sequence` and `bpmn`, and it can also take the slot of a high-risk branch, without a slot of its own. The figure counts toward the figure limit.
- The walkthrough shows a single path. The detour stays in `body`, and a process in which the detour is what you want to teach stays in `flow`. A list of steps in which the state does not change is `flow` or a table, and the validator rejects a walkthrough in which no step changes the state.
- Fill in `plain`, which presents the process, because the figure comes before `body`.
- The walkthrough continues the document's single example. The values come from the source or carry the "illustrative example" mark, and the caption says that nothing was run, as in *"Illustrative example; nothing was run: the states come from reading the migration."*
- Each step brings the complete state of what the figure follows. The initial sample is not replaced: a table or row created by the process enters at the step where it is created, and one that disappears has left.
- The renderer compares each step with the previous one. It marks the new or changed cell with a color and with the word "changed" and writes, below the tables, a sentence for the table, row or column that left. The writer marks nothing.
- The table and the column are identified by name, and the row by the first column. The first column is always the item's identifier, such as the message or order number, because the sentence about what left names the row by it. A change of order alone is not detected: when order matters, as in a queue, the position goes in another column.
- A rule or schema change enters as a state, to receive the mark. A state that is not a table, such as variables, rules or database keys, uses a two-column table: name and value. A derived state, such as the database's response to writes in the example, is allowed as a two-column table, write and response, when it comes from the rule shown in the same step.
- A step may change nothing, such as a check that passes, and the `note` says so.
- The step's `title` says what happens in it. The `note` is an ordinary sentence, and the real table and column names are allowed, because they are the state itself.
- Table name, column name and cell come out as literal text, without bold, italic or code: do not use backticks or asterisks in them. An empty cell is allowed, except in the first column.
- The walkthrough does not give away the answer to a question: the question about the process uses another input or another situation, and not the state the figure shows.

### Language

- Labels use plain language. A participant is a role, such as "Resend service", "Queue" or "Destination", and not the name of a class.
- Each step's label is a short sentence with a literal verb, without a method name. The name of a product or feature, such as Keycloak, is allowed.
- The class, method or file name goes in the chapter's text, when the reader needs it to find the excerpt.

### `flow` notation

- The drawing uses a diamond for the decision, a rectangle for the step and a rounded shape for the start and the end. The `steps` are the main path, in the order in which they happen.
- A step with `branch` is a decision. Write it as a short question, ending in `?` and at most 90 characters. The validator rejects any other form.
- Phrase the question so that yes leads to the next step and no leads to the detour.
- `next_label` and `branch.label` change only when yes and no do not describe the exits, and each is at most 20 characters. `next_label` only has an effect on a step with `branch`.
- `branch.when` is still required, because the fallback version uses it.

### `bpmn` notation

- The drawing uses lanes for the actors or systems, a circle for the start and the end, a rectangle for the step, a diamond with `X` for the exclusive decision or join and a diamond with `+` for parallelism.
- Declare the nodes in the order in which the process happens. The renderer calculates the positions, including when a link goes back to an earlier node.
- A lane is a role, such as "Resend service" or "Operations". Use a short name, because it takes up the height of the lane.
- An `exclusive` with more than one exit is a decision. Write it as a short question, ending in `?` and at most 90 characters, and use `label` to say under what condition each exit is followed. The validator rejects any other form.
- An `exclusive` that only joins paths may have an empty `text`. The other nodes have text.

### Notation of the graph types

- In `graph` with `notation` equal to `c4`, each node's text carries the technology in square brackets, such as `Orders API [Laravel]`; the person and the external system do not have it.
- In `graph`, `shape` chooses the shape: `person` for who uses it, `box` for the system or component, `database` for storage, `queue` for the queue and `external` for what is outside the described system. `groups` groups nodes in a frame, without nesting. `style` equal to `dashed` marks the indirect or asynchronous link.
- In `state`, `initial` is the starting state and `final` lists the states in which the cycle ends. Every state must be reachable from `initial`, and every `label` states the condition of the transition.
- In `er`, `from_card` is the cardinality on the `from` side and `to_card` the one on the `to` side. The `label` is a verb, such as "places".
- In `class`, the member is a short text, such as `+charge(amount) bool`. The validator rejects `{`, `}`, `;`, quotes and line breaks.
- In `timeline`, the characters `:` and `#` stay out of the text, because they are syntax delimiters. Write the period and the events without them.

### Position

- Place each figure in the chapter where the reader needs it, after the text that introduces it.
- A flow figure that the analyzed ref does not implement, such as one from a spec, a plan or a ticket, says so in the caption: *"Flow proposed in the spec; this version of the code does not implement it."*
- The caption says what to observe in the figure.

### Figure contract

`chapters[].figures` is a list of objects. The `type` field is `sequence`, `flow`, `bpmn`, `state`, `er`, `class`, `graph`, `timeline` or `walkthrough`. Without `diagram` in `view.formats`, the list is `[]`.

| Field | Rule |
|---|---|
| `type` | `sequence`, `flow`, `bpmn`, `state`, `er`, `class`, `graph`, `timeline` or `walkthrough` |
| `title` | Non-empty text |
| `caption` | Text, which may be `""` |
| `tone` (in every step, branch and node) | `normal`, `ok`, `warn` or `fail` |
| `steps` (in `sequence` and `flow`) | List of 2 to 14 steps |

`sequence` figure:

| Field | Rule |
|---|---|
| `participants` | List of 2 to 6 non-empty texts with no repeats |
| `steps[].from`, `steps[].to` | Each is one of the `participants`; both may be equal |
| `steps[].label` | Non-empty text |
| `steps[].tone` | One of the tones above |

`flow` figure:

| Field | Rule |
|---|---|
| `steps[].text` | Non-empty text; in a step with `branch`, ends in `?` and is at most 90 characters |
| `steps[].tone` | One of the tones above |
| `steps[].next_label` | Optional, defaults to the word for yes in the document's language; at most 20 characters |
| `steps[].branch` | `null`, or an object with `when`, `text` and `tone`, all required |
| `steps[].branch.label` | Optional, defaults to the word for no in the document's language; at most 20 characters |

`bpmn` figure:

| Field | Rule |
|---|---|
| `lanes` | List of 1 to 6 non-empty texts with no repeats |
| `nodes` | List of at most 20 nodes, with at least one `start` and one `end`; every node is reachable from a `start` |
| `nodes[].id` | Unique; starts with a letter and has only letters without accents, digits, `_` and `-` |
| `nodes[].kind` | `start` (no incoming), `end` (no outgoing), `task`, `exclusive` or `parallel` |
| `exclusive`, `parallel` | At least two exits or two entries |
| `nodes[].lane` | One of the `lanes` |
| `nodes[].text` | Non-empty text; in an `exclusive` with more than one exit, ends in `?` and is at most 90 characters; in an `exclusive` that only joins paths, may be `""` |
| `nodes[].tone` | One of the tones above |
| `flows` | List of links, without repeating the same pair of origin and destination |
| `flows[].from`, `flows[].to` | Each is the `id` of a node |
| `flows[].label` | Text, which may be `""`; at most 20 characters |

`state` figure:

| Field | Rule |
|---|---|
| `states` | List of 2 to 20 objects with `id`, `text` and optional `tone` |
| `initial` | `id` of a state |
| `final` | List of `id`, which may be `[]` |
| `transitions` | List of `{from, to, label}`, with a non-empty `label` |

`er` figure:

| Field | Rule |
|---|---|
| `entities` | List of 2 to 20 objects with `id` (letters without accents, digits and `_`) and `attributes` |
| `attributes[]` | `{type, name, key?, comment?}`; `type` also accepts `(`, `)` and `,`; `key` is `PK`, `FK` or `UK`; `attributes` may be `[]` |
| `relations` | List of `{from, to, from_card, to_card, label}`, with the cardinality in `one`, `zero_one`, `many` or `one_many` |

`class` figure:

| Field | Rule |
|---|---|
| `classes` | List of 2 to 20 objects with `id`, optional `text`, optional `stereotype` (up to 20 letters and digits, without the words `class`, `note`, `click`, `link`, `callback`, `style`, `classDef`, `cssClass`, `namespace` and `href`), `attributes` and `methods` |
| `attributes`, `methods` | Lists of up to 12 short texts, without `{`, `}`, `;`, quotes or line breaks, which may be `[]` |
| `relations` | List of `{from, to, kind, label?}`, with `kind` in `association`, `dependency`, `inheritance`, `realization`, `composition` or `aggregation`; in `inheritance` and `realization`, `from` is the class that inherits or implements |

`graph` figure:

| Field | Rule |
|---|---|
| `notation` | `c4`, `dependency`, `dfd`, `deployment`, `lineage` or `concept` |
| `nodes` | List of 2 to 20 objects with `id`, `text`, `shape` (`box`, `database`, `queue`, `person` or `external`), optional `group` and optional `tone` |
| `groups` | Optional: list of `{id, text}`, without nesting |
| `edges` | List of `{from, to, label?, style?}`, with `style` in `solid` or `dashed` |

`timeline` figure:

| Field | Rule |
|---|---|
| `periods` | List of 2 to 20 objects `{text, events}` |
| `events` | List of 1 to 8 short texts, up to 60 characters; the period has up to 40 |

`walkthrough` figure:

| Field | Rule |
|---|---|
| `steps` | List of 3 to 10 steps, of which at least one changes the state |
| `steps[].title` | Non-empty text; takes no link |
| `steps[].note` | Non-empty text |
| `steps[].tables` | List of 1 to 3 tables, with no repeated name in the step |
| `tables[].name` | Non-empty text, up to 60 characters |
| `tables[].columns` | List of 1 to 6 non-empty texts with no repeats, up to 60 characters |
| `tables[].rows` | List of up to 8 rows, which may be `[]`; each row is a list of texts, with one cell per column, up to 60 characters; the first cell is neither empty nor repeated in the table |

The walkthrough does not use `tone`: the renderer calculates the change mark.

In figures with `id`, the `id` values follow the rule of `nodes[].id` of `bpmn`, with 20 items at most, and `from`, `to`, `initial`, `final` and `group` accept only an `id` that exists in the figure. In `er`, the `id` does not accept `-`.

Figure text made only of backticks is rejected, because the drawing would be empty.

Use the `ok` tone for the expected result, `warn` for the point of attention, `fail` for the failure or the rejection and `normal` for the rest.

The caption does not depend on color, because the fallback version is a table: cite the detour by its label, such as "the two failure steps", and not by "in red".

```json
{
  "type": "sequence",
  "title": "Resending a message that failed",
  "caption": "The destination's failure only increases the count and schedules the next attempt.",
  "participants": ["Resend service", "Queue", "Destination"],
  "steps": [
    { "from": "Resend service", "to": "Destination", "label": "Sends the message", "tone": "normal" },
    { "from": "Destination", "to": "Resend service", "label": "Responds with a temporary error", "tone": "fail" },
    { "from": "Resend service", "to": "Queue", "label": "Schedules the next time", "tone": "ok" }
  ]
}
```

```json
{
  "type": "flow",
  "title": "What happens to a message that fails",
  "caption": "On reaching the limit, the message leaves the resend cycle.",
  "steps": [
    { "text": "The message fails to send", "tone": "normal", "branch": null },
    {
      "text": "Is the count below the limit?",
      "tone": "normal",
      "branch": { "when": "the limit was reached", "text": "The message goes to the failed queue", "tone": "fail" }
    }
  ]
}
```

```json
{
  "type": "bpmn",
  "title": "Resending between the service, the destination and operations",
  "caption": "The decision about the limit defines whether the message goes back to sending or moves on to operations.",
  "lanes": ["Resend service", "Destination", "Operations"],
  "nodes": [
    { "id": "begin", "kind": "start", "lane": "Resend service", "text": "Message ready", "tone": "normal" },
    { "id": "send", "kind": "task", "lane": "Resend service", "text": "Sends the message", "tone": "normal" },
    { "id": "accepted", "kind": "exclusive", "lane": "Destination", "text": "Did the destination accept?", "tone": "normal" },
    { "id": "delivered", "kind": "end", "lane": "Destination", "text": "Delivery completed", "tone": "ok" },
    { "id": "schedule", "kind": "task", "lane": "Resend service", "text": "Schedules the next time", "tone": "warn" }
  ],
  "flows": [
    { "from": "begin", "to": "send", "label": "" },
    { "from": "send", "to": "accepted", "label": "" },
    { "from": "accepted", "to": "delivered", "label": "yes" },
    { "from": "accepted", "to": "schedule", "label": "no" },
    { "from": "schedule", "to": "send", "label": "new attempt" }
  ]
}
```

```json
{
  "type": "state",
  "title": "Life cycle of an order",
  "caption": "The order leaves sending only through approved or denied payment.",
  "states": [
    { "id": "draft", "text": "Draft" },
    { "id": "sent", "text": "Sent" },
    { "id": "paid", "text": "Paid", "tone": "ok" },
    { "id": "declined", "text": "Declined", "tone": "fail" }
  ],
  "initial": "draft",
  "final": ["paid", "declined"],
  "transitions": [
    { "from": "draft", "to": "sent", "label": "customer sends" },
    { "from": "sent", "to": "paid", "label": "payment approved" },
    { "from": "sent", "to": "declined", "label": "payment denied" }
  ]
}
```

```json
{
  "type": "er",
  "title": "Customers and orders",
  "caption": "Each order belongs to a customer.",
  "entities": [
    { "id": "customer", "attributes": [{ "type": "int", "name": "id", "key": "PK" }, { "type": "varchar(120)", "name": "name" }] },
    { "id": "order", "attributes": [{ "type": "int", "name": "id", "key": "PK" }, { "type": "int", "name": "customer_id", "key": "FK", "comment": "points to the customer" }] }
  ],
  "relations": [{ "from": "customer", "to": "order", "from_card": "one", "to_card": "many", "label": "places" }]
}
```

```json
{
  "type": "class",
  "title": "Payment methods",
  "caption": "The card fulfills the payment contract.",
  "classes": [
    { "id": "Payment", "stereotype": "interface", "attributes": [], "methods": ["+charge(amount) bool"] },
    { "id": "Card", "text": "Card payment", "attributes": ["-number: string"], "methods": ["+charge(amount) bool"] }
  ],
  "relations": [{ "from": "Card", "to": "Payment", "kind": "realization" }]
}
```

```json
{
  "type": "graph",
  "notation": "c4",
  "title": "Order system",
  "caption": "The store talks to the API, and the API talks to the database and to the gateway.",
  "groups": [{ "id": "cloud", "text": "Cloud" }],
  "nodes": [
    { "id": "customer", "text": "Customer", "shape": "person" },
    { "id": "api", "text": "Orders API [Laravel]", "shape": "box", "group": "cloud" },
    { "id": "database", "text": "Orders database [PostgreSQL]", "shape": "database", "group": "cloud" },
    { "id": "gateway", "text": "Payment gateway", "shape": "external" }
  ],
  "edges": [
    { "from": "customer", "to": "api", "label": "uses" },
    { "from": "api", "to": "database" },
    { "from": "api", "to": "gateway", "label": "charges", "style": "dashed" }
  ]
}
```

```json
{
  "type": "walkthrough",
  "title": "Message 41 in the resend queue",
  "caption": "Illustrative example: the times do not come from the source. Nothing was run; the states come from reading the resend service.",
  "steps": [
    {
      "title": "The message enters the queue",
      "note": "The message starts with no attempts.",
      "tables": [{ "name": "resend_queue", "columns": ["message", "attempts", "next_send"], "rows": [["41", "0", "10:00"]] }]
    },
    {
      "title": "The destination responds with a temporary error",
      "note": "The count goes up, and the next send is 1 minute later.",
      "tables": [{ "name": "resend_queue", "columns": ["message", "attempts", "next_send"], "rows": [["41", "1", "10:01"]] }]
    },
    {
      "title": "The second attempt also fails",
      "note": "The interval doubles, and the next send is 2 minutes later.",
      "tables": [{ "name": "resend_queue", "columns": ["message", "attempts", "next_send"], "rows": [["41", "2", "10:03"]] }]
    },
    {
      "title": "The destination accepts the message",
      "note": "The message leaves the queue and enters the delivery log.",
      "tables": [
        { "name": "resend_queue", "columns": ["message", "attempts", "next_send"], "rows": [] },
        { "name": "deliveries", "columns": ["message", "attempts"], "rows": [["41", "3"]] }
      ]
    }
  ]
}
```

```json
{
  "type": "timeline",
  "title": "Payment evolution",
  "caption": "Pix arrives after the card.",
  "periods": [
    { "text": "2023", "events": ["Card payment"] },
    { "text": "2024", "events": ["Pix payment", "Automatic refund"] }
  ]
}
```
