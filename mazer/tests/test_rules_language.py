#!/usr/bin/env python3
import json
import re
import sys
import unittest
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PLUGIN_DIR / "scripts"))
PERSONAS_DIR = PLUGIN_DIR / "personas"
REGISTER = PERSONAS_DIR / "_language-register.md"
SHARED_BLOCKS = ("_base-conduct.md", "_git-policy.md", "_language-register.md")

PT_SECTION_HEADING = "### Portuguese (pt-BR) patterns"
OUTPUT_LANGUAGE_HEADING = "## Output language"
PORTUGUESE_WORDS = (
    "não", "você", "está", "são", "também", "quando", "para", "uma",
    "porque", "então", "isso", "pelo", "pela", "deve", "cada",
)
PORTUGUESE_WORD_RE = re.compile(r"\b(?:" + "|".join(PORTUGUESE_WORDS) + r")\b", re.IGNORECASE)

PT_EXAMPLES = (
    '"isso não está especificado em lugar nenhum, e ninguém declarou isso."',
    '"O comportamento em timeout não está especificado. Preciso da decisão para fechar o AC."',
    '"O erro caro não é não entender — é entender errado com convicção."',
    '"Interpretar o requisito errado custa mais que não interpretá-lo, porque o retrabalho só aparece no review."',
    '"Desculpa, eu não tinha como saber disso — não é culpa minha, o arquivo não estava no contexto."',
    '"Corrigido: o campo é `order_by`, não `sort`."',
    '"três delas já são possíveis hoje e a quarta é onde a restrição morde."',
    '"três delas já são possíveis hoje; a quarta é a que a restrição bloqueia."',
    '"antes de fechar, quero puxar o fio da autenticação."',
    '"antes de fechar, falta resolver a autenticação."',
    '"esse método está completamente quebrado e obviamente nunca deveria ter passado no review."',
    '"esse método falha quando `$items` está vazio; o review não cobriu esse caso."',
    '"Duas coisas que preciso pôr na mesa antes de você escolher."',
    '"Dois pontos para você decidir antes de continuar."',
    '"Duas questões abertas antes de iniciar."',
    '"E o que importa mais, porque ninguém vai te avisar: o cache de sessão não é compartilhado entre os workers."',
    '"O cache de sessão não é compartilhado entre os workers."',
    '"O achado mais crítico: o cache de sessão não é compartilhado entre os workers."',
    '"A única surpresa de conteúdo, e vale você saber antes de olhar a tela: o filtro de data ignora o fuso do usuário."',
    '"Ponto de atenção: o filtro de data ignora o fuso do usuário."',
    '"As duas migrations mais perigosas abortam em vez de corromper. Não é sorte, é desenho — e vale saber antes, para um deploy interrompido não virar susto."',
    '"As duas migrations mais perigosas abortam em vez de corromper. Um deploy interrompido nelas não deixa dados inconsistentes."',
    '"Na ADR-13 você decidiu assim, como descrito no §12."',
    '"Na ADR-13, que passou o processamento de pedidos para jobs em fila, você decidiu manter o retry no worker, como descreve o §12 do plano (tratamento de falhas)."',
)
PT_LIST_ANCHORS = (
    '"no que tange a"',
    "a restrição *morde*",
    "*puxar o fio*",
    '"extremamente"',
    '"deixa eu"',
    '"e o que importa mais"',
)


def _section_bounds(text: str, heading: str, levels: str) -> tuple[int, int] | None:
    """Start of the heading line and start of the next heading whose level is in `levels`, or the end of the text."""
    match = re.search(rf"(?m)^{re.escape(heading)}[ \t]*$", text)
    if not match:
        return None
    following = re.search(rf"(?m)^#{{{levels}}} ", text[match.end() :])
    end = match.end() + following.start() if following else len(text)
    return match.start(), end


def pt_section(text: str) -> str:
    """The register's pt-BR section, down to the next level 2 or 3 heading."""
    bounds = _section_bounds(text, PT_SECTION_HEADING, "2,3")
    return text[bounds[0] : bounds[1]] if bounds else ""


