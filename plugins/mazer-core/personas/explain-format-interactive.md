<!--
  explain-format-interactive.md — rules for the interaction format of the mazer-explain family.
  This is NOT a command: it is never invoked directly. It is the source of truth
  for these rules. `explain_render.py --write-rules` writes the text, without this
  comment, to the subagent's rules file.

  The contract comes from `_validate_interaction` and `_validate_interactions` in
  `plugins/mazer-core/scripts/explain_render.py`. A change to them requires a change
  here. The criterion for use and the content rules are stricter than the
  validator: the subagent that writes the document checks them before saving,
  and the content verifier checks them afterwards.
-->

## Document: interaction format

These rules apply to `chapters[].interactive` when `view.formats` includes `interactive`. Each interaction is an HTML, CSS and JavaScript snippet written by you. The renderer does not alter the snippet and runs it in an isolated `iframe`.

### When to use

Use an interaction when it shows a relation that the text and the static figure do not show, such as simulating input states and seeing the result of each rule, or comparing before and after. The linear sequence of states uses the `walkthrough` figure, from the diagram format, and the interaction is left for what depends on the reader's choice. Buttons that only repeat the chapter's text do not meet the criterion.

With `interactive` in `view.formats`, the renderer requires at least one interaction. If no relation meets the criterion, remove `interactive` from `view.formats`, do not write an interaction and say on the status line that the format was removed and why. If `interactive` is the only format, replace it with `text`. The delivery informs the user of this.

### Content

- The values come from the source. The simulated rule cites the source item in `caption` or in `description`.
- The illustrative example is identified as such in `caption` or in `description`, with the value that does not come from the source.
- The interaction does not give away the answer to a quiz question. If a question asks for the result of an input, the simulation does not offer that input.
- `description` says what the reader can do and what to observe. It is the text alternative: the fallback version and the fresh reader receive the title and this field, without the snippet.
- `title`, `caption` and `description` follow the document's language rules and accept bold, italic, code and link. Someone who reads only these fields understands what the interaction demonstrates.
- The text inside the snippet follows the same language rules. Color is never the only information in the result: accompany it with a word.

### Execution environment

The snippet works without a network and without an external library. The `iframe` has `sandbox` with only `allow-scripts`, without `allow-same-origin`, and the content policy accepts only CSS and JavaScript from the snippet itself and `data:` images. The snippet's code does not read the page that contains the `iframe`.

- Do not use `fetch`, `XMLHttpRequest`, `WebSocket`, `RTCPeerConnection`, external images, scripts or stylesheets, `localStorage`, cookies, form submission, `alert`, `confirm`, a new window, navigation or access to the page that contains the `iframe`. Use `<button type="button">` and keep the state in variables.
- The renderer rejects, case-insensitively, `<iframe`, `<frame`, `<object`, `<embed`, `<link`, `<meta`, `<base`, `RTCPeerConnection`, `RTCDataChannel`, `preconnect`, `dns-prefetch` and `prefetch` in `html`, `css` and `js`. The rejection does not catch the disguised form, such as the name assembled at run time, and a nested `iframe` or a `preconnect` in that form would reach the network. The content verification reads the code and treats these cases as a material finding.
- The snippet does not write to the console. Validation treats every console line from the snippet as an error.
- The initial state appears on load, without depending on a click.
- The height follows the content up to 1200 px. Above that, the content scrolls inside the `iframe`. The width goes from about 330 px, on a phone, to the page column, and the snippet must fit at both extremes.
- Use the page colors through `var(--name)`: `--bg`, `--fg`, `--muted`, `--border`, `--surface`, `--accent`, `--ok`, `--bad`, `--warn-bg` and `--warn-fg`. The values follow the reader's light or dark theme, and a fixed color breaks one of the two themes. The `button`, `input`, `select`, `a` and `code` elements already come with the page's style.

### Interaction contract

`chapters[].interactive` is a list of objects. Without `interactive` in `view.formats`, the list is `[]` or absent. The page shows the interaction after `body`.

| Field | Rule |
|---|---|
| `title` | Non-empty text |
| `caption` | Text, which may be `""` |
| `description` | Non-empty text |
| `html` | Text, which may be `""`. Content of the `body`, without `html`, `head` or `body` |
| `css` | Text, which may be `""` |
| `js` | Non-empty text |

The sum of `html`, `css` and `js` is at most 30 KB, counted in UTF-8 bytes.

```json
{
  "title": "Which check rejects the order",
  "caption": "Rules from item 3 of the spec. Illustrative example: the value of 500 does not come from the source.",
  "description": "Check the order's states and observe which check rejects it first. The order of the checks does not change with the states checked.",
  "html": "<label><input type=\"checkbox\" id=\"paid\"> Payment confirmed</label><br><label><input type=\"checkbox\" id=\"stock\"> Item in stock</label><p id=\"result\"></p>",
  "css": "#result { font-weight: 600; }",
  "js": "var paid = document.getElementById('paid');\nvar stock = document.getElementById('stock');\nvar result = document.getElementById('result');\nfunction evaluate() {\n  result.textContent = !paid.checked ? 'Rejected at the payment check.' : !stock.checked ? 'Rejected at the stock check.' : 'Accepted.';\n}\npaid.addEventListener('change', evaluate);\nstock.addEventListener('change', evaluate);\nevaluate();"
}
```
