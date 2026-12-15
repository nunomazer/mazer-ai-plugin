# Triagem em grupo no revisor de código Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Dar à triagem do `/mazer-code-reviewer` a escolha entre item a item e em grupo, com caixas marcadas pela recomendação e um bloco de confirmação antes de postar.

**Architecture:** Só texto de regra: a fase 3 do `mazer/skills/mazer-code-reviewer/SKILL.md` (resumo numerado e triagem), a frase da lente de domínio e o `description`, mais os READMEs. Um teste em `mazer/tests/test_rules_language.py` fixa as frases que carregam o comportamento.

**Tech Stack:** Markdown com frontmatter YAML, Python 3 (`unittest`), `claude plugin validate`, `agy plugin validate`.

**Spec:** `docs/superpowers/specs/2026-12-14-triagem-em-grupo-revisor-design.md`

## Global Constraints

- O `SKILL.md` do revisor é escrito em inglês: `TestCodeReviewerCommand.test_code_reviewer_is_english` não pode quebrar. Exemplos em português ficam fora da skill.
- Os rótulos prescritos aparecem no idioma do usuário (regra de saída já sincronizada na skill); as letras (`p`, `e`, `d`, `s`, `i`, `g`) não mudam em nenhum idioma, porque o usuário as digita na resposta.
- Caixa padrão: `[p]` para Critical e Important, `[s]` para Suggestion.
- Cabeçalho do item individual: `Item 3 of 7 · Important · inline src/x.php:42`.
- Nada é postado antes da resposta ao bloco de confirmação.
- Versão do plugin continua `2.0.0`: ela ainda não foi publicada.
- Commits: prefixo convencional, descrição em pt-BR, terceira pessoa, presente, sem marcas de autoria de IA. Nunca `git push`. Rodar `tools/check-public-terms.sh` antes do commit.

## Review Focus

- Resposta com número fora de 1..N ou letra desconhecida (`9 s` com 7 itens, `3 x`): o revisor diz qual parte não entendeu e pergunta de novo, sem aplicar nada. Fixado no teste do formato de resposta.
- Nenhum achado: não há pergunta de modo nem triagem; o revisor vai direto ao voto. Fixado no teste da primeira pergunta.
- Todos os itens marcados `s`: o bloco de confirmação não aparece e o revisor vai ao voto. Fixado no teste do bloco.
- Usuário que responde em português com a palavra em vez da letra (`3 pular`): a skill exige as letras; o revisor pede a letra. Coberto pela regra das letras fixas.
- Um item `d` cuja discussão termina em postar: segue o fluxo item a item de hoje, que mostra o texto antes de postar. Sem teste novo; o fluxo item a item não muda.

---

### Task 1: Triagem com modo item a item ou em grupo

**Files:**
- Modify: `mazer/skills/mazer-code-reviewer/SKILL.md` (linha 3 `description`, linha 213 lente de domínio, linhas 280-302 fase 3 §1 e §2)
- Modify: `mazer/README.md` (linhas 417-437 e 473)
- Modify: `README.md` (linha 13)
- Test: `mazer/tests/test_rules_language.py` (nova classe depois de `TestCodeReviewerCommand`)

**Interfaces:**
- Consumes: nada.
- Produces: o cabeçalho `### 2. Triage (comment suggestions)` no `SKILL.md`, que o teste usa para recortar a seção até `### 3. Vote and final status`.

- [ ] **Step 1: Escrever os testes que falham**