def english_text(path: Path) -> str:
    """Text of a rule file that must be in English.

    Keeps the front matter, because the `description` is read by the model too. Drops fenced
    blocks, inline code, URLs and the register's pt-BR section, which hold quoted text.
    """
    text = path.read_text(encoding="utf-8")
    text = re.sub(r"(?ms)^[ \t]*(```|~~~).*?^[ \t]*\1[^\n]*$", "", text)
    bounds = _section_bounds(text, PT_SECTION_HEADING, "2,3")
    if bounds:
        text = text[: bounds[0]] + text[bounds[1] :]
    text = re.sub(r"``.+?``", "", text)
    text = re.sub(r"`[^`\n]+`", "", text)
    return re.sub(r"https?://\S+", "", text)


def portuguese_words(text: str) -> list[str]:
    """Whole-word, case-insensitive occurrences of common Portuguese words."""
    return PORTUGUESE_WORD_RE.findall(text)


def output_language_item(label: str) -> str:
    """One item of the register's output language section, from its bold label to the next item."""
    text = REGISTER.read_text(encoding="utf-8")
    bounds = _section_bounds(text, OUTPUT_LANGUAGE_HEADING, "1,2")
    if not bounds:
        return ""
    section = text[bounds[0] : bounds[1]]
    start = section.find(f"- {label}")
    if start == -1:
        return ""
    following = re.search(r"(?m)^- \*\*", section[start + 2 :])
    end = start + 2 + following.start() if following else len(section)
    return section[start:end]


class TestSharedBlocksLanguage(unittest.TestCase):
    def test_shared_blocks_are_english(self):
        for name in SHARED_BLOCKS:
            with self.subTest(name=name):
                self.assertEqual(portuguese_words(english_text(PERSONAS_DIR / name)), [])

    def test_register_rules_have_english_pairs(self):
        text = REGISTER.read_text(encoding="utf-8")
        self.assertIn(PT_SECTION_HEADING, text)
        rules = text[: text.index(PT_SECTION_HEADING)]
        starts = []
        for number in range(1, 10):
            match = re.search(rf"(?m)^{number}\. \*\*", rules)
            self.assertIsNotNone(match, f"rule {number}")
            starts.append(match.start())
        self.assertEqual(starts, sorted(starts))
        for index, start in enumerate(starts):
            end = starts[index + 1] if index + 1 < len(starts) else len(rules)
            excerpt = rules[start:end]
            self.assertIn("**Don't:**", excerpt, f"rule {index + 1}")
            self.assertIn("**Do:**", excerpt, f"rule {index + 1}")

    def test_register_keeps_the_portuguese_pairs_verbatim(self):
        section = pt_section(REGISTER.read_text(encoding="utf-8"))
        self.assertTrue(section, PT_SECTION_HEADING)
        for example in PT_EXAMPLES:
            with self.subTest(example=example):
                self.assertIn(example, section)
        for anchor in PT_LIST_ANCHORS:
            with self.subTest(anchor=anchor):
                self.assertIn(anchor, section)

    def test_conduct_hands_over_manual_steps_one_at_a_time(self):
        heading = r"(?m)^10\. \*\*Hand over manual steps one at a time\.\*\*"
        conduct = (PERSONAS_DIR / "_base-conduct.md").read_text(encoding="utf-8")
        self.assertRegex(conduct, heading)
        for phrase in (
            '"Step N of M"',
            "Wait for the user's result before sending the next step.",
            "the user asks for the full list",
            "the deliverable is a document",
            "you carry out the steps yourself",
            "**Don't:**",
            "**Do:**",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, conduct)
        engineer = (PLUGIN_DIR / "skills" / "mazer-engineer" / "SKILL.md").read_text(encoding="utf-8")
        self.assertRegex(engineer, heading)

    def test_rule_9_description_does_not_count_under_rule_4(self):
        register = REGISTER.read_text(encoding="utf-8")
        rule_9 = re.search(r"(?ms)^9\. \*\*Describe every reference you cite\.\*\*.*?(?=^   - \*\*Don't:\*\*)", register)
        self.assertIsNotNone(rule_9, "rule 9 paragraph")
        self.assertIn("The phrase that describes a reference belongs to that reference.", rule_9.group(0))
        self.assertIn(
            "A relative clause or a parenthesis that carries it does not count as a second idea under rule 4 (one idea per sentence).",
            rule_9.group(0),
        )

    def test_register_has_the_calque_item_in_the_pt_br_section(self):
        section = pt_section(REGISTER.read_text(encoding="utf-8"))
        self.assertIn("- **Calques from English.** Not one of the nine rules", section)
        for phrase in (
            '"Resposta curta:" (*Short answer:*)',
            '"falhar aberto" (*fail open*)',
            '"de topo" (*top-level*)',
            '"ser sobre" (*to be about*)',
            "the em dash that hangs a reference at the end of a sentence",
            '- Sim: *"Sim, por três caminhos."*',
            "valida a assinatura com a chave pública (`src/auth/verify.py:41-48`).",
            "o filtro libera o acesso.",
        ):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, section)

    def test_output_language_rule_orders_the_sources_and_asks_on_doubt(self):
        third_party = output_language_item("**Text for third parties or stored in a repository.**")
        sources = ("explicit instruction", "`CLAUDE.md`", "destination", "user's language")
        for source in sources:
            self.assertIn(source, third_party, source)
        positions = [third_party.index(source) for source in sources]
        for earlier, later in zip(positions, positions[1:]):
            self.assertLess(earlier, later)
        doubt = output_language_item("**Doubt.**")
        self.assertIn("ask the user", doubt)
        self.assertIn("once per destination", doubt)
        self.assertIn("in the report", output_language_item("**Agents without access to the user.**"))

    def test_user_language_falls_back_when_the_user_wrote_no_prose(self):
        text_for_user = output_language_item("**Text for the user.**")
        fallbacks = (
            "no prose from the user",
            "the user's earlier messages in the session",
            "the material the user pointed to",
            "ask the user once",
        )
        for fallback in fallbacks:
            self.assertIn(fallback, text_for_user, fallback)
        positions = [text_for_user.index(fallback) for fallback in fallbacks]
        self.assertEqual(positions, sorted(positions))

    def test_doubt_is_limited_to_unsettled_destinations(self):
        third_party = output_language_item("**Text for third parties or stored in a repository.**")
        self.assertIn("An explicit instruction from the user in the session settles the language without a question.", third_party)
        self.assertIn("settles the language when the destination is in the same language or has no text yet", third_party)
        self.assertIn("The user's language is not a source. It is the default you offer when you ask.", third_party)
        self.assertIn("A difference between the user's language and the sources above is not a doubt.", third_party)
        doubt = output_language_item("**Doubt.**")
        self.assertNotIn("the sources disagree", doubt)
        self.assertIn("Without an explicit instruction, ask the user before writing in three cases:", doubt)
        cases = (
            "the `CLAUDE.md` and the destination are in different languages",
            "the destination mixes languages",
            "neither the `CLAUDE.md` nor the destination settles the language",
        )
        examples = (
            "the `CLAUDE.md` contradicts the commit history",
            "the history mixes languages",
            "the destination is new and the project has no convention",
        )
        for phrase in cases + examples:
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, doubt)


