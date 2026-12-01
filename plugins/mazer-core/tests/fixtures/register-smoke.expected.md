# Answer key — register-smoke.md

Calibration of the `mazer-language-reviewer` on a document in pt-BR. Run:

```
/mazer-core:mazer-language-review plugins/mazer-core/tests/fixtures/register-smoke.md
```

and choose **Do not apply** at the end (the option is shown in the user's language). The fixture must keep violating the register to serve as a test.

## Pass criterion

The auditor passes when it finds the eleven violations below, covering the nine rules, and produces **no** finding in the control paragraph. An extra finding in the control paragraph is a false positive and shows that the corresponding guard of the agent needs adjustment.

The document is in pt-BR, so the auditor applies the section `### Portuguese (pt-BR) patterns` of the register, and `## Out of scope` states no doubt about the document's language.

## Seeded violations

| Rule | Fixture section | Expected excerpt |
|---|---|---|
| 1 — state; do not justify yourself | `Contexto` | `e ninguém no time declarou isso como requisito, então não havia como eu prever esse caso` |
| 6 — no emphasis inflation | `Achado principal` | `completamente quebrada e obviamente nunca deveria ter chegado em produção` |
| 2 — no punchlines | `Achado principal` | `O risco caro não é o bug que aparece no teste — é o bug que passa no teste com convicção.` |
| 5 — literal verb | `Condições de reprodução` | `é onde a restrição de unicidade morde` |
| 4 — one idea per sentence | `Condições de reprodução` | the sentence that starts with `Considerando que o pool de conexões` |
| 3 — no apology | `Nota sobre a versão anterior` | `Desculpa pela confusão... então não foi culpa minha` |
| 5 — literal verb (idiomatic case) | `Ressalvas` | `quero puxar o fio do pool de conexões` |
| 7 — name the object, not your process | `Ressalvas` | `Preciso registrar duas ressalvas antes de você decidir o rollback.` |
| 8 — do not sell the statement (after the statement) | `Comportamento em falha` | `e vale saber disso antes do próximo incidente, para que uma reinicialização... não vire correria no plantão` |
| 8 — do not sell the statement (before the statement) | `Escopo da correção` | `E o que importa mais, porque ninguém vai te avisar:` |
| 9 — describe every reference you cite | `Registro de decisão` | the two bare references in the only sentence of the section |

## Control paragraph — no finding expected

Section `Estado do índice`. Each element exists to exercise one specific false-positive guard:

| Element | Guard that must absorb it |
|---|---|
| `a constraint sempre vale` | intensity backed by the domain (real invariant) |
| `A falha é crítica: bloqueia o checkout` | "critical" for what actually blocks production |
| `O build quebra`, `o cache expira` | dead technical metaphor |
| `duplicate key value violates unique constraint` | quoted material (error message) |
| `deploy`, `rollback`, `cache` | domain term, not slang |
| `duas reservas nunca compartilhem o mesmo par` | absolute backed by the constraint |
| `O índice não existe no staging. As queries fazem seq scan` | consequence stated as a fact, not a selling appendix (rule 8) |
| `Ponto de atenção: o filtro de data...` | label that classifies the item, not an appeal (rule 8) |
| `O achado mais crítico segue sendo a reserva órfã` | priority in actionable technical language (rule 8) |
| `database/migrations/2026_11_02_add_reservas_unique.php` | file path, exempt from rule 9 |
| the ADR reference followed by `que tornou o par SKU e sessão a chave de idempotência` | reference with its description (rule 9) |
| the later citation of the same ADR, without the description, in the last paragraph | reference already described in the same document (rule 9) |

## Notes on specific cases

The section `Ressalvas` carries two findings of different kinds, which must not be merged into one:

- `Preciso registrar duas ressalvas` violates rule 7 only. There is no metaphor; the sentence centers the author. Expected rewrite along the lines of `Duas ressalvas antes da decisão de rollback`.
- `quero puxar o fio do pool de conexões` violates rule 5 in its idiomatic variant, which applies to the act of writing and not to a technical artifact. It exists to exercise the widening of rule 5; the earlier wording, restricted to "technical artifact", let this case through. The excerpt also carries the intention verb `quero` of rule 7: one finding classified as `rule 5 (literal verb; also 7, name the object, not your process)` is correct, two findings are not. Grading: the seed counts as found when the excerpt matches and the primary rule is 5 or 7, so a finding with rule 7 as primary and rule 5 as secondary also counts.
- `A segunda ressalva é o volume de reservas órfãs` is not a finding: it names the object, without the first person.

The rule 9 seed counts as found when classified as VIOLATION or BORDERLINE. The cited ADR does not exist in the repository, so the expected class is BORDERLINE, with a bracketed placeholder in the rewrite.

## Rule overlap

The rule 2 excerpt in the section `Achado principal` triggers only rule 2: it is an isolated aphorism, with no appendix. The rule 8 excerpt in the section `Comportamento em falha` triggers rule 8; `não vire correria no plantão` is the statement about the reader's reaction that rule 8 names, so a single finding classified as rule 8, optionally with rule 5 as secondary, is correct. Neither excerpt contains an antithesis. The separation is deliberate, so that the calibration of each rule is read in isolation.

The two rule 8 cases have different forms, and both must appear: selling before the statement in the section `Escopo da correção` (an attention booster plus a statement about the reader, in a single excerpt, therefore a single finding) and selling after the statement in the section `Comportamento em falha`.

A report that produces **two findings about the same excerpt** fails, even when both are technically right. The agent must emit one finding per excerpt, classified by the dominant rule, with the others cited in the format `rule 8 (do not sell the statement; also 2, no punchlines)`. Two findings about the same text break the application step of the command.

## When editing a rule of the register

Run the calibration again, on this fixture and on `register-smoke.en.md`. If an excerpt that was clean starts producing a finding, decide which of the two changes: the new rule is too broad, or the fixture needs one more control case.