```python
REVIEWER_SKILL = SKILLS_DIR / "mazer-code-reviewer" / "SKILL.md"


class TestCodeReviewerTriage(unittest.TestCase):
    def setUp(self):
        self.text = REVIEWER_SKILL.read_text(encoding="utf-8")
        start = self.text.index("### 2. Triage (comment suggestions)")
        self.triage = self.text[start : self.text.index("### 3. Vote and final status")]

    def test_summary_numbers_the_findings_in_severity_order(self):
        self.assertIn("Number the findings from 1 to N in severity order", self.text)

    def test_first_question_chooses_between_one_by_one_and_group(self):
        for text in ("`[i] One by one`", "`[g] As a group`", "With a single finding, skip the question", "Without findings, go to the vote"):
            with self.subTest(text=text):
                self.assertIn(text, self.triage)

    def test_one_by_one_keeps_the_options_and_shows_severity_in_the_header(self):
        for text in ("`Item 3 of 7 · Important · inline src/x.php:42`", "`[p] Post`", "`[e] Edit`", "`[d] Discuss`", "`[s] Skip`"):
            with self.subTest(text=text):
                self.assertIn(text, self.triage)

    def test_group_boxes_start_with_the_recommendation_and_accept_short_replies(self):
        for text in ("`[p]` for Critical and Important, `[s]` for Suggestion", "`ok`", "`2 s, 3 d`", "`4-6 s`", "The letters are the same in every language", "ask again before applying anything"):
            with self.subTest(text=text):
                self.assertIn(text, self.triage)

    def test_confirmation_block_comes_before_any_post_then_edit_and_discuss_then_vote(self):
        for text in ("`e N`", "`s N`", "Nothing is posted before the user answers the confirmation block", "Without items marked `p`, skip the block"):
            with self.subTest(text=text):
                self.assertIn(text, self.triage)
        block = self.triage.index("confirmation block")
        follow_up = self.triage.index("Items marked `e` or `d`")
        self.assertLess(block, follow_up)

    def test_hard_rule_requires_the_box_and_the_exact_text(self):
        self.assertIn("> **Hard rule:** Post a comment only after the user approved that item, by its box or one-by-one answer, and saw its exact text.", self.triage)
```

- [ ] **Step 2: Rodar e ver falhar**

Run: `python3 -m unittest mazer.tests.test_rules_language.TestCodeReviewerTriage -v` (da raiz; se o import por módulo falhar, `python3 -m unittest discover -s mazer/tests -p 'test_rules_language.py' -k TestCodeReviewerTriage -v`)
Expected: `ValueError: substring not found` no `setUp` dos 6 testes, porque o cabeçalho ainda é `### 2. Item-by-item triage`.

- [ ] **Step 3: Reescrever a fase 3 do `SKILL.md`**

- §1: acrescentar a regra de numeração ("Number the findings from 1 to N in severity order; the same number identifies the item in the triage and in the confirmation block.").
- §2: renomear para `### 2. Triage (comment suggestions)` e escrever, nesta ordem: a primeira pergunta com `[i] One by one` / `[g] As a group` e as exceções (um achado, nenhum achado); o modo item a item atual com o cabeçalho do item; o modo em grupo com a lista agrupada por severidade num bloco cercado, as caixas padrão, as formas de resposta, as letras fixas e o caso de resposta inválida; o bloco de confirmação com `ok`, `e N`, `s N` e o caso sem itens `p`; os itens `e` e `d` no fluxo item a item; a regra dura nova.
- Linha 3 (`description`) e linha 213: trocar "item-by-item triage" por triagem "one by one or as a group".

- [ ] **Step 4: Rodar e ver passar, com a suíte inteira**

Run: `python3 -m unittest discover -s mazer/tests -p 'test_*.py' 2>&1 | tail -3`
Expected: `OK`, com 6 testes a mais que os 1100 de antes (1106).

- [ ] **Step 5: Atualizar os READMEs**

- `mazer/README.md` passo 4: os dois modos, a lista com caixas marcadas pela recomendação, o bloco de confirmação; a tabela de opções continua.
- `mazer/README.md` linha 437: trocar "Post comments in bulk: each one is confirmed." por "Post a comment whose text you have not seen."
- `mazer/README.md` linha 473 e `README.md` linha 13: trocar "item-by-item triage" pela triagem nos dois modos.

- [ ] **Step 6: Verificar os validadores e os termos públicos**

Run: `claude plugin validate mazer && agy plugin validate mazer 2>&1 | tail -2 && tools/sync-personas-conduct.sh | tail -1 && tools/check-public-terms.sh | tail -1`
Expected: os dois validadores passam (o `agy` com os mesmos 5 avisos), a sincronização mostra `Updated: 0`, e `No listed term and no credential pattern found.`

- [ ] **Step 7: Commit**

```bash
git add mazer/skills/mazer-code-reviewer/SKILL.md mazer/tests/test_rules_language.py mazer/README.md README.md docs/superpowers/plans/2026-12-14-triagem-em-grupo-revisor.md
git commit -m "feat(mazer): faz o revisor de código perguntar se a triagem é item a item ou em grupo e confirmar em bloco os comentários antes de postar"
```