SKILLS_DIR = PLUGIN_DIR / "skills"
PLUGINS_DIR = PLUGIN_DIR
OLD_ENGINEER_NAME = "mazer-engenheiro"


class RenamedCommandAssertions:
    def assert_name_is_gone(self, old: str, new: str) -> None:
        """The command `old` became `new`: no skill, command, README or other reference keeps `old`."""
        self.assertFalse((SKILLS_DIR / old).exists())
        self.assertTrue((SKILLS_DIR / new / "SKILL.md").exists())
        for path in list(PLUGINS_DIR.rglob("*.md")) + list(PLUGINS_DIR.rglob("*.py")):
            if path == Path(__file__).resolve():
                continue
            with self.subTest(path=str(path.relative_to(PLUGINS_DIR))):
                self.assertNotIn(old, path.read_text(encoding="utf-8"))


class TestEngineerCommand(RenamedCommandAssertions, unittest.TestCase):
    def test_engineer_is_english(self):
        path = SKILLS_DIR / "mazer-engineer" / "SKILL.md"
        self.assertTrue(path.exists())
        self.assertEqual(portuguese_words(english_text(path)), [])

    def test_old_engineer_name_is_gone(self):
        self.assert_name_is_gone(OLD_ENGINEER_NAME, "mazer-engineer")


class TestCodeReviewerCommand(unittest.TestCase):
    def test_code_reviewer_is_english(self):
        path = SKILLS_DIR / "mazer-code-reviewer" / "SKILL.md"
        self.assertEqual(portuguese_words(english_text(path)), [])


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

    def test_confirmation_block_changes_combine_and_post_only_on_ok(self):
        for text in (
            "exactly as it will be posted",
            "which can be combined (`s 3, e 5`",
            "After a change, show the updated block",
            "post only when the user answers `ok`",
            "A reply outside these forms is handled as in the list",
        ):
            with self.subTest(text=text):
                self.assertIn(text, self.triage)

    def test_one_by_one_edit_shows_the_text_as_it_will_be_posted(self):
        self.assertIn("`[e] Edit`: asks for alternative text, shows it exactly as it will be posted, and posts it on the user's confirmation.", self.triage)

    def test_domain_lens_requires_approval_of_each_item_and_its_exact_text(self):
        self.assertIn("without the user's approval of each item and without first showing its exact text", self.text)
        self.assertNotIn("waiting for the user's confirmation for each item", self.text)

    def test_hard_rule_requires_the_box_and_the_exact_text(self):
        self.assertIn("> **Hard rule:** Post a comment only after the user approved that item, by its box or one-by-one answer, and saw its exact text.", self.triage)


class TestProductOwnerSkill(unittest.TestCase):
    def test_product_owner_is_english(self):
        command = SKILLS_DIR / "mazer-product-owner" / "SKILL.md"
        for path in (command, PERSONAS_DIR / "product-owner-toolkit.md"):
            with self.subTest(path=path.name):
                self.assertEqual(portuguese_words(english_text(path)), [])
        text = command.read_text(encoding="utf-8")
        self.assertNotIn("arquiteto-solucoes", text)
        self.assertIn("solutions-architect", text)
        self.assertIn("`As a [persona], I want [action], so that [value]`, written in the output language", text)
        toolkit = (PERSONAS_DIR / "product-owner-toolkit.md").read_text(encoding="utf-8")
        self.assertIn("`duplicata` (a trade bill, not a copy)", toolkit)


AGENTS_DIR = PLUGIN_DIR / "claude-agents"
FIXTURES_DIR = PLUGIN_DIR / "tests" / "fixtures"
LANGUAGE_REVIEW_COMMAND = SKILLS_DIR / "mazer-language-review" / "SKILL.md"
LANGUAGE_REVIEWER_AGENT = AGENTS_DIR / "mazer-language-reviewer.md"
OLD_LANGUAGE_REVIEW_NAME = "mazer-revisao-linguistica"
REPORT_TITLE = "# Language review — <file> (<N> findings: <V> violations, <B> borderline)"
REPORT_SECTIONS = ("## Violations", "## Borderline", "## Count by rule", "## Out of scope")
REPORT_FIELDS = ('- Excerpt: "', '- Rewrite: "')
REPORT_CONTRACT = (
    REPORT_TITLE,
    *REPORT_SECTIONS,
    *REPORT_FIELDS,
    "- Judgment: ",
    "`VIOLATION`",
    "`BORDERLINE`",
)
REPORT_FORMAT_LABELS = (
    REPORT_TITLE,
    *(f"\n{section}\n" for section in REPORT_SECTIONS),
    *(f"\n{field}" for field in REPORT_FIELDS),
)
OLD_REPORT_LABELS = ("Trecho", "Reescrita", "VIOLAÇÃO")
REGISTER_BLOCK_RE = re.compile(r"(?s)<!-- LANGUAGE-REGISTER BEGIN.*?<!-- LANGUAGE-REGISTER END -->")


def markdown_section(text: str, heading: str) -> str:
    """A level 2 section, down to the next level 1 or 2 heading."""
    bounds = _section_bounds(text, heading, "1,2")
    return text[bounds[0] : bounds[1]] if bounds else ""


class TestLanguageReviewCommand(RenamedCommandAssertions, unittest.TestCase):
    def test_language_review_is_english(self):
        for path in (LANGUAGE_REVIEW_COMMAND, LANGUAGE_REVIEWER_AGENT):
            with self.subTest(path=path.name):
                self.assertTrue(path.exists())
                self.assertEqual(portuguese_words(english_text(path)), [])

    def test_old_language_review_name_is_gone(self):
        self.assert_name_is_gone(OLD_LANGUAGE_REVIEW_NAME, "mazer-language-review")

    def test_review_contract_labels_match(self):
        agent = LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8")
        command = LANGUAGE_REVIEW_COMMAND.read_text(encoding="utf-8")
        for label in REPORT_CONTRACT:
            with self.subTest(label=label):
                self.assertIn(label, agent)
        output_format = re.search(r"(?ms)^```[^\n]*\n(# Language review — .*?)^```", agent)
        self.assertIsNotNone(output_format, "fenced output format block")
        for label in REPORT_FORMAT_LABELS:
            with self.subTest(fenced_label=label):
                self.assertIn(label, output_format.group(1))
        self.assertIn("`VIOLATION`", command)
        apply_step = markdown_section(command, "## 5. Apply")
        self.assertRegex(apply_step, r"`Excerpt`[^\n]*`old_string`")
        self.assertRegex(apply_step, r"`Rewrite`[^\n]*`new_string`")
        for old_label in OLD_REPORT_LABELS:
            for surface, text in (("agent", agent), ("command", command)):
                with self.subTest(old_label=old_label, surface=surface):
                    self.assertNotIn(old_label, text)

    def test_count_by_rule_table_follows_the_register(self):
        register = REGISTER.read_text(encoding="utf-8")
        rules = register[: register.index(PT_SECTION_HEADING)]
        titles = dict(re.findall(r"(?m)^(\d)\. \*\*(.+?)\.?\*\*", rules))
        agent = LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8")
        rows = dict(re.findall(r"(?m)^\| (\d) — ([^|]+?) \| \| \|$", agent))
        self.assertEqual(sorted(rows), [str(number) for number in range(1, 10)])
        for number, short_name in rows.items():
            with self.subTest(rule=number):
                self.assertTrue(titles[number].lower().startswith(short_name), (titles[number], short_name))

    def test_reviewer_applies_the_pt_br_section_only_to_pt_br(self):
        agent = LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8")
        self.assertIn(PT_SECTION_HEADING, agent)
        own_text = REGISTER_BLOCK_RE.sub("", agent)
        self.assertIn("only when the audited document is in pt-BR", own_text)

    def test_reviewer_marks_rule_9_without_source_as_borderline(self):
        own_text = REGISTER_BLOCK_RE.sub("", LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8"))
        self.assertIn("nine rules", own_text)
        self.assertNotIn("eight rules", own_text)
        self.assertIn("`[what ADR-13 decided]`", own_text)
        self.assertRegex(own_text, r"(?s)rule 9.{0,400}Grep and Glob.{0,600}`BORDERLINE`")

    def test_apply_step_holds_back_rule_9_placeholders(self):
        apply_step = markdown_section(LANGUAGE_REVIEW_COMMAND.read_text(encoding="utf-8"), "## 5. Apply")
        self.assertRegex(apply_step, r"(?s)bracketed placeholder.{0,200}is never applied as is, whatever option the user chose")
        self.assertIn('"description missing"', apply_step)

    def test_reviewer_marks_a_description_from_another_file_as_borderline(self):
        own_text = REGISTER_BLOCK_RE.sub("", LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8"))
        self.assertRegex(own_text, r"(?s)\*\*Found in another file:\*\*.{0,200}`BORDERLINE`.{0,100}source path")
        self.assertIn("A rule 9 finding whose description comes from another file or was not found is also `BORDERLINE`.", own_text)

    def test_reference_described_earlier_and_cited_again_is_a_control_case(self):
        own_text = REGISTER_BLOCK_RE.sub("", LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8"))
        self.assertIn("an identifier that the same document already described are correct", own_text)
        for fixture, key, section in (
            ("register-smoke.md", "register-smoke.expected.md", "## Estado do índice"),
            ("register-smoke.en.md", "register-smoke.en.expected.md", "## Index state"),
        ):
            control = markdown_section((FIXTURES_DIR / fixture).read_text(encoding="utf-8"), section)
            key_control = markdown_section(
                (FIXTURES_DIR / key).read_text(encoding="utf-8"), "## Control paragraph — no finding expected"
            )
            with self.subTest(fixture=fixture):
                self.assertEqual(control.count("ADR-9"), 2)
                self.assertIn("the later citation of the same ADR, without the description", key_control)

    def test_secondary_rules_carry_their_short_name(self):
        agent = LANGUAGE_REVIEWER_AGENT.read_text(encoding="utf-8")
        command = LANGUAGE_REVIEW_COMMAND.read_text(encoding="utf-8")
        self.assertIn("`rule 8 (do not sell the statement; also 2, no punchlines)`", REGISTER_BLOCK_RE.sub("", agent))
        self.assertIn("rule with its short name", markdown_section(command, "## 6. Report the result"))
        for path in (
            LANGUAGE_REVIEWER_AGENT,
            LANGUAGE_REVIEW_COMMAND,
            FIXTURES_DIR / "register-smoke.expected.md",
            FIXTURES_DIR / "register-smoke.en.expected.md",
        ):
            with self.subTest(path=path.name):
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"\(also \d+\)")

    def test_answer_keys_do_not_name_the_rule_9_references(self):
        for fixture, key in (("register-smoke.md", "register-smoke.expected.md"), ("register-smoke.en.md", "register-smoke.en.expected.md")):
            fixture_text = (FIXTURES_DIR / fixture).read_text(encoding="utf-8")
            key_text = (FIXTURES_DIR / key).read_text(encoding="utf-8")
            for identifier in ("ADR-7", "§4.2", "ADR-9"):
                with self.subTest(key=key, identifier=identifier):
                    self.assertIn(identifier, fixture_text)
                    self.assertNotIn(identifier, key_text)

    def test_english_smoke_fixture_covers_every_rule(self):
        fixture = FIXTURES_DIR / "register-smoke.en.md"
        answer_key = FIXTURES_DIR / "register-smoke.en.expected.md"
        for path in (fixture, answer_key):
            self.assertTrue(path.exists(), path.name)
        headings = set(re.findall(r"(?m)^## (.+?)[ \t]*$", fixture.read_text(encoding="utf-8")))
        key_text = answer_key.read_text(encoding="utf-8")
        seeded = re.findall(r"(?m)^\| (\d) — [^|]+\| ([^|]+?) \|", markdown_section(key_text, "## Seeded violations"))
        self.assertEqual(sorted({rule for rule, _ in seeded}), [str(number) for number in range(1, 10)])
        for rule, section in seeded:
            with self.subTest(rule=rule, section=section):
                self.assertIn(section, headings)
        control = markdown_section(key_text, "## Control paragraph — no finding expected")
        named = re.search(r"Section \*\*(.+?)\*\*", control)
        self.assertIsNotNone(named, "control paragraph section")
        self.assertIn(named.group(1), headings)

    def test_smoke_answer_keys_are_english(self):
        for name in ("register-smoke.expected.md", "register-smoke.en.expected.md"):
            path = FIXTURES_DIR / name
            with self.subTest(name=name):
                self.assertTrue(path.exists())
                self.assertEqual(portuguese_words(english_text(path)), [])
                run_line = f"/mazer:mazer-language-review mazer/tests/fixtures/{name.replace('.expected', '')}"
                self.assertIn(run_line, path.read_text(encoding="utf-8"))


class TestAlreadyEnglishSurfaces(unittest.TestCase):
    SURFACES = (
        "skills/mazer-review-comments/SKILL.md",
        "skills/mazer-verify-git-config/SKILL.md",
        "claude-agents/mazer-php-comment-reviewer.md",
        "skills/git-discipline/SKILL.md",
        "skills/writing-php-comments/SKILL.md",
    )

    def test_already_english_surfaces_stay_english(self):
        for relative in self.SURFACES:
            with self.subTest(path=relative):
                self.assertEqual(portuguese_words(english_text(PLUGIN_DIR / relative)), [])

    def test_review_comments_states_the_report_language(self):
        command = (SKILLS_DIR / "mazer-review-comments" / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("plus the user's language for the prose of the report", command)

    def test_version_is_2_1_0(self):
        for relative in (".claude-plugin/plugin.json", "plugin.json"):
            with self.subTest(path=relative):
                self.assertIn('"version": "2.1.0"', (PLUGIN_DIR / relative).read_text(encoding="utf-8"))


NEW_PLACEHOLDERS = frozenset(
    {
        "LANGUAGE", "AUDIENCE", "OTHER_REPOSITORIES", "RESTRICTED_READING",
        "JSON_PATH", "LINK_BASES", "TEXT_FILE", "REPOSITORY",
        "ANALYZED_REF", "ORIGINAL_REQUEST", "UNREAD_SOURCES", "SOURCE",
        "SCRIPT_PATH", "REPORT_PATH", "DELTA_PATH", "AFFECTED_REPOSITORY",
        "GENERATION", "DURATION", "DESTINATION", "CURRENT_BRANCH",
        "BASE", "VERIFICATION", "TYPE", "SCRIPT_VERIFICATION_RULES",
        "VERIFICATION_RULES", "SCRIPT_RULES", "RULES", "REFERENCE",
        "INITIAL_QUESTIONS", "FINAL_QUESTIONS", "OBJECTIVE", "MODE",
        "MINUTES", "FORMATS", "CONCEPTS", "PREVIEW_COMPLEXITY",
        "NARRATION_FILE", "NARRATIVE", "PREVIOUS_REPORT",
    }
)
OLD_IDENTIFIERS = tuple(
    "{{" + name + "}}"
    for name in (
        "IDIOMA", "PUBLICO", "OUTROS_REPOSITORIOS", "LEITURA_RESTRITA",
        "CAMINHO_JSON", "BASES_DE_LINK", "ARQUIVO_TEXTO", "REPOSITORIO",
        "REF_ANALISADA", "PEDIDO_ORIGINAL", "FONTES_NAO_LIDAS", "FONTE",
        "CAMINHO_ROTEIRO", "CAMINHO_RELATORIO", "CAMINHO_DELTA", "REPOSITORIO_AFETADO",
        "GERACAO", "DURACAO", "DESTINO", "BRANCH_ATUAL",
        "VERIFICACAO", "TIPO", "REGRAS_VERIFICACAO_ROTEIRO",
        "REGRAS_VERIFICACAO", "REGRAS_ROTEIRO", "REGRAS", "REFERENCIA",
        "PERGUNTAS_INICIAIS", "PERGUNTAS_FINAIS", "OBJETIVO", "MODO",
        "MINUTOS", "FORMATOS", "CONCEITOS", "COMPLEXIDADE_PREVIA",
        "ARQUIVO_NARRACAO", "NARRATIVA",
    )
) + tuple(
    f"<{name}>"
    for name in (
        "alvo", "caminho-do-json", "pasta-do-documento", "trabalho", "roteiro",
        "materiais", "menores", "dono", "repositório", "id-ou-url", "chave-ou-url",
        "cena", "descrição", "numero", "nome", "lista", "caminho", "seção", "data",
        "chave", "campo", "arquivo", "valor", "tabela", "segundos", "pasta",
        "padrão", "frase", "estado", "cópia", "comando", "outro",
    )
) + (
    ".fonte.md", ".regras", ".leitor.txt", ".narracao.txt", ".valido",
    ".pre-leitor.json", ".pre-conferencia.json", ".verificacao-", ".roteiro.",
    "vozes.json", "tempos.json", "legendas.srt", "legendas.vtt",
    "EXPLAIN-ANALYSIS-IDIOMA", "EXPLAIN-ANALYSIS-COMPLEXIDADE",
    "EXPLAIN-ANALYSIS-LEITOR-NOVO", "EXPLAIN-FORMAT-TEXT-TAMANHO",
)
NEW_SECTION_MARKERS = (
    "EXPLAIN-ANALYSIS-LANGUAGE", "EXPLAIN-ANALYSIS-COMPLEXITY",
    "EXPLAIN-ANALYSIS-FRESH-READER", "EXPLAIN-FORMAT-TEXT-LENGTH",
)
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z_]+)\}\}")
TRANSLATED_EXPLAIN_PERSONAS = (
    "explain-format-text.md",
    "explain-format-interactive.md",
    "explain-format-quiz.md",
    "explain-format-diagram.md",
    "explain-analysis.md",
    "explain-verification.md",
    "explain-verification-video.md",
    "explain-format-video.md",
)


class TestExplainIdentifiers(unittest.TestCase):
    def explain_files(self) -> list[Path]:
        return [
            SKILLS_DIR / "mazer-explain" / "SKILL.md",
            PLUGIN_DIR / "README.md",
            *sorted(PERSONAS_DIR.glob("explain-*.md")),
            *sorted((PLUGIN_DIR / "scripts").glob("explain_*.py")),
            *sorted((PLUGIN_DIR / "tests").glob("test_explain_*.py")),
        ]

    def test_placeholders_use_the_english_set(self):
        command = (SKILLS_DIR / "mazer-explain" / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(set(PLACEHOLDER_RE.findall(command)), NEW_PLACEHOLDERS)
        for path in sorted(PERSONAS_DIR.glob("explain-*.md")):
            with self.subTest(path=path.name):
                found = set(PLACEHOLDER_RE.findall(path.read_text(encoding="utf-8")))
                self.assertLessEqual(found, NEW_PLACEHOLDERS)

    def test_old_explain_identifiers_are_gone(self):
        for path in self.explain_files():
            text = path.read_text(encoding="utf-8")
            for old in OLD_IDENTIFIERS:
                with self.subTest(path=path.name, old=old):
                    self.assertNotIn(old, text)

    def test_readme_has_no_migration_sections(self):
        readme = (PLUGIN_DIR / "README.md").read_text(encoding="utf-8")
        for fragment in ("Breaking changes in", "Upgrading from", ".roteiro."):
            with self.subTest(fragment=fragment):
                self.assertNotIn(fragment, readme)

    def test_level_values_are_english(self):
        import explain_render

        self.assertEqual(explain_render.LEVELS, ("low", "medium", "high", "not_estimated"))
        spec = json.loads((PLUGIN_DIR / "tests" / "fixtures" / "explain-sample.json").read_text(encoding="utf-8"))
        html = explain_render.render_html(spec)
        self.assertIn('class="level level-low"', html)
        self.assertIn('class="level level-medium"', html)
        self.assertIn(".level-not-estimated", html)

    def test_portuguese_level_value_is_rejected(self):
        import explain_render

        spec = json.loads((PLUGIN_DIR / "tests" / "fixtures" / "explain-sample.json").read_text(encoding="utf-8"))
        first = spec["complexity"]["preview"][0]
        first["level"] = "baixo"
        errors = explain_render.validate_spec(spec)
        self.assertTrue(errors)
        self.assertTrue(any("level" in error and "low" in error for error in errors))

    def test_section_markers_use_english_names(self):
        command = (SKILLS_DIR / "mazer-explain" / "SKILL.md").read_text(encoding="utf-8")
        names = set(re.findall(r"<!-- (EXPLAIN-[A-Z-]+) BEGIN", command))
        self.assertEqual(names, set(NEW_SECTION_MARKERS))

    def test_translated_explain_personas_are_english(self):
        self.assertEqual(
            set(TRANSLATED_EXPLAIN_PERSONAS),
            {path.name for path in PERSONAS_DIR.glob("explain-*.md")},
        )
        for name in TRANSLATED_EXPLAIN_PERSONAS:
            with self.subTest(path=name):
                self.assertEqual(portuguese_words(english_text(PERSONAS_DIR / name)), [])

    def test_verifier_contract_labels_match(self):
        verifier_files = (
            PERSONAS_DIR / "explain-verification.md",
            PERSONAS_DIR / "explain-verification-video.md",
            SKILLS_DIR / "mazer-explain" / "SKILL.md",
        )
        for path in verifier_files:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertIn("Findings: <material> material, <minor> minor", text)
                self.assertIn("[minor]", text)
                self.assertNotIn("Achados:", text)
                self.assertNotIn("[menor]", text)
        readme = (PLUGIN_DIR / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("Achados:", readme)
        self.assertNotIn("[menor]", readme)
        video = (PERSONAS_DIR / "explain-verification-video.md").read_text(encoding="utf-8")
        self.assertIn("`Script:`", video)

    def test_explain_command_is_english(self):
        self.assertEqual(portuguese_words(english_text(SKILLS_DIR / "mazer-explain" / "SKILL.md")), [])

    def test_missing_tools_form_a_single_step(self):
        for path in (SKILLS_DIR / "mazer-explain" / "SKILL.md",):
            step = re.search(r"(?m)^   2\. \*\*Missing in the system\.\*\*.*$", path.read_text(encoding="utf-8"))
            with self.subTest(path=path.name):
                self.assertIsNotNone(step)
                self.assertIn("The installation commands go in one message.", step.group(0))
                self.assertIn(
                    "Under item 10 of the conduct (hand over manual steps one at a time), they form a single step: "
                    "nothing needs checking between them, and the next call of the command checks the result.",
                    step.group(0),
                )

    def test_triage_labels_are_shown_in_the_user_language(self):
        command = (SKILLS_DIR / "mazer-explain" / "SKILL.md").read_text(encoding="utf-8")
        match = re.search(r"(?ms)^## Stage 4 — Triage\n(.*?)(?=^## |\Z)", command)
        self.assertIsNotNone(match)
        self.assertIn("Show the option labels in the user's language.", match.group(1))


if __name__ == "__main__":
    unittest.main()
