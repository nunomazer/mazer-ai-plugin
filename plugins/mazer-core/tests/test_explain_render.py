#!/usr/bin/env python3
import base64
import contextlib
import copy
import html
import io
import json
import os
import random
import re
import string
import sys
import tempfile
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date
from unittest import mock
from html.parser import HTMLParser
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import explain_render

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "explain-sample.json"


def load_sample():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


STRUCTURAL_KEYS = {"type", "objective", "narrative", "formats", "level", "kind", "axis", "id", "chapter_id", "tone", "chapter"}
HOSTILE_PAYLOADS = (
    "<script>x</script>",
    '"><img src=x onerror=y>',
    "</title><svg onload=y>",
    "' onclick='y",
    "[c](javascript:y)",
    "`</code><script>x</script>`",
    "**<script>x</script>**",
)
BACKTICK_FREE_KEYS = {"one_line", "plain", "insight"}
VOID_TAGS = {"meta", "input", "br", "hr", "img", "link"}


def poison(value, payload, key=None):
    if key in ("references", "flows"):
        return value
    if isinstance(value, dict):
        return {k: poison(v, payload, k) for k, v in value.items()}
    if isinstance(value, list):
        return [poison(v, payload, key) for v in value]
    if isinstance(value, str) and key not in STRUCTURAL_KEYS:
        if "`" in payload and key in BACKTICK_FREE_KEYS:
            return value
        return value + payload
    return value


def with_plain(spec):
    spec["chapters"][1]["plain"] = "Sem a fila de falhas, mensagens esgotadas ficariam presas e ninguém saberia."
    return spec


POINT_TEXT = "se a fila de falhas tem limite de tamanho."


def with_points(spec=None, *texts, chapters=None):
    spec = spec if spec is not None else load_sample()
    texts = texts or (POINT_TEXT,)
    chapters = chapters or ["fila-de-falhas"] * len(texts)
    spec["points"] = [{"chapter": chapter, "text": text} for chapter, text in zip(chapters, texts)]
    return spec


def with_final_complexity(spec):
    spec["complexity"]["final"] = [
        {"indicator": "Risco de regressão", "level": "high", "reason": "A migração altera registros em uso."}
    ]
    return spec


def fully_populated():
    spec = with_points(with_final_complexity(with_plain(load_sample())))
    spec["provenance"]["independent"] = False
    spec["provenance"]["sources_missing"] = ["docs/ausente.md"]
    spec["provenance"]["open_checks"] = ["Capítulo Fila de falhas: a contagem não foi confirmada em `worker.py`."]
    return spec


class TagCollector(HTMLParser):
    """Lista as tags abertas de um documento, cada uma com seus atributos e ancestrais."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.stack = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs), tuple(self.stack)))
        if tag not in VOID_TAGS:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack.pop() != tag:
                pass


def collect_tags(markup):
    collector = TagCollector()
    collector.feed(markup)
    collector.close()
    return collector.tags


def without_interaction(spec):
    if "interactive" in spec["view"]["formats"]:
        spec["view"]["formats"].remove("interactive")
    for chapter in spec["chapters"]:
        chapter.pop("interactive", None)
    return spec


def sample_interaction(**changes):
    item = {
        "title": "Simular as tentativas",
        "caption": "Exemplo ilustrativo.",
        "description": "Clique em Falhar e observe a espera dobrar a cada falha.",
        "html": '<button type="button" id="b">Falhar</button><p id="s"></p>',
        "css": "#s { color: var(--ok); }",
        "js": "document.getElementById('b').addEventListener('click', function () { document.getElementById('s').textContent = 'x'; });",
    }
    item.update(changes)
    return item


def with_interaction(*items):
    spec = without_interaction(load_sample())
    spec["view"]["formats"].append("interactive")
    spec["chapters"][0]["interactive"] = list(items) or [sample_interaction()]
    return spec


def without_bpmn(spec=None):
    spec = spec if spec is not None else load_sample()
    spec["chapters"][1]["figures"] = spec["chapters"][1]["figures"][:1]
    return spec


def hostile_specs():
    for payload in HOSTILE_PAYLOADS:
        spec = poison(fully_populated(), payload)
        for figure in spec["chapters"][1]["figures"]:
            for step in figure.get("steps", []):
                if step["branch"]:
                    step["text"] += "?"
            for node in figure.get("nodes", []):
                if node["kind"] == "exclusive":
                    node["text"] += "?"
        yield payload, spec


class TestValidateSpec(unittest.TestCase):
    def assertHasError(self, spec, prefix):
        errors = explain_render.validate_spec(spec)
        self.assertTrue(
            any(e.startswith(prefix) for e in errors),
            f"nenhum erro começa com {prefix!r}: {errors}",
        )

    def test_sample_is_valid(self):
        self.assertEqual(explain_render.validate_spec(load_sample()), [])

    def test_short_title_accepts_one_to_four_words(self):
        for value in ("Fila", "Fila de reenvio", "Fila de reenvio atrasada"):
            spec = load_sample()
            spec["short_title"] = value
            self.assertEqual(explain_render.validate_spec(spec), [], value)

    def test_short_title_rejects_more_than_four_words_empty_and_non_text(self):
        for value in ("Fila de reenvio com atraso crescente", "", "  ", 3):
            spec = load_sample()
            spec["short_title"] = value
            self.assertHasError(spec, "short_title")

    def test_non_object_inputs_report_an_error(self):
        for value in (None, [], "x", 1):
            self.assertNotEqual(explain_render.validate_spec(value), [])

    def test_missing_nested_field_names_its_path(self):
        spec = load_sample()
        del spec["analysis"]["insight"]
        self.assertHasError(spec, "analysis.insight")

    def test_wrong_field_types_report_an_error(self):
        spec = load_sample()
        spec["chapters"] = "x"
        self.assertHasError(spec, "chapters")
        spec = load_sample()
        spec["chapters"][0]["quiz"] = None
        self.assertHasError(spec, "chapters[0].quiz")
        for key in ("target", "view", "analysis", "complexity", "closing", "provenance"):
            spec = load_sample()
            spec[key] = 5
            self.assertHasError(spec, key)
        spec = load_sample()
        spec["chapters"] = [None, 3]
        spec["complexity"]["preview"] = ["x"]
        self.assertNotEqual(explain_render.validate_spec(spec), [])

    def test_open_checks_is_optional(self):
        spec = load_sample()
        self.assertNotIn("open_checks", spec["provenance"])
        self.assertEqual(explain_render.validate_spec(spec), [])
        for value in ([], ["Ponto sem confirmação."]):
            spec["provenance"]["open_checks"] = value
            self.assertEqual(explain_render.validate_spec(spec), [], value)

    def test_open_checks_rejects_wrong_shapes(self):
        cases = (
            ("x", "provenance.open_checks: deve ser uma lista"),
            (None, "provenance.open_checks: deve ser uma lista"),
            ([1], "provenance.open_checks[0]: deve ser texto"),
            (["ok", ""], "provenance.open_checks[1]: não pode ser vazio"),
            (["   "], "provenance.open_checks[0]: não pode ser vazio"),
        )
        for value, message in cases:
            spec = load_sample()
            spec["provenance"]["open_checks"] = value
            self.assertIn(message, explain_render.validate_spec(spec))

    def test_other_text_lists_still_accept_empty_items(self):
        spec = load_sample()
        spec["provenance"]["sources_missing"] = [""]
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_invalid_enums_and_version(self):
        spec = load_sample()
        spec["schema_version"] = 2
        spec["narrative"] = "outra"
        spec["target"]["objective"] = "review"
        spec["complexity"]["preview"][0]["level"] = "enorme"
        errors = explain_render.validate_spec(spec)
        for prefix in ("schema_version", "narrative", "target.objective", "complexity.preview[0].level"):
            self.assertTrue(any(e.startswith(prefix) for e in errors), prefix)

    def test_duplicate_chapter_id_is_rejected(self):
        spec = load_sample()
        spec["chapters"][1]["id"] = spec["chapters"][0]["id"]
        self.assertHasError(spec, "chapters[1].id")

    def test_chapter_id_format(self):
        spec = load_sample()
        spec["chapters"][0]["id"] = "Capítulo 1"
        self.assertHasError(spec, "chapters[0].id")

    def test_question_needs_exactly_one_correct_option(self):
        spec = load_sample()
        for option in spec["chapters"][0]["quiz"][0]["options"]:
            option["correct"] = False
        self.assertHasError(spec, "chapters[0].quiz[0].options")
        spec = load_sample()
        for option in spec["chapters"][0]["quiz"][0]["options"]:
            option["correct"] = True
        self.assertHasError(spec, "chapters[0].quiz[0].options")

    def test_question_needs_three_to_four_options(self):
        spec = load_sample()
        spec["chapters"][0]["quiz"][0]["options"].pop()
        self.assertHasError(spec, "chapters[0].quiz[0].options")
        spec = load_sample()
        options = spec["chapters"][0]["quiz"][0]["options"]
        options.extend(dict(options[0], correct=False) for _ in range(2))
        self.assertHasError(spec, "chapters[0].quiz[0].options")

    def test_option_needs_explanation(self):
        spec = load_sample()
        spec["chapters"][0]["quiz"][0]["options"][1]["explanation"] = ""
        self.assertHasError(spec, "chapters[0].quiz[0].options[1].explanation")

    def test_pretest_is_rejected_with_a_pointer_to_the_chapter_quiz(self):
        for value in ([], [{"question": "x"}], None):
            spec = load_sample()
            spec["pretest"] = value
            errors = explain_render.validate_spec(spec)
            self.assertTrue(any(e.startswith("pretest") and "chapters[].quiz" in e for e in errors), errors)

    def test_sample_has_no_pretest(self):
        self.assertNotIn("pretest", load_sample())

    def test_plain_is_required_in_every_chapter(self):
        spec = load_sample()
        del spec["chapters"][1]["plain"]
        self.assertHasError(spec, "chapters[1].plain")
        spec = load_sample()
        spec["chapters"][1]["plain"] = 5
        self.assertHasError(spec, "chapters[1].plain")

    def test_plain_cannot_be_empty_for_a_concept_but_can_for_content(self):
        spec = load_sample()
        spec["chapters"][0]["plain"] = "  "
        self.assertHasError(spec, "chapters[0].plain")
        spec = load_sample()
        self.assertEqual(spec["chapters"][1]["kind"], "content")
        spec["chapters"][1]["plain"] = ""
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_plain_rejects_backticks_and_code_blocks(self):
        for bad in ("Usa `foo` para isso.", "Veja:\n```php\n$a = 1;\n```"):
            spec = load_sample()
            spec["chapters"][0]["plain"] = bad
            self.assertHasError(spec, "chapters[0].plain")

    def test_one_line_rejects_backticks(self):
        spec = load_sample()
        spec["one_line"] = "Troca `foo` por bar."
        self.assertHasError(spec, "one_line")

    def test_insight_rejects_backticks(self):
        spec = load_sample()
        spec["analysis"]["insight"] = "Troca `foo` por bar."
        self.assertHasError(spec, "analysis.insight")

    def test_body_cannot_start_with_a_backtick(self):
        spec = load_sample()
        spec["chapters"][0]["body"] = "`foo` faz a troca."
        self.assertHasError(spec, "chapters[0].body")
        spec["chapters"][0]["body"] = "A função `foo` faz a troca."
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_the_word_aula_is_rejected_for_the_document_in_any_displayed_text(self):
        phrases = ("esta aula", "Essa aula", "nesta aula", "NESSA AULA", "desta aula", "Dessa Aula")
        for phrase in phrases:
            for setter, prefix in (
                (lambda s, v: s.update(title="Sobre " + v), "title"),
                (lambda s, v: s.update(one_line="Mostra " + v + "."), "one_line"),
                (lambda s, v: s["analysis"].update(insight="Em " + v + "."), "analysis.insight"),
                (lambda s, v: s["chapters"][0].update(plain="Em " + v + "."), "chapters[0].plain"),
                (lambda s, v: s["chapters"][0].update(body="Em " + v + "."), "chapters[0].body"),
                (lambda s, v: s["chapters"][0].update(evidence=[v]), "chapters[0].evidence[0]"),
                (lambda s, v: s["chapters"][0]["quiz"][0].update(question="Em " + v + "?"), "chapters[0].quiz[0].question"),
                (lambda s, v: s["chapters"][0]["quiz"][0]["options"][0].update(text=v), "chapters[0].quiz[0].options[0].text"),
                (lambda s, v: s["chapters"][0]["quiz"][0]["options"][0].update(explanation=v), "chapters[0].quiz[0].options[0].explanation"),
                (lambda s, v: s["complexity"]["preview"][0].update(reason=v), "complexity.preview[0].reason"),
                (lambda s, v: s["closing"].update(items=[v]), "closing.items[0]"),
                (lambda s, v: s["provenance"].update(open_checks=[v]), "provenance.open_checks[0]"),
            ):
                spec = load_sample()
                setter(spec, phrase)
                self.assertHasError(spec, prefix)

    def test_other_uses_of_the_word_aula_are_not_rejected(self):
        spec = load_sample()
        spec["chapters"][0]["body"] = "Cada aulas virtuais e a aula de reforço não mudam; veja a classe Aula."
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_schema_version_must_be_integer_one(self):
        for bad in (1.0, True, "1", 2, None):
            spec = load_sample()
            spec["schema_version"] = bad
            self.assertHasError(spec, "schema_version")

    def test_figures_must_be_a_list(self):
        for bad in (0, False, "", {}, None):
            spec = load_sample()
            spec["chapters"][0]["figures"] = bad
            self.assertHasError(spec, "chapters[0].figures")

    def test_aula_phrase_is_caught_across_any_whitespace(self):
        for phrase in ("esta  aula", "nesta\naula", "essa \t aula"):
            spec = load_sample()
            spec["chapters"][0]["body"] = "Em " + phrase + "."
            self.assertHasError(spec, "chapters[0].body")

    def test_closing_must_match_target_and_objective(self):
        spec = load_sample()
        spec["closing"]["kind"] = "team_suggestions"
        self.assertHasError(spec, "closing.kind")

    def test_closing_by_target_covers_every_pair(self):
        self.assertEqual(
            explain_render.CLOSING_BY_TARGET,
            {
                ("pr", "review"): "reading_guide",
                ("branch", "evaluate"): "local_checklist",
                ("spec", "approve"): "agent_corrections",
                ("plan", "approve"): "agent_corrections",
                ("ticket", "refinement"): "team_suggestions",
                ("ticket", "implementation"): "agent_decisions",
            },
        )

    def test_quiz_format_requires_a_question(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["quiz"] = []
            chapter["final_quiz"] = []
        self.assertHasError(spec, "chapters")

    def test_quiz_with_three_questions_must_cover_all_axes(self):
        spec = load_sample()
        spec["chapters"][1]["quiz"][0]["axis"] = "purpose"
        self.assertHasError(spec, "chapters")

    def test_risk_was_removed_and_null_stays_accepted_for_old_documents(self):
        spec = load_sample()
        spec["risk"] = {"level": "high"}
        self.assertHasError(spec, "risk: removido")
        spec = load_sample()
        for chapter in spec["chapters"]:
            del chapter["figures"]
        spec["view"]["formats"].remove("diagram")
        spec["risk"] = None
        self.assertEqual(explain_render.validate_spec(spec), [])


class TestValidateReferences(unittest.TestCase):
    def assertHasError(self, spec, prefix):
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any(e.startswith(prefix) for e in errors), f"nenhum erro começa com {prefix!r}: {errors}")

    def test_references_is_required_and_must_be_a_list(self):
        spec = load_sample()
        del spec["references"]
        self.assertHasError(spec, "references")
        for bad in ("x", {}, None, 3):
            spec = load_sample()
            spec["references"] = bad
            self.assertHasError(spec, "references")

    def test_empty_references_are_valid(self):
        spec = load_sample()
        spec["references"] = []
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_item_needs_label_and_url_as_non_empty_text(self):
        for field in ("label", "url"):
            for bad in (None, "", "  ", 3):
                spec = load_sample()
                spec["references"][0][field] = bad
                self.assertHasError(spec, f"references[0].{field}")
            spec = load_sample()
            del spec["references"][0][field]
            self.assertHasError(spec, f"references[0].{field}")
        spec = load_sample()
        spec["references"][0] = "x"
        self.assertHasError(spec, "references[0]")

    def test_url_accepts_only_http_and_https_without_spaces(self):
        for bad in ("javascript:alert(1)", "ftp://x/y", "//x/y", "https://x/a b", "data:text/html,x", "https://", " https://x/y"):
            spec = load_sample()
            spec["references"][0]["url"] = bad
            self.assertHasError(spec, "references[0].url")
        for good in ("http://x/y", "https://x/y?a=1&b=2#c"):
            spec = load_sample()
            spec["references"][0]["url"] = good
            self.assertEqual(explain_render.validate_spec(spec), [])

    def test_repeated_label_is_an_error(self):
        spec = load_sample()
        spec["references"][1]["label"] = spec["references"][0]["label"]
        self.assertHasError(spec, "references[1].label")

    def test_label_must_appear_in_some_displayed_text(self):
        spec = load_sample()
        spec["references"].append({"label": "PROJ-9999", "url": "https://tickets.example.com/PROJ-9999"})
        self.assertHasError(spec, "references[2].label")
        spec["chapters"][0]["body"] += " Veja PROJ-9999."
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_label_only_in_unlinkable_text_is_an_error(self):
        ref = {"label": "PROJ-9999", "url": "https://tickets.example.com/PROJ-9999"}
        for setter in (
            lambda s: s["chapters"][0].update(title="Sobre PROJ-9999"),
            lambda s: s["chapters"][0]["quiz"][0].update(question="O que é PROJ-9999?"),
            lambda s: s["chapters"][0]["quiz"][0]["options"][0].update(text="PROJ-9999"),
            lambda s: s["chapters"][0]["quiz"][0]["options"][0].update(explanation="Veja PROJ-9999."),
            lambda s: s["chapters"][0]["figures"][0].update(title="Fluxo de PROJ-9999"),
        ):
            spec = load_sample()
            spec["references"].append(ref)
            setter(spec)
            self.assertHasError(spec, "references[2].label")
        spec = load_sample()
        spec["references"].append(ref)
        spec["chapters"][0]["figures"][0]["caption"] = "Legenda de PROJ-9999."
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_label_with_surrounding_spaces_is_an_error(self):
        for bad in (" a.py ", "a.py ", " a.py"):
            spec = load_sample()
            spec["references"][0]["label"] = bad
            self.assertHasError(spec, "references[0].label")

    def test_evidence_path_needs_a_matching_label_when_references_exist(self):
        spec = load_sample()
        spec["chapters"][0]["evidence"] = ["services/reenvio.py: next_attempt_at"]
        spec["chapters"][1]["evidence"] = ["services/reenvio.py: move_to_failed"]
        self.assertHasError(spec, "chapters[0].evidence[0]")
        spec["references"][0]["label"] = "services/reenvio.py"
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_evidence_with_a_description_prefix_needs_no_label(self):
        spec = load_sample()
        spec["chapters"][0]["evidence"] = ["descrição: o trecho cita services/x.py", "migrations: coluna attempts"]
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_evidence_is_free_when_references_are_empty(self):
        spec = load_sample()
        spec["references"] = []
        spec["chapters"][0]["evidence"] = ["services/reenvio.py: next_attempt_at"]
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_references_go_through_the_aula_phrase_check(self):
        spec = load_sample()
        spec["references"][0]["label"] = "esta aula"
        spec["chapters"][0]["body"] += " Veja esta aula."
        self.assertHasError(spec, "references[0].label")


class TestLinkReferences(unittest.TestCase):
    REFS = [
        {"label": "services/reenvio.py", "url": "https://git.example.com/blob/a/services/reenvio.py"},
        {"label": "PROJ-1077", "url": "https://tickets.example.com/browse/PROJ-1077"},
        {"label": "demo-repo #5", "url": "https://git.example.com/pull/5"},
        {"label": "PROJ-10", "url": "https://tickets.example.com/browse/PROJ-10"},
    ]

    def link(self, rendered, refs=None):
        return explain_render._link_references(rendered, self.REFS if refs is None else refs)

    def anchor(self, label, text=None):
        ref = next(r for r in self.REFS if r["label"] == label)
        return (
            '<a href="' + ref["url"] + '" target="_blank" rel="noopener noreferrer">' + (text or label) + "</a>"
        )

    def test_exact_code_span_is_linked(self):
        out = self.link("<p>Veja <code>services/reenvio.py</code>.</p>")
        self.assertEqual(out, "<p>Veja " + self.anchor("services/reenvio.py", "<code>services/reenvio.py</code>") + ".</p>")

    def test_short_name_is_linked_when_it_matches_one_label(self):
        out = self.link("<p><code>reenvio.py</code></p>")
        self.assertIn(self.anchor("services/reenvio.py", "<code>reenvio.py</code>"), out)

    def test_ambiguous_short_name_is_not_linked(self):
        refs = self.REFS + [{"label": "jobs/reenvio.py", "url": "https://git.example.com/blob/a/jobs/reenvio.py"}]
        out = self.link("<p><code>reenvio.py</code></p>", refs)
        self.assertNotIn("<a ", out)

    def test_exact_label_wins_over_short_name_of_another(self):
        refs = [
            {"label": "reenvio.py", "url": "https://x.example.com/1"},
            {"label": "a/reenvio.py", "url": "https://x.example.com/2"},
        ]
        out = self.link("<code>reenvio.py</code>", refs)
        self.assertIn('href="https://x.example.com/1"', out)

    def test_label_without_slash_is_linked_in_running_text(self):
        out = self.link("<p>O ticket PROJ-1077 e o PR demo-repo #5 pedem isso.</p>")
        self.assertIn(self.anchor("PROJ-1077"), out)
        self.assertIn(self.anchor("demo-repo #5"), out)

    def test_longer_label_wins_and_word_boundary_is_respected(self):
        out = self.link("<p>PROJ-1077, PROJ-10, XPROJ-10 e PROJ-105.</p>")
        self.assertIn(self.anchor("PROJ-1077") + ",", out)
        self.assertIn(self.anchor("PROJ-10") + ",", out)
        self.assertIn("XPROJ-10 e PROJ-105.", out)

    def test_label_with_slash_is_not_linked_in_running_text(self):
        out = self.link("<p>Veja services/reenvio.py agora.</p>")
        self.assertNotIn("<a ", out)

    def test_nothing_is_linked_inside_anchor_or_pre(self):
        out = self.link('<p><a href="#x">PROJ-1077</a></p><pre><code>PROJ-1077</code></pre><pre>services/reenvio.py</pre>')
        self.assertNotIn("target=", out)
        self.assertEqual(out.count("<a "), 1)

    def test_attributes_are_untouched(self):
        source = '<p title="PROJ-1077"><span class="PROJ-1077">x</span></p>'
        self.assertEqual(self.link(source), source)

    def test_label_and_url_with_special_characters_are_escaped(self):
        refs = [{"label": 'a<b>&"c', "url": 'https://x.example.com/?a=1&b="2"'}]
        out = self.link("<p>" + explain_render._escape('a<b>&"c') + "</p>", refs)
        self.assertIn('href="https://x.example.com/?a=1&amp;b=&quot;2&quot;"', out)
        self.assertNotIn("<b>", out)
        self.assertEqual([n for n, _, _ in collect_tags(out)], ["p", "a"])

    def test_no_references_returns_input(self):
        self.assertEqual(self.link("<p>PROJ-1077</p>", []), "<p>PROJ-1077</p>")


class TestRenderReferences(unittest.TestCase):
    def spec(self):
        spec = load_sample()
        spec["references"].append({"label": "PROJ-1077", "url": "https://tickets.example.com/browse/PROJ-1077"})
        spec["chapters"][0]["title"] = "Ticket PROJ-1077"
        spec["chapters"][0]["body"] += " Ver PROJ-1077 e `resend.py`."
        spec["chapters"][0]["quiz"][0]["question"] = "O que `services/resend.py` faz com PROJ-1077?"
        spec["chapters"][0]["quiz"][0]["options"][0]["text"] = "Muda PROJ-1077"
        spec["chapters"][0]["quiz"][0]["options"][0]["explanation"] = "Veja PROJ-1077."
        spec["closing"]["items"].append("Conferir PROJ-1077.")
        spec["provenance"]["sources_read"].append("PROJ-1077")
        spec["provenance"]["sources_missing"] = ["comentários de PROJ-1077"]
        spec["target"]["source"] = "feature/reenvio-com-intervalo PROJ-1077"
        return spec

    def hrefs(self, markup):
        return [attrs.get("href") for name, attrs, _ in collect_tags(markup) if name == "a" and attrs.get("target") == "_blank"]

    def test_html_links_chapter_closing_provenance_and_source(self):
        page = explain_render.render_html(self.spec(), rng=random.Random(1))
        ticket = "https://tickets.example.com/browse/PROJ-1077"
        chapter = page[page.index('id="ch-intervalo-crescente"'):page.index('id="ch-fila-de-falhas"')]
        self.assertIn('<a href="https://git.example.com/org/repo/blob/0a1b2c3/services/resend.py" target="_blank" rel="noopener noreferrer"><code>resend.py</code></a>', chapter)
        self.assertEqual(self.hrefs(chapter).count(ticket), 1)
        for start, end in (('id="fechamento"', 'id="proveniencia"'), ('id="proveniencia"', "<script>")):
            self.assertIn(ticket, self.hrefs(page[page.index(start):page.index(end, page.index(start))]))
        source = page[page.index('class="source"'):page.index("</p>", page.index('class="source"'))]
        self.assertIn(ticket, self.hrefs(source))
        provenance = page[page.index('id="proveniencia"'):]
        self.assertEqual(self.hrefs(provenance).count(ticket), 2)

    def test_html_never_links_questions_options_headings_or_index(self):
        page = explain_render.render_html(self.spec(), rng=random.Random(1))
        ticket = "https://tickets.example.com/browse/PROJ-1077"
        questions = page[page.index('id="perguntas"'):page.index('class="insight"')]
        self.assertEqual(self.hrefs(questions), [])
        toc = page[page.index('class="toc"'):page.index("</nav>")]
        self.assertEqual(self.hrefs(toc), [])
        self.assertIn("<h2>Ticket PROJ-1077</h2>", page)
        self.assertNotIn("<h2>Ticket " + "<a", page)
        self.assertNotIn("Muda <a", page)

    def test_confluence_links_the_same_places(self):
        out = explain_render.render_confluence(self.spec(), rng=random.Random(1))
        ticket = "https://tickets.example.com/browse/PROJ-1077"
        self.assertIn(ticket, self.hrefs(out))
        self.assertIn('<code>resend.py</code></a>', out)
        self.assertIn("<h2>Ticket PROJ-1077</h2>", out)
        questions = out[out.index("<h2>Perguntas</h2>"):out.index("<p>" + load_sample()["analysis"]["insight"])]
        self.assertEqual(self.hrefs(questions), [])
        self.assertIn("Fonte: feature/reenvio-com-intervalo <a", out)

    def test_hostile_label_and_url_are_escaped_in_both_outputs(self):
        spec = load_sample()
        label = 'x<script>y</script>"&'
        spec["references"] = [{"label": label, "url": "https://x.example.com/?a=1&b=\"2\"<i>"}]
        spec["chapters"][0]["evidence"] = []
        spec["chapters"][1]["evidence"] = []
        spec["chapters"][0]["body"] += " Ver " + label + " ."
        spec["chapters"][0]["body"] = spec["chapters"][0]["body"].replace(label, "`" + label + "`")
        self.assertEqual(explain_render.validate_spec(spec), [])
        outputs = (
            (explain_render.render_html(spec, rng=random.Random(1)), 1),
            (explain_render.render_confluence(spec, rng=random.Random(1)), 0),
        )
        for out, scripts in outputs:
            names = [n for n, _, _ in collect_tags(out)]
            self.assertEqual(names.count("script"), scripts)
            self.assertNotIn("<script>y", out)
            self.assertNotIn("<i>", out)
            self.assertIn("&lt;script&gt;y&lt;/script&gt;", out)

    def test_figure_titles_are_never_linked_but_captions_and_steps_are(self):
        spec = load_sample()
        spec["references"].append({"label": "PROJ-1", "url": "https://tickets.example.com/browse/PROJ-1"})
        figure = spec["chapters"][0]["figures"][0]
        figure["title"] = "Fluxo de PROJ-1"
        figure["caption"] = "Caso PROJ-1."
        figure["steps"][0]["label"] = "Envia conforme PROJ-1"
        self.assertEqual(explain_render.validate_spec(spec), [])
        html_page = explain_render.render_html(spec, rng=random.Random(1))
        confluence = explain_render.render_confluence(spec, rng=random.Random(1))
        self.assertIn('<p class="fig-title">Fluxo de PROJ-1</p>', html_page)
        self.assertIn("<h3>Fluxo de PROJ-1</h3>", confluence)
        for out in (html_page, confluence):
            self.assertEqual(out.count('browse/PROJ-1"'), 2)

    def test_sources_lists_are_linked(self):
        out = explain_render.render_confluence(self.spec(), rng=random.Random(1))
        provenance = out[out.index("<h2>Proveniência</h2>"):]
        self.assertGreaterEqual(self.hrefs(provenance).count("https://tickets.example.com/browse/PROJ-1077"), 2)


class TestMarkdown(unittest.TestCase):
    def md(self, text):
        return explain_render.markdown_to_html(text)

    def test_html_is_always_escaped(self):
        for evil in ["<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "</style><b>x</b>"]:
            for wrapped in (evil, "- " + evil, "1. " + evil, "| " + evil + " |\n|---|\n| " + evil + " |", "**" + evil + "**", "`" + evil + "`"):
                out = self.md(wrapped)
                for bad in ("<script", "<img", "</style>", "<b>"):
                    self.assertNotIn(bad, out)

    def test_only_http_links_become_anchors(self):
        self.assertIn('<a href="https://a.example/x" target="_blank" rel="noopener noreferrer">a</a>', self.md("[a](https://a.example/x)"))
        self.assertIn('href="http://a.example"', self.md("[a](http://a.example)"))
        for bad in ("javascript:alert(1)", "data:text/html,x", "JAVASCRIPT:x", "//a.example", "ftp://a.example"):
            self.assertNotIn("href", self.md("[a](" + bad + ")"))

    def test_link_url_cannot_break_the_attribute(self):
        for url in ('https://a.example/"onclick="x', "https://a.example/'onclick='x", "https://a.example/ onclick=x", "https://a.example/<x>"):
            out = self.md("[a](" + url + ")")
            self.assertNotIn("<a ", out)
            self.assertNotIn("onclick=", out.replace("&quot;onclick=&quot;", "").replace("&#x27;onclick=&#x27;", "").replace(" onclick=x", ""))
        out = self.md("[a](https://a.example/?q=1&r=2)")
        self.assertIn('href="https://a.example/?q=1&amp;r=2"', out)

    def test_link_text_is_escaped(self):
        out = self.md('[<i>x</i>"](https://a.example)')
        self.assertNotIn("<i>", out)
        self.assertIn("&lt;i&gt;", out)

    def test_code_block_keeps_markdown_characters(self):
        out = self.md("```php\n$a = **b**; // <x>\n```")
        self.assertIn('<pre><code class="language-php">', out)
        self.assertIn("**b**", out)
        self.assertIn("&lt;x&gt;", out)
        self.assertNotIn("<strong>", out)

    def test_code_block_without_language_has_no_class(self):
        out = self.md("```\nx\n```")
        self.assertEqual(out, "<pre><code>x</code></pre>")

    def test_unclosed_code_block_keeps_its_content(self):
        out = self.md("```\nlinha 1\nlinha 2")
        self.assertIn("linha 1", out)
        self.assertIn("linha 2", out)
        self.assertTrue(out.endswith("</code></pre>"))

    def test_language_label_is_sanitized(self):
        out = self.md('```x" onerror="y\ncode\n```')
        self.assertNotIn("onerror", out.split("<code")[1].split(">")[0])
        self.assertNotIn("class", out)
        self.assertIn('class="language-c++"', self.md("```c++\nx\n```"))
        self.assertIn('class="language-objective-c_x"', self.md("```objective-c_x\nx\n```"))

    def test_inline_formatting_does_not_apply_in_code_spans(self):
        out = self.md("use `**a** *b* [x](https://a.example)` now")
        self.assertIn("<code>**a** *b* [x](https://a.example)</code>", out)
        self.assertNotIn("<strong>", out)
        self.assertNotIn("<a ", out)

    def test_table_renders_header_and_rows(self):
        out = self.md("| A | B |\n|---|:--:|\n| 1 | **2** |\n| 3 | 4 |")
        self.assertEqual(
            out,
            "<table><thead><tr><th>A</th><th>B</th></tr></thead>"
            "<tbody><tr><td>1</td><td><strong>2</strong></td></tr>"
            "<tr><td>3</td><td>4</td></tr></tbody></table>",
        )

    def test_lists_and_inline_formatting(self):
        out = self.md("Texto **forte** e *leve*\n\n- um\n- dois `c`\n\n1. a\n2. b")
        self.assertIn("<p>Texto <strong>forte</strong> e <em>leve</em></p>", out)
        self.assertIn("<ul><li>um</li><li>dois <code>c</code></li></ul>", out)
        self.assertIn("<ol><li>a</li><li>b</li></ol>", out)

    def test_tags_are_well_nested(self):
        for text in ("***x***", "**a *b** c*", "*a **b* c**"):
            out = self.md(text)
            stack = []
            for closing, name in re.findall(r"<(/?)(strong|em)>", out):
                if closing:
                    self.assertEqual(stack.pop() if stack else None, name, out)
                else:
                    stack.append(name)
            self.assertEqual(stack, [], out)

    def test_quotes_are_escaped_in_text(self):
        self.assertIn("&quot;", self.md('say "hi"'))

    def test_empty_and_non_string_input(self):
        self.assertEqual(self.md(""), "")
        self.assertEqual(self.md(None), "")
        self.assertEqual(self.md("  \n\n "), "")
        self.assertIn("42", self.md(42))
        self.assertIsInstance(self.md(["a"]), str)
        self.assertIsInstance(self.md({"a": 1}), str)

    def test_emphasis_and_links_compose_with_code_spans(self):
        cases = {
            "**`foo`** faz X": "<p><strong><code>foo</code></strong> faz X</p>",
            "**usar `foo` aqui**": "<p><strong>usar <code>foo</code> aqui</strong></p>",
            "*usar `foo` aqui*": "<p><em>usar <code>foo</code> aqui</em></p>",
            "**[a](https://a.example)**": '<p><strong><a href="https://a.example" target="_blank" rel="noopener noreferrer">a</a></strong></p>',
            "[`foo`](https://a.example)": '<p><a href="https://a.example" target="_blank" rel="noopener noreferrer"><code>foo</code></a></p>',
        }
        for text, expected in cases.items():
            self.assertEqual(self.md(text), expected)

    def test_forged_placeholders_are_neutralised(self):
        for text in ("\ue0000\ue001", "`a` \ue0001\ue001", "\ue000\ue0000\ue001\ue001 `<script>`", "[\ue0000\ue001](https://a.example) `x`"):
            out = self.md(text)
            self.assertNotIn("\ue000", out)
            self.assertNotIn("\ue001", out)
            self.assertNotIn("<script", out)
        self.assertEqual(self.md("`a` \ue0000\ue001"), "<p><code>a</code> 0</p>")
        self.assertEqual(self.md("[a](https://x.example/\ue0000\ue001)"), '<p><a href="https://x.example/0" target="_blank" rel="noopener noreferrer">a</a></p>')

    def test_windows_newlines(self):
        self.assertEqual(self.md("- a\r\n- b\r\n"), "<ul><li>a</li><li>b</li></ul>")


class HostileContentChecks:
    def assertNoInjectedMarkup(self, markup, allowed_scripts, allowed_svgs=0, allowed_iframes=0):
        tags = collect_tags(markup)
        names = [name for name, _, _ in tags]
        self.assertEqual(names.count("script"), allowed_scripts)
        self.assertEqual(names.count("svg"), allowed_svgs)
        self.assertEqual(names.count("iframe"), allowed_iframes)
        for forbidden in ("img", "object", "embed", "link", "base"):
            self.assertNotIn(forbidden, names)
        for name, attrs, _ in tags:
            for attribute, value in attrs.items():
                self.assertFalse(attribute.startswith("on"), f"<{name} {attribute}>")
                if attribute == "href":
                    self.assertNotIn("javascript:", (value or "").lower())


class TestRenderHtml(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None, seed=1):
        return explain_render.render_html(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def test_document_has_title_index_header_and_summary(self):
        page = self.render()
        spec = load_sample()
        self.assertIn("<title>" + spec["title"] + "</title>", page)
        self.assertIn('href="#ch-intervalo-crescente"', page)
        self.assertIn('href="#ch-fila-de-falhas"', page)
        self.assertRegex(page, r"(?s)<header.*<h1>" + re.escape(spec["title"]) + r"</h1>.*" + re.escape(spec["one_line"]))

    def test_short_title_defines_the_title_tag_and_h1_keeps_title(self):
        spec = load_sample()
        spec["short_title"] = "Fila de reenvio"
        page = self.render(spec)
        self.assertIn("<title>Fila de reenvio</title>", page)
        self.assertIn("<h1>" + spec["title"] + "</h1>", page)

    def test_title_tag_falls_back_to_title_without_short_title(self):
        spec = load_sample()
        self.assertNotIn("short_title", spec)
        self.assertIn("<title>" + spec["title"] + "</title>", self.render(spec))

    def test_confluence_keeps_title_with_short_title(self):
        spec = load_sample()
        spec["short_title"] = "Fila de reenvio"
        fragment = explain_render.render_confluence(spec, rng=random.Random(1))
        self.assertNotIn("<title>", fragment)
        self.assertNotIn("Fila de reenvio", fragment)

    def test_contains_sections_in_order(self):
        page = self.render(fully_populated())
        markers = [
            "<h1>",
            'class="summary"',
            'id="perguntas"',
            'id="resultado"',
            'class="insight"',
            'class="source"',
            'class="warning"',
            'class="toc"',
            'id="complexidade"',
            'id="ch-intervalo-crescente"',
            'id="ch-fila-de-falhas"',
            'id="perguntas-finais"',
            'id="fechamento"',
            'id="proveniencia"',
        ]
        positions = [page.index(marker) for marker in markers]
        self.assertEqual(positions, sorted(positions))
        self.assertRegex(page, r'<details open id="perguntas" data-quiz-block>')
        self.assertRegex(page, r'<details id="complexidade">')

    def test_insight_follows_the_summary_and_other_analysis_fields_stay_out(self):
        spec = load_sample()
        page = self.render(spec)
        analysis = spec["analysis"]
        self.assertLess(page.index(spec["one_line"]), page.index(analysis["insight"]))
        self.assertLess(page.index(analysis["insight"]), page.index('id="complexidade"'))
        self.assertLess(page.index('id="perguntas"'), page.index(analysis["insight"]))
        for key in ("problem", "key_decision", "example", "misconception", "objection"):
            self.assertNotIn(analysis[key], page)
        for key in ("mechanism", "limits"):
            for item in analysis[key]:
                self.assertNotIn(item, page)

    def test_untrusted_fields_are_escaped(self):
        for payload, spec in hostile_specs():
            self.assertEqual(explain_render.validate_spec(spec), [], payload)
            page = self.render(spec)
            self.assertNotIn("<script>x", page)
            self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=self.clean_svgs(), allowed_iframes=1)

    def clean_svgs(self, spec=None):
        page = self.render(spec if spec is not None else fully_populated())
        return [name for name, _, _ in collect_tags(page)].count("svg")

    def test_script_does_not_vary_with_the_content(self):
        script_re = re.compile(r"(?s)<script>(.*?)</script>")
        clean = script_re.findall(self.render(fully_populated()))
        for _, spec in hostile_specs():
            self.assertEqual(script_re.findall(self.render(spec)), clean)

    def test_each_field_uses_its_own_formatter(self):
        spec = load_sample()
        spec["title"] = "**t**"
        spec["one_line"] = "**o**"
        spec["analysis"]["insight"] = "**i**"
        spec["chapters"][0]["title"] = "**c**"
        spec["chapters"][0]["evidence"] = ["`a.py`"]
        spec["chapters"][0]["quiz"][0]["question"] = "`q`"
        spec["chapters"][0]["quiz"][0]["options"][0]["text"] = "`op`"
        spec["chapters"][0]["quiz"][0]["options"][0]["explanation"] = "- item"
        spec["closing"]["items"] = ["`f`"]
        spec["provenance"]["sources_read"] = ["**s**"]
        spec["complexity"]["preview"][0]["reason"] = "**r**"
        page = self.render(spec)
        for literal in ("<h1>**t**</h1>", "**o**", "**s**", "**r**"):
            self.assertIn(literal, page)
        for rendered in (
            "<strong>i</strong>",
            "<h2><strong>c</strong></h2>",
            "<code>a.py</code>",
            "<code>q</code>",
            "<code>op</code>",
            "<ul><li>item</li></ul>",
            "<code>f</code>",
        ):
            self.assertIn(rendered, page)
        self.assertIn("<strong>dobra</strong>", self.render())

    def test_concept_gets_a_marker_next_to_the_title_and_there_is_no_type_line(self):
        page = self.render()
        first = page[page.index('id="ch-intervalo-crescente"'):page.index('id="ch-fila-de-falhas"')]
        self.assertIn('</h2><span class="kind">Conceito</span>', first)
        self.assertNotIn("Tipo:", page)
        self.assertNotIn(">concept<", page)
        second = page[page.index('id="ch-fila-de-falhas"'):page.index('id="fechamento"')]
        self.assertNotIn('class="kind"', second)
        self.assertNotIn("Conteúdo", second)

    def test_evidence_is_a_closed_details_with_the_count(self):
        page = self.render()
        first = page[page.index('id="ch-intervalo-crescente"'):page.index('id="ch-fila-de-falhas"')]
        self.assertIn('<details class="evidence"><summary>Evidências (2)</summary><ul><li><a href="https://git.example.com/org/repo/blob/0a1b2c3/services/resend.py" target="_blank" rel="noopener noreferrer">services/resend.py</a>: função next_attempt_at</li>', first)
        self.assertIn("migrations: coluna attempts", first)
        second = page[page.index('id="ch-fila-de-falhas"'):page.index('id="fechamento"')]
        self.assertIn("<summary>Evidências (1)</summary>", second)
        self.assertNotRegex(page, r'<details class="evidence"[^>]* open')

    def test_chapter_without_plain_text_shows_no_business_block(self):
        page = self.render()
        second = page[page.index('id="ch-fila-de-falhas"'):page.index('id="fechamento"')]
        self.assertNotIn("Em termos de negócio", second)
        self.assertNotIn('class="plain"', second)

    def test_plain_is_highlighted_with_its_label_before_the_body(self):
        spec = with_plain(load_sample())
        page = self.render(spec)
        first = page[page.index('id="ch-intervalo-crescente"'):page.index('id="ch-fila-de-falhas"')]
        self.assertIn('<div class="plain"><p class="plain-label">Em termos de negócio</p><p>', first)
        self.assertLess(first.index("Em termos de negócio"), first.index("Cada falha"))
        second = page[page.index('id="ch-fila-de-falhas"'):page.index('id="fechamento"')]
        self.assertLess(second.index("Em termos de negócio"), second.index("Ao atingir o limite"))
        self.assertIn(spec["chapters"][1]["plain"], second)

    def test_plain_is_escaped_and_formatted_as_markdown(self):
        spec = load_sample()
        spec["chapters"][0]["plain"] = "Evita **perda** <script>x</script> e [c](javascript:y)."
        page = self.render(spec)
        self.assertNotIn("<script>x", page)
        self.assertIn("<strong>perda</strong>", page)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", page)
        self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=self.clean_svgs(load_sample()), allowed_iframes=1)

    def test_level_cells_are_colored_by_level_and_keep_the_text(self):
        spec = with_final_complexity(load_sample())
        page = self.render(spec)
        self.assertIn('<td><span class="level level-low">Baixo</span></td>', page)
        self.assertIn('<td><span class="level level-medium">Médio</span></td>', page)
        self.assertIn('<td><span class="level level-high">Alto</span></td>', page)
        spec["complexity"]["preview"][0]["level"] = "not_estimated"
        self.assertIn('<span class="level level-not-estimated">Não estimado</span>', self.render(spec))

    def test_complexity_is_closed_and_the_summary_shows_the_highest_level(self):
        page = self.render()
        self.assertRegex(page, r'<details id="complexidade"><summary><h2>Complexidade: Médio</h2></summary>')
        self.assertNotRegex(page, r'<details id="complexidade"[^>]* open')

    def test_complexity_summary_uses_final_when_the_indicator_changed(self):
        page = self.render(with_final_complexity(load_sample()))
        self.assertIn("<h2>Complexidade: Alto</h2>", page)
        spec = load_sample()
        spec["complexity"]["final"] = [{"indicator": "Risco de regressão", "level": "low", "reason": "Reduzido."}]
        self.assertIn("<h2>Complexidade: Baixo</h2>", self.render(spec))

    def test_complexity_summary_ignores_not_estimated(self):
        spec = load_sample()
        spec["complexity"]["preview"][1]["level"] = "not_estimated"
        self.assertIn("<h2>Complexidade: Baixo</h2>", self.render(spec))
        for item in spec["complexity"]["preview"]:
            item["level"] = "not_estimated"
        self.assertIn("<h2>Complexidade: Não estimado</h2>", self.render(spec))

    def test_insight_is_highlighted_with_an_icon(self):
        page = self.render()
        match = re.search(r'<p class="insight"><svg[^>]*aria-hidden="true"[^>]*>.*?</svg> ?(?:<span>)?O reenvio', page)
        self.assertIsNotNone(match)

    def test_a_point_gets_an_icon_and_the_attention_style(self):
        page = self.render(with_points())
        self.assertRegex(
            page, r'<p class="attention" id="ponto-fila-de-falhas"><svg[^>]*aria-hidden="true"[^>]*>.*?</svg> se a fila de falhas tem limite'
        )

    def test_inference_at_the_start_of_a_paragraph_becomes_a_tag(self):
        page = self.render()
        self.assertIn('<p><span class="tag">Inferência</span>: o reprocessamento manual', page)
        spec = load_sample()
        spec["chapters"][0]["body"] = "O texto tem uma Inferência no meio e Ponto para verificar: no meio."
        spec["chapters"][1]["body"] = "Sem marcas."
        del spec["chapters"][0]["quiz"][1]["inference"]
        self.assertEqual(explain_render.validate_spec(spec), [])
        page = self.render(spec)
        self.assertNotIn('class="tag"', page)
        self.assertNotIn('class="attention"', page)

    def test_icons_are_few_inline_decorative_and_offline(self):
        page = self.render(fully_populated())
        svgs = re.findall(r"<svg.*?</svg>", page)
        self.assertGreater(len(svgs), 0)
        self.assertLessEqual(len(set(svgs)), 6)
        for svg in svgs:
            self.assertIn('aria-hidden="true"', svg)
            self.assertNotIn("http", svg)
            self.assertNotIn("<use", svg)
        for name, attrs, _ in collect_tags(page):
            if name == "svg":
                self.assertNotIn("href", attrs)
        self.assertNotIn("<img", page)

    def test_answers_have_a_correct_and_a_wrong_icon_beside_the_text(self):
        page = self.render()
        verdicts = re.findall(r'<p class="verdict"[^>]*>(.*?)</p>', page)
        self.assertEqual(len(verdicts), 4)
        for verdict in verdicts:
            self.assertEqual(verdict.count("<svg"), 2)
            self.assertIn('class="verdict-text"', verdict)

    def test_dark_light_and_print_themes_define_every_tone(self):
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        for tone in ("low-bg", "low-fg", "mid-bg", "mid-fg", "high-bg", "high-fg", "info-bg", "attn-bg", "attn-border"):
            self.assertGreaterEqual(css.count("--" + tone + ":"), 4, tone)

    def test_print_opens_every_details(self):
        page = self.render()
        self.assertIn("beforeprint", page)
        self.assertIn("querySelectorAll('details')", page)

    def test_chapter_without_evidence_has_no_empty_list(self):
        spec = load_sample()
        spec["chapters"][0]["evidence"] = []
        self.assertNotIn("<ul></ul>", self.render(spec))

    def test_all_questions_are_grouped_in_the_questions_block_before_the_chapters(self):
        page = self.render()
        spec = load_sample()
        block = page[page.index('id="perguntas"'):page.index('id="complexidade"')]
        first_chapter = page.index('id="ch-intervalo-crescente"')
        for chapter in spec["chapters"]:
            for question in chapter["quiz"]:
                self.assertIn(question["question"], block)
                self.assertEqual(page.count(question["question"]), 1)
                self.assertLess(page.index(question["question"]), first_chapter)

    def test_chapters_carry_no_questions(self):
        page = self.render()
        chapters = page[page.index('id="ch-intervalo-crescente"'):page.index('id="perguntas-finais"')]
        for marker in ('class="question"', "<input", "Tentar novamente", "<h3>Perguntas</h3>"):
            self.assertNotIn(marker, chapters)

    def test_every_question_counts_toward_the_score(self):
        page = self.render()
        self.assertEqual(page.count('class="question"'), 4)
        self.assertNotIn("data-counted", re.sub(r"(?s)<script>.*?</script>", "", page))
        self.assertIn("0 de 3 corretas", page)
        self.assertIn("Respondidas: 0 de 3", page)

    def test_no_pretest_block_or_text_exists(self):
        page = self.render()
        self.assertNotIn('id="pre-teste"', page)
        self.assertNotIn("Pré-teste", page)
        self.assertNotIn("pretest", page.lower())

    def test_result_lives_inside_the_questions_block_with_the_ids_the_script_uses(self):
        page = self.render()
        block = page[page.index('id="perguntas"'):page.index('class="insight"')]
        for element_id in ("resultado", "quiz-score", "quiz-answered", "quiz-approved", "quiz-review"):
            self.assertIn('id="' + element_id + '"', block)
            self.assertIn('id="' + element_id + '"', page)
        self.assertIn("Todas as respostas certas na última tentativa.", block)
        self.assertNotIn("Aula aprovada", page)
        self.assertLess(block.index("Tentar novamente"), block.index('id="resultado"'))

    def test_the_questions_block_has_a_toc_entry_and_no_separate_result_entry(self):
        page = self.render()
        toc = page[page.index('class="toc"'):page.index('id="complexidade"')]
        self.assertIn('<a href="#perguntas">Perguntas</a>', toc)
        self.assertNotIn("#resultado", toc)
        self.assertLess(toc.index("#perguntas"), toc.index("#complexidade"))

    def test_chapter_title_renders_inline_code_and_stays_escaped_elsewhere(self):
        spec = load_sample()
        spec["chapters"][0]["title"] = "Uso de `x` <b>"
        page = self.render(spec)
        self.assertIn("<h2>Uso de <code>x</code> &lt;b&gt;</h2>", page)
        self.assertIn('<a href="#ch-intervalo-crescente">Uso de <code>x</code> &lt;b&gt;</a>', page)
        self.assertIn("Revisar o capítulo: Uso de <code>x</code> &lt;b&gt;", page)
        self.assertNotIn("<b>", page)
        self.assertNotIn("`x`", page)

    def test_chapter_title_link_shows_text_without_nested_anchor(self):
        spec = load_sample()
        spec["chapters"][0]["title"] = "Uso [x](https://a.example) fim"
        page = self.render(spec)
        self.assertNotIn("a.example", page)
        self.assertIn('<a href="#ch-intervalo-crescente">Uso x fim</a>', page)
        self.assertIn("<h2>Uso x fim</h2>", page)
        self.assertIn("Revisar o capítulo: Uso x fim</a>", page)
        self.assertIsNone(re.search(r"<a [^>]*>(?:(?!</a>).)*<a ", page))

    def test_chapter_title_keeps_title_tag_and_anchor_as_plain_text(self):
        spec = load_sample()
        spec["title"] = "Título `y`"
        spec["chapters"][0]["title"] = "</h2><script>x</script>"
        page = self.render(spec)
        self.assertIn("<title>Título `y`</title>", page)
        self.assertNotIn("<script>x", page)
        self.assertIn('id="ch-intervalo-crescente"', page)

    def test_wrong_answer_links_to_the_chapter_of_the_question(self):
        page = self.render()
        block = page[page.index('id="perguntas"'):page.index('id="complexidade"')]
        self.assertEqual(block.count('<a href="#ch-intervalo-crescente">Revisar o capítulo: Intervalo crescente</a>'), 3)
        self.assertEqual(block.count('<a href="#ch-fila-de-falhas">Revisar o capítulo: Fila de falhas</a>'), 2)

    def test_result_section_offers_each_chapter_for_review(self):
        page = self.render()
        result = page[page.index('id="resultado"'):page.index('class="insight"')]
        self.assertIn('data-review-chapter="intervalo-crescente"', result)
        self.assertIn('<a href="#ch-fila-de-falhas">Revisar o capítulo: Fila de falhas</a>', result)
        self.assertNotIn("bloque", result.lower())
        self.assertNotIn("!", result)

    def test_seeded_shuffle_keeps_the_correct_option(self):
        spec = load_sample()
        expected = {
            option["text"]: option["correct"]
            for chapter in spec["chapters"]
            for question in chapter["quiz"] + chapter["final_quiz"]
            for option in question["options"]
        }
        rendered = re.findall(r'data-correct="(true|false)"[^>]*>\s*<span>(.*?)</span>', self.render(seed=1))
        self.assertEqual(len(rendered), 13)
        self.assertEqual({text: flag == "true" for flag, text in rendered}, expected)

    def test_shuffle_follows_the_seed_and_leaves_the_spec_untouched(self):
        spec = load_sample()
        self.assertEqual(self.render(spec, seed=1), self.render(spec, seed=1))
        self.assertEqual(spec, load_sample())
        first_option_re = re.compile(r'<span>([^<]*)</span>')
        orders = {tuple(first_option_re.findall(self.render(spec, seed=seed))) for seed in range(10)}
        self.assertGreater(len(orders), 1)
        self.assertIsInstance(explain_render.render_html(spec), str)

    def test_explanations_are_in_the_page_but_hidden_until_answered(self):
        spec = load_sample()
        page = self.render(spec)
        for option in spec["chapters"][0]["quiz"][0]["options"]:
            self.assertRegex(page, r"<div class=\"explanation\" hidden><p>" + re.escape(option["explanation"]) + "</p></div>")

    def test_text_only_view_has_no_quiz(self):
        spec = load_sample()
        spec["view"]["formats"] = ["text"]
        page = self.render(spec)
        markup = re.sub(r"(?s)<script>.*?</script>", "", page)
        self.assertNotIn("data-correct", markup)
        self.assertNotIn("data-counted", markup)
        self.assertNotIn("<input", markup)
        self.assertNotIn('id="resultado"', page)
        self.assertNotIn('id="perguntas"', page)
        self.assertNotIn('href="#perguntas"', page)
        self.assertNotIn(spec["chapters"][0]["quiz"][0]["question"], page)
        self.assertNotRegex(page, r'<details[^>]* id="ch-')
        self.assertIn('id="ch-intervalo-crescente"', page)

    def test_quiz_only_view_collapses_chapters_and_keeps_anchors(self):
        spec = load_sample()
        spec["view"]["formats"] = ["quiz"]
        page = self.render(spec)
        self.assertEqual(len(re.findall(r'<details[^>]* id="ch-[a-z0-9-]+"', page)), 2)
        self.assertNotRegex(page, r'<details[^>]* id="ch-[^>]* open')
        self.assertIn('id="resultado"', page)
        self.assertIn("0 de 3 corretas", page)
        tags = collect_tags(page)
        for name, attrs, ancestors in tags:
            if name == "input":
                self.assertEqual(len([a for a in ancestors if a in ("details", "section")]), 1)

    def test_full_view_does_not_collapse_chapters(self):
        self.assertNotRegex(self.render(), r'<details[^>]* id="ch-')

    def test_links_open_collapsed_chapters(self):
        spec = load_sample()
        spec["view"]["formats"] = ["quiz"]
        self.assertIn("hashchange", self.render(spec))

    def test_complexity_change_shows_preview_final_and_reason(self):
        spec = with_final_complexity(load_sample())
        page = self.render(spec)
        section = page[page.index('id="complexidade"'):page.index('id="ch-intervalo-crescente"')]
        self.assertIn("Arquivos alterados", section)
        self.assertIn("A mudança se concentra no serviço de reenvio", section)
        self.assertIn("Motivo da mudança", section)
        self.assertRegex(
            section,
            r'<tr><td>Risco de regressão</td><td><span class="level level-medium">Médio</span></td>'
            r'<td><span class="level level-high">Alto</span></td><td>A migração altera registros em uso\.</td></tr>',
        )

    def test_final_entry_with_unchanged_level_shows_the_corrected_reason(self):
        spec = load_sample()
        first = spec["complexity"]["preview"][0]
        spec["complexity"]["final"] = [{"indicator": first["indicator"], "level": first["level"], "reason": "Motivo corrigido."}]
        page = self.render(spec)
        self.assertIn("Motivo corrigido.", page)
        self.assertRegex(
            page,
            r"<tr><td>" + re.escape(first["indicator"]) + r'</td><td><span class="level level-(\w+)">[^<]*</span></td>'
            r'<td><span class="level level-\1">[^<]*</span></td><td>Motivo corrigido\.</td></tr>',
        )

    def test_final_complexity_is_omitted_when_empty(self):
        self.assertNotIn("Motivo da mudança", self.render())

    def test_final_complexity_for_an_indicator_without_preview(self):
        spec = load_sample()
        spec["complexity"]["final"] = [{"indicator": "Domínio", "level": "low", "reason": "Sem regras novas."}]
        self.assertIn(
            '<tr><td>Domínio</td><td>Sem prévia</td><td><span class="level level-low">Baixo</span></td><td>Sem regras novas.</td></tr>',
            self.render(spec),
        )

    def test_closing_uses_a_portuguese_label(self):
        page = self.render()
        section = page[page.index('id="fechamento"'):page.index('id="proveniencia"')]
        self.assertIn("Checklist de avaliação local", section)
        self.assertNotIn("local_checklist", page)
        self.assertIn("Rodar a suíte de testes", section)

    def test_every_closing_kind_has_a_label(self):
        for kind in set(explain_render.CLOSING_BY_TARGET.values()):
            spec = load_sample()
            spec["closing"]["kind"] = kind
            self.assertNotIn(kind, self.render(spec))

    def test_provenance_lists_sources(self):
        spec = load_sample()
        spec["provenance"]["sources_missing"] = ["docs/ausente.md"]
        section = self.render(spec).split('id="proveniencia"')[1]
        self.assertIn("services/resend.py", section)
        self.assertIn("docs/ausente.md", section)
        self.assertIn("Fontes lidas", section)
        self.assertIn("Fontes ausentes", section)

    def test_not_independent_shows_a_warning(self):
        spec = load_sample()
        warning = "independência não foi garantida"
        self.assertNotIn(warning, self.render(spec))
        spec["provenance"]["independent"] = False
        self.assertIn(warning, self.render(spec).split('id="proveniencia"')[1])

    def test_open_checks_appear_as_a_warning_in_provenance_with_a_notice_at_the_top(self):
        spec = load_sample()
        spec["provenance"]["open_checks"] = ["Capítulo Fila: `worker.py` não confirma a **contagem**."]
        page = self.render(spec)
        header, section = page.split('id="proveniencia"')
        self.assertIn('<div class="warning"><p>Verificações em aberto</p><ul>', section)
        self.assertIn("<code>worker.py</code>", section)
        self.assertIn("<strong>contagem</strong>", section)
        self.assertIn('<p class="warning">', header.split("</header>")[0])
        self.assertIn('href="#proveniencia">', header.split("</header>")[0])

    def test_no_open_checks_shows_no_warning(self):
        spec = load_sample()
        spec["provenance"].pop("open_checks", None)
        self.assertNotIn("Verificações em aberto", self.render(spec))
        self.assertNotIn("verificações em aberto", self.render(spec))
        spec["provenance"]["open_checks"] = []
        self.assertNotIn("Verificações em aberto", self.render(spec))
        self.assertNotIn("verificações em aberto", self.render(spec))

    def test_open_checks_are_escaped(self):
        spec = load_sample()
        spec["provenance"]["open_checks"] = ['<script>x</script> "><img src=x onerror=y> [c](javascript:y)']
        page = self.render(spec)
        self.assertNotIn("<script>x", page)
        self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=self.clean_svgs(load_sample()), allowed_iframes=1)

    def test_page_has_csp_and_no_external_reference_in_its_markup(self):
        page = self.render(fully_populated())
        self.assertIn(
            """<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline' https://cdn.jsdelivr.net/npm/mermaid@12.2.0/ https://cdn.jsdelivr.net/npm/@mermaid-js/layout-elk@1.0.1/ https://cdn.jsdelivr.net/npm/bpmn-js@18.31.0/dist/bpmn-viewer.production.min.js; img-src data:">""",
            page,
        )
        self.assertLess(page.index("Content-Security-Policy"), page.index("<style>"))
        for name, attrs, _ in collect_tags(page):
            self.assertNotIn("src", attrs, name)
            if attrs.get("target") == "_blank":
                self.assertRegex(attrs["href"], r"^https?://")
                self.assertEqual(attrs.get("rel"), "noopener noreferrer")
            elif "href" in attrs:
                self.assertTrue(attrs["href"].startswith("#"), attrs["href"])
        self.assertNotIn("url(", page)
        self.assertNotIn("@import", page)

    def test_table_cells_do_not_break_words(self):
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        rule = re.search(r"(?m)^th, td \{([^}]*)\}", css)
        self.assertIsNotNone(rule)
        self.assertIn("overflow-wrap: normal", rule.group(1))

    def test_fixed_texts_call_it_documento_and_never_aula(self):
        spec = fully_populated()
        page = self.render(spec)
        visible = re.sub(r"(?s)<(script|style)>.*?</\1>", "", page)
        self.assertNotRegex(visible, r"(?i)\baulas?\b")
        self.assertIn("A independência não foi garantida neste documento.", page)
        self.assertIn("Este documento tem verificações em aberto", page)

    def test_page_defines_dark_theme_and_print_behaviour(self):
        page = self.render()
        for fragment in (
            "@media (prefers-color-scheme: dark)",
            ':root:not([data-theme="light"])',
            ':root[data-theme="dark"]',
            "@media print",
            "beforeprint",
        ):
            self.assertIn(fragment, page)


class TestRenderConfluence(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None, seed=1):
        return explain_render.render_confluence(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def visible_part(self, fragment):
        return re.sub(r"(?s)<details>.*?</details>", "", fragment)

    def test_fragment_has_no_document_or_script_tags(self):
        fragment = self.render(fully_populated())
        for forbidden in ("<html", "<head", "<body", "<script", "<style", "onclick", "<ac:", "<!doctype", "<section", "<button"):
            self.assertNotIn(forbidden, fragment.lower())

    def test_answers_are_inside_expand(self):
        spec = load_sample()
        fragment = self.render(spec)
        self.assertEqual(fragment.count("<details><summary>Resposta</summary>"), 4)
        visible = self.visible_part(fragment)
        for chapter in spec["chapters"]:
            for question in chapter["quiz"] + chapter["final_quiz"]:
                self.assertIn(question["question"], visible)
                for option in question["options"]:
                    self.assertIn(option["text"], visible)
                    self.assertNotIn(option["explanation"], visible)
                    self.assertIn(option["explanation"], fragment)
        self.assertNotIn("Resposta correta", visible)
        self.assertIn(
            "Resposta correta: Ela é movida para a fila de falhas e marcada para análise manual",
            fragment,
        )

    def test_questions_are_grouped_before_the_chapters_and_numbered_across_them(self):
        fragment = self.render()
        spec = load_sample()
        first_chapter = fragment.index("<h2>Intervalo crescente</h2>")
        self.assertLess(fragment.index("<h2>Perguntas</h2>"), first_chapter)
        for chapter in spec["chapters"]:
            for question in chapter["quiz"]:
                self.assertEqual(fragment.count(question["question"]), 1)
                self.assertLess(fragment.index(question["question"]), first_chapter)
        self.assertEqual(fragment.count("<h3>Perguntas</h3>"), 0)
        self.assertEqual([int(n) for n in re.findall(r'<ol start="(\d+)">', fragment)], [1, 2, 3, 1])
        self.assertIn("Revisar o capítulo: Fila de falhas", fragment)

    def test_order_follows_the_page(self):
        spec = fully_populated()
        fragment = self.render(spec)
        order = [
            fragment.index("<p>" + spec["one_line"] + "</p>"),
            fragment.index("<h2>Perguntas</h2>"),
            fragment.index(spec["analysis"]["insight"]),
            fragment.index("<p>Fonte:"),
            fragment.index("<summary>Complexidade: Alto</summary>"),
            fragment.index("<h2>Intervalo crescente</h2>"),
            fragment.index("<h2>Fechamento</h2>"),
            fragment.index("<h2>Proveniência</h2>"),
        ]
        self.assertEqual(order, sorted(order))
        self.assertLess(fragment.index("panel-warning"), order[0])

    def test_no_pretest_text(self):
        fragment = self.render()
        self.assertNotIn("Pré-teste", fragment)

    def test_complexity_is_a_details_with_the_highest_level(self):
        fragment = self.render()
        self.assertIn("<details><summary>Complexidade: Médio</summary><h3>Estimativa prévia</h3><table>", fragment)
        self.assertNotIn("<h2>Complexidade</h2>", fragment)
        self.assertIn("<td>Médio</td>", fragment)
        self.assertNotIn("class=", self.render().split("<summary>Complexidade")[1].split("</details>")[0])

    def test_plain_is_a_paragraph_with_a_bold_label_and_there_are_no_icons_or_marks(self):
        fragment = self.render(with_plain(load_sample()))
        self.assertIn("<p><strong>Em termos de negócio:</strong> Quando um serviço externo", fragment)
        self.assertIn("<p><strong>Em termos de negócio:</strong> Sem a fila de falhas", fragment)
        self.assertLess(fragment.index("Em termos de negócio"), fragment.index("Cada falha"))
        for forbidden in ("<svg", 'class="', "Tipo:"):
            self.assertNotIn(forbidden, fragment)
        self.assertNotIn("Em termos de negócio", self.render().split("<h2>Fila de falhas</h2>")[1])

    def test_plain_is_escaped(self):
        spec = load_sample()
        spec["chapters"][0]["plain"] = "Evita <script>x</script> [c](javascript:y)."
        fragment = self.render(spec)
        self.assertNotIn("<script", fragment)
        self.assertNoInjectedMarkup(fragment, allowed_scripts=0)

    def test_fixed_texts_say_documento(self):
        fragment = self.render(fully_populated())
        self.assertNotRegex(fragment, r"(?i)\baulas?\b")
        self.assertIn("versão simplificada do documento", fragment)

    def test_chapter_title_renders_inline_code(self):
        spec = load_sample()
        spec["chapters"][0]["title"] = "Uso de `x` <b>"
        fragment = self.render(spec)
        self.assertIn("<h2>Uso de <code>x</code> &lt;b&gt;</h2>", fragment)
        self.assertNotIn("<b>", fragment)

    def test_chapter_title_link_shows_text_without_nested_anchor(self):
        spec = load_sample()
        spec["chapters"][0]["title"] = "Uso [x](https://a.example) fim"
        fragment = self.render(spec)
        self.assertIn("<h2>Uso x fim</h2>", fragment)
        self.assertNotIn("a.example", fragment)

    def test_closing_is_a_task_list(self):
        fragment = self.render()
        self.assertIn(
            '<ul data-type="task-list"><li data-type="task-item"><input type="checkbox"> '
            "Rodar a suíte de testes do serviço de reenvio.</li>",
            fragment,
        )
        self.assertEqual(fragment.count('data-type="task-item"'), 3)
        self.assertIn("Checklist de avaliação local", fragment)

    def test_simplification_notice_is_present(self):
        fragment = self.render()
        self.assertTrue(fragment.startswith('<div data-type="panel-note"><p>'), fragment[:80])
        notice = fragment[:fragment.index("</div>")]
        self.assertIn("versão simplificada", notice)
        self.assertIn("sem pontuação nem interatividade", notice)
        self.assertNotIn("Resultado:", fragment)

    def test_structure_follows_the_nesting_rules(self):
        for name, attrs, ancestors in collect_tags(self.render(fully_populated())):
            if name == "details":
                self.assertNotIn("li", ancestors)
                self.assertNotIn("details", ancestors)
                self.assertNotIn("div", ancestors)
            if name == "table":
                self.assertNotIn("div", ancestors)
                self.assertNotIn("li", ancestors)
            if name == "input":
                self.assertEqual(ancestors[-1], "li")

    def test_table_in_explanation_stays_outside_list_items(self):
        spec = load_sample()
        spec["chapters"][0]["quiz"][0]["options"][0]["explanation"] = "| A |\n|---|\n| 1 |"
        for name, _, ancestors in collect_tags(self.render(spec)):
            if name == "table":
                self.assertNotIn("li", ancestors)

    def test_no_empty_lists(self):
        spec = load_sample()
        spec["chapters"][0]["evidence"] = []
        fragment = self.render(spec)
        self.assertNotIn("<ul></ul>", fragment)
        self.assertEqual(spec["provenance"]["sources_missing"], [])

    def test_complexity_and_provenance_are_rendered(self):
        fragment = self.render(fully_populated())
        self.assertIn("<tr><td>Risco de regressão</td><td>Médio</td><td>Alto</td>", fragment)
        self.assertIn("docs/ausente.md", fragment)
        self.assertIn("services/resend.py", fragment)
        self.assertIn('<div data-type="panel-warning"><p>', fragment)
        self.assertIn("independência não foi garantida", fragment)
        self.assertNotIn("panel-warning", self.render())

    def test_open_checks_appear_in_warning_panels(self):
        spec = load_sample()
        spec["provenance"]["open_checks"] = ["Capítulo Fila: `worker.py` não confirma a **contagem**."]
        fragment = self.render(spec)
        top, section = fragment.split("<h2>Proveniência</h2>")
        self.assertIn('<div data-type="panel-warning"><p>Verificações em aberto</p><ul>', section)
        self.assertIn("<code>worker.py</code>", section)
        self.assertIn("<strong>contagem</strong>", section)
        self.assertLess(top.index("panel-warning"), top.index("<summary>Complexidade"))

    def test_no_open_checks_adds_no_panel(self):
        spec = load_sample()
        for value in (None, []):
            if value is None:
                spec["provenance"].pop("open_checks", None)
            else:
                spec["provenance"]["open_checks"] = value
            fragment = self.render(spec)
            self.assertNotIn("panel-warning", fragment)
            self.assertNotIn("Verificações em aberto", fragment)

    def test_open_checks_are_escaped(self):
        spec = load_sample()
        spec["provenance"]["open_checks"] = ['<script>x</script> "><img src=x onerror=y> [c](javascript:y)']
        fragment = self.render(spec)
        self.assertNotIn("<script", fragment)
        self.assertNoInjectedMarkup(fragment, allowed_scripts=0)

    def test_insight_and_source_are_rendered(self):
        spec = load_sample()
        fragment = self.render(spec)
        self.assertIn(spec["analysis"]["insight"], fragment)
        self.assertIn(spec["one_line"], fragment)
        self.assertIn(spec["target"]["source"], fragment)
        self.assertNotIn(spec["analysis"]["problem"], fragment)

    def test_text_only_view_has_no_questions(self):
        spec = load_sample()
        spec["view"]["formats"] = ["text"]
        fragment = self.render(spec)
        self.assertNotIn("Resposta", fragment)
        self.assertNotIn("<h2>Perguntas</h2>", fragment)
        self.assertNotIn(spec["chapters"][0]["quiz"][0]["question"], fragment)

    def test_quiz_only_view_collapses_chapter_bodies(self):
        spec = load_sample()
        spec["view"]["formats"] = ["quiz"]
        fragment = self.render(spec)
        self.assertIn("<details><summary>Intervalo crescente</summary>", fragment)
        self.assertIn(spec["chapters"][0]["quiz"][0]["question"], self.visible_part(fragment))
        self.assertNotIn("services/resend.py: função next_attempt_at", self.visible_part(fragment))

    def test_untrusted_fields_are_escaped(self):
        for payload, spec in hostile_specs():
            self.assertEqual(explain_render.validate_spec(spec), [], payload)
            fragment = self.render(spec)
            self.assertNotIn("<script", fragment)
            self.assertNoInjectedMarkup(fragment, allowed_scripts=0)

    def test_seeded_shuffle_keeps_the_correct_answer(self):
        spec = load_sample()
        self.assertEqual(self.render(spec, seed=1), self.render(spec, seed=1))
        self.assertEqual(spec, load_sample())
        for seed in range(5):
            self.assertIn("Resposta correta: Evitar sobrecarregar", self.render(spec, seed=seed))


class TestValidateFigures(unittest.TestCase):
    def assertHasError(self, spec, prefix):
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any(e.startswith(prefix) for e in errors), f"nenhum erro começa com {prefix!r}: {errors}")

    def sequence(self, spec):
        return spec["chapters"][0]["figures"][0]

    def flow(self, spec):
        return spec["chapters"][1]["figures"][0]

    def test_sample_has_one_figure_of_each_type_and_declares_diagram(self):
        spec = load_sample()
        self.assertIn("diagram", spec["view"]["formats"])
        self.assertEqual(self.sequence(spec)["type"], "sequence")
        self.assertEqual(self.flow(spec)["type"], "flow")
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_type_title_and_caption(self):
        for bad in ("pie", "", None, 3):
            spec = load_sample()
            self.sequence(spec)["type"] = bad
            self.assertHasError(spec, "chapters[0].figures[0].type")
        for bad in ("", "  ", None, 3):
            spec = load_sample()
            self.sequence(spec)["title"] = bad
            self.assertHasError(spec, "chapters[0].figures[0].title")
        spec = load_sample()
        self.sequence(spec)["caption"] = ""
        self.assertEqual(explain_render.validate_spec(spec), [])
        for bad in (None, 3):
            spec = load_sample()
            self.sequence(spec)["caption"] = bad
            self.assertHasError(spec, "chapters[0].figures[0].caption")
        spec = load_sample()
        spec["chapters"][0]["figures"] = ["x"]
        self.assertHasError(spec, "chapters[0].figures[0]")

    def test_tone_must_be_one_of_the_four(self):
        for bad in ("danger", "", None, 1):
            spec = load_sample()
            self.sequence(spec)["steps"][0]["tone"] = bad
            self.assertHasError(spec, "chapters[0].figures[0].steps[0].tone")
            spec = load_sample()
            self.flow(spec)["steps"][0]["tone"] = bad
            self.assertHasError(spec, "chapters[1].figures[0].steps[0].tone")
            spec = load_sample()
            self.flow(spec)["steps"][1]["branch"]["tone"] = bad
            self.assertHasError(spec, "chapters[1].figures[0].steps[1].branch.tone")
        for good in ("normal", "ok", "warn", "fail"):
            spec = load_sample()
            self.sequence(spec)["steps"][0]["tone"] = good
            self.assertEqual(explain_render.validate_spec(spec), [])

    def test_sequence_participants(self):
        for bad in (["A"], ["A", "B", "C", "D", "E", "F", "G"], "AB", None):
            spec = load_sample()
            self.sequence(spec)["participants"] = bad
            self.assertHasError(spec, "chapters[0].figures[0].participants")
        spec = load_sample()
        figure = self.sequence(spec)
        figure["participants"] = ["A", "A", "B"]
        for step in figure["steps"]:
            step["from"], step["to"] = "A", "B"
        self.assertHasError(spec, "chapters[0].figures[0].participants")
        for bad in ("", " ", 4):
            spec = load_sample()
            self.sequence(spec)["participants"][1] = bad
            self.assertHasError(spec, "chapters[0].figures[0].participants[1]")

    def test_sequence_accepts_two_and_six_participants(self):
        for count in (2, 6):
            spec = load_sample()
            figure = self.sequence(spec)
            figure["participants"] = ["P" + str(i) for i in range(count)]
            figure["steps"] = [
                {"from": "P0", "to": "P" + str(count - 1), "label": "Vai", "tone": "normal"},
                {"from": "P" + str(count - 1), "to": "P0", "label": "Volta", "tone": "normal"},
            ]
            self.assertEqual(explain_render.validate_spec(spec), [], count)

    def test_sequence_steps(self):
        for steps in ([], [{"from": "Fila", "to": "Destino", "label": "x", "tone": "normal"}], "x", None):
            spec = load_sample()
            self.sequence(spec)["steps"] = steps
            self.assertHasError(spec, "chapters[0].figures[0].steps")
        spec = load_sample()
        self.sequence(spec)["steps"] = [self.sequence(spec)["steps"][0]] * 15
        self.assertHasError(spec, "chapters[0].figures[0].steps")
        spec = load_sample()
        self.sequence(spec)["steps"] = [self.sequence(spec)["steps"][0]] * 14
        self.assertEqual(explain_render.validate_spec(spec), [])
        for key in ("from", "to"):
            for bad in ("Desconhecido", "", None, 2):
                spec = load_sample()
                self.sequence(spec)["steps"][0][key] = bad
                self.assertHasError(spec, "chapters[0].figures[0].steps[0]." + key)
        for bad in ("", "  ", None, 2):
            spec = load_sample()
            self.sequence(spec)["steps"][0]["label"] = bad
            self.assertHasError(spec, "chapters[0].figures[0].steps[0].label")
        spec = load_sample()
        self.sequence(spec)["steps"][0] = "x"
        self.assertHasError(spec, "chapters[0].figures[0].steps[0]")

    def test_sequence_allows_from_equal_to(self):
        spec = load_sample()
        step = self.sequence(spec)["steps"][0]
        step["to"] = step["from"]
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_flow_steps_and_branch(self):
        for steps in ([], [{"text": "x", "tone": "normal", "branch": None}], "x", None):
            spec = load_sample()
            self.flow(spec)["steps"] = steps
            self.assertHasError(spec, "chapters[1].figures[0].steps")
        spec = load_sample()
        self.flow(spec)["steps"] = [self.flow(spec)["steps"][0]] * 15
        self.assertHasError(spec, "chapters[1].figures[0].steps")
        for bad in ("", " ", None, 3):
            spec = load_sample()
            self.flow(spec)["steps"][0]["text"] = bad
            self.assertHasError(spec, "chapters[1].figures[0].steps[0].text")
        for key in ("when", "text"):
            for bad in ("", " ", None, 3):
                spec = load_sample()
                self.flow(spec)["steps"][1]["branch"][key] = bad
                self.assertHasError(spec, "chapters[1].figures[0].steps[1].branch." + key)
        for bad in ("x", [], 3):
            spec = load_sample()
            self.flow(spec)["steps"][1]["branch"] = bad
            self.assertHasError(spec, "chapters[1].figures[0].steps[1].branch")
        spec = load_sample()
        self.flow(spec)["steps"][1]["branch"] = None
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_flow_step_with_a_branch_is_a_short_question(self):
        spec = load_sample()
        self.flow(spec)["steps"][1]["text"] = "A contagem é comparada ao limite"
        self.assertHasError(spec, "chapters[1].figures[0].steps[1].text")
        spec = load_sample()
        self.flow(spec)["steps"][1]["text"] = "x" * 90 + "?"
        self.assertHasError(spec, "chapters[1].figures[0].steps[1].text")
        for good in ("x" * 89 + "?", "Atingiu o limite?  "):
            spec = load_sample()
            self.flow(spec)["steps"][1]["text"] = good
            self.assertEqual(explain_render.validate_spec(spec), [], good)

    def test_flow_step_without_a_branch_is_not_a_question(self):
        spec = load_sample()
        self.flow(spec)["steps"][0]["text"] = "x" * 200
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_exit_labels_are_optional_short_texts(self):
        for good in ("reenvia", "x" * 20):
            spec = load_sample()
            self.flow(spec)["steps"][1]["next_label"] = good
            self.flow(spec)["steps"][1]["branch"]["label"] = good
            self.assertEqual(explain_render.validate_spec(spec), [], good)
        for bad in ("x" * 21, "", " ", None, 3):
            spec = load_sample()
            self.flow(spec)["steps"][1]["next_label"] = bad
            self.assertHasError(spec, "chapters[1].figures[0].steps[1].next_label")
            spec = load_sample()
            self.flow(spec)["steps"][1]["branch"]["label"] = bad
            self.assertHasError(spec, "chapters[1].figures[0].steps[1].branch.label")

    def test_figure_text_made_only_of_backticks_is_rejected(self):
        for bad in ("``", "`", "` `", "  ``  "):
            setters = (
                (lambda s: self.flow(s)["steps"][0].update(text=bad), "chapters[1].figures[0].steps[0].text"),
                (lambda s: self.flow(s)["steps"][1]["branch"].update(text=bad), "chapters[1].figures[0].steps[1].branch.text"),
                (lambda s: self.flow(s)["steps"][1].update(next_label=bad), "chapters[1].figures[0].steps[1].next_label"),
                (lambda s: self.flow(s)["steps"][1]["branch"].update(label=bad), "chapters[1].figures[0].steps[1].branch.label"),
                (lambda s: self.sequence(s)["steps"][0].update(label=bad), "chapters[0].figures[0].steps[0].label"),
                (lambda s: self.sequence(s)["participants"].__setitem__(1, bad), "chapters[0].figures[0].participants[1]"),
            )
            for setter, prefix in setters:
                spec = load_sample()
                setter(spec)
                self.assertHasError(spec, prefix)

    def test_figure_text_with_code_in_backticks_is_accepted(self):
        spec = load_sample()
        self.flow(spec)["steps"][0]["text"] = "Chama `reenviar`"
        self.sequence(spec)["steps"][0]["label"] = "`enviar`"
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_the_word_aula_is_rejected_in_the_exit_labels(self):
        spec = load_sample()
        self.flow(spec)["steps"][1]["next_label"] = "esta aula"
        self.assertHasError(spec, "chapters[1].figures[0].steps[1].next_label")
        spec = load_sample()
        self.flow(spec)["steps"][1]["branch"]["label"] = "esta aula"
        self.assertHasError(spec, "chapters[1].figures[0].steps[1].branch.label")

    def test_diagram_format_requires_a_figure_and_no_diagram_forbids_them(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["figures"] = []
        self.assertHasError(spec, "chapters")
        spec = load_sample()
        spec["chapters"][1]["figures"] = []
        self.assertEqual(explain_render.validate_spec(spec), [])
        spec = load_sample()
        spec["view"]["formats"].remove("diagram")
        self.assertHasError(spec, "chapters[0].figures")
        for chapter in spec["chapters"]:
            chapter["figures"] = []
        self.assertEqual(explain_render.validate_spec(spec), [])
        spec = load_sample()
        spec["view"]["formats"].remove("diagram")
        for chapter in spec["chapters"]:
            del chapter["figures"]
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_malformed_figures_give_a_validation_error_with_references(self):
        for bad in (3, True, "x", {"a": 1}):
            spec = load_sample()
            self.assertTrue(spec["references"])
            spec["chapters"][0]["figures"] = bad
            errors = explain_render.validate_spec(spec)
            self.assertIn("chapters[0].figures: deve ser uma lista", errors, bad)

    def test_diagram_is_a_known_format(self):
        self.assertIn("diagram", explain_render.FORMATS)

    def test_the_word_aula_is_rejected_in_every_figure_text(self):
        setters = (
            (lambda s: self.sequence(s).update(title="Sobre esta aula"), "chapters[0].figures[0].title"),
            (lambda s: self.sequence(s).update(caption="Veja nesta  aula"), "chapters[0].figures[0].caption"),
            (lambda s: self.sequence(s)["steps"][0].update(label="Nessa aula"), "chapters[0].figures[0].steps[0].label"),
            (lambda s: self.flow(s)["steps"][0].update(text="Desta aula"), "chapters[1].figures[0].steps[0].text"),
            (lambda s: self.flow(s)["steps"][1]["branch"].update(when="esta aula"), "chapters[1].figures[0].steps[1].branch.when"),
            (lambda s: self.flow(s)["steps"][1]["branch"].update(text="essa aula"), "chapters[1].figures[0].steps[1].branch.text"),
        )
        for setter, prefix in setters:
            spec = load_sample()
            setter(spec)
            self.assertHasError(spec, prefix)

    def test_aula_in_a_participant_name_is_rejected_too(self):
        spec = load_sample()
        figure = self.sequence(spec)
        figure["participants"][0] = "esta aula"
        for step in figure["steps"]:
            for key in ("from", "to"):
                if step[key] == "Serviço de reenvio":
                    step[key] = "esta aula"
        self.assertHasError(spec, "chapters[0].figures[0].participants[0]")


class TestRenderFigures(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None, seed=1):
        return explain_render.render_html(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def figures(self, page):
        return re.findall(r"(?s)<figure.*?</figure>", page)

    def rows(self, figure):
        return re.findall(r'(?s)<li class="seq-row[^"]*".*?</li>', figure)

    def test_each_figure_is_a_figure_with_title_diagram_and_caption(self):
        spec = without_bpmn()
        figures = self.figures(self.render(spec))
        self.assertEqual(len(figures), 2)
        for figure, source in zip(figures, (spec["chapters"][0]["figures"][0], spec["chapters"][1]["figures"][0])):
            self.assertIn('<p class="fig-title">' + source["title"], figure)
            self.assertTrue(figure.rstrip().endswith("<figcaption>" + source["caption"] + "</figcaption></figure>"))
            self.assertLess(figure.index("fig-title"), figure.index("<ol"))
            self.assertLess(figure.index("<ol"), figure.index("<figcaption>"))

    def test_empty_caption_has_no_figcaption(self):
        spec = without_bpmn()
        spec["chapters"][0]["figures"][0]["caption"] = ""
        self.assertEqual(self.render(spec).count("<figcaption>"), 1)

    def test_figures_sit_between_plain_and_body(self):
        spec = load_sample()
        page = self.render(spec)
        first = page[page.index('id="ch-intervalo-crescente"'):page.index('id="ch-fila-de-falhas"')]
        self.assertLess(first.index("Quando um serviço externo"), first.index("<figure"))
        self.assertLess(first.index("<figure"), first.index("Cada falha"))
        self.assertLess(first.index("Cada falha"), first.index("Evidências"))
        spec = with_plain(load_sample())
        page = self.render(spec)
        second = page[page.index('id="ch-fila-de-falhas"'):page.index('id="fechamento"')]
        self.assertLess(second.index("Sem a fila de falhas"), second.index("<figure"))
        self.assertLess(second.index("<figure"), second.index("Ao atingir o limite"))

    def test_chapter_without_figures_renders_none(self):
        spec = load_sample()
        spec["chapters"][1]["figures"] = []
        del spec["chapters"][0]["figures"]
        self.assertEqual(self.render(spec).count("<figure"), 0)

    def test_collapsed_chapters_keep_the_figures_inside_the_details(self):
        spec = load_sample()
        spec["view"]["formats"] = ["quiz", "diagram"]
        page = self.render(spec)
        for chapter_id in ("intervalo-crescente", "fila-de-falhas"):
            block = re.search(r'(?s)<details class="chapter" id="ch-' + chapter_id + '".*?</details>', page).group(0)
            self.assertIn("<figure", block)

    def test_sequence_has_a_header_with_participants_and_one_row_per_step(self):
        spec = load_sample()
        source = spec["chapters"][0]["figures"][0]
        figure = self.figures(self.render(spec))[0]
        head = re.search(r'(?s)<div class="seq-head".*?</div>', figure).group(0)
        for name in source["participants"]:
            self.assertIn(">" + name + "<", head)
        rows = self.rows(figure)
        self.assertEqual(len(rows), len(source["steps"]))
        for row in rows:
            self.assertEqual(row.count('class="seq-life"'), len(source["participants"]))
        self.assertIn("--cols:3", figure)

    def test_arrows_cover_from_centre_to_centre_in_both_directions(self):
        figure = self.figures(self.render())[0]
        rows = self.rows(figure)
        self.assertRegex(rows[0], r'<div class="seq-arrow seq-ltr" style="grid-column:1 / 4;--span:3">')
        self.assertRegex(rows[1], r'<div class="seq-arrow seq-rtl seq-fail" style="grid-column:1 / 4;--span:3">')
        self.assertRegex(rows[3], r'<div class="seq-arrow seq-ltr seq-ok" style="grid-column:1 / 3;--span:2">')

    def test_arrow_between_non_adjacent_columns_in_reverse_order(self):
        spec = load_sample()
        figure = spec["chapters"][0]["figures"][0]
        figure["participants"] = ["A", "B", "C", "D", "E", "F"]
        figure["steps"] = [
            {"from": "E", "to": "B", "label": "Volta quatro colunas", "tone": "normal"},
            {"from": "B", "to": "F", "label": "Vai quatro colunas", "tone": "normal"},
        ]
        self.assertEqual(explain_render.validate_spec(spec), [])
        rows = self.rows(self.figures(self.render(spec))[0])
        self.assertIn('class="seq-arrow seq-rtl" style="grid-column:2 / 6;--span:4"', rows[0])
        self.assertIn('class="seq-arrow seq-ltr" style="grid-column:2 / 7;--span:5"', rows[1])

    def test_internal_step_is_a_note_in_the_participant_column(self):
        rows = self.rows(self.figures(self.render())[0])
        self.assertIn('<div class="seq-note seq-note-right seq-warn" style="grid-column:1 / 3">', rows[2])
        self.assertNotIn("seq-arrow", rows[2])
        self.assertIn("Soma 1 à contagem", rows[2])

    def test_note_spans_two_columns_anchored_on_its_own_lifeline(self):
        spec = load_sample()
        figure = spec["chapters"][0]["figures"][0]
        figure["participants"] = ["A", "B", "C", "D", "E", "F"]
        figure["steps"] = [
            {"from": "A", "to": "A", "label": "Primeira coluna", "tone": "normal"},
            {"from": "C", "to": "C", "label": "Coluna do meio", "tone": "normal"},
            {"from": "F", "to": "F", "label": "Última coluna", "tone": "normal"},
        ]
        self.assertEqual(explain_render.validate_spec(spec), [])
        rows = self.rows(self.figures(self.render(spec))[0])
        self.assertIn('class="seq-note seq-note-right" style="grid-column:1 / 3"', rows[0])
        self.assertIn('class="seq-note seq-note-right" style="grid-column:3 / 5"', rows[1])
        self.assertIn('class="seq-note seq-note-left" style="grid-column:5 / 7"', rows[2])
        css = re.search(r"(?s)<style>(.*?)</style>", self.render(spec)).group(1)
        self.assertRegex(css, r"\.seq-note-right \{[^}]*margin-left: 25%")
        self.assertRegex(css, r"\.seq-note-left \{[^}]*margin-right: 25%")

    def test_long_unbroken_words_wrap_in_names_boxes_and_branches(self):
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        for selector in (".seq-name", ".flow-box", ".flow-branch"):
            rule = re.search(r"(?m)^" + re.escape(selector) + r" \{([^}]*)\}", css)
            self.assertIsNotNone(rule, selector)
            self.assertIn("overflow-wrap: anywhere", rule.group(1))

    def test_flow_connector_lives_in_the_box_column_and_fills_the_row(self):
        figure = self.figures(self.render())[1]
        items = re.findall(r'(?s)<li class="flow-step[^"]*">.*?</li>', figure)
        for item in items[:-1]:
            self.assertRegex(item, r'<div class="flow-col"><div class="flow-box">.*?</div><span class="flow-link"></span></div>')
        self.assertNotIn("flow-link", items[-1])
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        self.assertRegex(css, r"\.flow-col \{[^}]*flex-direction: column")
        self.assertRegex(css, r"\.flow-col \{[^}]*align-self: stretch")
        self.assertRegex(css, r"\.flow-link \{[^}]*flex: 1 1 1\.6rem")

    def test_every_row_has_a_route_text_for_narrow_screens_and_screen_readers(self):
        rows = self.rows(self.figures(self.render())[0])
        self.assertIn('<span class="seq-route">Serviço de reenvio → Destino: </span>', rows[0])
        self.assertIn('<span class="seq-route">Destino → Serviço de reenvio: </span>', rows[1])
        self.assertIn('<span class="seq-route">Serviço de reenvio: </span>', rows[2])

    def test_tone_is_never_only_a_colour(self):
        rows = self.rows(self.figures(self.render())[0])
        for tone, word, icon in (("fail", "Falha", "icon-wrong"), ("warn", "Atenção", "icon-attention"), ("ok", "Ok", "icon-correct")):
            row = next(r for r in rows if "seq-" + tone in r)
            mark = re.search(r'(?s)<span class="tone-mark">(.*?)</span>', row).group(1)
            self.assertIn(icon, mark)
            self.assertIn(word, mark)
        normal = next(r for r in rows if "seq-fail" not in r and "seq-warn" not in r and "seq-ok" not in r)
        self.assertNotIn("tone-mark", normal)

    def test_flow_steps_are_boxes_with_the_branch_inside_the_same_item(self):
        spec = load_sample()
        source = spec["chapters"][1]["figures"][0]
        figure = self.figures(self.render(spec))[1]
        items = re.findall(r'(?s)<li class="flow-step[^"]*">.*?</li>', figure)
        self.assertEqual(len(items), len(source["steps"]))
        for item, step in zip(items, source["steps"]):
            self.assertIn('<div class="flow-box">', item)
            self.assertIn(step["text"], item)
            if step["branch"]:
                self.assertLess(item.index("flow-box"), item.index("flow-branch"))
                self.assertIn("Se " + step["branch"]["when"], item)
                self.assertIn(step["branch"]["text"], item)
            else:
                self.assertNotIn("flow-branch", item)

    def test_flow_tone_has_a_visible_marker(self):
        figure = self.figures(self.render())[1]
        branch = re.search(r'(?s)<div class="flow-branch[^"]*">.*?</div>', figure).group(0)
        self.assertIn("flow-fail", branch)
        self.assertRegex(branch, r'<span class="tone-mark">.*icon-wrong.*Falha')

    def test_figure_markup_has_no_active_content(self):
        figure = "".join(self.figures(self.render()))
        for forbidden in ("<script", "<img", "<iframe", "<object", "onclick", "<use", "href="):
            self.assertNotIn(forbidden, figure)

    def test_csp_allows_only_the_exact_library_paths_on_pages_with_figures(self):
        csp = (
            "default-src 'none'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline' https://cdn.jsdelivr.net/npm/mermaid@12.2.0/ https://cdn.jsdelivr.net/npm/@mermaid-js/layout-elk@1.0.1/; "
            "img-src data:"
        )
        self.assertIn('content="' + csp + '"', self.render(without_bpmn()))

    def test_csp_has_no_external_source_on_pages_without_figures(self):
        self.assertEqual(explain_render.CSP, "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:")
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["figures"] = []
        page = self.render(spec)
        self.assertIn('content="' + explain_render.CSP + '"', page)
        self.assertNotIn("jsdelivr", page)

    def test_page_sends_no_referrer_and_says_so_before_any_script(self):
        page = self.render()
        marker = '<meta name="referrer" content="no-referrer">'
        self.assertIn(marker, page)
        self.assertLess(page.index(marker), page.index("<script"))
        self.assertLess(page.index(marker), page.index("</head>"))

    def test_icons_stay_within_the_cap_with_every_tone_present(self):
        page = self.render(fully_populated())
        self.assertLessEqual(len(set(re.findall(r"<svg.*?</svg>", page))), 6)

    def test_css_has_the_narrow_layout_and_print_rules(self):
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        self.assertIn("@media (max-width: 600px)", css)
        narrow = css[css.index("@media (max-width: 600px)"):]
        narrow = narrow[:narrow.index("@media print")] if "@media print" in narrow else narrow
        for selector in (".seq-head", ".seq-life", ".flow-branch", ".seq-route"):
            self.assertIn(selector, narrow)
        printing = css[css.index("@media print"):]
        self.assertIn("figure", printing)
        self.assertIn("break-inside: avoid", printing)

    def test_figure_text_is_escaped_and_goes_through_inline(self):
        spec = load_sample()
        figure = spec["chapters"][0]["figures"][0]
        figure["title"] = "T <script>x</script> `c`"
        figure["caption"] = "C **forte** [l](javascript:y)"
        figure["participants"][1] = "<b>F</b>"
        figure["steps"][3]["to"] = "<b>F</b>"
        figure["steps"][0]["label"] = "L <img src=x onerror=y>"
        spec["chapters"][1]["figures"][0]["steps"][1]["branch"]["when"] = "<i>q</i> `k`"
        self.assertEqual(explain_render.validate_spec(spec), [])
        page = self.render(spec)
        self.assertNotIn("<script>x", page)
        self.assertIn("&lt;script&gt;x&lt;/script&gt; <code>c</code>", page)
        self.assertIn("<strong>forte</strong>", page)
        self.assertIn("&lt;b&gt;F&lt;/b&gt;", page)
        self.assertIn("Se &lt;i&gt;q&lt;/i&gt; <code>k</code>", page)
        baseline = [n for n, _, _ in collect_tags(self.render())].count("svg")
        self.assertGreater(baseline, 0)
        self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=baseline, allowed_iframes=1)


HOSTILE_MERMAID_TEXTS = (
    '%%{init: {"securityLevel":"loose"}}%%',
    '"]; click n0 call x()',
    "</pre><script>x</script>",
    "a\nclick n0 call x()",
    "a\r\n%% b",
    "#quot; `c` &amp; d",
)
FLOW_SOURCE_LINE = re.compile(
    r'''  (?:'''
    r'''[nb]\d+(?:\(\["[^"\n]*"\]\)|\["[^"\n]*"\]|\{"[^"\n]*"\})'''
    r'''|n\d+ --> n\d+'''
    r'''|n\d+ -->\|"[^"\n]*"\| [nb]\d+'''
    r'''|classDef (?:ok|warn|fail) stroke:--[a-z-]+,stroke-width:2px'''
    r'''|class [nb]\d+ (?:ok|warn|fail)'''
    r''')'''
)
SEQUENCE_SOURCE_LINE = re.compile(r'''  (?:participant p\d+ as [^";%<>`\n]*|p\d+(?:->>|-x)p\d+: [^";%<>`\n]*)''')


def without_entity_codes(text):
    return re.sub(r"#\d+;", "", text)


class TestMermaidText(unittest.TestCase):
    def test_plain_text_is_untouched(self):
        for text in ("Serviço de reenvio", "Atingiu o limite?", "Fila: 3 (ok), a/b - c + d"):
            self.assertEqual(explain_render._mermaid_text(text), text)

    def test_special_characters_become_entity_codes_that_keep_the_reading(self):
        for raw, code in (('"', "#34;"), ("%", "#37;"), ("#", "#35;"), (";", "#59;"), ("<", "#60;"), (">", "#62;"), ("&", "#38;")):
            self.assertEqual(explain_render._mermaid_text("a" + raw + "b"), "a" + code + "b")

    def test_backticks_are_removed_and_line_breaks_become_spaces(self):
        self.assertEqual(explain_render._mermaid_text("usa `fila` agora"), "usa fila agora")
        self.assertEqual(explain_render._mermaid_text("a\nb\r\nc\rd"), "a b c d")

    def test_hostile_text_keeps_no_syntax_character(self):
        for text in HOSTILE_MERMAID_TEXTS:
            neutral = explain_render._mermaid_text(text)
            self.assertNotRegex(without_entity_codes(neutral), r'[";%#<>`\r\n]')


class TestMermaidSequence(unittest.TestCase):
    def figure(self):
        return load_sample()["chapters"][0]["figures"][0]

    def test_code_has_participants_arrows_and_tone_marks(self):
        self.assertEqual(
            explain_render._mermaid_sequence(self.figure()),
            "sequenceDiagram\n"
            "  participant p0 as Serviço de reenvio\n"
            "  participant p1 as Fila\n"
            "  participant p2 as Destino\n"
            "  p0->>p2: Envia a mensagem\n"
            "  p2-xp0: Falha: Responde com erro<br/>temporário\n"
            "  p0->>p0: Atenção: Soma 1 à contagem de<br/>tentativas\n"
            "  p0->>p1: Ok: Agenda o próximo horário",
        )

    def test_failed_message_to_itself_keeps_the_cross(self):
        figure = self.figure()
        figure["steps"][0] = {"from": "Fila", "to": "Fila", "label": "Descarta", "tone": "fail"}
        self.assertIn("  p1-xp1: Falha: Descarta", explain_render._mermaid_sequence(figure))

    def test_hostile_text_stays_inside_its_own_line(self):
        for text in HOSTILE_MERMAID_TEXTS:
            figure = self.figure()
            figure["participants"][1] = text
            figure["steps"][3].update(to=text, label=text)
            lines = explain_render._mermaid_sequence(figure).split("\n")
            self.assertEqual(len(lines), 1 + len(figure["participants"]) + len(figure["steps"]), text)
            self.assertEqual(lines[0], "sequenceDiagram")
            for line in lines[1:]:
                self.assertRegex(line.replace("<br/>", " "), SEQUENCE_SOURCE_LINE)
                self.assertNotIn("click", line.replace(explain_render._mermaid_text(text), ""))

    def test_long_labels_and_names_break_at_spaces_around_thirty_characters(self):
        figure = self.figure()
        figure["participants"][1] = "Serviço de autenticação do cliente externo"
        figure["steps"][3].update(to=figure["participants"][1], label="Agenda o próximo horário da mensagem que falhou no envio")
        code = explain_render._mermaid_sequence(figure)
        self.assertIn("participant p1 as Serviço de autenticação do<br/>cliente externo", code)
        self.assertIn("p0->>p1: Ok: Agenda o próximo horário<br/>da mensagem que falhou no<br/>envio", code)

    def test_short_text_has_no_break(self):
        self.assertEqual(explain_render._mermaid_lines("x" * 15 + " " + "y" * 14), "x" * 15 + " " + "y" * 14)

    def test_entity_code_counts_as_one_character_when_breaking(self):
        self.assertEqual(explain_render._mermaid_lines("x" * 15 + " " + ";" * 14), "x" * 15 + " " + "#59;" * 14)

    def test_break_never_falls_inside_an_entity_code(self):
        word = "caminho#interno;" * 6
        code = explain_render._mermaid_lines("antes " + word + " depois " + "a;b " * 20)
        self.assertIn("caminho#35;interno#59;" * 6, code, "palavra longa inteira")
        for piece in code.split("<br/>"):
            self.assertEqual(piece, piece.strip())
            self.assertNotRegex(re.sub(r"#\d+;", "", piece), r"[#;]")
        self.assertEqual(code.replace("<br/>", " "), explain_render._mermaid_text("antes " + word + " depois " + "a;b " * 20).strip())

    def test_long_word_stays_whole_in_the_sequence_code(self):
        figure = self.figure()
        word = "caminho#interno;" * 6
        figure["participants"][1] = word
        figure["steps"][3].update(to=word, label=word)
        code = explain_render._mermaid_sequence(figure)
        self.assertIn("participant p1 as " + "caminho#35;interno#59;" * 6, code)
        self.assertIn("p0->>p1: Ok:<br/>" + "caminho#35;interno#59;" * 6, code)

    def test_flow_labels_have_no_manual_break(self):
        figure = load_sample()["chapters"][1]["figures"][0]
        figure["steps"][0]["text"] = "Um passo bem longo que passa de trinta caracteres sem nenhuma dúvida"
        self.assertNotIn("<br/>", explain_render._mermaid_flow(figure))


class TestMermaidFlow(unittest.TestCase):
    def figure(self):
        return load_sample()["chapters"][1]["figures"][0]

    def test_code_declares_the_main_path_before_the_branches(self):
        self.assertEqual(
            explain_render._mermaid_flow(self.figure()),
            "---\n"
            "config:\n"
            "  layout: elk\n"
            "---\n"
            "flowchart TD\n"
            '  n0(["A mensagem falha no envio"])\n'
            '  n1{"A contagem está abaixo do limite?"}\n'
            '  n2["O próximo horário é calculado"]\n'
            '  n3(["Ok: A mensagem é reenviada"])\n'
            "  n0 --> n1\n"
            '  n1 -->|"sim"| n2\n'
            "  n2 --> n3\n"
            '  b1["Falha: A mensagem vai para a fila de falhas"]\n'
            '  n1 -->|"não"| b1\n'
            "  classDef ok stroke:--ok,stroke-width:2px\n"
            "  classDef fail stroke:--bad,stroke-width:2px\n"
            "  class n3 ok\n"
            "  class b1 fail",
        )

    def test_informed_labels_replace_the_defaults(self):
        figure = self.figure()
        figure["steps"][1]["next_label"] = "abaixo"
        figure["steps"][1]["branch"]["label"] = "no limite"
        code = explain_render._mermaid_flow(figure)
        self.assertIn('n1 -->|"abaixo"| n2', code)
        self.assertIn('n1 -->|"no limite"| b1', code)
        self.assertNotIn('"sim"', code)
        self.assertNotIn('"não"', code)

    def test_first_and_last_steps_are_diamonds_when_they_have_a_branch(self):
        figure = self.figure()
        branch = {"when": "x", "text": "Desvio", "tone": "normal"}
        figure["steps"][0].update(text="Começa?", branch=branch)
        figure["steps"][3].update(text="Termina?", branch=branch)
        code = explain_render._mermaid_flow(figure)
        self.assertIn('n0{"Começa?"}', code)
        self.assertIn('n3{"Ok: Termina?"}', code)

    def test_last_decision_has_only_the_branch_exit(self):
        figure = self.figure()
        figure["steps"][3].update(text="Termina?", branch={"when": "x", "text": "Desvio", "tone": "normal"})
        code = explain_render._mermaid_flow(figure)
        self.assertIn('n3 -->|"não"| b3', code)
        self.assertEqual(re.findall(r"(?m)^  n3 -->.*$", code), ['  n3 -->|"não"| b3'])

    def test_no_node_exists_beyond_the_data(self):
        figure = self.figure()
        nodes = re.findall(r'(?m)^  ([nb]\d+)[(\[{]', explain_render._mermaid_flow(figure))
        self.assertEqual(nodes, ["n0", "n1", "n2", "n3", "b1"])

    def test_only_tones_in_use_get_a_class(self):
        figure = self.figure()
        for step in figure["steps"]:
            step["tone"] = "normal"
        figure["steps"][1]["branch"]["tone"] = "warn"
        code = explain_render._mermaid_flow(figure)
        self.assertEqual(re.findall(r"(?m)^  classDef .*$", code), ["  classDef warn stroke:--attn-border,stroke-width:2px"])
        self.assertEqual(re.findall(r"(?m)^  class .*$", code), ["  class b1 warn"])
        self.assertIn('b1["Atenção: A mensagem vai para a fila de falhas"]', code)

    def test_hostile_text_stays_inside_its_own_node(self):
        for text in HOSTILE_MERMAID_TEXTS:
            figure = self.figure()
            figure["steps"][0]["text"] = text
            figure["steps"][1].update(text=text, next_label=text)
            figure["steps"][1]["branch"].update(text=text, label=text)
            lines = explain_render._mermaid_flow(figure).split("\n")
            self.assertEqual(lines[:5], ["---", "config:", "  layout: elk", "---", "flowchart TD"], text)
            for line in lines[5:]:
                self.assertRegex(line, FLOW_SOURCE_LINE)
            self.assertEqual(len([line for line in lines if re.match(r"  [nb]\d+[(\[{]", line)]), 5, text)


class TestRenderFigureScript(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None, seed=1):
        return explain_render.render_html(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def script(self, page):
        return re.search(r"(?s)<script>(.*?)</script>", page).group(1)

    def without_figures(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["figures"] = []
        return spec

    def test_library_versions_are_exact(self):
        self.assertEqual(explain_render.MERMAID_URL, "https://cdn.jsdelivr.net/npm/mermaid@12.2.0/dist/mermaid.esm.min.mjs")
        self.assertEqual(
            explain_render.MERMAID_ELK_URL,
            "https://cdn.jsdelivr.net/npm/@mermaid-js/layout-elk@1.0.1/dist/mermaid-layout-elk.esm.min.mjs",
        )

    def test_page_with_a_figure_has_fallback_source_and_loader(self):
        spec = load_sample()
        page = self.render(spec)
        figures = re.findall(r"(?s)<figure.*?</figure>", page)
        sources = (explain_render._mermaid_sequence, explain_render._mermaid_flow)
        for figure, chapter, source in zip(figures, spec["chapters"], sources):
            self.assertRegex(figure, r'<pre class="fig-source"[^>]* hidden>' + re.escape(explain_render._escape(source(chapter["figures"][0]))) + "</pre>")
            self.assertIn('<div class="fig-fallback">', figure)
            self.assertNotRegex(re.search(r'<div class="fig-fallback"[^>]*>', figure).group(0), "hidden")
        script = self.script(page)
        for fragment in (
            explain_render.MERMAID_URL,
            explain_render.MERMAID_ELK_URL,
            "import(",
            "registerLayoutLoaders",
            "startOnLoad: false",
            "securityLevel: 'strict'",
            "theme: 'base'",
            "themeVariables",
            "suppressErrorRendering: true",
            "wrap: false",
            "nodePlacementStrategy: 'NETWORK_SIMPLEX'",
            "mermaid.render(",
            "console.error(",
        ):
            self.assertIn(fragment, script, fragment)

    def test_the_viewer_cannot_draw_the_source_on_its_own(self):
        page = self.render()
        self.assertNotRegex(page, r'class="[^"]*\bmermaid\b')
        self.assertNotIn("startOnLoad: true", page)

    def test_page_without_figures_does_not_load_mermaid(self):
        page = self.render(self.without_figures())
        self.assertNotIn("mermaid", page.lower())
        self.assertNotIn("import(", page)
        self.assertNotIn("fig-source\" hidden", page)

    def test_the_library_is_loaded_only_by_script_code(self):
        for name, attrs, _ in collect_tags(self.render()):
            self.assertNotIn("src", attrs, name)

    def test_figure_source_is_not_linked_to_references(self):
        spec = load_sample()
        spec["references"].append({"label": "PROJ-1", "url": "https://tickets.example.com/browse/PROJ-1"})
        spec["chapters"][0]["figures"][0]["steps"][0]["label"] = "Envia conforme PROJ-1"
        page = self.render(spec)
        source = re.search(r'(?s)<pre class="fig-source"[^>]*? hidden>(.*?)</pre>', page).group(1)
        self.assertIn("Envia conforme PROJ-1", source)
        self.assertNotIn("<a", source)
        fallback = page[page.index('<div class="fig-fallback">'):]
        self.assertIn('<a href="https://tickets.example.com/browse/PROJ-1"', fallback)

    def test_hostile_figure_text_does_not_become_markup(self):
        baseline = [n for n, _, _ in collect_tags(self.render())].count("svg")
        for text in HOSTILE_MERMAID_TEXTS:
            spec = load_sample()
            sequence = spec["chapters"][0]["figures"][0]
            sequence["steps"][0]["label"] = text
            flow = spec["chapters"][1]["figures"][0]
            flow["steps"][0]["text"] = text
            flow["steps"][1]["branch"]["text"] = text
            self.assertEqual(explain_render.validate_spec(spec), [], text)
            page = self.render(spec)
            self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=baseline, allowed_iframes=1)
            self.assertNotIn("<script>x", page)
            for source in re.findall(r'(?s)<pre class="fig-source"[^>]*? hidden>(.*?)</pre>', page):
                self.assertNotIn("%%", source)
                self.assertNotRegex(source, r"(?m)^\s*click ")

    def test_redraw_failure_removes_the_earlier_drawing(self):
        script = self.script(self.render())
        failure = script[script.index(".catch(function (error) {"):]
        failure = failure[:failure.index("});")]
        self.assertIn(".remove()", failure)
        self.assertIn("classList.remove('is-drawn')", failure)
        self.assertIn("console.error(", failure)

    def test_elk_is_loaded_apart_so_its_failure_only_affects_flow_figures(self):
        script = self.script(self.render())
        self.assertNotIn("Promise.all", script)
        self.assertIn("import('" + explain_render.MERMAID_URL + "')", script)
        self.assertIn("import('" + explain_render.MERMAID_ELK_URL + "')", script)
        self.assertIn("usesElk", script)
        self.assertIn("ELK não carregou", script)

    def test_script_reads_the_colours_from_the_page_tokens(self):
        script = self.script(self.render())
        self.assertIn("getPropertyValue(", script)
        for token in ("bg", "fg", "muted", "surface", "border"):
            self.assertIn("token('" + token + "')", script, token)
        self.assertRegex(script, r"replace\(/\^ \*classDef")

    def test_page_scrolls_inside_the_figure_when_text_would_shrink(self):
        page = self.render()
        css = re.search(r"(?s)<style>(.*?)</style>", page).group(1)
        self.assertRegex(css, r"(?m)^\.fig-drawn \{[^}]*overflow-x: auto")
        self.assertRegex(css, r"(?m)^\.fig-drawn \{[^}]*max-width: 100%")
        self.assertRegex(css, r"(?m)^figure\.figure \{[^}]*min-width: 0")
        self.assertIn("MINIMUM_TEXT_PX = 12", self.script(page))
        self.assertIn("minWidth", self.script(page))

    def test_only_the_sequence_carries_the_tone_of_each_step(self):
        spec = load_sample()
        page = self.render(spec)
        sequence, flow = re.findall(r'<pre class="fig-source"[^>]*>', page)[:2]
        tones = ",".join(step["tone"] for step in spec["chapters"][0]["figures"][0]["steps"])
        self.assertEqual(sequence, '<pre class="fig-source" data-tones="' + tones + '" hidden>')
        self.assertIn("fail", tones)
        self.assertNotIn("data-tones", flow)

    def test_wide_figure_leaves_the_column_without_transform_and_prints_in_the_column(self):
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        self.assertIn(
            "figure.figure.is-wide { --fig-outer: min(var(--fig-width), calc(100vw - 32px)); width: var(--fig-outer); "
            "max-width: none; margin-left: calc((100% - var(--fig-outer)) / 2); }",
            css,
        )
        self.assertNotIn("transform", css[css.index("figure.figure.is-wide"):].split("\n")[0])
        printing = css[css.index("@media print"):]
        self.assertIn("figure.figure.is-wide { width: auto; margin-left: 0; }", printing)

    def test_both_drawings_fit_the_figure_to_its_natural_width(self):
        script = self.script(self.render())
        self.assertIn("function fitFigureWidth(figure, naturalWidth)", script)
        self.assertIn("setProperty('--fig-width'", script)
        self.assertIn("classList.add('is-wide')", script)
        self.assertIn("classList.remove('is-wide')", script)
        self.assertIn("fitFigureWidth(figure, svg.viewBox.baseVal.width)", script)
        self.assertLess(script.index("fitFigureWidth(figure, parseFloat("), script.index("viewer.importXML("))

    def test_sequence_tones_are_painted_with_the_page_tokens_and_skipped_when_counts_differ(self):
        script = self.script(self.render())
        self.assertIn("""var TONE_TOKENS = {"ok": "--ok", "warn": "--attn-border", "fail": "--bad"};""", script)
        self.assertIn("'[class^=\"messageLine\"], .messageText'", script)
        self.assertIn("if (lines.length !== tones.length) { return; }", script)
        self.assertIn("part.style.stroke = token(", script)
        self.assertIn("text.style.fill = token(", script)
        self.assertLess(script.index("holder.innerHTML = result.svg"), script.index("paintTones(figure, svg);"))

    def test_the_diagram_persona_tells_the_legend_not_to_depend_on_colour(self):
        text = (Path(explain_render.__file__).parent.parent / "personas" / "explain-format-diagram.md").read_text(encoding="utf-8")
        self.assertIn('cite the detour by its label, such as "the two failure steps", and not by "in red"', text)

    def test_drawing_replaces_the_fallback_on_screen_and_print_keeps_the_fallback(self):
        css = re.search(r"(?s)<style>(.*?)</style>", self.render()).group(1)
        self.assertRegex(css, r"(?m)^\.is-drawn \.fig-fallback \{ display: none; \}")
        printing = css[css.index("@media print"):]
        self.assertRegex(printing, r"\.is-drawn \.fig-fallback \{ display: block; \}")
        self.assertRegex(printing, r"\.fig-drawn \{ display: none; \}")


BPMN = "{http://www.omg.org/spec/BPMN/20100524/MODEL}"
BPMNDI = "{http://www.omg.org/spec/BPMN/20100524/DI}"
DC = "{http://www.omg.org/spec/DD/20100524/DC}"
DI = "{http://www.omg.org/spec/DD/20100524/DI}"
BIOC = "{http://bpmn.io/schema/bpmn/biocolor/1.0}"


def bpmn_node(node_id, kind="task", lane="A", text=None, tone="normal"):
    return {"id": node_id, "kind": kind, "lane": lane, "text": text if text is not None else "Etapa " + node_id, "tone": tone}


def bpmn_link(source, target, label=""):
    return {"from": source, "to": target, "label": label}


def bpmn_figure(nodes=None, flows=None, lanes=("A", "B")):
    return {
        "type": "bpmn",
        "title": "Processo",
        "caption": "",
        "lanes": list(lanes),
        "nodes": nodes if nodes is not None else [bpmn_node("s", "start"), bpmn_node("t", lane="B"), bpmn_node("e", "end")],
        "flows": flows if flows is not None else [bpmn_link("s", "t"), bpmn_link("t", "e")],
    }


def bpmn_branching(lanes=("A", "B")):
    return bpmn_figure(
        nodes=[bpmn_node("s", "start"), bpmn_node("t", lane="B"), bpmn_node("e", "end"), bpmn_node("g", "exclusive", text="Segue?")],
        flows=[bpmn_link("s", "t"), bpmn_link("t", "g"), bpmn_link("g", "e", "sim"), bpmn_link("g", "t", "não")],
        lanes=lanes,
    )


def sample_bpmn(spec=None):
    return (spec if spec is not None else load_sample())["chapters"][1]["figures"][1]


def only_bpmn(spec=None):
    spec = spec if spec is not None else load_sample()
    spec["chapters"][0]["figures"] = []
    spec["chapters"][1]["figures"] = spec["chapters"][1]["figures"][1:]
    return spec


class TestValidateBpmn(unittest.TestCase):
    def errors(self, figure):
        spec = load_sample()
        spec["chapters"][1]["figures"] = [figure]
        return explain_render.validate_spec(spec)

    def assertRefused(self, figure, prefix):
        errors = self.errors(figure)
        full = "chapters[1].figures[0]." + prefix
        self.assertTrue(any(error.startswith(full) for error in errors), f"nenhum erro começa com {full!r}: {errors}")

    def test_sample_and_minimal_figures_are_accepted(self):
        self.assertEqual(explain_render.validate_spec(load_sample()), [])
        self.assertEqual(self.errors(bpmn_branching()), [])

    def test_lanes_are_one_to_six_distinct_texts(self):
        self.assertEqual(self.errors(bpmn_branching(lanes=("A", "B", "C", "D", "E", "F"))), [])
        for lanes in ([], ["A", "B", "C", "D", "E", "F", "G"]):
            self.assertRefused(bpmn_figure(lanes=lanes), "lanes")
        for bad in ("", "  ", "``", 3, None, "A"):
            self.assertRefused(bpmn_figure(lanes=["A", "B", bad]), "lanes[2]")
        figure = bpmn_figure()
        figure["lanes"] = "A"
        self.assertRefused(figure, "lanes")

    def test_node_fields(self):
        for key, bad in (("kind", "gateway"), ("kind", []), ("lane", "Z"), ("lane", ["A"]), ("tone", "ruim"), ("text", 3)):
            figure = bpmn_figure()
            figure["nodes"][1][key] = bad
            self.assertRefused(figure, "nodes[1]." + key)
        figure = bpmn_figure()
        figure["nodes"][1] = "x"
        self.assertRefused(figure, "nodes[1]")
        figure = bpmn_figure()
        figure["nodes"] = {}
        self.assertRefused(figure, "nodes")

    def test_node_id_is_unique_and_safe_for_xml(self):
        for bad in ("", "1a", "a b", 'a"b', "a<b", "a&b", "a:b", "a.b", "ação", "a\n", "_gerado", [], 3):
            figure = bpmn_figure()
            figure["nodes"][1]["id"] = bad
            self.assertRefused(figure, "nodes[1].id")
        figure = bpmn_figure(nodes=[bpmn_node("s", "start"), bpmn_node("s"), bpmn_node("e", "end")], flows=[bpmn_link("s", "e")])
        self.assertRefused(figure, "nodes[1].id")
        for good in ("a", "A1", "a_b", "a-b"):
            figure = bpmn_branching()
            figure["nodes"][1]["id"] = good
            figure["flows"] = [bpmn_link("s", good), bpmn_link(good, "g"), bpmn_link("g", "e", "sim"), bpmn_link("g", good, "não")]
            self.assertEqual(self.errors(figure), [], good)

    def test_only_twenty_nodes_are_accepted(self):
        middle = [bpmn_node("n" + str(number)) for number in range(16)]
        nodes = [bpmn_node("s", "start"), bpmn_node("p", "parallel", text="Divide")] + middle + [bpmn_node("j", "parallel", text="Junta"), bpmn_node("e", "end")]
        links = [bpmn_link("s", "p"), bpmn_link("j", "e")]
        for node in middle:
            links += [bpmn_link("p", node["id"]), bpmn_link(node["id"], "j")]
        self.assertEqual(len(nodes), 20)
        self.assertEqual(self.errors(bpmn_figure(nodes=nodes, flows=links)), [])
        nodes.insert(1, bpmn_node("x"))
        links.append(bpmn_link("p", "x"))
        links.append(bpmn_link("x", "j"))
        self.assertRefused(bpmn_figure(nodes=nodes, flows=links), "nodes")

    def test_flow_fields(self):
        for key, bad in (("from", "z"), ("to", "z"), ("from", []), ("to", None)):
            figure = bpmn_figure()
            figure["flows"][0][key] = bad
            self.assertRefused(figure, "flows[0]." + key)
        for bad in (3, None, "``", "x" * 21):
            figure = bpmn_figure()
            figure["flows"][0]["label"] = bad
            self.assertRefused(figure, "flows[0].label")
        figure = bpmn_branching()
        figure["flows"][0]["label"] = "x" * 20
        self.assertEqual(self.errors(figure), [])
        figure = bpmn_figure()
        figure["flows"][0] = "x"
        self.assertRefused(figure, "flows[0]")
        figure = bpmn_figure()
        figure["flows"] = {}
        self.assertRefused(figure, "flows")

    def test_a_repeated_link_is_refused_because_it_would_hide_the_other(self):
        figure = bpmn_figure()
        figure["flows"].append(bpmn_link("s", "t", "de novo"))
        self.assertRefused(figure, "flows[2]")

    def test_figure_needs_a_start_and_an_end(self):
        self.assertRefused(bpmn_figure(nodes=[bpmn_node("t"), bpmn_node("e", "end")], flows=[bpmn_link("t", "e")]), "nodes")
        self.assertRefused(bpmn_figure(nodes=[bpmn_node("s", "start"), bpmn_node("t")], flows=[bpmn_link("s", "t")]), "nodes")

    def test_start_has_no_entry_and_end_has_no_exit(self):
        figure = bpmn_figure()
        figure["flows"].append(bpmn_link("t", "s"))
        self.assertRefused(figure, "nodes[0]")
        figure = bpmn_figure()
        figure["flows"].append(bpmn_link("e", "t"))
        self.assertRefused(figure, "nodes[2]")

    def test_every_node_is_reachable_from_a_start(self):
        figure = bpmn_figure()
        figure["nodes"].insert(1, bpmn_node("solto"))
        self.assertRefused(figure, "nodes[1]")
        ilha = bpmn_figure(
            nodes=[bpmn_node("s", "start"), bpmn_node("e", "end"), bpmn_node("x"), bpmn_node("y")],
            flows=[bpmn_link("s", "e"), bpmn_link("x", "y"), bpmn_link("y", "x")],
        )
        self.assertRefused(ilha, "nodes[2]")
        self.assertRefused(ilha, "nodes[3]")

    def gateway(self, kind, text, exits=2, entries=1):
        nodes = [bpmn_node("s", "start"), bpmn_node("g", kind, text=text), bpmn_node("e", "end")]
        flows = [bpmn_link("s", "g"), bpmn_link("g", "e")]
        if entries > 1:
            nodes.append(bpmn_node("p", "parallel", text="Divide"))
            flows = [bpmn_link("s", "p"), bpmn_link("p", "g"), bpmn_link("g", "e")]
        for number in range(entries - 1):
            nodes.append(bpmn_node("i" + str(number)))
            flows += [bpmn_link("p", "i" + str(number)), bpmn_link("i" + str(number), "g")]
        for number in range(exits - 1):
            nodes.append(bpmn_node("o" + str(number)))
            flows += [bpmn_link("g", "o" + str(number)), bpmn_link("o" + str(number), "e")]
        return bpmn_figure(nodes=nodes, flows=flows)

    def test_gateway_needs_two_exits_or_two_entries(self):
        for kind, text in (("exclusive", "Vale?"), ("parallel", "Divide")):
            self.assertEqual(self.errors(self.gateway(kind, text)), [], kind)
            self.assertEqual(self.errors(self.gateway(kind, text, exits=1, entries=2)), [], kind)
            self.assertRefused(self.gateway(kind, text, exits=1, entries=1), "nodes[1]")

    def test_exclusive_with_more_than_one_exit_is_a_short_question(self):
        self.assertRefused(self.gateway("exclusive", "Sem pergunta"), "nodes[1].text")
        self.assertRefused(self.gateway("exclusive", ""), "nodes[1].text")
        self.assertRefused(self.gateway("exclusive", "x" * 90 + "?"), "nodes[1].text")
        self.assertEqual(self.errors(self.gateway("exclusive", "x" * 89 + "?")), [])

    def test_exclusive_that_only_joins_may_have_empty_text(self):
        self.assertEqual(self.errors(self.gateway("exclusive", "", exits=1, entries=2)), [])
        self.assertEqual(self.errors(self.gateway("exclusive", "Junta", exits=1, entries=2)), [])
        self.assertRefused(self.gateway("exclusive", "``", exits=1, entries=2), "nodes[1].text")

    def test_every_other_node_needs_text(self):
        self.assertRefused(self.gateway("parallel", ""), "nodes[1].text")
        self.assertRefused(self.gateway("parallel", "", exits=1, entries=2), "nodes[1].text")
        for index in range(3):
            for bad in ("", "  ", "``"):
                figure = bpmn_figure()
                figure["nodes"][index]["text"] = bad
                self.assertRefused(figure, "nodes[" + str(index) + "].text")

    def test_a_return_is_accepted(self):
        figure = bpmn_figure()
        figure["nodes"].insert(2, bpmn_node("g", "exclusive", text="Volta?"))
        figure["flows"] = [bpmn_link("s", "t"), bpmn_link("t", "g"), bpmn_link("g", "t", "sim"), bpmn_link("g", "e", "não")]
        self.assertEqual(self.errors(figure), [])

    def test_aula_in_a_lane_or_node_is_rejected(self):
        figure = bpmn_figure()
        figure["nodes"][1]["text"] = "Nesta aula"
        self.assertRefused(figure, "nodes[1].text")
        figure = bpmn_figure()
        figure["lanes"][1] = "Nesta aula"
        figure["nodes"][1]["lane"] = "Nesta aula"
        self.assertRefused(figure, "lanes[1]")

    def test_missing_keys_produce_messages_and_never_crash(self):
        for key in ("lanes", "nodes", "flows"):
            figure = bpmn_figure()
            del figure[key]
            self.assertRefused(figure, key)
        for key in ("id", "kind", "lane", "text", "tone"):
            figure = bpmn_figure()
            del figure["nodes"][1][key]
            self.assertRefused(figure, "nodes[1]." + key)
        for key in ("from", "to", "label"):
            figure = bpmn_figure()
            del figure["flows"][0][key]
            self.assertRefused(figure, "flows[0]." + key)


def bounds_overlap(a, b):
    return a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"] and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"]


def inside(point, box):
    return box["x"] < point[0] < box["x"] + box["width"] and box["y"] < point[1] < box["y"] + box["height"]


def segment_crosses(start, end, box):
    if start[0] == end[0]:
        return box["x"] < start[0] < box["x"] + box["width"] and min(start[1], end[1]) < box["y"] + box["height"] and box["y"] < max(start[1], end[1])
    return box["y"] < start[1] < box["y"] + box["height"] and min(start[0], end[0]) < box["x"] + box["width"] and box["x"] < max(start[0], end[0])


def crowded_figure():
    nodes = [bpmn_node("s", "start", "A")]
    nodes += [bpmn_node("g", "exclusive", "A", "Qual caminho seguir agora que a etapa terminou com um texto bem comprido mesmo?")]
    nodes += [bpmn_node("t" + str(number), lane="AB"[number % 2], text="Etapa com um texto mais longo que a largura " + str(number)) for number in range(5)]
    nodes += [bpmn_node("j", "exclusive", "B", ""), bpmn_node("e", "end", "B")]
    flows = [bpmn_link("s", "g")]
    flows += [bpmn_link("g", "t" + str(number), "saída " + str(number)) for number in range(5)]
    flows += [bpmn_link("t0", "t1"), bpmn_link("t1", "j"), bpmn_link("t2", "j"), bpmn_link("t3", "e"), bpmn_link("t4", "e"), bpmn_link("j", "e", "fim")]
    flows += [bpmn_link("t3", "g", "volta"), bpmn_link("t1", "t0", "de novo"), bpmn_link("t4", "t4")]
    return bpmn_figure(nodes=nodes, flows=flows)


class TestBpmnLayout(unittest.TestCase):
    def figures(self):
        return (bpmn_figure(), sample_bpmn(), crowded_figure())

    def test_columns_follow_the_longest_path_and_ignore_returns(self):
        figure = bpmn_figure(
            nodes=[bpmn_node("s", "start"), bpmn_node("a"), bpmn_node("b"), bpmn_node("c"), bpmn_node("e", "end")],
            flows=[bpmn_link("s", "a"), bpmn_link("a", "b"), bpmn_link("b", "c"), bpmn_link("c", "a"), bpmn_link("s", "c"), bpmn_link("c", "e")],
        )
        nodes = explain_render._bpmn_layout(figure)["nodes"]
        positions = [nodes[name]["x"] for name in ("s", "a", "b", "c", "e")]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(len(set(positions)), 5)

    def test_nodes_do_not_overlap_each_other_and_stay_in_their_lane(self):
        for figure in self.figures():
            layout = explain_render._bpmn_layout(figure)
            boxes = list(layout["nodes"].items())
            for name, box in boxes:
                lane = layout["lanes"][next(n["lane"] for n in figure["nodes"] if n["id"] == name)]
                self.assertGreaterEqual(box["y"], lane["y"], name)
                self.assertLessEqual(box["y"] + box["height"], lane["y"] + lane["height"], name)
                self.assertGreater(box["x"], lane["x"], name)
                self.assertLessEqual(box["x"] + box["width"], lane["x"] + lane["width"], name)
                if "label" in box:
                    self.assertLessEqual(box["label"]["y"] + box["label"]["height"], lane["y"] + lane["height"], name)
            shapes = [box for _, box in boxes] + [box["label"] for _, box in boxes if "label" in box]
            for index, first in enumerate(shapes):
                for second in shapes[index + 1:]:
                    self.assertFalse(bounds_overlap(first, second), (first, second))

    def test_nodes_of_the_same_column_and_lane_are_offset(self):
        layout = explain_render._bpmn_layout(sample_bpmn())
        self.assertEqual(layout["nodes"]["move"]["x"], layout["nodes"]["avisa"]["x"])
        self.assertGreater(layout["nodes"]["avisa"]["y"], layout["nodes"]["move"]["y"] + layout["nodes"]["move"]["height"] - 1)

    def test_lanes_are_contiguous_inside_the_pool(self):
        for figure in self.figures():
            layout = explain_render._bpmn_layout(figure)
            pool = layout["pool"]
            lanes = [layout["lanes"][name] for name in figure["lanes"]]
            self.assertEqual(lanes[0]["y"], pool["y"])
            for first, second in zip(lanes, lanes[1:]):
                self.assertEqual(first["y"] + first["height"], second["y"])
            self.assertEqual(lanes[-1]["y"] + lanes[-1]["height"], pool["y"] + pool["height"])
            self.assertLessEqual(pool["x"] + pool["width"], layout["width"])
            self.assertLessEqual(pool["y"] + pool["height"], layout["height"])

    def test_room_is_kept_for_the_viewer_mark_below_the_pool(self):
        layout = explain_render._bpmn_layout(bpmn_figure())
        self.assertGreaterEqual(layout["height"] - (layout["pool"]["y"] + layout["pool"]["height"]), 40)

    def test_links_are_orthogonal_touch_their_nodes_and_avoid_the_others(self):
        for figure in self.figures():
            layout = explain_render._bpmn_layout(figure)
            self.assertEqual(len(layout["flows"]), len(figure["flows"]))
            for flow, route in zip(figure["flows"], layout["flows"]):
                points = route["waypoints"]
                self.assertGreaterEqual(len(points), 2)
                for start, end in zip(points, points[1:]):
                    self.assertTrue((start[0] == end[0]) != (start[1] == end[1]), (flow, points))
                source, target = layout["nodes"][flow["from"]], layout["nodes"][flow["to"]]
                on_edge = lambda point, box: box["x"] <= point[0] <= box["x"] + box["width"] and box["y"] <= point[1] <= box["y"] + box["height"]
                self.assertTrue(on_edge(points[0], source), (flow, points))
                self.assertTrue(on_edge(points[-1], target), (flow, points))
                for name, box in layout["nodes"].items():
                    for start, end in zip(points, points[1:]):
                        if name not in (flow["from"], flow["to"]):
                            self.assertFalse(segment_crosses(start, end, box), (flow, name, points))
                        if "label" in box:
                            self.assertFalse(segment_crosses(start, end, box["label"]), (flow, name, points))

    def test_a_straight_link_stays_straight(self):
        layout = explain_render._bpmn_layout(sample_bpmn())
        self.assertEqual(len(layout["flows"][0]["waypoints"]), 2)

    def test_a_return_and_a_loop_end_without_hanging(self):
        figure = bpmn_figure(
            nodes=[bpmn_node("s", "start"), bpmn_node("a"), bpmn_node("b"), bpmn_node("e", "end")],
            flows=[bpmn_link("s", "a"), bpmn_link("a", "b"), bpmn_link("b", "a"), bpmn_link("a", "a"), bpmn_link("b", "e")],
        )
        layout = explain_render._bpmn_layout(figure)
        self.assertLess(layout["nodes"]["a"]["x"], layout["nodes"]["b"]["x"])
        self.assertEqual(len(layout["flows"]), 5)

    def test_flow_labels_have_bounds_only_when_they_have_text(self):
        layout = explain_render._bpmn_layout(sample_bpmn())
        figure = sample_bpmn()
        for flow, route in zip(figure["flows"], layout["flows"]):
            self.assertEqual("label" in route, bool(flow["label"]), flow)

    def test_flow_labels_do_not_overlap_nodes(self):
        for figure in self.figures():
            layout = explain_render._bpmn_layout(figure)
            labels = [route["label"] for route in layout["flows"] if "label" in route]
            for label in labels:
                for name, box in layout["nodes"].items():
                    self.assertFalse(bounds_overlap(label, box), (label, name))
            for index, first in enumerate(labels):
                for second in labels[index + 1:]:
                    self.assertFalse(bounds_overlap(first, second), (first, second))

    def test_long_text_grows_the_task(self):
        short = explain_render._bpmn_layout(bpmn_figure())["nodes"]["t"]
        figure = bpmn_figure()
        figure["nodes"][1]["text"] = "palavra " * 30
        self.assertGreater(explain_render._bpmn_layout(figure)["nodes"]["t"]["height"], short["height"])


HOSTILE_XML_TEXTS = (
    "a & b",
    "a < b > c",
    "]]>",
    'aspas " e \' juntas',
    '<!ENTITY x SYSTEM "file:///etc/passwd">',
    "&x;",
    '"/><bpmn:task id="injetado"/>',
    "<![CDATA[x]]>",
    "linha\nnova\r\ncom\tquebra",
    "controle \x01\x0b\x1f ￾ fim",
)


def duplicate_label_figure(second="ok"):
    return bpmn_figure(
        nodes=[
            bpmn_node("s", "start"),
            bpmn_node("p", "parallel", text="Divide"),
            bpmn_node("a"),
            bpmn_node("b"),
            bpmn_node("j", "exclusive", text=""),
            bpmn_node("e", "end"),
        ],
        flows=[
            bpmn_link("s", "p"),
            bpmn_link("p", "a"),
            bpmn_link("p", "b"),
            bpmn_link("a", "j", "ok"),
            bpmn_link("b", "j", second),
            bpmn_link("j", "e"),
        ],
    )


class TestBpmnLimits(unittest.TestCase):
    def errors(self, figure):
        spec = load_sample()
        spec["chapters"][1]["figures"] = [figure]
        return explain_render.validate_spec(spec)

    def test_limit_is_the_window_minus_margins_and_frame(self):
        self.assertEqual(explain_render.BPMN_WIDTH_LIMIT, 1280 - 2 * 16 - 26)

    def test_a_figure_one_pixel_over_the_limit_is_refused_and_at_the_limit_is_accepted(self):
        figure = bpmn_branching()
        width = explain_render._bpmn_layout(figure)["width"]
        with mock.patch.object(explain_render, "BPMN_WIDTH_LIMIT", width):
            self.assertEqual(self.errors(figure), [])
        with mock.patch.object(explain_render, "BPMN_WIDTH_LIMIT", width - 1):
            errors = self.errors(figure)
        self.assertEqual(len(errors), 1)
        self.assertIn(str(width) + "px", errors[0])
        self.assertIn(str(width - 1) + "px", errors[0])
        self.assertIn("reduza as etapas", errors[0])
        self.assertIn("outra notação", errors[0])

    def test_a_wide_chain_with_a_decision_is_refused_for_its_width(self):
        nodes = [bpmn_node("s", "start")] + [bpmn_node("n" + str(i)) for i in range(12)] + [bpmn_node("g", "exclusive", text="Volta?"), bpmn_node("e", "end")]
        ids = ["s"] + ["n" + str(i) for i in range(12)] + ["g"]
        flows = [bpmn_link(a, b) for a, b in zip(ids, ids[1:])] + [bpmn_link("g", "e", "não"), bpmn_link("g", "n0", "sim")]
        errors = self.errors(bpmn_figure(nodes=nodes, flows=flows))
        self.assertTrue(any("de largura, acima do limite de 1222px" in error for error in errors), errors)

    def test_a_linear_figure_is_refused_and_points_to_a_table(self):
        errors = self.errors(bpmn_figure())
        self.assertEqual(len(errors), 1)
        self.assertIn("tabela", errors[0])

    def test_a_decision_a_parallel_split_or_a_return_makes_the_figure_acceptable(self):
        self.assertEqual(self.errors(bpmn_branching()), [])
        self.assertEqual(self.errors(duplicate_label_figure()), [])
        with_return = bpmn_figure(
            nodes=[bpmn_node("s", "start"), bpmn_node("t"), bpmn_node("u"), bpmn_node("e", "end")],
            flows=[bpmn_link("s", "t"), bpmn_link("t", "u"), bpmn_link("u", "t"), bpmn_link("u", "e")],
        )
        self.assertEqual(self.errors(with_return), [])

    def test_shape_rules_only_run_when_the_figure_has_no_other_error(self):
        figure = bpmn_figure()
        figure["nodes"][1]["text"] = ""
        errors = self.errors(figure)
        self.assertEqual(len(errors), 1)
        self.assertIn("nodes[1].text", errors[0])


class TestBpmnEqualLabels(unittest.TestCase):
    def labeled_flows(self, root):
        return [flow.get("name") for flow in root.findall(BPMN + "process/" + BPMN + "sequenceFlow") if flow.get("name")]

    def test_two_equal_labels_on_the_same_target_name_only_the_first_flow(self):
        figure = duplicate_label_figure()
        root = ET.fromstring(explain_render._bpmn_xml(figure))
        self.assertEqual(self.labeled_flows(root), ["ok"])
        self.assertEqual(len(root.findall(".//" + BPMNDI + "BPMNEdge/" + BPMNDI + "BPMNLabel")), 1)
        layout = explain_render._bpmn_layout(figure)
        self.assertIn("label", layout["flows"][3])
        self.assertNotIn("label", layout["flows"][4])

    def test_different_labels_on_the_same_target_keep_both(self):
        figure = duplicate_label_figure("outro")
        root = ET.fromstring(explain_render._bpmn_xml(figure))
        self.assertEqual(self.labeled_flows(root), ["ok", "outro"])
        self.assertEqual(len(root.findall(".//" + BPMNDI + "BPMNEdge/" + BPMNDI + "BPMNLabel")), 2)

    def test_equal_labels_on_different_targets_keep_both(self):
        figure = duplicate_label_figure()
        figure["flows"][4]["to"] = "e"
        root = ET.fromstring(explain_render._bpmn_xml(figure))
        self.assertEqual(self.labeled_flows(root), ["ok", "ok"])

    def test_the_fallback_table_still_lists_the_label_twice(self):
        spec = load_sample()
        spec["chapters"][1]["figures"] = [duplicate_label_figure()]
        self.assertEqual(explain_render.validate_spec(spec), [])
        page = explain_render.render_html(spec, rng=random.Random(1))
        self.assertEqual(page.count("<td>ok</td>"), 2)


def with_reference_chapter(spec=None, **changes):
    spec = spec if spec is not None else load_sample()
    chapter = {
        "id": "decisoes-de-consulta",
        "title": "Decisões de consulta",
        "kind": "content",
        "plain": "",
        "body": "Lista das decisões tomadas, para consulta.",
        "evidence": [],
        "figures": [],
        "interactive": [],
        "quiz": [],
        "final_quiz": [],
        "reference": True,
    }
    chapter.update(changes)
    spec["chapters"].append(chapter)
    return spec


class TestReferenceChapter(unittest.TestCase):
    def render(self, spec, seed=1):
        return explain_render.render_html(spec, rng=random.Random(seed))

    def test_a_reference_chapter_is_valid(self):
        self.assertEqual(explain_render.validate_spec(with_reference_chapter()), [])

    def test_reference_must_be_a_boolean(self):
        for value in ("true", 1, None):
            errors = explain_render.validate_spec(with_reference_chapter(reference=value))
            self.assertTrue(any(e.startswith("chapters[2].reference") for e in errors), errors)

    def test_a_reference_chapter_refuses_questions(self):
        question = load_sample()["chapters"][1]["quiz"][0]
        for key in ("quiz", "final_quiz"):
            errors = explain_render.validate_spec(with_reference_chapter(**{key: [question]}))
            self.assertTrue(any(e.startswith(f"chapters[2].{key}") for e in errors), errors)

    def test_a_reference_chapter_refuses_the_concept_kind(self):
        errors = explain_render.validate_spec(with_reference_chapter(kind="concept", plain="Texto comum sobre o conceito."))
        self.assertTrue(any(e.startswith("chapters[2].reference") for e in errors), errors)

    def test_a_normal_chapter_after_a_reference_chapter_is_refused(self):
        spec = with_reference_chapter()
        self.assertEqual(explain_render.validate_spec(spec), [])
        spec["chapters"].append(copy.deepcopy(spec["chapters"][0]))
        spec["chapters"][-1]["id"] = "depois-da-consulta"
        spec["chapters"][-1]["quiz"] = []
        spec["chapters"][-1]["final_quiz"] = []
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any(e.startswith("chapters[3]") and "consulta" in e for e in errors), errors)

    def test_a_document_made_only_of_reference_chapters_is_refused(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["kind"] = "content"
            chapter["quiz"] = []
            chapter["final_quiz"] = []
            chapter["reference"] = True
        spec["view"]["formats"] = ["text"]
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any(e.startswith("chapters:") and "consulta" in e for e in errors), errors)

    def test_false_reference_is_a_normal_chapter(self):
        spec = load_sample()
        spec["chapters"][1]["reference"] = False
        self.assertEqual(explain_render.validate_spec(spec), [])
        self.assertNotIn("Consulta", self.render(spec))

    def test_the_page_shows_it_as_a_closed_details_with_the_label(self):
        page = self.render(with_reference_chapter())
        start = page.index('id="ch-decisoes-de-consulta"')
        opening = page[page.rindex("<", 0, start):start]
        self.assertEqual(opening, "<details class=\"chapter\" ")
        fragment = page[start:page.index("</details>", start)]
        self.assertIn('</h2><span class="kind">Consulta</span>', fragment)

    def test_it_stays_closed_when_the_text_format_is_present(self):
        spec = with_reference_chapter()
        self.assertIn("text", spec["view"]["formats"])
        page = self.render(spec)
        self.assertIn('<details class="chapter" id="ch-decisoes-de-consulta">', page)
        self.assertIn('<section class="chapter" id="ch-intervalo-crescente">', page)

    def test_the_index_carries_the_label_and_links_to_the_details(self):
        page = self.render(with_reference_chapter())
        toc = page[page.index('class="toc"'):page.index("</nav>")]
        self.assertIn('<a href="#ch-decisoes-de-consulta">Decisões de consulta</a> <span class="kind">Consulta</span>', toc)
        self.assertNotIn('Fila de falhas</a> <span class="kind">Consulta', toc)
        self.assertIn("target.tagName === 'DETAILS'", page)

    def test_reading_minutes_does_not_count_it(self):
        base = load_sample()
        baseline = explain_render._reading_minutes(base)
        long_body = " ".join(["palavra"] * 4000)
        spec = with_reference_chapter(load_sample(), body=long_body, interactive=[{}])
        self.assertEqual(explain_render._reading_minutes(spec), baseline)
        spec["chapters"][-1]["reference"] = False
        self.assertGreater(explain_render._reading_minutes(spec), baseline)

    def test_confluence_renders_it_as_a_normal_chapter_with_the_label_in_the_title(self):
        fragment = explain_render.render_confluence(with_reference_chapter(), rng=random.Random(1))
        self.assertIn("<h2>Decisões de consulta (Consulta)</h2>", fragment)
        self.assertNotIn("<h2>Fila de falhas (Consulta)</h2>", fragment)

    def test_confluence_collapsed_keeps_the_label_in_the_summary(self):
        spec = with_reference_chapter()
        spec["view"]["formats"] = ["quiz"]
        fragment = explain_render.render_confluence(spec, rng=random.Random(1))
        self.assertIn("<summary>Decisões de consulta (Consulta)</summary>", fragment)


class TestPoints(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None, seed=1):
        return explain_render.render_html(spec if spec is not None else with_points(), rng=random.Random(seed))

    def errors(self, spec):
        return explain_render.validate_spec(spec)

    def assertHasError(self, spec, prefix):
        errors = self.errors(spec)
        self.assertTrue(any(e.startswith(prefix) for e in errors), errors)

    def allowed(self):
        names = [name for name, _, _ in collect_tags(self.render())]
        return {"allowed_scripts": names.count("script"), "allowed_svgs": names.count("svg"), "allowed_iframes": names.count("iframe")}

    def section(self, page):
        start = page.index('<section id="pontos-para-verificar">')
        return page[start:page.index("</section>", start)]

    def test_points_are_optional_and_valid(self):
        self.assertEqual(self.errors(load_sample()), [])
        self.assertEqual(self.errors(with_points()), [])
        self.assertEqual(self.errors(with_points(load_sample(), *[])), [])

    def test_an_unknown_chapter_is_refused(self):
        spec = with_points()
        spec["points"][0]["chapter"] = "nao-existe"
        self.assertHasError(spec, "points[0].chapter")
        spec["points"][0]["chapter"] = 3
        self.assertHasError(spec, "points[0].chapter")

    def test_text_and_shape_are_checked(self):
        for text in ("", "  ", 3, None):
            spec = with_points()
            spec["points"][0]["text"] = text
            self.assertHasError(spec, "points[0].text")
        for value in ("x", {}, [1]):
            spec = load_sample()
            spec["points"] = value
            self.assertHasError(spec, "points")

    def test_the_prefix_is_refused_in_the_text_of_a_point(self):
        self.assertHasError(with_points(load_sample(), "Ponto para verificar: algo."), "points[0].text")

    def test_the_prefix_is_refused_in_a_body_paragraph_with_or_without_bold(self):
        for prefix in ("Ponto para verificar:", "**Ponto para verificar:**", "**Ponto para verificar**:"):
            spec = load_sample()
            spec["chapters"][1]["body"] += "\n\n" + prefix + " se a fila tem limite."
            errors = self.errors(spec)
            self.assertTrue(any(e.startswith("chapters[1].body") and "points" in e for e in errors), (prefix, errors))

    def test_the_prefix_is_refused_in_a_list_item_with_or_without_bold(self):
        for item in ("- Ponto para verificar: x.", "- **Ponto para verificar:** x.", "1. Ponto para verificar: x."):
            spec = load_sample()
            spec["chapters"][1]["body"] += "\n\n- Primeiro item.\n" + item
            self.assertHasError(spec, "chapters[1].body")

    def test_the_prefix_is_refused_in_the_wider_forms(self):
        forms = (
            "*Ponto para verificar:* x.", "***Ponto para verificar:*** x.", "- *Ponto para verificar:* x.",
            "Pontos para verificar: x.", "ponto para verificar: x.", "PONTO PARA VERIFICAR: x.", "Ponto  para  verificar: x.",
        )
        for form in forms:
            spec = load_sample()
            spec["chapters"][1]["body"] += "\n\n" + form
            self.assertHasError(spec, "chapters[1].body")

    def test_the_prefix_is_refused_right_after_a_list_a_fence_or_a_table(self):
        blocks = (
            "- a\n- b\nPonto para verificar: x.",
            "```\ncodigo\n```\nPonto para verificar: x.",
            "| a | b |\n|---|---|\n| 1 | 2 |\nPonto para verificar: x.",
        )
        for block in blocks:
            spec = load_sample()
            spec["chapters"][1]["body"] += "\n\n" + block
            self.assertHasError(spec, "chapters[1].body")

    def test_a_continuation_line_and_code_inside_a_fence_are_accepted(self):
        spec = load_sample()
        spec["chapters"][1]["body"] += "\n\nTexto que segue\nPonto para verificar: na segunda linha.\n\n```\nPonto para verificar: em código\n```"
        self.assertEqual(self.errors(spec), [])

    def test_a_mention_in_the_middle_of_a_sentence_is_accepted(self):
        spec = load_sample()
        spec["chapters"][1]["body"] += "\n\nO texto cita o Ponto para verificar: no meio e segue.\n\n- Item com Ponto para verificar: no meio."
        self.assertEqual(self.errors(spec), [])

    def test_the_section_comes_after_the_last_chapter_and_before_the_final_questions(self):
        spec = with_points()
        spec["chapters"][1]["final_quiz"] = [copy.deepcopy(spec["chapters"][1]["quiz"][0])]
        spec["chapters"][1]["final_quiz"][0]["question"] += " (final)"
        self.assertEqual(self.errors(spec), [])
        page = self.render(spec)
        self.assertEqual(page.count('id="pontos-para-verificar"'), 1)
        self.assertIn("<h2>Pontos para verificar</h2>", page)
        self.assertLess(page.index('id="ch-fila-de-falhas"'), page.index('id="pontos-para-verificar"'))
        self.assertLess(page.index('id="pontos-para-verificar"'), page.index('id="perguntas-finais"'))
        self.assertLess(page.index('id="pontos-para-verificar"'), page.index('id="fechamento"'))

    def test_the_index_links_to_the_section_between_the_chapters_and_the_closing(self):
        page = self.render()
        toc = page[page.index('class="toc"'):page.index("</nav>")]
        self.assertIn('<a href="#pontos-para-verificar">Pontos para verificar</a>', toc)
        self.assertLess(toc.index("#ch-fila-de-falhas"), toc.index("#pontos-para-verificar"))
        self.assertLess(toc.index("#pontos-para-verificar"), toc.index("#fechamento"))

    def test_without_points_there_is_no_section_no_mark_and_no_index_entry(self):
        page = self.render(load_sample())
        body = page.split("</style>", 1)[1]
        for absent in ("pontos-para-verificar", "ponto-fila", "points-mark", "ponto para verificar", "Pontos para verificar"):
            self.assertNotIn(absent, body)

    def test_the_mark_uses_the_singular_and_the_plural(self):
        one = self.render(with_points())
        self.assertIn('<a href="#ponto-fila-de-falhas">1 ponto para verificar</a>', one)
        two = self.render(with_points(load_sample(), "primeiro.", "segundo."))
        self.assertIn('<a href="#ponto-fila-de-falhas">2 pontos para verificar</a>', two)
        self.assertEqual(two.count('id="ponto-fila-de-falhas"'), 1)
        self.assertNotIn("ponto-intervalo-crescente", one)

    def test_the_mark_comes_after_the_body_and_before_the_evidence(self):
        page = self.render()
        chapter = page[page.index('id="ch-fila-de-falhas"'):]
        self.assertLess(chapter.index("Inferência"), chapter.index("1 ponto para verificar"))
        self.assertLess(chapter.index("1 ponto para verificar"), chapter.index('class="evidence"'))

    def test_the_first_item_of_each_chapter_is_the_anchor_and_links_to_the_chapter(self):
        spec = with_points(load_sample(), "do segundo.", "do primeiro.", chapters=["fila-de-falhas", "intervalo-crescente"])
        page = self.render(spec)
        section = self.section(page)
        self.assertLess(section.index("do primeiro."), section.index("do segundo."))
        self.assertIn('id="ponto-intervalo-crescente"', section)
        self.assertIn('id="ponto-fila-de-falhas"', section)
        self.assertEqual(section.count('class="attention"'), 2)
        self.assertEqual(section.count("<svg"), 2)
        self.assertIn('<a href="#ch-intervalo-crescente">', section)
        self.assertIn('<a href="#ch-fila-de-falhas">Fila de falhas</a>', section)
        self.assertEqual(page.count('id="ponto-fila-de-falhas"'), 1)

    def test_the_text_has_inline_rendering_and_is_escaped(self):
        spec = with_points(load_sample(), "veja `worker.py` e **isto** [doc](https://example.com/x) <script>x</script> [c](javascript:y).")
        page = self.render(spec)
        section = self.section(page)
        self.assertIn("<code>worker.py</code>", section)
        self.assertIn("<strong>isto</strong>", section)
        self.assertIn('href="https://example.com/x"', section)
        self.assertNotIn("<script>x", section)
        self.assertNoInjectedMarkup(page, **self.allowed())

    def test_points_reach_a_reference_label(self):
        spec = with_points(load_sample(), "ver [Doc](https://example.com/doc).")
        spec["references"].append({"label": "Doc", "url": "https://example.com/doc"})
        self.assertEqual(self.errors(spec), [])
        self.assertIn('href="https://example.com/doc"', self.section(self.render(spec)))

    def test_the_prefix_style_is_no_longer_applied_to_the_body(self):
        spec = load_sample()
        spec["chapters"][1]["body"] += "\n\nSegue um ponto sem prefixo."
        self.assertNotIn('class="attention"', self.render(spec))

    def test_reading_minutes_do_not_count_points_and_points_minutes_does(self):
        base = load_sample()
        spec = with_points(load_sample(), " ".join(["palavra"] * 401))
        self.assertEqual(explain_render._reading_minutes(spec), explain_render._reading_minutes(base))
        self.assertEqual(explain_render._points_minutes(spec), 3)
        self.assertEqual(explain_render._points_minutes(with_points(load_sample(), " ".join(["palavra"] * 200))), 1)
        self.assertEqual(explain_render._points_minutes(base), 0)

    def test_the_mark_does_not_enter_reading_minutes(self):
        self.assertEqual(
            explain_render._reading_minutes(with_points()), explain_render._reading_minutes(load_sample())
        )

    def test_the_json_answer_carries_points_minutes_for_html_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            for fmt, expected in (("html", True), ("confluence", False)):
                out, err = io.StringIO(), io.StringIO()
                spec = with_points(load_sample(), " ".join(["palavra"] * 250))
                old_stdin, sys.stdin = sys.stdin, io.StringIO(json.dumps(spec))
                try:
                    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                        code = explain_render.main(["--json", "--format", fmt, "--out", str(Path(tmp) / ("x." + fmt))])
                finally:
                    sys.stdin = old_stdin
                self.assertEqual(code, 0, err.getvalue())
                result = json.loads(out.getvalue())
                self.assertEqual("points_minutes" in result, expected)
                if expected:
                    self.assertEqual(result["points_minutes"], 2)

    def test_confluence_renders_the_section_as_a_list_without_the_mark(self):
        fragment = explain_render.render_confluence(with_points(load_sample(), "veja `x`.", "outro."), rng=random.Random(1))
        self.assertIn("<h2>Pontos para verificar</h2><ul><li>veja <code>x</code>. (Fila de falhas)</li><li>outro. (Fila de falhas)</li></ul>", fragment)
        self.assertNotIn("para verificar</a>", fragment)
        self.assertNotIn("ponto-", fragment)
        self.assertNotIn('class="', fragment)
        self.assertLess(fragment.index("<h2>Fila de falhas</h2>"), fragment.index("<h2>Pontos para verificar</h2>"))
        self.assertLess(fragment.index("<h2>Pontos para verificar</h2>"), fragment.index("<h2>Fechamento</h2>"))
        self.assertNotIn("Pontos para verificar", explain_render.render_confluence(load_sample(), rng=random.Random(1)))

    def test_hostile_content_in_points_is_neutralised(self):
        for payload in HOSTILE_PAYLOADS:
            spec = with_points()
            spec["points"][0]["text"] += payload
            self.assertEqual(self.errors(spec), [], payload)
            page = self.render(spec)
            self.assertNotIn("<script>x", page)
            self.assertNoInjectedMarkup(page, **self.allowed())


class TestReadingMinutes(unittest.TestCase):
    def spec(self, **chapter):
        base = {"title": "", "plain": "", "body": "", "evidence": ["nao conta aqui"], "quiz": [], "final_quiz": [], "figures": [], "interactive": []}
        base.update(chapter)
        return {"chapters": [base]}

    def words(self, count):
        return " ".join(["palavra"] * count)

    def test_counts_title_plain_and_body_at_200_words_per_minute(self):
        self.assertEqual(explain_render._reading_minutes(self.spec(title=self.words(50), plain=self.words(50), body=self.words(100))), 1)
        self.assertEqual(explain_render._reading_minutes(self.spec(body=self.words(201))), 2)
        self.assertEqual(explain_render._reading_minutes(self.spec(body=self.words(1))), 1)

    def test_counts_questions_options_and_figure_title_and_caption_but_not_explanations_or_evidence(self):
        question = {
            "question": self.words(20),
            "options": [{"text": self.words(10), "explanation": self.words(500), "correct": True}, {"text": self.words(10), "explanation": self.words(500), "correct": False}],
        }
        figure = {"title": self.words(20), "caption": self.words(20), "steps": [{"text": self.words(500)}]}
        spec = self.spec(quiz=[question], final_quiz=[question], figures=[figure], body=self.words(60))
        self.assertEqual(explain_render._reading_minutes(spec), 1)
        spec = self.spec(quiz=[question, question, question], final_quiz=[question, question, question], figures=[figure], body=self.words(60))
        self.assertEqual(explain_render._reading_minutes(spec), 2)

    def test_urls_link_syntax_and_table_syntax_do_not_count(self):
        url = "https://example.com/" + "a" * 50
        body = "[" + self.words(100) + "](" + url + ") " + url + "\n\n| a | b |\n|---|---|\n| " + self.words(1) + " | " + self.words(1) + " |"
        self.assertEqual(explain_render._reading_words(body), 104)
        self.assertEqual(explain_render._reading_words("veja " + url), 1)

    def test_each_interaction_adds_one_minute(self):
        spec = self.spec(body=self.words(100), interactive=[{"title": self.words(1000)}, {}])
        self.assertEqual(explain_render._reading_minutes(spec), 3)

    def test_the_sample_is_counted_by_the_cli_json(self):
        spec = load_sample()
        minutes = explain_render._reading_minutes(spec)
        self.assertGreaterEqual(minutes, 1)
        self.assertIsInstance(minutes, int)


class TestBpmnXml(unittest.TestCase):
    def parse(self, figure):
        return ET.fromstring(explain_render._bpmn_xml(figure))

    def test_has_process_pool_lanes_and_flow_node_refs(self):
        figure = sample_bpmn()
        root = self.parse(figure)
        participants = root.findall(BPMN + "collaboration/" + BPMN + "participant")
        self.assertEqual(len(participants), 1)
        process = root.find(BPMN + "process")
        self.assertEqual(participants[0].get("processRef"), process.get("id"))
        lanes = process.findall(BPMN + "laneSet/" + BPMN + "lane")
        self.assertEqual([lane.get("name") for lane in lanes], figure["lanes"])
        for lane, name in zip(lanes, figure["lanes"]):
            self.assertEqual(
                [ref.text for ref in lane.findall(BPMN + "flowNodeRef")],
                [node["id"] for node in figure["nodes"] if node["lane"] == name],
            )

    def test_each_kind_becomes_its_element(self):
        figure = sample_bpmn()
        process = self.parse(figure).find(BPMN + "process")
        tags = {"start": "startEvent", "end": "endEvent", "task": "task", "exclusive": "exclusiveGateway", "parallel": "parallelGateway"}
        for node in figure["nodes"]:
            element = process.find(BPMN + tags[node["kind"]] + "[@id='" + node["id"] + "']")
            self.assertIsNotNone(element, node["id"])
            self.assertIn(node["text"], element.get("name"))

    def test_sequence_flows_refer_to_the_nodes_with_incoming_and_outgoing(self):
        figure = sample_bpmn()
        process = self.parse(figure).find(BPMN + "process")
        flows = process.findall(BPMN + "sequenceFlow")
        self.assertEqual(
            [(flow.get("sourceRef"), flow.get("targetRef"), flow.get("name", "")) for flow in flows],
            [(flow["from"], flow["to"], flow["label"]) for flow in figure["flows"]],
        )
        element = process.find(BPMN + "exclusiveGateway[@id='limite']")
        by_id = {flow.get("id"): flow for flow in flows}
        self.assertEqual(len(element.findall(BPMN + "outgoing")), 2)
        for ref in element.findall(BPMN + "outgoing"):
            self.assertEqual(by_id[ref.text].get("sourceRef"), "limite")
        self.assertEqual(by_id[element.find(BPMN + "incoming").text].get("targetRef"), "limite")

    def test_every_node_lane_pool_and_link_has_diagram_interchange(self):
        figure = crowded_figure()
        root = self.parse(figure)
        plane = root.find(BPMNDI + "BPMNDiagram/" + BPMNDI + "BPMNPlane")
        self.assertEqual(plane.get("bpmnElement"), root.find(BPMN + "collaboration").get("id"))
        shapes = {shape.get("bpmnElement"): shape for shape in plane.findall(BPMNDI + "BPMNShape")}
        edges = {edge.get("bpmnElement"): edge for edge in plane.findall(BPMNDI + "BPMNEdge")}
        process = root.find(BPMN + "process")
        expected = [node["id"] for node in figure["nodes"]]
        expected += [lane.get("id") for lane in process.iter(BPMN + "lane")]
        expected.append(root.find(BPMN + "collaboration/" + BPMN + "participant").get("id"))
        for element_id in expected:
            self.assertIsNotNone(shapes[element_id].find(DC + "Bounds"), element_id)
        for flow in process.findall(BPMN + "sequenceFlow"):
            self.assertGreaterEqual(len(edges[flow.get("id")].findall(DI + "waypoint")), 2)

    def test_pool_and_lanes_are_horizontal_and_the_exclusive_marker_is_visible(self):
        figure = sample_bpmn()
        root = self.parse(figure)
        plane = root.find(BPMNDI + "BPMNDiagram/" + BPMNDI + "BPMNPlane")
        shapes = {shape.get("bpmnElement"): shape for shape in plane.findall(BPMNDI + "BPMNShape")}
        participant = root.find(BPMN + "collaboration/" + BPMN + "participant").get("id")
        self.assertEqual(shapes[participant].get("isHorizontal"), "true")
        for lane in root.iter(BPMN + "lane"):
            self.assertEqual(shapes[lane.get("id")].get("isHorizontal"), "true")
        self.assertEqual(shapes["limite"].get("isMarkerVisible"), "true")

    def test_labels_of_events_and_gateways_and_links_have_bounds(self):
        figure = sample_bpmn()
        root = self.parse(figure)
        plane = root.find(BPMNDI + "BPMNDiagram/" + BPMNDI + "BPMNPlane")
        shapes = {shape.get("bpmnElement"): shape for shape in plane.findall(BPMNDI + "BPMNShape")}
        for name in ("inicio", "analise", "limite", "divide"):
            self.assertIsNotNone(shapes[name].find(BPMNDI + "BPMNLabel/" + DC + "Bounds"), name)
        self.assertIsNone(shapes["envia"].find(BPMNDI + "BPMNLabel"))
        labelled = [edge for edge in plane.findall(BPMNDI + "BPMNEdge") if edge.find(BPMNDI + "BPMNLabel") is not None]
        self.assertEqual(len(labelled), sum(1 for flow in figure["flows"] if flow["label"]))

    def test_tone_has_a_page_token_and_a_text_mark(self):
        figure = sample_bpmn()
        root = self.parse(figure)
        process = root.find(BPMN + "process")
        plane = root.find(BPMNDI + "BPMNDiagram/" + BPMNDI + "BPMNPlane")
        shapes = {shape.get("bpmnElement"): shape for shape in plane.findall(BPMNDI + "BPMNShape")}
        self.assertEqual(process.find(BPMN + "task[@id='move']").get("name"), "Falha: Move para a fila de falhas")
        self.assertEqual(process.find(BPMN + "task[@id='agenda']").get("name"), "Atenção: Agenda o próximo horário")
        self.assertEqual(process.find(BPMN + "endEvent[@id='entregue']").get("name"), "Ok: Entrega concluída")
        self.assertEqual(shapes["move"].get(BIOC + "stroke"), "--bad")
        self.assertEqual(shapes["agenda"].get(BIOC + "stroke"), "--attn-border")
        self.assertEqual(shapes["entregue"].get(BIOC + "stroke"), "--ok")
        self.assertIsNone(shapes["envia"].get(BIOC + "stroke"))

    def test_empty_text_and_label_have_no_name(self):
        figure = bpmn_figure(
            nodes=[bpmn_node("s", "start"), bpmn_node("a"), bpmn_node("b"), bpmn_node("j", "exclusive", text=""), bpmn_node("e", "end")],
            flows=[bpmn_link("s", "a"), bpmn_link("s", "b"), bpmn_link("a", "j"), bpmn_link("b", "j"), bpmn_link("j", "e")],
        )
        root = self.parse(figure)
        process = root.find(BPMN + "process")
        self.assertIsNone(process.find(BPMN + "exclusiveGateway").get("name"))
        self.assertIsNone(process.find(BPMN + "sequenceFlow").get("name"))
        plane = root.find(BPMNDI + "BPMNDiagram/" + BPMNDI + "BPMNPlane")
        shapes = {shape.get("bpmnElement"): shape for shape in plane.findall(BPMNDI + "BPMNShape")}
        self.assertIsNone(shapes["j"].find(BPMNDI + "BPMNLabel"))

    def test_there_is_no_doctype_or_entity_and_no_inline_code_mark(self):
        figure = sample_bpmn()
        figure["nodes"][1]["text"] = "Envia `payload` & registra"
        xml = explain_render._bpmn_xml(figure)
        self.assertNotIn("<!DOCTYPE", xml)
        self.assertNotIn("<!ENTITY", xml)
        self.assertNotIn("`", xml)
        task = ET.fromstring(xml).find(BPMN + "process/" + BPMN + "task[@id='envia']")
        self.assertEqual(task.get("name"), "Envia payload & registra")

    def test_hostile_text_does_not_become_element_or_entity(self):
        baseline = [element.tag for element in self.parse(bpmn_figure()).iter()]
        for text in HOSTILE_XML_TEXTS:
            figure = bpmn_figure(lanes=(text, "B"))
            figure["nodes"][0]["lane"] = text
            figure["nodes"][2]["lane"] = text
            figure["nodes"][1]["text"] = text
            figure["flows"][0]["label"] = text
            xml = explain_render._bpmn_xml(figure)
            self.assertNotIn("<!DOCTYPE", xml, text)
            self.assertNotIn("<!ENTITY", xml, text)
            root = ET.fromstring(xml)
            tags = [element.tag for element in root.iter()]
            self.assertEqual(sorted(set(tags)), sorted(set(baseline + [BPMNDI + "BPMNLabel", DC + "Bounds"])), text)
            self.assertIsNone(root.find(".//*[@id='injetado']"), text)
            task = root.find(BPMN + "process/" + BPMN + "task")
            self.assertNotRegex(task.get("name"), "[\x00-\x08\x0b\x0c\x0e-\x1f￾\n\r]", text)
            self.assertEqual(task.get("name").split(), explain_render._bpmn_text(text).split(), text)

    def test_hostile_token_look_alike_stays_inside_the_name(self):
        figure = bpmn_figure()
        figure["nodes"][1]["text"] = 'bioc:stroke="--ok"'
        xml = explain_render._bpmn_xml(figure)
        self.assertEqual(ET.fromstring(xml).find(BPMN + "process/" + BPMN + "task").get("name"), 'bioc:stroke="--ok"')
        self.assertNotIn('bioc:stroke="--ok"', xml)


class TestRenderBpmn(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None):
        return explain_render.render_html(spec if spec is not None else load_sample(), rng=random.Random(1))

    def csp(self, page):
        return re.search(r'http-equiv="Content-Security-Policy" content="([^"]*)"', page).group(1)

    def script(self, page):
        return re.findall(r"(?s)<script>(.*?)</script>", page)[0]

    def figure(self, page):
        return next(figure for figure in re.findall(r"(?s)<figure.*?</figure>", page) if "fig-bpmn" in figure)

    def test_library_constants_are_exact(self):
        self.assertEqual(explain_render.BPMN_URL, "https://cdn.jsdelivr.net/npm/bpmn-js@18.31.0/dist/bpmn-viewer.production.min.js")
        self.assertRegex(explain_render.BPMN_INTEGRITY, r"^sha384-[A-Za-z0-9+/]{64}$")

    def test_page_with_bpmn_loads_the_script_with_integrity_and_crossorigin(self):
        script = self.script(self.render())
        for fragment in (
            explain_render.BPMN_URL,
            explain_render.BPMN_INTEGRITY,
            "createElement('script')",
            ".integrity =",
            ".crossOrigin = 'anonymous'",
            "new window.BpmnJS(",
            "importXML(",
            "defaultFillColor",
            "defaultStrokeColor",
            "defaultLabelColor",
            "textRenderer",
            "console.error(",
        ):
            self.assertIn(fragment, script, fragment)

    def test_the_viewer_has_no_navigation_module(self):
        script = self.script(self.render())
        for forbidden in ("NavigatedViewer", "zoomScroll", "moveCanvas", "addEventListener('wheel'"):
            self.assertNotIn(forbidden, script, forbidden)
        self.assertIn("bpmn-viewer.production", explain_render.BPMN_URL)

    def test_library_is_only_loaded_by_script_code(self):
        for name, attrs, _ in collect_tags(self.render()):
            self.assertNotIn("src", attrs, name)

    def test_csp_adds_only_the_exact_path_of_the_library(self):
        self.assertEqual(
            self.csp(self.render(only_bpmn())),
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline' "
            + explain_render.BPMN_URL + "; img-src data:",
        )
        self.assertEqual(
            self.csp(self.render()),
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline' "
            + explain_render.MERMAID_BASE + " " + explain_render.MERMAID_ELK_BASE + " " + explain_render.BPMN_URL
            + "; img-src data:",
        )

    def test_page_without_bpmn_does_not_load_the_library(self):
        page = self.render(without_bpmn())
        self.assertNotIn("bpmn", page.lower())
        self.assertEqual(
            self.csp(page),
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline' "
            + explain_render.MERMAID_BASE + " " + explain_render.MERMAID_ELK_BASE + "; img-src data:",
        )

    def test_page_with_only_bpmn_does_not_load_mermaid(self):
        page = self.render(only_bpmn())
        self.assertNotIn("mermaid", page.lower())
        self.assertNotIn("import(", page)
        self.assertNotIn("fig-source", page)

    def test_fallback_shows_by_default_and_the_xml_has_its_own_element(self):
        spec = load_sample()
        figure = self.figure(self.render(spec))
        self.assertIn('<div class="fig-fallback">', figure)
        self.assertNotIn("is-drawn", figure)
        source = re.search(r'(?s)<pre class="fig-bpmn"[^>]* hidden>(.*?)</pre>', figure)
        self.assertIsNotNone(source)
        self.assertEqual(html.unescape(source.group(1)), explain_render._bpmn_xml(sample_bpmn(spec)))

    def test_the_viewbox_comes_from_the_layout(self):
        spec = load_sample()
        layout = explain_render._bpmn_layout(sample_bpmn(spec))
        self.assertIn(
            'data-viewbox="0 0 ' + str(layout["width"]) + " " + str(layout["height"]) + '"',
            self.figure(self.render(spec)),
        )

    def test_fallback_has_lanes_nodes_and_links_with_tone_mark(self):
        figure = self.figure(self.render())
        fallback = figure[figure.index('<div class="fig-fallback">'):]
        for fragment in ("<th>Raia</th>", "<th>De</th>", "<th>Para</th>", "Serviço de reenvio", "Operação", "O destino aceitou?", "nova tentativa"):
            self.assertIn(fragment, fallback, fragment)
        row = next(row for row in re.findall(r"(?s)<tr>.*?</tr>", fallback) if "Move para a fila" in row)
        self.assertRegex(row, r'class="tone-mark">.*icon-wrong.*Falha')

    def test_fallback_goes_through_inline_and_escapes(self):
        spec = load_sample()
        figure = sample_bpmn(spec)
        figure["nodes"][1]["text"] = "Envia `x` <b>y</b>"
        figure["flows"][6]["label"] = "<i>s</i> `k`"
        self.assertEqual(explain_render.validate_spec(spec), [])
        page = self.figure(self.render(spec))
        self.assertIn("Envia <code>x</code> &lt;b&gt;y&lt;/b&gt;", page)
        self.assertIn("&lt;i&gt;s&lt;/i&gt; <code>k</code>", page)

    def test_a_join_without_text_has_a_name_in_the_fallback(self):
        spec = load_sample()
        spec["chapters"][1]["figures"] = [
            bpmn_figure(
                nodes=[bpmn_node("s", "start"), bpmn_node("p", "parallel", text="Divide"), bpmn_node("a"), bpmn_node("b"), bpmn_node("j", "exclusive", text=""), bpmn_node("e", "end")],
                flows=[bpmn_link("s", "p"), bpmn_link("p", "a"), bpmn_link("p", "b"), bpmn_link("a", "j"), bpmn_link("b", "j"), bpmn_link("j", "e")],
            )
        ]
        self.assertEqual(explain_render.validate_spec(spec), [])
        figure = self.figure(self.render(spec))
        self.assertIn("<td>Junção</td>", figure[figure.index('<div class="fig-fallback">'):])

    def test_hostile_text_does_not_become_markup(self):
        baseline = [n for n, _, _ in collect_tags(self.render())].count("svg")
        for text in HOSTILE_XML_TEXTS + HOSTILE_MERMAID_TEXTS:
            spec = load_sample()
            figure = sample_bpmn(spec)
            figure["nodes"][1]["text"] = text
            figure["flows"][6]["label"] = "<script>x</script>"
            self.assertEqual(explain_render.validate_spec(spec), [], text)
            page = self.render(spec)
            self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=baseline, allowed_iframes=1)
            self.assertNotIn("<script>x", page)
            source = re.search(r'(?s)<pre class="fig-bpmn"[^>]* hidden>(.*?)</pre>', page).group(1)
            ET.fromstring(html.unescape(source))

    def test_figure_failures_are_independent(self):
        script = self.script(self.render())
        self.assertNotIn("Promise.all", script)
        loader = script[script.index("createElement('script')"):]
        self.assertIn("onerror", loader)
        self.assertIn("import('" + explain_render.MERMAID_URL + "')", script)
        self.assertIn("querySelector('.fig-source')", script)

    def test_failure_returns_to_the_fallback_and_warnings_count_as_failure(self):
        script = self.script(self.render(only_bpmn()))
        failure = script[script.index(".catch(function (error) {"):]
        failure = failure[:failure.index("});")]
        self.assertIn(".remove()", failure)
        self.assertIn("classList.remove('is-drawn')", failure)
        self.assertIn("console.error(", failure)
        self.assertIn("warnings.length", script)

    def test_redraws_when_the_theme_changes(self):
        script = self.script(self.render(only_bpmn()))
        self.assertIn("prefers-color-scheme: dark", script)
        self.assertIn("attributeFilter: ['data-theme']", script)
        self.assertIn(".destroy()", script)

    def test_small_text_scrolls_inside_the_container(self):
        page = self.render(only_bpmn())
        self.assertIn("MINIMUM_TEXT_PX = 12", self.script(page))
        self.assertIn("style.minWidth", self.script(page))
        self.assertIn(".fig-drawn { overflow-x: auto;", page)

    def test_the_mark_of_the_viewer_is_kept_visible(self):
        page = self.render()
        rule = re.search(r"\.fig-drawn \.bjs-powered-by \{([^}]*)\}", page).group(1)
        for forbidden in ("display", "visibility", "opacity"):
            self.assertNotIn(forbidden, rule)
        self.assertIn("background: #ffffff", rule)
        self.assertNotIn("saveSVG", page)


class TestRenderConfluenceBpmn(HostileContentChecks, unittest.TestCase):
    def render(self, spec=None):
        return explain_render.render_confluence(spec if spec is not None else load_sample(), rng=random.Random(1))

    def test_has_table_by_lane_and_links_without_xml_or_script(self):
        fragment = self.render()
        self.assertIn("<h3>Reenvio entre o serviço, o destino e a operação</h3>", fragment)
        lanes = re.search(r"(?s)<table><thead><tr><th>Raia</th>.*?</table>", fragment).group(0)
        for text in ("Serviço de reenvio", "Destino", "Operação", "Falha: Move para a fila de falhas", "O destino aceitou?"):
            self.assertIn(text, lanes)
        self.assertEqual(lanes.count("<tr>"), 1 + len(sample_bpmn()["nodes"]))
        links = re.search(r"(?s)<table><thead><tr><th>De</th><th>Para</th><th>Condição</th></tr></thead>.*?</table>", fragment).group(0)
        self.assertEqual(links.count("<tr>"), 1 + len(sample_bpmn()["flows"]))
        self.assertIn("<td>Agenda o próximo horário</td><td>Envia a mensagem</td><td>nova tentativa</td>", re.sub(r"(?:Atenção|Falha|Ok): ", "", links))
        for forbidden in ("bpmn:", "<script", "<?xml", "fig-fallback", "data-viewbox"):
            self.assertNotIn(forbidden, fragment, forbidden)

    def test_hostile_text_does_not_become_markup(self):
        spec = load_sample()
        sample_bpmn(spec)["nodes"][1]["text"] = "<script>x</script> `c`"
        sample_bpmn(spec)["flows"][6]["label"] = "<script>y</script>"
        self.assertEqual(explain_render.validate_spec(spec), [])
        fragment = self.render(spec)
        self.assertIn("&lt;script&gt;y&lt;/script&gt;", fragment)
        self.assertNoInjectedMarkup(fragment, allowed_scripts=0)
        self.assertIn("&lt;script&gt;x&lt;/script&gt; <code>c</code>", fragment)


class TestRenderConfluenceFigures(unittest.TestCase):
    def render(self, spec=None, seed=1):
        return explain_render.render_confluence(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def test_exit_labels_do_not_change_the_fragment(self):
        spec = load_sample()
        spec["chapters"][1]["figures"][0]["steps"][1]["next_label"] = "abaixo"
        spec["chapters"][1]["figures"][0]["steps"][1]["branch"]["label"] = "no limite"
        self.assertEqual(self.render(spec), self.render())

    def test_flow_fragment_stays_a_plain_list(self):
        self.assertIn(
            "<h3>O que acontece com uma mensagem que falha</h3>"
            "<ol><li><p>A mensagem falha no envio</p></li>"
            "<li><p>A contagem está abaixo do limite?</p><p>Se o limite foi atingido: A mensagem vai para a fila de falhas (Falha)</p></li>"
            "<li><p>O próximo horário é calculado</p></li>"
            "<li><p>Ok: A mensagem é reenviada</p></li></ol>"
            "<p><em>Ao atingir o limite, a mensagem sai do ciclo de reenvio.</em></p>",
            self.render(),
        )

    def test_sequence_is_a_table_de_para_o_que_acontece(self):
        fragment = self.render()
        self.assertIn("<h3>Fluxo entre o serviço, a fila e o destino</h3>", fragment)
        table = re.search(r"(?s)<table><thead><tr><th>De</th><th>Para</th><th>O que acontece</th></tr></thead>.*?</table>", fragment)
        self.assertIsNotNone(table)
        self.assertIn("<tr><td>Serviço de reenvio</td><td>Destino</td><td>Envia a mensagem</td></tr>", table.group(0))
        self.assertEqual(table.group(0).count("<tr>"), 5)

    def test_tone_is_a_plain_word_in_the_confluence_text(self):
        fragment = self.render()
        self.assertIn("<td>Falha: Responde com erro temporário</td>", fragment)
        self.assertIn("<td>Atenção: Soma 1 à contagem de tentativas</td>", fragment)
        self.assertIn("<td>Ok: Agenda o próximo horário</td>", fragment)

    def test_flow_is_a_numbered_list_with_the_branch_in_the_item(self):
        fragment = self.render()
        flow = re.search(r"(?s)<ol><li><p>A mensagem falha no envio</p></li>.*?</ol>", fragment).group(0)
        self.assertEqual(flow.count("<li>"), 4)
        self.assertIn("<li><p>A contagem está abaixo do limite?</p><p>Se o limite foi atingido: A mensagem vai para a fila de falhas (Falha)</p></li>", flow)

    def test_normal_branch_has_no_tone_word(self):
        spec = load_sample()
        spec["chapters"][1]["figures"][0]["steps"][1]["branch"]["tone"] = "normal"
        self.assertIn("<p>Se o limite foi atingido: A mensagem vai para a fila de falhas</p>", self.render(spec))

    def test_caption_follows_and_figures_sit_between_plain_and_body(self):
        fragment = self.render(with_plain(load_sample()))
        self.assertIn("<p><em>", fragment)
        first = fragment[fragment.index("<h2>Intervalo crescente</h2>"):fragment.index("<h2>Fila de falhas</h2>")]
        self.assertLess(first.index("Em termos de negócio"), first.index("<table>"))
        self.assertLess(first.index("<table>"), first.index("Cada falha"))
        second = fragment[fragment.index("<h2>Fila de falhas</h2>"):]
        self.assertLess(second.index("Sem a fila de falhas"), second.index("<ol><li><p>A mensagem falha"))
        self.assertLess(second.index("<ol><li><p>A mensagem falha"), second.index("Ao atingir o limite"))

    def test_collapsed_view_keeps_figures_inside_the_chapter_details(self):
        spec = load_sample()
        spec["view"]["formats"] = ["quiz", "diagram"]
        fragment = self.render(spec)
        block = re.search(r"(?s)<details><summary>Intervalo crescente</summary>.*?</details>", fragment).group(0)
        self.assertIn("<table><thead><tr><th>De</th>", block)

    def test_figure_text_is_escaped(self):
        spec = load_sample()
        spec["chapters"][0]["figures"][0]["steps"][0]["label"] = "<script>x</script> [c](javascript:y) `k`"
        spec["chapters"][0]["figures"][0]["title"] = "<img src=x onerror=y>"
        spec["chapters"][1]["figures"][0]["steps"][1]["branch"]["when"] = "<b>q</b>"
        fragment = self.render(spec)
        for bad in ("<script>x", "<img", "<b>q", 'href="javascript'):
            self.assertNotIn(bad, fragment)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", fragment)
        self.assertIn("<code>k</code>", fragment)

    def test_no_classes_styles_or_svgs_in_the_fragment(self):
        fragment = self.render(fully_populated())
        for forbidden in ("<svg", 'class="', "style=", "<figure"):
            self.assertNotIn(forbidden, fragment)


class TestValidateInteractive(unittest.TestCase):
    def assertHasError(self, spec, prefix):
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any(e.startswith(prefix) for e in errors), f"nenhum erro começa com {prefix!r}: {errors}")

    def test_forbidden_network_constructs_are_rejected_in_every_field(self):
        terms = ("<iframe", "<frame", "<object", "<embed", "<link", "<meta", "<base", "RTCPeerConnection", "RTCDataChannel", "preconnect", "dns-prefetch", "prefetch")
        for term in terms:
            for field in ("html", "css", "js"):
                for text in (term, term.upper()):
                    with self.subTest(term=term, field=field, text=text):
                        spec = with_interaction(sample_interaction(**{field: "a " + text + " b"}))
                        errors = explain_render.validate_spec(spec)
                        self.assertTrue(
                            any(e.startswith(f"chapters[0].interactive[0].{field}") and term.lower() in e.lower() for e in errors),
                            errors,
                        )

    def test_tags_need_a_word_boundary(self):
        for code in ("i<objects.length", "i<frames.length", "a<embedded", "x <iframes"):
            with self.subTest(code=code):
                spec = with_interaction(sample_interaction(js="for (var i=0;" + code + ";i++) {}"))
                self.assertEqual(explain_render.validate_spec(spec), [], code)
        for code in ("<iframe", "<iframe>", "<frame ", "<frame>", "<object>", "<OBJECT data=x>", "<embed/>", "<embed src=x>", '<link rel="&#112;reconnect">', "<meta http-equiv=refresh>", '<base href="x">'):
            with self.subTest(code=code):
                spec = with_interaction(sample_interaction(html="a " + code + " b"))
                self.assertNotEqual(explain_render.validate_spec(spec), [], code)

    def test_legitimate_snippet_with_neighbor_words_passes(self):
        item = sample_interaction(
            html='<button type="button" id="b">Objeto e quadro</button><p id="s"></p>',
            js="var objeto = {frame: 1}; document.getElementById('s').textContent = String(objeto.frame);",
        )
        self.assertEqual(explain_render.validate_spec(with_interaction(item)), [])

    def test_interactive_is_a_known_format(self):
        self.assertIn("interactive", explain_render.FORMATS)

    def test_valid_interaction_passes(self):
        self.assertEqual(explain_render.validate_spec(with_interaction()), [])

    def test_field_is_optional_without_the_format(self):
        spec = without_interaction(load_sample())
        self.assertEqual(explain_render.validate_spec(spec), [])
        spec["chapters"][0]["interactive"] = []
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_interaction_without_the_format_is_rejected(self):
        spec = with_interaction()
        spec["view"]["formats"].remove("interactive")
        self.assertHasError(spec, "chapters[0].interactive")

    def test_format_without_any_interaction_is_rejected(self):
        spec = with_interaction()
        spec["chapters"][0]["interactive"] = []
        self.assertHasError(spec, "chapters: com interactive em view.formats")

    def test_field_must_be_a_list_of_objects(self):
        for bad in ("x", 3, {"title": "t"}):
            spec = with_interaction()
            spec["chapters"][0]["interactive"] = bad
            self.assertHasError(spec, "chapters[0].interactive")
        spec = with_interaction()
        spec["chapters"][0]["interactive"] = ["x"]
        self.assertHasError(spec, "chapters[0].interactive[0]")

    def test_every_field_is_required_text(self):
        for key in ("title", "caption", "description", "html", "css", "js"):
            spec = with_interaction()
            del spec["chapters"][0]["interactive"][0][key]
            self.assertHasError(spec, f"chapters[0].interactive[0].{key}")
            spec = with_interaction(sample_interaction(**{key: 3}))
            self.assertHasError(spec, f"chapters[0].interactive[0].{key}")

    def test_title_description_and_js_must_not_be_empty(self):
        for key in ("title", "description", "js"):
            spec = with_interaction(sample_interaction(**{key: "  "}))
            self.assertHasError(spec, f"chapters[0].interactive[0].{key}")

    def test_caption_html_and_css_may_be_empty(self):
        spec = with_interaction(sample_interaction(caption="", html="", css=""))
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_code_size_limit_is_the_sum_of_the_three_fields_in_bytes(self):
        limit = explain_render.INTERACTIVE_MAX_BYTES
        self.assertEqual(limit, 30 * 1024)
        third = limit // 3
        exact = sample_interaction(html="a" * third, css="b" * third, js="c" * (limit - 2 * third))
        self.assertEqual(explain_render.validate_spec(with_interaction(exact)), [])
        over = sample_interaction(html="a" * third, css="b" * third, js="c" * (limit - 2 * third + 1))
        self.assertHasError(with_interaction(over), "chapters[0].interactive[0]: html, css e js")
        accented = sample_interaction(html="", css="", js="ã" * (limit // 2 + 1))
        self.assertHasError(with_interaction(accented), "chapters[0].interactive[0]: html, css e js")

    def test_size_of_invalid_unicode_does_not_raise(self):
        spec = with_interaction(sample_interaction(js="\ud800"))
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_the_word_aula_is_rejected_in_displayed_text(self):
        for key in ("title", "caption", "description"):
            spec = with_interaction(sample_interaction(**{key: "Veja nesta aula"}))
            self.assertHasError(spec, f"chapters[0].interactive[0].{key}")

    def test_reference_cited_only_in_the_description_counts_as_shown(self):
        spec = with_interaction(sample_interaction(description="Regra de `services/novo.py`."))
        spec["references"].append({"label": "services/novo.py", "url": "https://git.example.com/novo.py"})
        self.assertEqual(explain_render.validate_spec(spec), [])

    def test_reference_cited_only_in_the_code_does_not_count(self):
        spec = with_interaction(sample_interaction(js="var a = 'services/novo.py';"))
        spec["references"].append({"label": "services/novo.py", "url": "https://git.example.com/novo.py"})
        self.assertHasError(spec, "references[2].label")

    def test_malformed_field_does_not_break_the_reference_check(self):
        spec = with_interaction()
        spec["chapters"][0]["interactive"] = 3
        self.assertHasError(spec, "chapters[0].interactive")


class TestRenderInteractive(HostileContentChecks, unittest.TestCase):
    INNER_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"

    def render(self, spec=None, seed=1):
        return explain_render.render_html(spec if spec is not None else with_interaction(), rng=random.Random(seed))

    def frames(self, page):
        return [attrs for name, attrs, _ in collect_tags(page) if name == "iframe"]

    def block(self, page):
        return re.search(r'(?s)<div class="interactive">.*?</div>', page).group(0)

    def test_frame_is_sandboxed_without_same_origin(self):
        frames = self.frames(self.render())
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["sandbox"], "allow-scripts")
        self.assertNotIn("allow-same-origin", self.render())
        self.assertEqual(frames[0]["title"], "Simular as tentativas")

    def test_document_carries_the_inner_csp_before_any_authored_content(self):
        source = self.frames(self.render())[0]["srcdoc"]
        meta = '<meta http-equiv="Content-Security-Policy" content="' + self.INNER_CSP + '">'
        self.assertIn(meta, source)
        item = sample_interaction()
        positions = [source.index(meta), source.index(item["css"]), source.index(item["html"]), source.index(item["js"])]
        self.assertEqual(positions, sorted(positions))

    def test_document_has_the_page_colour_tokens_in_both_themes(self):
        source = self.frames(self.render())[0]["srcdoc"]
        self.assertIn(explain_render.COLOR_TOKENS_CSS, source)
        self.assertIn("@media (prefers-color-scheme: dark)", source)
        self.assertIn("--bg: #0d1117", source)
        self.assertTrue(explain_render.PAGE_CSS.startswith(explain_render.COLOR_TOKENS_CSS))

    def test_height_report_runs_before_the_authored_content(self):
        source = self.frames(self.render())[0]["srcdoc"]
        self.assertIn("postMessage", source)
        self.assertIn("ResizeObserver", source)
        self.assertLess(source.index("postMessage"), source.index(sample_interaction()["css"]))

    def test_authored_code_cannot_close_the_attribute_or_reach_the_page(self):
        payloads = (
            '"></iframe><script>x</script>',
            "'></iframe><script>x</script>",
            '&quot;></iframe><script>x</script>',
            "</script></body></html><img src=x onerror=y>",
            "<!--",
            "]]>",
        )
        for payload in payloads:
            for key in ("html", "css", "js"):
                item = sample_interaction(**{key: payload})
                spec = with_interaction(item)
                self.assertEqual(explain_render.validate_spec(spec), [], payload)
                page = self.render(spec)
                self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=self.baseline_svgs(), allowed_iframes=1)
                self.assertNotIn("<script>x", page)
                self.assertIn(payload, self.frames(page)[0]["srcdoc"], payload)

    def baseline_svgs(self):
        return [name for name, _, _ in collect_tags(self.render())].count("svg")

    def test_webrtc_is_removed_before_the_authored_content(self):
        source = self.frames(self.render())[0]["srcdoc"]
        for name in ("RTCPeerConnection", "webkitRTCPeerConnection", "RTCDataChannel"):
            self.assertIn("'" + name + "'", source)
            self.assertLess(source.index("'" + name + "'"), source.index(sample_interaction()["css"]))
        self.assertIn("delete window[name]", source)
        self.assertLess(source.index("delete window[name]"), source.index("postMessage"))

    def test_frame_title_has_no_inline_markup(self):
        cases = (
            ("**Forte** e *leve*", "Forte e leve"),
            ("Usa `next_attempt`", "Usa next_attempt"),
            ("[Regra](https://example.com/r)", "Regra"),
            ("<b>literal</b> & \"aspas\"", '<b>literal</b> & "aspas"'),
        )
        for title, expected in cases:
            page = self.render(with_interaction(sample_interaction(title=title)))
            self.assertEqual(self.frames(page)[0]["title"], expected, title)
            self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=self.baseline_svgs(), allowed_iframes=1)

    def test_srcdoc_has_no_raw_markup_or_quote(self):
        page = self.render()
        raw = re.search(r'srcdoc="([^"]*)"', page).group(1)
        for character in "<>'":
            self.assertNotIn(character, raw)

    def test_text_fields_are_escaped(self):
        item = sample_interaction(title="<b>t</b>", caption="<i>c</i>", description="<u>d</u> <script>x</script>")
        page = self.render(with_interaction(item))
        block = self.block(page)
        self.assertIn("&lt;b&gt;t&lt;/b&gt;", block)
        self.assertIn("&lt;i&gt;c&lt;/i&gt;", block)
        self.assertIn("&lt;u&gt;d&lt;/u&gt;", block)
        self.assertNotIn("<script>x", page)
        self.assertNoInjectedMarkup(page, allowed_scripts=1, allowed_svgs=self.baseline_svgs(), allowed_iframes=1)

    def test_description_comes_after_the_frame_and_links_references(self):
        item = sample_interaction(description="Veja `services/resend.py` e **observe**.")
        block = self.block(self.render(with_interaction(item)))
        self.assertLess(block.index("<iframe"), block.index('class="interactive-description"'))
        description = re.search(r'(?s)<p class="interactive-description">.*?</p>', block).group(0)
        self.assertIn("<strong>observe</strong>", description)
        self.assertIn('href="https://git.example.com/org/repo/blob/0a1b2c3/services/resend.py"', description)

    def test_empty_caption_is_omitted(self):
        block = self.block(self.render(with_interaction(sample_interaction(caption=""))))
        self.assertNotIn("interactive-caption", block)

    def test_interaction_comes_after_the_body_and_before_the_evidence(self):
        page = self.render()
        chapter = re.search(r'(?s)id="ch-intervalo-crescente".*?</section>', page).group(0)
        positions = [chapter.index("sobrevive a reinícios"), chapter.index('class="interactive"'), chapter.index('class="evidence"')]
        self.assertEqual(positions, sorted(positions))

    def test_collapsed_chapter_keeps_the_interaction_inside_the_details(self):
        spec = with_interaction()
        spec["view"]["formats"] = ["quiz", "diagram", "interactive"]
        block = re.search(r'(?s)<details class="chapter" id="ch-intervalo-crescente".*?</details>\s*<details class="chapter"', self.render(spec)).group(0)
        self.assertIn("<iframe", block)

    def test_page_listens_for_the_height_of_its_own_frames_only(self):
        script = re.search(r"(?s)<script>(.*?)</script>", self.render()).group(1)
        self.assertIn("addEventListener('message'", script)
        self.assertIn("contentWindow === event.source", script)
        self.assertIn("typeof height !== 'number'", script)
        self.assertIn("MAX_HEIGHT_PX = 1200", script)
        self.assertIn("Math.min(", script)

    def test_page_without_interaction_has_no_frame_nor_listener(self):
        page = self.render(without_interaction(load_sample()))
        self.assertNotIn("<iframe", page)
        self.assertNotIn("srcdoc", page)
        self.assertNotIn("addEventListener('message'", page)

    def test_interaction_does_not_count_as_a_figure(self):
        spec = with_interaction()
        for chapter in spec["chapters"]:
            chapter["figures"] = []
        spec["view"]["formats"].remove("diagram")
        page = self.render(spec)
        self.assertNotIn("<figure", page)
        self.assertNotIn("cdn.jsdelivr.net", page)
        self.assertIn('content="' + explain_render.CSP + '"', page)

    def test_page_csp_does_not_change_with_an_interaction(self):
        page = self.render()
        self.assertIn('content="' + explain_render._page_csp(True, True) + '"', page)


class TestRenderConfluenceInteractive(HostileContentChecks, unittest.TestCase):
    def render(self, spec):
        return explain_render.render_confluence(spec, rng=random.Random(1))

    def test_shows_title_and_description_without_active_content(self):
        item = sample_interaction()
        fragment = self.render(with_interaction(item))
        self.assertIn("<h3>" + item["title"] + "</h3>", fragment)
        self.assertIn(item["description"], fragment)
        for forbidden in ("<iframe", "<script", "srcdoc", item["js"], "<button"):
            self.assertNotIn(forbidden, fragment)
        self.assertNoInjectedMarkup(fragment, allowed_scripts=0)

    def test_text_is_escaped_and_references_are_linked(self):
        item = sample_interaction(title="<b>t</b>", description="<script>x</script> `services/resend.py`")
        fragment = self.render(with_interaction(item))
        self.assertIn("&lt;b&gt;t&lt;/b&gt;", fragment)
        self.assertNotIn("<script", fragment)
        self.assertIn('href="https://git.example.com/org/repo/blob/0a1b2c3/services/resend.py"', fragment)

    def test_interaction_comes_after_the_body_and_before_the_evidence(self):
        fragment = self.render(with_interaction())
        positions = [fragment.index("sobrevive a reinícios"), fragment.index("Simular as tentativas"), fragment.index("<h3>Evidências</h3>")]
        self.assertEqual(positions, sorted(positions))


class TestResultBlock(unittest.TestCase):
    def test_result_title_is_not_repeated_in_the_score_line(self):
        page = explain_render.render_html(load_sample(), rng=random.Random(1))
        visible = re.sub(r"(?s)<script>.*?</script>", "", page)
        self.assertEqual(visible.count("Resultado"), 2)
        templates = 'data-one="{correct} de {total} correta" data-many="{correct} de {total} corretas"'
        self.assertIn('<h3>Resultado</h3><p id="quiz-score" data-role="score" ' + templates + ">0 de 3 corretas</p>", visible)
        self.assertIn('<h3>Resultado</h3><p id="quiz-score-finais" data-role="score" ' + templates + ">0 de 1 correta</p>", visible)
        script = re.search(r"(?s)<script>(.*?)</script>", page).group(1)
        self.assertNotIn("'Resultado: '", script)
        self.assertIn("getAttribute(questions.length === 1 ? 'data-one' : 'data-many')", script)

    def test_script_has_no_counted_alias(self):
        self.assertNotIn("counted", explain_render.PAGE_JS)


class TestFinalQuiz(unittest.TestCase):
    def errors(self, spec):
        return explain_render.validate_spec(spec)

    def assertHasError(self, spec, prefix):
        errors = self.errors(spec)
        self.assertTrue(any(e.startswith(prefix) for e in errors), f"nenhum erro começa com {prefix!r}: {errors}")

    def render(self, spec=None, seed=1):
        return explain_render.render_html(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def confluence(self, spec=None, seed=1):
        return explain_render.render_confluence(spec if spec is not None else load_sample(), rng=random.Random(seed))

    def markup(self, page):
        return re.sub(r"(?s)<(script|style)>.*?</\1>", "", page)

    def question(self, text, axis="purpose"):
        question = copy.deepcopy(load_sample()["chapters"][0]["quiz"][0])
        question["question"] = text
        question["axis"] = axis
        return question

    def only_final(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["quiz"] = []
        spec["chapters"][1]["final_quiz"] = [
            self.question("Primeira situação nova?", "purpose"),
            self.question("Segunda situação nova?", "implementation"),
            self.question("Terceira situação nova?", "change"),
        ]
        return spec

    def only_initial(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            chapter["final_quiz"] = []
        return spec

    def neither(self):
        spec = self.only_initial()
        for chapter in spec["chapters"]:
            chapter["quiz"] = []
        return spec

    def test_final_quiz_is_required_and_must_be_a_list(self):
        spec = load_sample()
        del spec["chapters"][1]["final_quiz"]
        self.assertHasError(spec, "chapters[1].final_quiz")
        for bad in (None, "x", {}, 3):
            spec = load_sample()
            spec["chapters"][0]["final_quiz"] = bad
            self.assertHasError(spec, "chapters[0].final_quiz")

    def test_each_final_question_is_validated_like_an_initial_one(self):
        spec = load_sample()
        spec["chapters"][1]["final_quiz"][0]["options"].pop()
        spec["chapters"][1]["final_quiz"][0]["options"].pop()
        self.assertHasError(spec, "chapters[1].final_quiz[0]")
        spec = load_sample()
        spec["chapters"][1]["final_quiz"][0]["axis"] = "x"
        self.assertHasError(spec, "chapters[1].final_quiz[0].axis")
        spec = load_sample()
        spec["chapters"][1]["final_quiz"] = ["x"]
        self.assertHasError(spec, "chapters[1].final_quiz[0]")

    def test_quiz_format_needs_a_question_in_one_of_the_blocks(self):
        self.assertEqual(self.errors(self.only_initial()), [])
        self.assertEqual(self.errors(self.only_final()), [])
        self.assertHasError(self.neither(), "chapters")

    def test_axis_coverage_is_checked_per_block(self):
        spec = load_sample()
        spec["chapters"][1]["final_quiz"] = [
            self.question("Primeira situação nova?", "purpose"),
            self.question("Segunda situação nova?", "purpose"),
            self.question("Terceira situação nova?", "change"),
        ]
        self.assertHasError(spec, "chapters")
        self.assertIn("implementation", " ".join(self.errors(spec)))
        spec = self.only_final()
        spec["chapters"][1]["final_quiz"][1]["axis"] = "purpose"
        self.assertHasError(spec, "chapters")

    def test_small_blocks_need_no_axis_coverage(self):
        spec = load_sample()
        spec["chapters"][1]["final_quiz"] = [self.question("Situação nova?", "change"), self.question("Outra situação?", "change")]
        self.assertEqual(self.errors(spec), [])

    def test_final_statement_equal_to_an_initial_one_is_an_error(self):
        spec = load_sample()
        initial = spec["chapters"][0]["quiz"][0]["question"]
        spec["chapters"][1]["final_quiz"][0]["question"] = "  " + initial.upper().replace(" ", "  ") + "\n"
        self.assertHasError(spec, "chapters[1].final_quiz[0].question")

    def test_distinct_statements_are_accepted(self):
        self.assertEqual(self.errors(load_sample()), [])

    def test_final_quiz_text_goes_through_the_aula_phrase_check(self):
        for setter, prefix in (
            (lambda s: s["chapters"][1]["final_quiz"][0].update(question="Em esta aula?"), "chapters[1].final_quiz[0].question"),
            (lambda s: s["chapters"][1]["final_quiz"][0]["options"][0].update(text="nesta aula"), "chapters[1].final_quiz[0].options[0].text"),
            (lambda s: s["chapters"][1]["final_quiz"][0]["options"][0].update(explanation="dessa aula"), "chapters[1].final_quiz[0].options[0].explanation"),
        ):
            spec = load_sample()
            setter(spec)
            self.assertHasError(spec, prefix)

    def test_label_only_in_final_quiz_is_an_error(self):
        ref = {"label": "PROJ-9999", "url": "https://tickets.example.com/PROJ-9999"}
        for setter in (
            lambda s: s["chapters"][1]["final_quiz"][0].update(question="O que é PROJ-9999?"),
            lambda s: s["chapters"][1]["final_quiz"][0]["options"][0].update(text="PROJ-9999"),
            lambda s: s["chapters"][1]["final_quiz"][0]["options"][0].update(explanation="Veja PROJ-9999."),
        ):
            spec = load_sample()
            spec["references"].append(ref)
            setter(spec)
            self.assertHasError(spec, "references[2].label")

    def test_final_block_is_never_linked(self):
        spec = load_sample()
        spec["chapters"][1]["final_quiz"][0]["question"] = "O que services/resend.py faz?"
        page = self.render(spec)
        block = page[page.index('id="perguntas-finais"'):page.index('id="fechamento"')]
        self.assertNotIn("blob/0a1b2c3", block)
        self.assertNotIn("_blank", block)

    def test_the_four_presence_cases_in_html(self):
        both = self.render()
        self.assertIn('id="perguntas"', both)
        self.assertIn('id="perguntas-finais"', both)
        initial = self.render(self.only_initial())
        self.assertIn('id="perguntas"', initial)
        self.assertNotIn("perguntas-finais", self.markup(initial))
        self.assertNotIn("Perguntas finais", initial)
        final = self.render(self.only_final())
        self.assertNotIn('id="perguntas"', final)
        self.assertNotIn('href="#perguntas"', final)
        self.assertIn('id="perguntas-finais"', final)
        neither_formats = load_sample()
        neither_formats["view"]["formats"] = ["text"]
        text_only = self.render(neither_formats)
        self.assertNotIn("perguntas", self.markup(text_only))
        self.assertNotIn("data-quiz-block", self.markup(text_only))

    def test_final_block_sits_after_the_last_chapter_and_before_the_closing(self):
        page = self.render()
        last = page.index('id="ch-fila-de-falhas"')
        self.assertLess(last, page.index('id="perguntas-finais"'))
        self.assertLess(page.index('id="perguntas-finais"'), page.index('id="fechamento"'))
        self.assertRegex(page, r'<section[^>]* id="perguntas-finais"')

    def test_final_questions_render_only_in_the_final_block(self):
        spec = load_sample()
        page = self.render(spec)
        question = spec["chapters"][1]["final_quiz"][0]["question"]
        self.assertEqual(page.count(question), 1)
        self.assertGreater(page.index(question), page.index('id="perguntas-finais"'))
        initial = page[page.index('id="perguntas"'):page.index('class="insight"')]
        self.assertNotIn(question, initial)
        self.assertEqual(page.count('class="question"'), 4)

    def test_hints_depend_on_the_final_block(self):
        both = self.render()
        initial = both[both.index('id="perguntas"'):both.index('class="insight"')]
        self.assertIn("Tente responder antes de ler os capítulos. As perguntas finais avaliam o que você leu.", initial)
        self.assertNotIn("você pode refazer", initial)
        final = both[both.index('id="perguntas-finais"'):both.index('id="fechamento"')]
        self.assertIn("Responda depois de ler os capítulos.", final)
        alone = self.render(self.only_initial())
        self.assertIn("Tente responder antes de ler os capítulos. Depois da leitura, você pode refazer as perguntas.", alone)
        self.assertNotIn("As perguntas finais avaliam", alone)

    def test_toc_has_its_own_entry_for_the_final_block(self):
        page = self.render()
        toc = page[page.index('class="toc"'):page.index("</nav>")]
        self.assertIn('<a href="#perguntas-finais">Perguntas finais</a>', toc)
        self.assertLess(toc.index("#ch-fila-de-falhas"), toc.index("#perguntas-finais"))
        self.assertLess(toc.index("#perguntas-finais"), toc.index("#fechamento"))
        self.assertNotIn("perguntas-finais", self.markup(self.render(self.only_initial())))

    def test_ids_are_unique_and_input_names_are_unique_per_question(self):
        page = self.render(fully_populated())
        tags = collect_tags(page)
        ids = [attrs["id"] for _, attrs, _ in tags if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        names = [attrs["name"] for name, attrs, _ in tags if name == "input"]
        self.assertEqual(len(names), 13)
        self.assertEqual(len(set(names)), 4)

    def test_each_block_has_its_own_result_and_review_list(self):
        page = self.render()
        initial = page[page.index('id="perguntas"'):page.index('class="insight"')]
        final = page[page.index('id="perguntas-finais"'):page.index('id="fechamento"')]
        self.assertIn("0 de 3 corretas", initial)
        self.assertIn("Respondidas: 0 de 3", initial)
        self.assertIn("0 de 1 correta<", final)
        self.assertNotIn("1 corretas", final)
        self.assertIn("Respondida: 0 de 1", final)
        for block in (initial, final):
            self.assertIn('data-role="score" data-one="{correct} de {total} correta" data-many="{correct} de {total} corretas"', block)
            self.assertIn('data-role="answered" data-one="Respondida: {answered} de {total}" data-many="Respondidas: {answered} de {total}"', block)
        self.assertEqual(initial.count("data-review-chapter"), 2)
        self.assertEqual(final.count("data-review-chapter"), 1)
        self.assertIn('data-review-chapter="fila-de-falhas"', final)
        self.assertNotIn('data-review-chapter="intervalo-crescente"', final)
        self.assertEqual(final.count("Todas as respostas certas na última tentativa."), 1)
        self.assertEqual(initial.count("Todas as respostas certas na última tentativa."), 1)
        self.assertEqual(final.count("Capítulos a rever"), 1)

    def test_blocks_are_marked_for_the_script(self):
        page = self.render()
        self.assertEqual(self.markup(page).count("data-quiz-block"), 2)
        for name, attrs, ancestors in collect_tags(page):
            if name == "input":
                self.assertTrue(set(ancestors) & {"details", "section"})

    def test_script_scores_each_block_separately(self):
        script = explain_render.PAGE_JS
        self.assertIn("data-quiz-block", script)
        self.assertNotIn("getElementById('quiz-", script)
        self.assertNotIn("document.querySelectorAll('.question')", script)
        self.assertNotIn("document.querySelectorAll('[data-review-chapter]')", script)
        self.assertIn("block.querySelectorAll('.question')", script)
        self.assertIn("block.querySelectorAll('[data-review-chapter]')", script)
        self.assertIn("getAttribute(questions.length === 1 ? 'data-one' : 'data-many')", script)

    def test_result_elements_are_found_by_role_inside_each_block(self):
        page = self.render()
        for block in (page[page.index('id="perguntas"'):page.index('class="insight"')], page[page.index('id="perguntas-finais"'):page.index('id="fechamento"')]):
            for role in ("score", "answered", "approved", "review"):
                self.assertEqual(block.count('data-role="' + role + '"'), 1)

    def test_print_and_open_handlers_still_cover_the_final_block(self):
        self.assertIn("beforeprint", explain_render.PAGE_JS)
        self.assertIn("a[href^=\"#\"]", explain_render.PAGE_JS.replace("'", '"'))
        self.assertIn("button { display: none !important; }", explain_render.PAGE_CSS)
        self.assertIn("#perguntas-finais", explain_render.PAGE_CSS)

    def test_review_links_in_the_final_block_point_to_collapsed_chapters(self):
        spec = load_sample()
        spec["view"]["formats"] = ["quiz"]
        page = self.render(spec)
        final = page[page.index('id="perguntas-finais"'):page.index('id="fechamento"')]
        self.assertIn('<a href="#ch-fila-de-falhas">Revisar o capítulo: Fila de falhas</a>', final)
        self.assertRegex(page, r'<details[^>]* id="ch-fila-de-falhas"')

    def test_confluence_has_the_final_section_before_the_closing(self):
        spec = load_sample()
        fragment = self.confluence(spec)
        question = spec["chapters"][1]["final_quiz"][0]["question"]
        self.assertEqual(fragment.count("<h2>Perguntas finais</h2>"), 1)
        self.assertLess(fragment.index("<h2>Fila de falhas</h2>"), fragment.index("<h2>Perguntas finais</h2>"))
        self.assertLess(fragment.index("<h2>Perguntas finais</h2>"), fragment.index("<h2>Fechamento</h2>"))
        self.assertEqual(fragment.count(question), 1)
        self.assertGreater(fragment.index(question), fragment.index("<h2>Perguntas finais</h2>"))
        self.assertEqual(fragment.count("<details><summary>Resposta</summary>"), 4)
        self.assertEqual([int(n) for n in re.findall(r'<ol start="(\d+)">', fragment)], [1, 2, 3, 1])

    def test_confluence_omits_absent_blocks(self):
        alone = self.confluence(self.only_initial())
        self.assertNotIn("Perguntas finais", alone)
        self.assertIn("<h2>Perguntas</h2>", alone)
        final = self.confluence(self.only_final())
        self.assertNotIn("<h2>Perguntas</h2>", final)
        self.assertIn("<h2>Perguntas finais</h2>", final)

    def test_hostile_text_in_the_final_block_is_escaped(self):
        spec = load_sample()
        spec["chapters"][1]["final_quiz"][0]["question"] = "<script>x</script> situação?"
        spec["chapters"][1]["final_quiz"][0]["options"][0]["text"] = '"><img src=x onerror=y>'
        for output in (self.render(spec), self.confluence(spec)):
            self.assertNotIn("<script>x", output)
            self.assertNotIn("<img", output)


class TestQuestionInference(unittest.TestCase):
    NOTE = '<p class="question-note"><span class="tag">Inferência</span> por leitura de <code>config.py</code></p>'

    def errors(self, spec):
        return explain_render.validate_spec(spec)

    def with_inference(self, value="por leitura de `config.py`", block="quiz"):
        spec = load_sample()
        question = spec["chapters"][0]["quiz"][0]
        if block == "final_quiz":
            question = copy.deepcopy(question)
            question["question"] = "Situação nova para o reenvio?"
            spec["chapters"][1]["final_quiz"] = [question]
        question["inference"] = value
        return spec, question

    def test_sample_with_inference_is_valid(self):
        self.assertEqual(self.errors(load_sample()), [])

    def test_html_renders_the_note_before_the_prompt_in_both_blocks(self):
        for block in ("quiz", "final_quiz"):
            spec, question = self.with_inference(block=block)
            page = explain_render.render_html(spec, rng=random.Random(1))
            note = self.NOTE
            self.assertIn(note + '<p class="prompt">' + question["question"], page, block)

    def test_confluence_renders_the_note_as_its_own_paragraph_before_the_prompt(self):
        for block in ("quiz", "final_quiz"):
            spec, question = self.with_inference(block=block)
            fragment = explain_render.render_confluence(spec, rng=random.Random(1))
            self.assertIn("<p>Inferência por leitura de <code>config.py</code></p><p>" + question["question"], fragment, block)
        self.assertNotIn("question-note", fragment)

    def test_question_without_the_field_has_no_note(self):
        spec = load_sample()
        for chapter in spec["chapters"]:
            for key in ("quiz", "final_quiz"):
                for question in chapter[key]:
                    question.pop("inference", None)
        page = explain_render.render_html(spec, rng=random.Random(1))
        self.assertNotIn('<p class="question-note">', page)
        self.assertNotIn("<li><p>Inferência", explain_render.render_confluence(spec, rng=random.Random(1)))

    def test_never_on_an_option(self):
        spec, _ = self.with_inference()
        page = explain_render.render_html(spec, rng=random.Random(1))
        options = re.findall(r'<ul class="options">.*?</ul>', page, re.S)
        self.assertTrue(all("question-note" not in block and "Inferência" not in block for block in options))

    def test_invalid_values_report_the_field_path(self):
        for value in ("", "   ", 3, ["x"], " por leitura de `a.py`", "por leitura de `a.py` "):
            spec, _ = self.with_inference(value)
            self.assertTrue(any(e.startswith("chapters[0].quiz[0].inference") for e in self.errors(spec)), repr(value))
        spec, _ = self.with_inference("x", block="final_quiz")
        spec["chapters"][1]["final_quiz"][0]["inference"] = ""
        self.assertTrue(any(e.startswith("chapters[1].final_quiz[0].inference") for e in self.errors(spec)))

    def test_prompt_starting_with_the_label_is_rejected_pointing_to_the_field(self):
        for text in ("Inferência por leitura de `a.py`: qual é o limite?", "**Inferência** por leitura: qual é o limite?", "  inferência: qual é o limite?"):
            spec = load_sample()
            spec["chapters"][0]["quiz"][0]["question"] = text
            found = [e for e in self.errors(spec) if e.startswith("chapters[0].quiz[0].question")]
            self.assertTrue(found and "inference" in found[0], text)

    def test_prompt_mentioning_the_word_later_is_accepted(self):
        spec = load_sample()
        spec["chapters"][0]["quiz"][0]["question"] = "Qual inferência o código permite sobre o limite?"
        self.assertEqual(self.errors(spec), [])

    def test_inference_is_not_linked_to_references(self):
        spec, _ = self.with_inference("por leitura de `resend.py` em PROJ-1077")
        spec["references"].append({"label": "PROJ-1077", "url": "https://tickets.example.com/browse/PROJ-1077"})
        page = explain_render.render_html(spec, rng=random.Random(1))
        note = page[page.index('<p class="question-note">'):]
        note = note[: note.index("</p>")]
        self.assertNotIn("<a ", note)

    def test_note_is_smaller_unbold_and_muted(self):
        page = explain_render.render_html(load_sample(), rng=random.Random(1))
        rule = re.search(r"\.question-note \{([^}]*)\}", page).group(1)
        self.assertIn("font-size: 0.9rem", rule)
        self.assertIn("font-weight: 400", rule)
        self.assertIn("color: var(--muted)", rule)


class TestDocumentDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patcher = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.tmp / "xdg"), "HOME": str(self.tmp / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.day = date(2026, 10, 30)

    def test_data_dir_uses_absolute_xdg(self):
        self.assertEqual(
            explain_render.document_data_dir(), self.tmp / "xdg" / "mazer-ai-plugin" / "mazer-explain"
        )

    def test_data_dir_ignores_relative_xdg(self):
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": "relativa"}):
            self.assertEqual(
                explain_render.document_data_dir(),
                self.tmp / "home" / ".local" / "share" / "mazer-ai-plugin" / "mazer-explain",
            )

    def test_data_dir_without_xdg_uses_home(self):
        env = {key: value for key, value in os.environ.items() if key != "XDG_DATA_HOME"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                explain_render.document_data_dir(),
                self.tmp / "home" / ".local" / "share" / "mazer-ai-plugin" / "mazer-explain",
            )

    def test_creates_private_folder_with_slug(self):
        path = explain_render.create_document_dir("Ação & Útil!", today=self.day)
        self.assertEqual(path, explain_render.document_data_dir() / "2026-10-30-acao-util")
        self.assertTrue(path.is_dir())
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_created_parent_folders_are_private(self):
        path = explain_render.create_document_dir("tema", today=self.day)
        for folder in (path.parent, path.parent.parent):
            self.assertEqual(folder.stat().st_mode & 0o777, 0o700, folder)

    def test_existing_parent_keeps_its_mode(self):
        parent = self.tmp / "base"
        parent.mkdir(mode=0o755)
        parent.chmod(0o755)
        explain_render.create_document_dir("tema", base=str(parent), today=self.day)
        self.assertEqual(parent.stat().st_mode & 0o777, 0o755)

    def test_same_day_gets_numeric_suffix(self):
        first = explain_render.create_document_dir("tema", today=self.day)
        (first / "marca.txt").write_text("x", encoding="utf-8")
        second = explain_render.create_document_dir("tema", today=self.day)
        third = explain_render.create_document_dir("tema", today=self.day)
        self.assertEqual(second.name, "2026-10-30-tema-2")
        self.assertEqual(third.name, "2026-10-30-tema-3")
        self.assertEqual([item.name for item in first.iterdir()], ["marca.txt"])

    def test_base_expands_home(self):
        path = explain_render.create_document_dir("tema", base="~/docs", today=self.day)
        self.assertEqual(path, self.tmp / "home" / "docs" / "2026-10-30-tema")

    def test_blank_base_uses_default(self):
        for blank in ("", "   "):
            path = explain_render.create_document_dir(f"tema{len(blank)}", base=blank, today=self.day)
            self.assertEqual(path.parent, explain_render.document_data_dir())

    def test_target_without_valid_character_is_error(self):
        for target in ("###", "", "   "):
            with self.assertRaises(ValueError):
                explain_render.create_document_dir(target, today=self.day)
        self.assertFalse(explain_render.document_data_dir().exists())


class TestCli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.xdg = self.tmp / "xdg"
        patcher = mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(self.xdg)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_cli(self, args, stdin_text=""):
        out, err = io.StringIO(), io.StringIO()
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(stdin_text)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = explain_render.main(args)
        finally:
            sys.stdin = old_stdin
        return code, out.getvalue(), err.getvalue()

    def test_slug_removes_accents(self):
        path = explain_render.output_path("Ação é Útil", "html", today=date(2026, 10, 30))
        self.assertEqual(path.name, "explain-acao-e-util.html")
        self.assertEqual(path.parent, self.xdg / "mazer-ai-plugin" / "mazer-explain" / "2026-10-30-acao-e-util")

    def test_symbol_only_title_uses_fallback_slug(self):
        path = explain_render.output_path("###", "html", today=date(2026, 10, 30))
        self.assertEqual(path.name, "explain-explain.html")

    def test_long_title_is_shortened(self):
        path = explain_render.output_path("a" * 200, "html", today=date(2026, 10, 30))
        self.assertEqual(path.name, "explain-" + "a" * 80 + ".html")

    def test_confluence_path_suffix_and_custom_path(self):
        path = explain_render.output_path("Tema", "confluence", today=date(2026, 10, 30))
        self.assertEqual(path.name, "explain-tema.confluence.html")
        custom = self.tmp / "sub" / "x.html"
        self.assertEqual(explain_render.output_path("Tema", "html", str(custom)), custom)

    def test_document_dir_prints_created_path(self):
        code, out, _ = self.run_cli(["--document-dir", "Meu Alvo"])
        self.assertEqual(code, 0)
        created = Path(out.strip())
        self.assertTrue(created.is_dir())
        self.assertEqual(created.parent, self.xdg / "mazer-ai-plugin" / "mazer-explain")
        self.assertTrue(created.name.endswith("-meu-alvo"))

    def test_document_dir_respects_base(self):
        base = self.tmp / "outra"
        code, out, _ = self.run_cli(["--document-dir", "alvo", "--base", str(base)])
        self.assertEqual(code, 0)
        self.assertEqual(Path(out.strip()).parent, base)

    def test_document_dir_without_valid_target_fails(self):
        code, out, err = self.run_cli(["--document-dir", "###"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertTrue(err.strip())
        self.assertFalse(self.xdg.exists())

    def test_document_dir_filesystem_error_fails(self):
        blocker = self.tmp / "arquivo"
        blocker.write_text("x", encoding="utf-8")
        code, out, err = self.run_cli(["--document-dir", "alvo", "--base", str(blocker / "sub")])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertNotIn("Traceback", err)
        self.assertTrue(err.strip())

    def test_invalid_json_returns_1_without_traceback(self):
        code, out, err = self.run_cli([], "{não é json")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertNotIn("Traceback", err)
        self.assertTrue(err.strip())

    def test_empty_input_and_missing_file_return_1(self):
        code, _, err = self.run_cli([], "   ")
        self.assertEqual(code, 1)
        self.assertTrue(err.strip())
        code, _, err = self.run_cli(["--input", str(self.tmp / "nope.json")])
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)

    def test_invalid_spec_lists_every_error_and_returns_1(self):
        spec = load_sample()
        del spec["title"]
        del spec["chapters"]
        expected = explain_render.validate_spec(spec)
        self.assertGreaterEqual(len(expected), 2)
        target = self.tmp / "out.html"
        code, out, err = self.run_cli(["--out", str(target)], json.dumps(spec))
        self.assertEqual(code, 1)
        self.assertEqual(err.strip().splitlines(), expected)
        self.assertFalse(target.exists())

    def test_null_json_returns_1(self):
        code, out, err = self.run_cli([], "null")
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)
        self.assertTrue(err.strip())

    def test_json_output_reports_file_and_format(self):
        spec = load_sample()
        target = self.tmp / "explain.html"
        code, out, err = self.run_cli(["--json", "--out", str(target)], json.dumps(spec))
        self.assertEqual(code, 0, err)
        self.assertEqual(
            json.loads(out),
            {
                "file": str(target),
                "title": spec["title"],
                "format": "html",
                "reading_minutes": explain_render._reading_minutes(spec),
                "reference_minutes": 0,
                "points_minutes": 0,
            },
        )
        self.assertTrue(target.read_text(encoding="utf-8").lstrip().lower().startswith("<!doctype html"))

    def test_json_output_reports_reference_minutes_apart_from_reading_minutes(self):
        spec = with_reference_chapter(body=" ".join(["palavra"] * 400))
        target = self.tmp / "explain.html"
        code, out, err = self.run_cli(["--json", "--out", str(target)], json.dumps(spec))
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["reference_minutes"], explain_render._reading_minutes(spec, reference=True))
        self.assertGreaterEqual(result["reference_minutes"], 2)
        self.assertEqual(result["reading_minutes"], explain_render._reading_minutes(load_sample()))

    def test_input_file_is_read(self):
        source = self.tmp / "spec.json"
        source.write_text(json.dumps(load_sample()), encoding="utf-8")
        target = self.tmp / "out.html"
        code, out, err = self.run_cli(["--input", str(source), "--out", str(target)])
        self.assertEqual(code, 0, err)
        self.assertIn(str(target), out)
        self.assertTrue(target.exists())

    def test_confluence_format_writes_fragment(self):
        target = self.tmp / "frag.confluence.html"
        code, out, err = self.run_cli(
            ["--format", "confluence", "--json", "--out", str(target)], json.dumps(load_sample())
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["format"], "confluence")
        fragment = target.read_text(encoding="utf-8")
        self.assertNotIn("<html", fragment.lower())
        self.assertIn("<h2>Fechamento</h2>", fragment)

    def test_write_rules_needs_no_input(self):
        target = self.tmp / "regras.md"
        code, out, err = self.run_cli(
            ["--write-rules", "writing", "--formats", "text,quiz,diagram", "--out", str(target)]
        )
        self.assertEqual(code, 0, err)
        rules = target.read_text(encoding="utf-8")
        for heading in (
            "## Register — how to write",
            "## Document: analysis and JSON contract",
            "## Document: text format",
            "## Document: quiz format",
            "## Document: diagram format",
        ):
            self.assertIn(heading, rules, heading)
        self.assertNotIn("## Document: content verification", rules)
        self.assertNotIn("<!--", rules)
        self.assertNotIn(" BEGIN", rules)
        self.assertLess(rules.index("## Register"), rules.index("## Document: analysis"))
        self.assertLess(rules.index("text format"), rules.index("quiz format"))
        self.assertIn(str(target), out)

    def test_write_rules_includes_only_the_selected_formats(self):
        target = self.tmp / "regras.md"
        code, _, err = self.run_cli(["--write-rules", "writing", "--formats", "text", "--out", str(target)])
        self.assertEqual(code, 0, err)
        rules = target.read_text(encoding="utf-8")
        self.assertIn("## Document: text format", rules)
        self.assertNotIn("## Document: quiz format", rules)
        self.assertNotIn("## Document: diagram format", rules)
        self.assertNotIn("## Document: interaction format", rules)

    def test_write_rules_includes_the_interactive_block_when_selected(self):
        target = self.tmp / "regras.md"
        code, _, err = self.run_cli(["--write-rules", "writing", "--formats", "text,interactive", "--out", str(target)])
        self.assertEqual(code, 0, err)
        self.assertIn("## Document: interaction format", target.read_text(encoding="utf-8"))

    def test_write_rules_for_verification_writes_only_the_verification_rules(self):
        target = self.tmp / "verification.md"
        code, _, err = self.run_cli(["--write-rules", "verification", "--formats", "text,quiz", "--out", str(target)])
        self.assertEqual(code, 0, err)
        rules = target.read_text(encoding="utf-8")
        self.assertIn("## Document: content verification", rules)
        self.assertNotIn("## Document: analysis", rules)
        for heading in ("text", "quiz", "diagram", "interaction"):
            self.assertNotIn(f"## Document: {heading} format", rules)
        self.assertNotIn("<!--", rules)

    def test_write_rules_requires_out_and_valid_formats(self):
        code, _, err = self.run_cli(["--write-rules", "writing"])
        self.assertEqual(code, 1)
        self.assertIn("--out", err)
        code, _, err = self.run_cli(
            ["--write-rules", "writing", "--formats", "slides", "--out", str(self.tmp / "x.md")]
        )
        self.assertEqual(code, 1)
        self.assertIn("slides", err)
        self.assertIn("video", err)
        self.assertNotIn("Traceback", err)

    def test_write_rules_accepts_video_without_a_rules_block(self):
        text_only, with_video, default = self.tmp / "texto.md", self.tmp / "video.md", self.tmp / "padrao.md"
        code, _, err = self.run_cli(["--write-rules", "writing", "--formats", "text", "--out", str(text_only)])
        self.assertEqual(code, 0, err)
        code, _, err = self.run_cli(["--write-rules", "writing", "--formats", "text,video", "--out", str(with_video)])
        self.assertEqual(code, 0, err)
        self.assertEqual(with_video.read_text(encoding="utf-8"), text_only.read_text(encoding="utf-8"))
        self.assertNotIn("vídeo", with_video.read_text(encoding="utf-8").lower())
        code, _, err = self.run_cli(["--write-rules", "writing", "--out", str(default)])
        self.assertEqual(code, 0, err)
        self.assertIn("## Document: interaction format", default.read_text(encoding="utf-8"))

    def test_write_rules_video_has_the_register_and_the_script_rules(self):
        self.assertEqual(explain_render.RULES_BY_MODE["video"], ("_language-register.md", "explain-format-video.md"))
        target, with_formats = self.tmp / "roteiro.md", self.tmp / "roteiro-formatos.md"
        code, out, err = self.run_cli(["--write-rules", "video", "--out", str(target)])
        self.assertEqual(code, 0, err)
        self.assertIn(str(target), out)
        rules = target.read_text(encoding="utf-8")
        self.assertIn("## Register — how to write", rules)
        self.assertIn("## Video: script", rules)
        self.assertLess(rules.index("## Register"), rules.index("## Video: script"))
        for old in ("## Vídeo: verificação do roteiro", "## Video: verification of the script"):
            self.assertNotIn(old, rules)
        for old in ("## Documento:", "## Document:"):
            self.assertNotIn(old, rules)
        self.assertNotIn("<!--", rules)
        persona = (SCRIPTS_DIR.parent / "personas" / "explain-format-video.md").read_text(encoding="utf-8")
        self.assertIn(persona[persona.index("-->") + 3 :].strip(), rules)
        code, _, err = self.run_cli(["--write-rules", "video", "--formats", "text,quiz", "--out", str(with_formats)])
        self.assertEqual(code, 0, err)
        self.assertEqual(with_formats.read_text(encoding="utf-8"), rules)

    def test_write_rules_video_verification_writes_only_the_script_verifier(self):
        self.assertEqual(explain_render.RULES_BY_MODE["video-verification"], ("explain-verification-video.md",))
        target = self.tmp / "roteiro-verificacao.md"
        code, _, err = self.run_cli(["--write-rules", "video-verification", "--out", str(target)])
        self.assertEqual(code, 0, err)
        rules = target.read_text(encoding="utf-8")
        self.assertIn("## Video: verification of the script", rules)
        for old in ("## Vídeo: roteiro", "## Video: script\n"):
            self.assertNotIn(old, rules)
        self.assertNotIn("## Register", rules)
        for old in ("## Documento:", "## Document:"):
            self.assertNotIn(old, rules)
        self.assertNotIn("<!--", rules)
        persona = (SCRIPTS_DIR.parent / "personas" / "explain-verification-video.md").read_text(encoding="utf-8")
        self.assertIn(persona[persona.index("-->") + 3 :].strip(), rules)

    PT_BR_PATTERNS_RE = re.compile(r"(?ms)^### Portuguese \(pt-BR\) patterns\n.*?(?=^#{1,3} )")

    def test_write_rules_removes_only_the_pt_br_patterns_for_en_and_es(self):
        for mode in ("writing", "video"):
            full = self.tmp / f"{mode}-full.md"
            code, _, err = self.run_cli(["--write-rules", mode, "--out", str(full)])
            self.assertEqual(code, 0, err)
            full_rules = full.read_text(encoding="utf-8")
            section = self.PT_BR_PATTERNS_RE.search(full_rules)
            self.assertIsNotNone(section, mode)
            self.assertIn("**Calques from English.**", section.group(0))
            for lang in ("en", "es"):
                target = self.tmp / f"{mode}-{lang}.md"
                code, _, err = self.run_cli(["--write-rules", mode, "--out", str(target), "--lang", lang])
                self.assertEqual(code, 0, err)
                rules = target.read_text(encoding="utf-8")
                self.assertNotIn("### Portuguese (pt-BR) patterns", rules, (mode, lang))
                self.assertEqual(rules, full_rules.replace(section.group(0), ""), (mode, lang))

    def test_write_rules_keeps_the_pt_br_patterns_for_pt_br(self):
        for mode in ("writing", "video"):
            default, pt_br = self.tmp / f"{mode}-default.md", self.tmp / f"{mode}-pt-br.md"
            code, _, err = self.run_cli(["--write-rules", mode, "--out", str(default)])
            self.assertEqual(code, 0, err)
            code, _, err = self.run_cli(["--write-rules", mode, "--out", str(pt_br), "--lang", "pt-BR"])
            self.assertEqual(code, 0, err)
            self.assertIn("### Portuguese (pt-BR) patterns", pt_br.read_text(encoding="utf-8"), mode)
            self.assertEqual(pt_br.read_text(encoding="utf-8"), default.read_text(encoding="utf-8"), mode)

    def test_write_rules_reports_a_missing_persona_file_accurately(self):
        import unittest.mock as mock

        with mock.patch.object(explain_render, "PERSONAS_DIR", self.tmp / "sem-personas"):
            code, _, err = self.run_cli(["--write-rules", "verification", "--out", str(self.tmp / "x.md")])
        self.assertEqual(code, 1)
        self.assertIn("arquivo de regras não encontrado", err)
        self.assertNotIn("Erro ao gravar", err)

    def test_write_rules_matches_the_persona_sources(self):
        target = self.tmp / "regras.md"
        self.run_cli(["--write-rules", "writing", "--formats", "quiz", "--out", str(target)])
        quiz = (SCRIPTS_DIR.parent / "personas" / "explain-format-quiz.md").read_text(encoding="utf-8")
        body = quiz[quiz.index("-->") + 3 :].strip()
        self.assertIn(body, target.read_text(encoding="utf-8"))

    def test_unwritable_output_returns_1(self):
        blocker = self.tmp / "file"
        blocker.write_text("x", encoding="utf-8")
        code, _, err = self.run_cli(["--out", str(blocker / "out.html")], json.dumps(load_sample()))
        self.assertEqual(code, 1)
        self.assertNotIn("Traceback", err)


class TestDelta(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def spec(self, *chapters, **extra):
        return {"title": "Doc", "chapters": list(chapters), **extra}

    def run_delta(self, before, after):
        before_file, after_file, out_file = self.tmp / "antes.json", self.tmp / "depois.json", self.tmp / "delta.txt"
        before_file.write_text(json.dumps(before), encoding="utf-8")
        after_file.write_text(json.dumps(after), encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = explain_render.main(
                ["--delta-from", str(before_file), "--input", str(after_file), "--out", str(out_file)]
            )
        return code, json.loads(out.getvalue()) if out.getvalue() else None, out_file

    def test_points_are_compared_like_the_other_fields(self):
        before = self.spec({"title": "Cache", "body": "x."}, points=[{"chapter": "cache", "text": "A validade é de 60 s."}])
        after = self.spec({"title": "Cache", "body": "x."}, points=[{"chapter": "cache", "text": "A validade é de 30 s."}])
        code, result, out_file = self.run_delta(before, after)
        self.assertEqual(code, 0)
        self.assertEqual(result, {"changed": 1})
        text = out_file.read_text(encoding="utf-8")
        self.assertIn("[text]", text)
        self.assertIn("-A validade é de 60 s.", text)
        self.assertIn("+A validade é de 30 s.", text)

    def test_changed_field_writes_removed_and_added_sentences(self):
        before = self.spec({"title": "Cache", "body": "A validade é de 60 s. O cache vale por chave."})
        after = self.spec({"title": "Cache", "body": "A validade é de 30 s. O cache vale por chave."})
        code, result, out_file = self.run_delta(before, after)
        self.assertEqual(code, 0)
        self.assertEqual(result, {"changed": 1})
        text = out_file.read_text(encoding="utf-8")
        self.assertIn("## Cache [body]", text)
        self.assertIn("-A validade é de 60 s.", text)
        self.assertIn("+A validade é de 30 s.", text)
        self.assertNotIn("O cache vale por chave", text)

    def test_line_breaks_split_sentences(self):
        before = self.spec({"title": "A", "body": "Primeira\nSegunda"})
        after = self.spec({"title": "A", "body": "Primeira\nTerceira"})
        _, _, out_file = self.run_delta(before, after)
        lines = out_file.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ["## A [body]", "-Segunda", "+Terceira"])

    def test_chapter_insertion_does_not_mark_the_following_chapters(self):
        old = [{"id": "a", "title": "A", "body": "Texto A."}, {"id": "b", "title": "B", "body": "Texto B."}]
        new = [old[0], {"id": "n", "title": "Novo", "body": "Texto novo."}, old[1]]
        code, result, out_file = self.run_delta(self.spec(*old), self.spec(*new))
        self.assertEqual(code, 0)
        text = out_file.read_text(encoding="utf-8")
        self.assertIn("+Texto novo.", text)
        self.assertNotIn("Texto B", text)
        self.assertNotIn("Texto A", text)

    def test_items_without_id_or_title_are_matched_by_position(self):
        before = self.spec({"title": "A", "body": "x", "tags": ["um", "dois"]})
        after = self.spec({"title": "A", "body": "x", "tags": ["um", "tres"]})
        _, result, out_file = self.run_delta(before, after)
        self.assertEqual(result, {"changed": 1})
        self.assertIn("+tres", out_file.read_text(encoding="utf-8"))

    def test_provenance_and_analysis_are_left_out_but_insight_is_compared(self):
        before = self.spec(
            {"title": "A", "body": "x"},
            provenance={"note": "antes"},
            analysis={"insight": "Ideia antiga.", "notes": "antes"},
        )
        after = self.spec(
            {"title": "A", "body": "x"},
            provenance={"note": "depois"},
            analysis={"insight": "Ideia nova.", "notes": "depois"},
        )
        _, result, out_file = self.run_delta(before, after)
        text = out_file.read_text(encoding="utf-8")
        self.assertEqual(result, {"changed": 1})
        self.assertIn("## analysis.insight [insight]", text)
        self.assertIn("-Ideia antiga.", text)
        self.assertNotIn("antes\n", text.replace("-Ideia antiga.", ""))
        self.assertNotIn("depois", text)

    def test_no_difference_reports_zero_and_writes_an_empty_file(self):
        document = self.spec({"title": "A", "body": "Texto."})
        code, result, out_file = self.run_delta(document, copy.deepcopy(document))
        self.assertEqual(code, 0)
        self.assertEqual(result, {"changed": 0})
        self.assertEqual(out_file.read_text(encoding="utf-8"), "")

    def test_works_on_json_that_does_not_validate(self):
        code, result, _ = self.run_delta({"x": "a."}, {"x": "b."})
        self.assertEqual(code, 0)
        self.assertEqual(result, {"changed": 1})

    def test_invalid_json_and_missing_file_exit_with_error(self):
        good = self.tmp / "good.json"
        good.write_text("{}", encoding="utf-8")
        bad = self.tmp / "bad.json"
        bad.write_text("{nao", encoding="utf-8")
        for before, after in ((bad, good), (good, bad), (self.tmp / "ausente.json", good)):
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                code = explain_render.main(
                    ["--delta-from", str(before), "--input", str(after), "--out", str(self.tmp / "d.txt")]
                )
            self.assertEqual(code, 1)
            self.assertNotIn("Traceback", err.getvalue())

    def test_flipping_a_quiz_correct_flag_registers(self):
        def quiz(correct):
            return self.spec({"title": "Q", "body": "x", "quiz": [{"id": "q1", "options": [{"text": "A", "correct": correct}]}]})

        code, result, out_file = self.run_delta(quiz(True), quiz(False))
        self.assertEqual(code, 0)
        self.assertGreater(result["changed"], 0)
        text = out_file.read_text(encoding="utf-8")
        self.assertIn("-true", text)
        self.assertIn("+false", text)

    def test_type_change_and_removal_of_a_scalar_register(self):
        _, result, out_file = self.run_delta({"n": 1, "k": 2}, {"n": "1"})
        self.assertEqual(result, {"changed": 2})
        text = out_file.read_text(encoding="utf-8")
        self.assertIn("-1", text)
        self.assertIn("+1", text)
        self.assertIn("-2", text)
        _, result, _ = self.run_delta({"n": None}, {"n": None})
        self.assertEqual(result, {"changed": 0})

    def test_header_cannot_be_forged_by_a_title(self):
        title = "Real\n## falso [body]\r\u2028+inventada"
        before = self.spec({"id": "a", "title": title, "body": "Antes."})
        after = self.spec({"id": "a", "title": title, "body": "Depois."})
        _, _, out_file = self.run_delta(before, after)
        content = out_file.read_text(encoding="utf-8")
        lines = re.split(r"[\n\r\u2028\u2029\x0b\x0c\x1c-\x1e\x85]", content.rstrip("\n"))
        self.assertEqual([line for line in lines if line.startswith("## ")], ["## Real ## falso [body] +inventada [body]"])
        self.assertEqual(lines[1:], ["-Antes.", "+Depois."])

    def test_line_separators_in_sentences_do_not_start_lines(self):
        before = self.spec({"title": "A", "body": "x"})
        after = self.spec({"title": "A", "body": "x\u2028## falso\rmais\x85fim"})
        _, _, out_file = self.run_delta(before, after)
        for line in re.split(r"[\n\r\u2028\u2029\x0b\x0c\x1c-\x1e\x85]", out_file.read_text(encoding="utf-8")):
            self.assertTrue(not line or line[0] in "#+-", line)

    def test_requires_input_and_out(self):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = explain_render.main(["--delta-from", str(self.tmp / "a.json")])
        self.assertEqual(code, 1)
        self.assertIn("--delta-from exige", err.getvalue())


def phase2_figures():
    return {
        "state": {
            "type": "state", "title": "Ciclo de um pedido", "caption": "Do rascunho ao fim.",
            "states": [
                {"id": "rascunho", "text": "Rascunho"},
                {"id": "enviado", "text": "Enviado", "tone": "warn"},
                {"id": "pago", "text": "Pago", "tone": "ok"},
            ],
            "initial": "rascunho", "final": ["pago"],
            "transitions": [
                {"from": "rascunho", "to": "enviado", "label": "cliente envia"},
                {"from": "enviado", "to": "pago", "label": "pagamento aprovado"},
            ],
        },
        "er": {
            "type": "er", "title": "Pedidos", "caption": "Um cliente faz pedidos.",
            "entities": [
                {"id": "cliente", "attributes": [
                    {"type": "int", "name": "id", "key": "PK"},
                    {"type": "decimal(10,2)", "name": "limite", "comment": "valor em reais"},
                ]},
                {"id": "pedido", "attributes": []},
            ],
            "relations": [{"from": "cliente", "to": "pedido", "from_card": "one", "to_card": "many", "label": "faz"}],
        },
        "class": {
            "type": "class", "title": "Pagamentos", "caption": "Contrato e implementação.",
            "classes": [
                {"id": "Pagamento", "stereotype": "interface", "attributes": [], "methods": ["+cobrar(valor) bool"]},
                {"id": "Cartao", "text": "Pagamento com cartão", "attributes": ["-numero: string"], "methods": ["+cobrar(valor) bool"]},
                {"id": "Pix", "attributes": [], "methods": []},
            ],
            "relations": [
                {"from": "Cartao", "to": "Pagamento", "kind": "realization"},
                {"from": "Pix", "to": "Pagamento", "kind": "inheritance", "label": "usa"},
            ],
        },
        "graph": {
            "type": "graph", "notation": "c4", "title": "Sistema", "caption": "Quem fala com quem.",
            "groups": [{"id": "nuvem", "text": "Nuvem"}],
            "nodes": [
                {"id": "cli", "text": "Cliente", "shape": "person"},
                {"id": "api", "text": "API [Laravel]", "shape": "box", "group": "nuvem", "tone": "ok"},
                {"id": "db", "text": "Banco [PostgreSQL]", "shape": "database", "group": "nuvem"},
                {"id": "fila", "text": "Fila [Redis]", "shape": "queue"},
                {"id": "gw", "text": "Gateway", "shape": "external"},
            ],
            "edges": [
                {"from": "cli", "to": "api", "label": "usa"},
                {"from": "api", "to": "db"},
                {"from": "api", "to": "gw", "style": "dashed", "label": "cobra"},
                {"from": "api", "to": "fila", "style": "dashed"},
            ],
        },
        "timeline": {
            "type": "timeline", "title": "Evolução", "caption": "Dois marcos.",
            "periods": [
                {"text": "2023", "events": ["Pagamento por cartão", "Primeiros clientes"]},
                {"text": "2024", "events": ["Pagamento por Pix"]},
            ],
        },
    }


def phase2_spec(kind, figure=None):
    spec = load_sample()
    spec["chapters"][0]["figures"] = [figure if figure is not None else copy.deepcopy(phase2_figures()[kind])]
    spec["chapters"][1]["figures"] = []
    return spec


PHASE2_TYPES = ("state", "er", "class", "graph", "timeline")
HOSTILE_PHASE2_TEXTS = HOSTILE_MERMAID_TEXTS + ('x --> y : z', 'a" --> b["c', "a:b #c", "%%{init: {}}%% end")
PHASE2_TEXT_FIELDS = {
    "state": (("states", 0, "text"), ("states", 1, "text"), ("transitions", 0, "label")),
    "er": (("entities", 0, "attributes", 1, "comment"), ("relations", 0, "label")),
    "class": (("classes", 1, "text"), ("classes", 1, "attributes", 0), ("classes", 1, "methods", 0), ("relations", 1, "label")),
    "graph": (("nodes", 0, "text"), ("nodes", 1, "text"), ("groups", 0, "text"), ("edges", 0, "label"), ("edges", 2, "label")),
    "timeline": (("periods", 0, "events", 0), ("periods", 0, "events", 1), ("periods", 1, "events", 0)),
}
PHASE2_CLASS_UNSAFE = re.compile('[{};"`]')


def set_path(figure, path, value):
    target = figure
    for step in path[:-1]:
        target = target[step]
    target[path[-1]] = value


class TestValidatePhase2Figures(unittest.TestCase):
    def errors(self, kind, change=None):
        figure = copy.deepcopy(phase2_figures()[kind])
        if change:
            change(figure)
        return explain_render.validate_spec(phase2_spec(kind, figure))

    def assertRefused(self, kind, change, prefix):
        errors = self.errors(kind, change)
        self.assertTrue(any(e.startswith("chapters[0].figures[0]." + prefix) for e in errors), f"{prefix}: {errors}")

    def test_the_samples_pass_and_the_types_are_declared(self):
        for kind in PHASE2_TYPES:
            self.assertEqual(self.errors(kind), [], kind)
            self.assertIn(kind, explain_render.FIGURE_TYPES)

    def test_a_figure_without_a_title_or_with_a_bad_text_is_refused(self):
        for kind in PHASE2_TYPES:
            self.assertRefused(kind, lambda f: f.pop("title"), "title")
            self.assertRefused(kind, lambda f: f.pop("caption"), "caption")

    def test_text_made_only_of_backticks_is_refused_in_every_text_field(self):
        for kind, paths in PHASE2_TEXT_FIELDS.items():
            for path in paths:
                self.assertTrue(self.errors(kind, lambda f: set_path(f, path, "``")), (kind, path))
                self.assertTrue(self.errors(kind, lambda f: set_path(f, path, "  ")), (kind, path))

    def test_ids_are_unique_known_and_well_formed(self):
        for kind, key in (("state", "states"), ("er", "entities"), ("class", "classes"), ("graph", "nodes")):
            self.assertRefused(kind, lambda f: f[key][1].update(id=f[key][0]["id"]), key + "[1].id")
            self.assertRefused(kind, lambda f: f[key][0].update(id="1x"), key + "[0].id")
            self.assertRefused(kind, lambda f: f[key][0].update(id="a b"), key + "[0].id")
            self.assertRefused(kind, lambda f: f[key][0].pop("id"), key + "[0].id")
        self.assertRefused("er", lambda f: f["entities"][0].update(id="a-b"), "entities[0].id")
        self.assertEqual(self.errors("state", lambda f: f["states"][0].update(id="a-b") or f.update(initial="a-b") or f["transitions"][0].update({"from": "a-b"})), [])

    def test_a_reference_to_an_unknown_id_is_refused(self):
        self.assertRefused("state", lambda f: f.update(initial="nada"), "initial")
        self.assertRefused("state", lambda f: f.update(final=["nada"]), "final[0]")
        self.assertRefused("state", lambda f: f["transitions"][0].update({"to": "nada"}), "transitions[0].to")
        self.assertRefused("er", lambda f: f["relations"][0].update({"from": "nada"}), "relations[0].from")
        self.assertRefused("class", lambda f: f["relations"][0].update({"to": "nada"}), "relations[0].to")
        self.assertRefused("graph", lambda f: f["edges"][0].update({"to": "nada"}), "edges[0].to")
        self.assertRefused("graph", lambda f: f["nodes"][1].update(group="nada"), "nodes[1].group")
        self.assertRefused("graph", lambda f: f["edges"][0].update({"from": 3}), "edges[0].from")

    def test_more_than_twenty_items_are_refused(self):
        def grow(key, extra):
            def change(f):
                f[key] += [dict(extra, id="x" + str(n)) for n in range(20)]
            return change

        self.assertRefused("state", grow("states", {"text": "x"}), "states")
        self.assertRefused("er", grow("entities", {"attributes": []}), "entities")
        self.assertRefused("class", grow("classes", {"attributes": [], "methods": []}), "classes")
        self.assertRefused("graph", grow("nodes", {"text": "x", "shape": "box"}), "nodes")
        self.assertRefused("timeline", lambda f: f["periods"].extend({"text": "p", "events": ["e"]} for _ in range(20)), "periods")

    def test_state_refuses_unreachable_states_and_empty_labels(self):
        self.assertRefused("state", lambda f: f["states"].append({"id": "solto", "text": "Solto"}), "states[3].id: estado inalcançável")
        self.assertRefused("state", lambda f: f["transitions"][0].update(label=""), "transitions[0].label")
        self.assertRefused("state", lambda f: f.pop("transitions"), "transitions")
        self.assertRefused("state", lambda f: f.pop("initial"), "initial")
        self.assertRefused("state", lambda f: f.update(final=["pago", "pago"]), "final[1]")
        self.assertRefused("state", lambda f: f["states"][0].update(tone="rosa"), "states[0].tone")

    def test_state_accepts_no_final_state_and_an_omitted_tone(self):
        self.assertEqual(self.errors("state", lambda f: f.update(final=[])), [])
        self.assertRefused("state", lambda f: f.pop("final"), "final")

    def test_er_attribute_rules(self):
        self.assertRefused("er", lambda f: f["entities"][0]["attributes"][0].update(key="XX"), "entities[0].attributes[0].key")
        self.assertRefused("er", lambda f: f["entities"][0]["attributes"][0].update(name="a b"), "entities[0].attributes[0].name")
        self.assertRefused("er", lambda f: f["entities"][0]["attributes"][0].update(name="a(b)"), "entities[0].attributes[0].name")
        self.assertRefused("er", lambda f: f["entities"][0]["attributes"][0].update(type='int"'), "entities[0].attributes[0].type")
        self.assertRefused("er", lambda f: f["entities"][0]["attributes"][0].update(type="in t"), "entities[0].attributes[0].type")
        self.assertRefused("er", lambda f: f["entities"][0]["attributes"][0].pop("name"), "entities[0].attributes[0].name")
        self.assertRefused("er", lambda f: f["entities"][0].pop("attributes"), "entities[0].attributes")
        self.assertEqual(self.errors("er", lambda f: f["entities"][0]["attributes"][0].update(type="numeric(8,2)", key="UK")), [])

    def test_er_relation_rules(self):
        self.assertRefused("er", lambda f: f["relations"][0].update(from_card="some"), "relations[0].from_card")
        self.assertRefused("er", lambda f: f["relations"][0].update(to_card=["one"]), "relations[0].to_card")
        self.assertRefused("er", lambda f: f["relations"][0].update(label=""), "relations[0].label")
        for card in ("one", "zero_one", "many", "one_many"):
            self.assertEqual(self.errors("er", lambda f: f["relations"][0].update(from_card=card, to_card=card)), [])

    def test_class_member_rules(self):
        for bad in ("a{b", "a}b", "a;b", 'a"b', "a`b", "a\nb", "a b", "", "x" * 61):
            self.assertRefused("class", lambda f: f["classes"][1]["methods"].append(bad), "classes[1].methods[1]")
            self.assertRefused("class", lambda f: f["classes"][1]["attributes"].append(bad), "classes[1].attributes[1]")
        self.assertRefused("class", lambda f: f["classes"][1]["methods"].append(3), "classes[1].methods[1]")
        self.assertRefused("class", lambda f: f["classes"][1].pop("methods"), "classes[1].methods")
        self.assertRefused("class", lambda f: f["classes"][1].update(attributes=["x"] * 13), "classes[1].attributes")

    def test_class_stereotype_and_relation_kind(self):
        for bad in ("a>>b", "<<x", "a\nb", "", "1a", "x" * 21, "abstract class", "a b", "a-b", "a_b", "é", "a;"):
            self.assertRefused("class", lambda f: f["classes"][0].update(stereotype=bad), "classes[0].stereotype")
        for kind in ("association", "dependency", "inheritance", "realization", "composition", "aggregation"):
            self.assertEqual(self.errors("class", lambda f: f["relations"][0].update(kind=kind)), [])
        self.assertRefused("class", lambda f: f["relations"][0].update(kind="uses"), "relations[0].kind")

    def test_class_stereotype_refuses_the_words_the_lexer_reads_as_statements(self):
        for word in ("class", "note", "click", "link", "callback", "style", "classDef", "cssClass", "namespace", "href"):
            self.assertRefused("class", lambda f: f["classes"][0].update(stereotype=word), "classes[0].stereotype: palavra reservada")
        for word in ("interface", "abstract", "Class", "Note", "enumeration", "Service2"):
            self.assertEqual(self.errors("class", lambda f: f["classes"][0].update(stereotype=word)), [])

    def test_graph_rules(self):
        self.assertRefused("graph", lambda f: f.update(notation="uml"), "notation")
        self.assertRefused("graph", lambda f: f["nodes"][0].update(shape="circle"), "nodes[0].shape")
        self.assertRefused("graph", lambda f: f["nodes"][0].pop("shape"), "nodes[0].shape")
        self.assertRefused("graph", lambda f: f["edges"][0].update(style="dotted"), "edges[0].style")
        self.assertRefused("graph", lambda f: f["groups"][0].update(group="nuvem"), "groups[0].group")
        self.assertRefused("graph", lambda f: f["groups"].append({"id": "nuvem", "text": "Outra"}), "groups[1].id")
        for notation in ("c4", "dependency", "dfd", "deployment", "lineage", "concept"):
            self.assertEqual(self.errors("graph", lambda f: f.update(notation=notation)), [])
        self.assertEqual(self.errors("graph", lambda f: f.pop("groups") and [n.pop("group", None) for n in f["nodes"]]), [])

    def test_timeline_rules(self):
        self.assertRefused("timeline", lambda f: f["periods"][0].update(events=[]), "periods[0].events")
        self.assertRefused("timeline", lambda f: f["periods"][0].pop("events"), "periods[0].events")
        self.assertRefused("timeline", lambda f: f["periods"][0].update(text=":#"), "periods[0].text")
        self.assertRefused("timeline", lambda f: f["periods"][0]["events"].append("#"), "periods[0].events[2]")
        self.assertRefused("timeline", lambda f: f["periods"][0]["events"].append("x" * 61), "periods[0].events[2]")
        self.assertRefused("timeline", lambda f: f["periods"][0].update(text="x" * 41), "periods[0].text")
        self.assertRefused("timeline", lambda f: f["periods"][0].update(events=["e"] * 9), "periods[0].events")
        self.assertRefused("timeline", lambda f: f["periods"].pop(), "periods")

    def test_non_object_items_are_reported_without_raising(self):
        for kind in PHASE2_TYPES:
            for key in [k for k, v in phase2_figures()[kind].items() if isinstance(v, list)]:
                for junk in (3, None, "x", [1]):
                    figure = copy.deepcopy(phase2_figures()[kind])
                    figure[key] = [junk, junk]
                    self.assertTrue(explain_render.validate_spec(phase2_spec(kind, figure)), (kind, key, junk))
                figure = copy.deepcopy(phase2_figures()[kind])
                figure[key] = {"a": 1}
                self.assertTrue(explain_render.validate_spec(phase2_spec(kind, figure)), (kind, key))

    def test_unhashable_values_in_choice_fields_are_reported_without_raising(self):
        for kind, path in (("graph", ("notation",)), ("graph", ("nodes", 0, "shape")), ("class", ("relations", 0, "kind")), ("timeline", ("type",))):
            figure = copy.deepcopy(phase2_figures()[kind])
            set_path(figure, path, ["x"])
            self.assertTrue(explain_render.validate_spec(phase2_spec(kind, figure)))


class TestMermaidPhase2(unittest.TestCase):
    def source(self, kind, figure=None):
        return explain_render.MERMAID_BUILDERS[kind](figure if figure is not None else copy.deepcopy(phase2_figures()[kind]))

    def test_state_source(self):
        self.assertEqual(
            self.source("state"),
            "---\nconfig:\n  layout: elk\n---\nstateDiagram-v2\n  direction LR\n"
            '  state "Rascunho" as s0\n  state "Atenção: Enviado" as s1\n  state "Ok: Pago" as s2\n'
            "  [*] --> s0\n  s0 --> s1 : cliente envia\n  s1 --> s2 : pagamento aprovado\n  s2 --> [*]\n"
            "  classDef warn stroke:--attn-border,stroke-width:2px\n  classDef ok stroke:--ok,stroke-width:2px\n"
            "  class s1 warn\n  class s2 ok",
        )

    def test_er_source(self):
        self.assertEqual(
            self.source("er"),
            '---\nconfig:\n  layout: elk\n---\nerDiagram\n  e0["cliente"] {\n    int id PK\n    decimal(10,2) limite "valor em reais"\n  }\n'
            '  e1["pedido"]\n  e0 ||--o{ e1 : "faz"',
        )

    def test_er_cardinality_symbols(self):
        expected = {("one", "one"): "||--||", ("zero_one", "zero_one"): "|o--o|", ("many", "many"): "}o--o{", ("one_many", "one_many"): "}|--|{"}
        for (left, right), symbols in expected.items():
            figure = copy.deepcopy(phase2_figures()["er"])
            figure["relations"][0].update(from_card=left, to_card=right)
            self.assertIn("  e0 " + symbols + " e1 :", self.source("er", figure))

    def test_class_source(self):
        self.assertEqual(
            self.source("class"),
            '---\nconfig:\n  layout: elk\n---\nclassDiagram\n  direction LR\n'
            '  class c0["Pagamento"] {\n    +cobrar(valor) bool\n  }\n  <<interface>> c0\n'
            '  class c1["Pagamento com cartão"] {\n    -numero: string\n    +cobrar(valor) bool\n  }\n'
            '  class c2["Pix"]\n  c1 ..|> c0\n  c2 --|> c0 : usa',
        )

    def test_class_relation_arrows(self):
        arrows = {"association": "-->", "dependency": "..>", "inheritance": "--|>", "realization": "..|>", "composition": "*--", "aggregation": "o--"}
        for kind, arrow in arrows.items():
            figure = copy.deepcopy(phase2_figures()["class"])
            figure["relations"] = [{"from": "Cartao", "to": "Pagamento", "kind": kind}]
            self.assertTrue(self.source("class", figure).endswith("  c1 " + arrow + " c0"), kind)

    def test_graph_source(self):
        self.assertEqual(
            self.source("graph"),
            '---\nconfig:\n  layout: elk\n---\nflowchart LR\n  n0("Cliente")\n  n3[["Fila [Redis]"]]\n  n4>"Gateway"]\n'
            '  subgraph g0["Nuvem"]\n    n1["Ok: API [Laravel]"]\n    n2[("Banco [PostgreSQL]")]\n  end\n'
            '  n0 -->|"usa"| n1\n  n1 --> n2\n  n1 -.->|"cobra"| n4\n  n1 -.-> n3\n'
            "  classDef ok stroke:--ok,stroke-width:2px\n  class n1 ok",
        )

    def test_a_group_without_nodes_is_not_declared(self):
        figure = copy.deepcopy(phase2_figures()["graph"])
        figure["groups"].append({"id": "vazio", "text": "Vazio"})
        self.assertNotIn("g1", self.source("graph", figure))

    def test_timeline_source_has_no_title_and_no_delimiter_from_the_text(self):
        figure = copy.deepcopy(phase2_figures()["timeline"])
        figure["periods"][1]["events"] = ["Fase: Pix # novo"]
        self.assertEqual(
            self.source("timeline", figure),
            "timeline\n  #50;023 : Pagamento por cartão : Primeiros clientes\n  #50;024 : Fase Pix  novo",
        )

    def test_timeline_period_never_starts_with_a_statement_keyword(self):
        for text in ("title Plano", "section Fase", "accDescr {", "Title x", "%% nota"):
            figure = copy.deepcopy(phase2_figures()["timeline"])
            figure["periods"][0]["text"] = text
            self.assertRegex(self.source("timeline", figure).split("\n")[1], r"^  #\d+;")

    def test_only_graph_like_types_ask_for_elk(self):
        for kind in ("state", "er", "class", "graph"):
            self.assertTrue(self.source(kind).startswith("---\nconfig:\n  layout: elk\n---\n"), kind)
        self.assertTrue(self.source("timeline").startswith("timeline"))

    def test_hostile_text_never_changes_the_structure_of_the_source(self):
        for kind, paths in PHASE2_TEXT_FIELDS.items():
            clean = (lambda t: explain_render._mermaid_text(explain_render._timeline_clean(t))) if kind == "timeline" else explain_render._mermaid_text
            for path in paths:
                for text in HOSTILE_PHASE2_TEXTS:
                    if kind == "class" and path[-2] in ("attributes", "methods") and PHASE2_CLASS_UNSAFE.search(text):
                        continue
                    baseline = copy.deepcopy(phase2_figures()[kind])
                    set_path(baseline, path, "ZZ")
                    figure = copy.deepcopy(baseline)
                    set_path(figure, path, text)
                    base_source = self.source(kind, baseline)
                    hostile_source = self.source(kind, figure)
                    cleaner = explain_render._mermaid_label if path[-1] == "label" and kind in ("state", "class") else clean
                    neutral = cleaner(text).strip() if kind == "class" and path[-2] in ("attributes", "methods") else cleaner(text)
                    self.assertEqual(hostile_source.replace(neutral, "ZZ"), base_source, (kind, path, text))
                    self.assertEqual(hostile_source.count("\n"), base_source.count("\n"), (kind, path, text))
                    self.assertNotIn("%%", hostile_source.replace("ZZ", ""), (kind, path, text))
                    self.assertNotIn("<script", hostile_source, (kind, path, text))

    def test_hostile_period_text_keeps_one_line_per_period(self):
        for text in HOSTILE_PHASE2_TEXTS:
            figure = copy.deepcopy(phase2_figures()["timeline"])
            figure["periods"][0]["text"] = text
            lines = self.source("timeline", figure).split("\n")
            self.assertEqual(len(lines), 3, text)
            self.assertRegex(lines[1], r"^  #\d+;[^\n]* : Pagamento por cartão : Primeiros clientes$")
            self.assertEqual(lines[1].count(" : "), 2, text)
            self.assertNotRegex(lines[1], r"[%<>\"`]", text)

    def test_hostile_text_in_a_class_label_cannot_add_a_statement(self):
        figure = copy.deepcopy(phase2_figures()["class"])
        figure["relations"][1]["label"] = 'x"\nclick c0 call y()'
        lines = self.source("class", figure).split("\n")
        self.assertEqual(len(lines), len(self.source("class").split("\n")))
        self.assertEqual(lines[-1], "  c2 --|> c0 : x#34; click c0 call y()")

    def test_a_colon_in_a_state_or_class_label_becomes_an_entity_code(self):
        state = copy.deepcopy(phase2_figures()["state"])
        state["transitions"][0]["label"] = "se: a"
        self.assertIn("  s0 --> s1 : se#58; a", self.source("state", state))
        klass = copy.deepcopy(phase2_figures()["class"])
        klass["relations"][1]["label"] = "usa: x"
        self.assertTrue(self.source("class", klass).endswith(" : usa#58; x"))

    def test_the_word_direction_is_encoded_in_every_text_so_it_cannot_become_a_statement(self):
        for text in ("direction TB", "Direction lr", "direction   RL", "direction TBD", "a direction: BT b", "xdirection LR"):
            neutral = explain_render._mermaid_text(text)
            self.assertNotRegex(neutral, r"(?i)direction")
            self.assertEqual(html.unescape(re.sub(r"#(\d+);", lambda m: "&#" + m.group(1) + ";", neutral)), text)
        sample = load_sample()
        for figure in (sample["chapters"][0]["figures"][0], sample["chapters"][1]["figures"][0]):
            figure = copy.deepcopy(figure)
            key = "label" if figure["type"] == "sequence" else "text"
            figure["steps"][0][key] = "direction TB"
            builder = explain_render._mermaid_sequence if figure["type"] == "sequence" else explain_render._mermaid_flow
            self.assertNotRegex(builder(figure).replace("\n  direction", ""), r"(?i)direction")
        for kind, paths in PHASE2_TEXT_FIELDS.items():
            for path in paths:
                figure = copy.deepcopy(phase2_figures()[kind])
                set_path(figure, path, "direction LR")
                source = self.source(kind, figure)
                self.assertEqual(len(re.findall(r"(?i)direction", source)), 1 if kind in ("state", "class") else 0, (kind, path))

    def test_ids_never_reach_the_source_except_as_er_entity_names(self):
        figure = copy.deepcopy(phase2_figures()["state"])
        figure["states"][0]["id"] = "end"
        figure["initial"] = "end"
        figure["transitions"][0]["from"] = "end"
        self.assertNotRegex(self.source("state", figure), r"\bend\b")


class TestRenderPhase2Figures(unittest.TestCase):
    def html(self, kind):
        return explain_render.render_html(phase2_spec(kind), rng=random.Random(1))

    def confluence(self, kind):
        return explain_render.render_confluence(phase2_spec(kind), rng=random.Random(1))

    def test_each_page_carries_the_source_the_fallback_and_the_mermaid_policy(self):
        for kind in PHASE2_TYPES:
            page = self.html(kind)
            source = explain_render._escape(explain_render.MERMAID_BUILDERS[kind](phase2_figures()[kind]))
            self.assertIn('<pre class="fig-source" hidden>' + source + "</pre>", page, kind)
            self.assertIn('<div class="fig-fallback"><', page, kind)
            self.assertIn("<table>", re.search(r'(?s)<div class="fig-fallback">.*?</figure>', page).group(0), kind)
            self.assertIn("https://cdn.jsdelivr.net/npm/mermaid@12.2.0/", page, kind)
            self.assertIn("layout-elk@1.0.1", page, kind)
            self.assertNotIn("bpmn-js", page, kind)
            self.assertIn("mermaid.render(", page, kind)

    def test_the_policy_names_mermaid_for_a_page_with_only_a_new_type(self):
        for kind in PHASE2_TYPES:
            csp = re.search(r'Content-Security-Policy" content="([^"]*)"', self.html(kind)).group(1)
            self.assertEqual(csp, explain_render._page_csp(True, False), kind)
            self.assertIn("mermaid@12.2.0/", csp)

    def test_elk_is_decided_by_the_layout_line_in_the_source(self):
        page = self.html("state")
        self.assertIn(r"/^---\nconfig:\n  layout: elk\n---\n/.test(", page)
        self.assertNotIn("indexOf('sequenceDiagram')", page)

    def test_the_page_script_themes_the_er_rows_and_the_timeline_scale(self):
        page = self.html("er")
        for fragment in ("rowOdd: token('surface')", "attributeBackgroundColorOdd", "cScale' + i", "cScaleLabel' + i"):
            self.assertIn(fragment, page)

    def test_fallback_tables(self):
        state = self.html("state")
        self.assertIn("<th>Estado</th><th>Papel</th>", state)
        self.assertIn("<td>Rascunho</td><td>Inicial</td>", state)
        self.assertIn("<td>Pago</td><td>Final</td>", re.sub(r'<span class="tone-mark">.*?</span> ', "", state))
        self.assertIn("<th>De</th><th>Para</th><th>Condição</th>", state)
        er = self.html("er")
        self.assertIn("<th>Entidade</th><th>Tipo</th><th>Atributo</th><th>Chave</th><th>Comentário</th>", er)
        self.assertIn("<td>cliente</td><td>decimal(10,2)</td><td>limite</td><td></td><td>valor em reais</td>", er)
        self.assertIn("<td>pedido</td><td></td><td></td><td></td><td></td>", er)
        self.assertIn("<td>cliente</td><td>um</td><td>muitos</td><td>pedido</td><td>faz</td>", er)
        klass = self.html("class")
        self.assertIn("<td>Pagamento com cartão</td><td></td><td>Atributo</td><td>-numero: string</td>", klass)
        self.assertIn("<td>Pagamento</td><td>interface</td><td>Método</td><td>+cobrar(valor) bool</td>", klass)
        self.assertIn("<td>Pix</td><td>herança</td><td>Pagamento</td><td>usa</td>", klass)
        graph = self.html("graph")
        self.assertIn("<p>Notação: C4.</p>", graph)
        self.assertIn("<td>Nuvem</td>", graph)
        self.assertIn("<td>Banco de dados</td>", graph)
        self.assertIn("Tracejada", graph)
        timeline = self.html("timeline")
        self.assertIn("<td>2023</td><td>Pagamento por cartão</td>", timeline)
        self.assertIn("<td>2023</td><td>Primeiros clientes</td>", timeline)

    def test_confluence_uses_tables_with_the_tone_as_a_word(self):
        for kind in PHASE2_TYPES:
            fragment = self.confluence(kind)
            self.assertIn("<h3>" + phase2_figures()[kind]["title"] + "</h3>", fragment, kind)
            self.assertEqual(fragment.count("<table>") >= 1, True, kind)
            self.assertNotIn("tone-mark", fragment, kind)
            self.assertNotIn("fig-source", fragment, kind)
            self.assertNotIn("mermaid", fragment.lower(), kind)
        self.assertIn("<td>Ok: Pago</td><td>Final</td>", self.confluence("state"))
        self.assertIn("<td>Atenção: Enviado</td>", self.confluence("state"))
        self.assertIn("<td>Ok: API [Laravel]</td>", self.confluence("graph"))
        self.assertIn("<td>cliente</td><td>um</td><td>muitos</td><td>pedido</td><td>faz</td>", self.confluence("er"))
        self.assertIn("<p><em>Dois marcos.</em></p>", self.confluence("timeline"))

    def test_hostile_text_is_escaped_in_the_fallback_and_in_the_confluence_fragment(self):
        for kind, paths in PHASE2_TEXT_FIELDS.items():
            for path in paths:
                spec = phase2_spec(kind)
                figure = spec["chapters"][0]["figures"][0]
                set_path(figure, path, "</td><script>alert(1)</script>")
                if kind == "class" and path[-2] in ("attributes", "methods"):
                    set_path(figure, path, "</td><b>alert(1)</b>")
                for output in (
                    explain_render.render_html(spec, rng=random.Random(1)),
                    explain_render.render_confluence(spec, rng=random.Random(1)),
                ):
                    self.assertNotIn("<script>alert", output, (kind, path))
                    self.assertNotIn("<b>alert", output, (kind, path))
                    self.assertEqual(output.count("<script>"), 1 if output.startswith("<!doctype") else 0, (kind, path))

    def test_a_page_with_only_a_timeline_and_a_state_figure_loads_mermaid_once(self):
        spec = phase2_spec("timeline")
        spec["chapters"][1]["figures"] = [phase2_figures()["state"]]
        page = explain_render.render_html(spec, rng=random.Random(1))
        self.assertEqual(page.count("import('" + explain_render.MERMAID_URL), 1)
        self.assertEqual(page.count("mermaid.render("), 1)

    def test_write_rules_mentions_every_figure_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "rules.txt"
            explain_render.write_rules("writing", ["diagram"], out)
            text = out.read_text(encoding="utf-8")
        for kind in explain_render.FIGURE_TYPES:
            self.assertIn('"type": "' + kind + '"', text)


def wt_table(name="pedidos", columns=("id", "cliente"), rows=(("12", "Ana"), ("13", "Rui"))):
    return {"name": name, "columns": list(columns), "rows": [list(row) for row in rows]}


def wt_step(*tables, title="Etapa", note="O que acontece nesta etapa."):
    return {"title": title, "note": note, "tables": list(tables) or [wt_table()]}


def walkthrough_figure():
    columns = ("id", "cliente", "prazo_dias")
    return {
        "type": "walkthrough",
        "title": "O pedido 12 durante a migração",
        "caption": "Exemplo ilustrativo. Nada foi executado.",
        "steps": [
            wt_step(wt_table(), title="Antes da migração", note="A tabela ainda não tem prazo."),
            wt_step(
                wt_table(columns=columns, rows=(("12", "Ana", ""), ("13", "Rui", ""))),
                title="A coluna entra vazia",
                note="A coluna aceita valor vazio durante a troca.",
            ),
            wt_step(
                wt_table(columns=columns, rows=(("12", "Ana", "7"), ("14", "Lia", "3"))),
                title="Os pedidos antigos recebem o prazo",
                note="O preenchimento atualiza as linhas antigas.",
            ),
            wt_step(
                wt_table(columns=columns, rows=(("12", "Ana", "7"), ("14", "Lia", "3"))),
                wt_table(name="regras", columns=("nome", "valor"), rows=(("prazo_dias obrigatório", "sim"),)),
                title="A coluna passa a ser obrigatória",
                note="Os dados não mudam nesta etapa: muda a regra.",
            ),
        ],
    }


def walkthrough_spec(figure=None):
    return phase2_spec("walkthrough", figure if figure is not None else walkthrough_figure())


class TestWalkthroughChanges(unittest.TestCase):
    def changes(self, previous, current):
        return explain_render._walkthrough_changes(previous, current)

    def test_without_a_previous_step_nothing_is_marked(self):
        self.assertEqual(self.changes(None, wt_step()), (set(), []))

    def test_an_identical_step_has_no_marks_and_no_sentences(self):
        self.assertEqual(self.changes(wt_step(), wt_step()), (set(), []))

    def test_a_new_table_marks_the_header_and_every_cell(self):
        marks, gone = self.changes(wt_step(), wt_step(wt_table(), wt_table(name="fila", columns=("a", "b"), rows=(("1", "2"),))))
        self.assertEqual(marks, {(1, -1, 0), (1, -1, 1), (1, 0, 0), (1, 0, 1)})
        self.assertEqual(gone, [])

    def test_a_new_column_marks_the_column(self):
        current = wt_step(wt_table(columns=("id", "cliente", "prazo"), rows=(("12", "Ana", "7"), ("13", "Rui", "7"))))
        marks, gone = self.changes(wt_step(), current)
        self.assertEqual(marks, {(0, -1, 2), (0, 0, 2), (0, 1, 2)})
        self.assertEqual(gone, [])

    def test_a_new_row_marks_the_row(self):
        current = wt_step(wt_table(rows=(("12", "Ana"), ("13", "Rui"), ("14", "Lia"))))
        marks, gone = self.changes(wt_step(), current)
        self.assertEqual(marks, {(0, 2, 0), (0, 2, 1)})
        self.assertEqual(gone, [])

    def test_a_different_value_marks_the_cell(self):
        marks, gone = self.changes(wt_step(), wt_step(wt_table(rows=(("12", "Ana"), ("13", "Bia")))))
        self.assertEqual(marks, {(0, 1, 1)})
        self.assertEqual(gone, [])

    def test_a_value_that_becomes_empty_is_a_change(self):
        marks, _ = self.changes(wt_step(), wt_step(wt_table(rows=(("12", ""), ("13", "Rui")))))
        self.assertEqual(marks, {(0, 0, 1)})

    def test_a_table_that_left_is_a_sentence(self):
        previous = wt_step(wt_table(), wt_table(name="fila", columns=("a",), rows=(("1",),)))
        marks, gone = self.changes(previous, wt_step())
        self.assertEqual(marks, set())
        self.assertEqual(gone, ["Saiu a tabela fila."])

    def test_a_row_that_left_is_named_by_its_first_column(self):
        marks, gone = self.changes(wt_step(), wt_step(wt_table(rows=(("12", "Ana"),))))
        self.assertEqual(marks, set())
        self.assertEqual(gone, ["Saiu a linha 13 da tabela pedidos."])

    def test_a_column_that_left_is_a_sentence(self):
        marks, gone = self.changes(wt_step(), wt_step(wt_table(columns=("id",), rows=(("12",), ("13",)))))
        self.assertEqual(marks, set())
        self.assertEqual(gone, ["Saiu a coluna cliente da tabela pedidos."])

    def test_a_renamed_column_is_one_exit_and_one_entry(self):
        marks, gone = self.changes(wt_step(), wt_step(wt_table(columns=("id", "nome"))))
        self.assertEqual(marks, {(0, -1, 1), (0, 0, 1), (0, 1, 1)})
        self.assertEqual(gone, ["Saiu a coluna cliente da tabela pedidos."])

    def test_a_renamed_table_is_one_exit_and_one_entry(self):
        marks, gone = self.changes(wt_step(), wt_step(wt_table(name="compras", rows=(("12", "Ana"),))))
        self.assertEqual(marks, {(0, -1, 0), (0, -1, 1), (0, 0, 0), (0, 0, 1)})
        self.assertEqual(gone, ["Saiu a tabela pedidos."])

    def test_the_sentence_names_the_row_by_its_first_column_so_a_position_column_goes_after_it(self):
        queue = ("mensagem", "posicao", "tentativas")
        previous = wt_step(wt_table(name="fila", columns=queue, rows=(("41", "1", "2"), ("42", "2", "0"))))
        current = wt_step(wt_table(name="fila", columns=queue, rows=(("42", "1", "0"),)))
        marks, gone = self.changes(previous, current)
        self.assertEqual(gone, ["Saiu a linha 41 da tabela fila."])
        self.assertEqual(marks, {(0, 0, 1)})

    def test_a_change_only_of_order_is_not_detected(self):
        current = wt_step(wt_table(columns=("id", "cliente"), rows=(("13", "Rui"), ("12", "Ana"))))
        self.assertEqual(self.changes(wt_step(), current), (set(), []))
        swapped = wt_step(wt_table(), wt_table(name="fila", columns=("a",), rows=(("1",),)))
        self.assertEqual(self.changes(swapped, wt_step(swapped["tables"][1], swapped["tables"][0])), (set(), []))

    def test_a_value_follows_its_column_when_the_columns_change_place(self):
        current = wt_step(wt_table(columns=("id", "total", "cliente"), rows=(("12", "9", "Ana"), ("13", "8", "Rui"))))
        marks, gone = self.changes(wt_step(), current)
        self.assertEqual(marks, {(0, -1, 1), (0, 0, 1), (0, 1, 1)})
        self.assertEqual(gone, [])

    def test_white_space_the_page_does_not_show_is_not_a_change(self):
        current = wt_step(wt_table(name=" pedidos", columns=("id ", "cliente"), rows=(("12 ", "Ana"), ("13", "  Rui\n"))))
        self.assertEqual(self.changes(wt_step(), current), (set(), []))

    def test_the_comparison_does_not_change_the_steps(self):
        previous, current = wt_step(), wt_step(wt_table(columns=("id", "nome")))
        before = copy.deepcopy((previous, current))
        self.changes(previous, current)
        self.assertEqual((previous, current), before)


class TestValidateWalkthrough(unittest.TestCase):
    def errors(self, change=None):
        figure = walkthrough_figure()
        if change:
            change(figure)
        return explain_render.validate_spec(walkthrough_spec(figure))

    def assertRefused(self, change, prefix):
        errors = self.errors(change)
        self.assertTrue(any(e.startswith("chapters[0].figures[0]." + prefix) for e in errors), f"{prefix}: {errors}")

    def assertAccepted(self, change):
        self.assertEqual(self.errors(change), [])

    def table(self, figure, step=0, table=0):
        return figure["steps"][step]["tables"][table]

    def test_the_sample_passes_and_the_type_is_declared_outside_mermaid(self):
        self.assertEqual(self.errors(), [])
        self.assertIn("walkthrough", explain_render.FIGURE_TYPES)
        self.assertNotIn("walkthrough", explain_render.MERMAID_TYPES)
        self.assertNotIn("walkthrough", explain_render.MERMAID_BUILDERS)

    def test_the_step_count_goes_from_3_to_10(self):
        self.assertRefused(lambda f: f.update(steps=f["steps"][:2]), "steps")
        self.assertAccepted(lambda f: f.update(steps=f["steps"][:3]))
        base = walkthrough_figure()["steps"]
        self.assertRefused(lambda f: f.update(steps=base + base + base[:3]), "steps: deve ter de 3 a 10")
        self.assertAccepted(lambda f: f.update(steps=base + base + base[:2]))

    def test_steps_must_be_a_list_of_objects(self):
        self.assertRefused(lambda f: f.pop("steps"), "steps")
        self.assertRefused(lambda f: f.update(steps={"a": 1}), "steps")
        self.assertRefused(lambda f: f["steps"].__setitem__(1, "x"), "steps[1]")

    def test_a_step_needs_one_to_three_tables(self):
        self.assertRefused(lambda f: f["steps"][0].update(tables=[]), "steps[0].tables")
        self.assertRefused(lambda f: f["steps"][0].pop("tables"), "steps[0].tables")
        self.assertRefused(lambda f: f["steps"][0].update(tables="x"), "steps[0].tables")
        self.assertRefused(lambda f: f["steps"][0].update(tables=[3]), "steps[0].tables[0]")
        extra = [wt_table(name=name) for name in ("a", "b", "c", "d")]
        self.assertRefused(lambda f: f["steps"][0].update(tables=extra), "steps[0].tables: deve ter de 1 a 3")
        self.assertAccepted(lambda f: f["steps"][0].update(tables=extra[:3]))

    def test_a_table_name_repeated_in_the_step_is_refused(self):
        self.assertRefused(lambda f: f["steps"][0].update(tables=[wt_table(), wt_table()]), "steps[0].tables[1].name")
        self.assertRefused(lambda f: f["steps"][0].update(tables=[wt_table(), wt_table(name=" pedidos")]), "steps[0].tables[1].name")

    def test_a_table_can_have_up_to_six_columns(self):
        def columns(count):
            names = ["c" + str(n) for n in range(count)]
            return wt_table(columns=names, rows=(["v"] * count,))

        self.assertRefused(lambda f: f["steps"][0].update(tables=[columns(7)]), "steps[0].tables[0].columns")
        self.assertAccepted(lambda f: f["steps"][0].update(tables=[columns(6)]))
        self.assertRefused(lambda f: self.table(f).update(columns=[], rows=[]), "steps[0].tables[0].columns")
        self.assertRefused(lambda f: self.table(f).pop("columns"), "steps[0].tables[0].columns")
        self.assertRefused(lambda f: self.table(f).update(columns="id"), "steps[0].tables[0].columns")

    def test_a_repeated_column_is_refused(self):
        self.assertRefused(lambda f: self.table(f).update(columns=["id", "id"]), "steps[0].tables[0].columns[1]")
        self.assertRefused(lambda f: self.table(f).update(columns=["id", "id "]), "steps[0].tables[0].columns[1]")

    def test_a_table_can_have_up_to_eight_rows(self):
        rows = [[str(n), "x"] for n in range(9)]
        self.assertRefused(lambda f: self.table(f).update(rows=rows), "steps[0].tables[0].rows: deve ter no máximo 8")
        self.assertAccepted(lambda f: self.table(f).update(rows=rows[:8]))
        self.assertRefused(lambda f: self.table(f).pop("rows"), "steps[0].tables[0].rows")
        self.assertRefused(lambda f: self.table(f).update(rows="x"), "steps[0].tables[0].rows")

    def test_a_table_without_rows_is_accepted_because_a_queue_can_empty(self):
        self.assertAccepted(lambda f: self.table(f).update(rows=[]))

    def test_a_cell_above_60_characters_or_that_is_not_text_is_refused(self):
        self.assertRefused(lambda f: self.table(f)["rows"][0].__setitem__(1, "x" * 61), "steps[0].tables[0].rows[0][1]")
        self.assertAccepted(lambda f: self.table(f)["rows"][0].__setitem__(1, "x" * 60))
        for bad in (3, None, ["x"], True, {"a": 1}):
            self.assertRefused(lambda f: self.table(f)["rows"][0].__setitem__(1, bad), "steps[0].tables[0].rows[0][1]")

    def test_a_row_with_the_wrong_number_of_cells_is_refused(self):
        self.assertRefused(lambda f: self.table(f)["rows"][0].pop(), "steps[0].tables[0].rows[0]")
        self.assertRefused(lambda f: self.table(f)["rows"][0].append("x"), "steps[0].tables[0].rows[0]")
        self.assertRefused(lambda f: self.table(f)["rows"].__setitem__(0, "12"), "steps[0].tables[0].rows[0]")
        self.assertRefused(lambda f: self.table(f)["rows"].__setitem__(0, []), "steps[0].tables[0].rows[0]")

    def test_a_repeated_first_column_is_refused(self):
        self.assertRefused(lambda f: self.table(f).update(rows=[["12", "Ana"], ["12", "Rui"]]), "steps[0].tables[0].rows[1][0]")
        self.assertRefused(lambda f: self.table(f).update(rows=[["12", "Ana"], [" 12 ", "Rui"]]), "steps[0].tables[0].rows[1][0]")

    def test_an_empty_cell_is_accepted_but_the_first_column_identifies_the_row(self):
        self.assertAccepted(lambda f: self.table(f)["rows"][0].__setitem__(1, ""))
        self.assertAccepted(lambda f: self.table(f)["rows"][0].__setitem__(1, "   "))
        self.assertRefused(lambda f: self.table(f)["rows"][0].__setitem__(0, ""), "steps[0].tables[0].rows[0][0]")
        self.assertRefused(lambda f: self.table(f)["rows"][0].__setitem__(0, "  "), "steps[0].tables[0].rows[0][0]")

    def test_a_walkthrough_in_which_no_step_changes_the_state_is_refused(self):
        same = [wt_step(), wt_step(), wt_step()]
        self.assertRefused(lambda f: f.update(steps=same), "steps: nenhuma etapa muda o estado")

    def test_a_single_step_that_changes_nothing_is_accepted(self):
        same = [wt_step(), wt_step(), wt_step(wt_table(rows=(("12", "Ana"),)))]
        self.assertAccepted(lambda f: f.update(steps=same))
        reversed_rows = [wt_step(), wt_step(wt_table(rows=(("13", "Rui"), ("12", "Ana")))), wt_step()]
        self.assertRefused(lambda f: f.update(steps=reversed_rows), "steps: nenhuma etapa muda o estado")

    def test_the_texts_go_through_the_figure_text_rule(self):
        for bad in ("", "  ", "``"):
            self.assertRefused(lambda f: f["steps"][0].update(title=bad), "steps[0].title")
            self.assertRefused(lambda f: f["steps"][0].update(note=bad), "steps[0].note")
            self.assertRefused(lambda f: self.table(f).update(name=bad), "steps[0].tables[0].name")
            self.assertRefused(lambda f: self.table(f).update(columns=[bad, "cliente"]), "steps[0].tables[0].columns[0]")
        self.assertRefused(lambda f: f["steps"][0].pop("title"), "steps[0].title")
        self.assertRefused(lambda f: f["steps"][0].pop("note"), "steps[0].note")
        self.assertRefused(lambda f: self.table(f).pop("name"), "steps[0].tables[0].name")
        self.assertRefused(lambda f: f["steps"][0].update(note=3), "steps[0].note")

    def test_the_names_of_table_and_column_also_stop_at_60_characters(self):
        self.assertRefused(lambda f: self.table(f).update(name="x" * 61), "steps[0].tables[0].name")
        self.assertAccepted(lambda f: self.table(f).update(name="x" * 60))
        self.assertRefused(lambda f: self.table(f).update(columns=["id", "x" * 61]), "steps[0].tables[0].columns[1]")
        self.assertAccepted(lambda f: self.table(f).update(columns=["id", "x" * 60]))

    def test_the_figure_needs_title_and_caption_and_no_tone(self):
        self.assertRefused(lambda f: f.pop("title"), "title")
        self.assertRefused(lambda f: f.pop("caption"), "caption")
        self.assertAccepted(lambda f: f.update(caption=""))

    def test_the_document_rule_about_the_word_aula_reaches_the_cells(self):
        errors = self.errors(lambda f: self.table(f)["rows"][0].__setitem__(1, "esta aula"))
        self.assertTrue(any("não chame o documento de aula" in e for e in errors), errors)

    def test_junk_in_any_field_is_reported_without_raising(self):
        for junk in (3, None, [1], {"a": 1}):
            for change in (
                lambda f: f.update(steps=[junk, junk, junk]),
                lambda f: f["steps"][0].update(tables=junk),
                lambda f: f["steps"][0].update(tables=[junk]),
                lambda f: self.table(f).update(columns=junk),
                lambda f: self.table(f).update(rows=junk),
                lambda f: self.table(f).update(rows=[junk]),
                lambda f: self.table(f).update(columns=[junk, "x"]),
                lambda f: self.table(f).update(name=junk),
            ):
                self.assertTrue(self.errors(change), junk)


HOSTILE_WALKTHROUGH_TEXTS = ("</td><script>alert(1)</script>", "<img src=x onerror=alert(1)>", '"><b>x</b>', "`<i>x</i>`", "' onclick='alert(1)")


def walkthrough_fragment(page):
    return re.search(r'(?s)<figure class="figure walkthrough">.*?</figure>', page).group(0)


def walkthrough_css(page):
    style = re.search(r"(?s)<style>(.*?)</style>", page).group(1)
    return [line for line in style.splitlines() if ".wt-" in line]


class TestRenderWalkthrough(HostileContentChecks, unittest.TestCase):
    def page(self, spec=None):
        return explain_render.render_html(spec if spec is not None else walkthrough_spec(), rng=random.Random(1))

    def fragment(self, spec=None):
        return walkthrough_fragment(self.page(spec))

    def steps(self, spec=None):
        return re.findall(r'(?s)<div class="wt-step">.*?(?=<div class="wt-step">|<div class="wt-nav")', self.fragment(spec))

    def test_every_step_comes_out_in_sequence_with_its_number(self):
        fragment = self.fragment()
        positions = [
            fragment.index("Etapa " + str(n + 1) + " de 4</p>" + '<p class="wt-step-title">' + step["title"])
            for n, step in enumerate(walkthrough_figure()["steps"])
        ]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(fragment.count('<div class="wt-step">'), 4)
        self.assertEqual(fragment.count('<p class="wt-note">'), 4)

    def test_without_javascript_the_steps_stay_visible_and_the_controls_stay_hidden(self):
        fragment = self.fragment()
        self.assertNotIn('class="wt-step" hidden', fragment)
        self.assertNotIn("is-stepping", fragment)
        self.assertIn('<div class="wt-nav" hidden>', fragment)
        self.assertRegex(fragment, r'<p class="wt-counter" aria-live="polite" hidden>')
        page = self.page()
        self.assertIn(".is-stepping .wt-step:not(.is-current)", page)

    def test_the_controls_name_the_buttons_and_the_numbers(self):
        fragment = self.fragment()
        self.assertIn('<button type="button" class="wt-prev">Anterior</button>', fragment)
        self.assertIn('<button type="button" class="wt-next">Próxima</button>', fragment)
        for number in range(1, 5):
            self.assertIn('<button type="button" class="wt-number" aria-label="Ir para a etapa ' + str(number) + '">' + str(number) + "</button>", fragment)
        self.assertEqual(fragment.count('class="wt-number"'), 4)

    def test_the_counter_is_a_live_region_above_the_steps(self):
        fragment = self.fragment()
        self.assertLess(fragment.index('aria-live="polite"'), fragment.index('<div class="wt-step">'))
        self.assertEqual(fragment.count("aria-live"), 1)

    def test_the_first_step_has_no_mark(self):
        first = self.steps()[0]
        self.assertNotIn("wt-changed", first)
        self.assertNotIn("mudou", first)
        self.assertNotIn("wt-removed", first)

    def test_a_changed_cell_has_the_class_and_the_word(self):
        steps = self.steps()
        self.assertIn('<td class="wt-changed">7 <span class="wt-mark">mudou</span></td>', steps[2])
        self.assertIn("<td>Ana</td>", steps[2])

    def test_a_new_column_marks_its_header_and_its_cells(self):
        second = self.steps()[1]
        self.assertIn('<th class="wt-changed">prazo_dias <span class="wt-mark">mudou</span></th>', second)
        self.assertIn("<th>id</th>", second)
        self.assertEqual(second.count('<td class="wt-changed"> <span class="wt-mark">mudou</span></td>'), 2)

    def test_a_new_row_marks_every_cell_of_the_row(self):
        third = self.steps()[2]
        for value in ("14", "Lia", "3"):
            self.assertIn('<td class="wt-changed">' + value + ' <span class="wt-mark">mudou</span></td>', third)

    def test_what_left_is_a_generated_sentence_below_the_tables(self):
        third = self.steps()[2]
        self.assertIn('<p class="wt-removed">Saiu a linha 13 da tabela pedidos.</p>', third)
        self.assertLess(third.index("</table>"), third.index("wt-removed"))

    def test_a_step_identical_to_the_previous_one_has_no_mark(self):
        figure = walkthrough_figure()
        figure["steps"].append(copy.deepcopy(figure["steps"][-1]))
        figure["steps"][-1]["title"] = "A conferência passa"
        spec = walkthrough_spec(figure)
        self.assertEqual(explain_render.validate_spec(spec), [])
        last = self.steps(spec)[-1]
        self.assertNotIn("wt-changed", last)
        self.assertNotIn("wt-removed", last)
        self.assertIn("Etapa 5 de 5", last)

    def test_the_table_scrolls_inside_its_own_container(self):
        third = self.steps()[2]
        self.assertIn('<div class="wt-scroll" tabindex="0" role="group" aria-label="pedidos"><table>', third)
        self.assertIn('<p class="wt-table-name">pedidos</p>', third)

    def test_the_colours_come_from_tokens(self):
        rules = walkthrough_css(self.page())
        self.assertTrue(rules)
        for rule in rules:
            self.assertNotRegex(rule, r"#[0-9a-fA-F]{3,6}\b", rule)
        joined = "\n".join(rules)
        self.assertIn("var(--warn-bg)", joined)
        self.assertIn("var(--warn-fg)", joined)
        self.assertIn("var(--accent)", joined)

    def test_two_walkthroughs_have_no_id_and_each_one_is_wired_by_its_own_figure(self):
        spec = walkthrough_spec()
        spec["chapters"][1]["figures"] = [walkthrough_figure()]
        page = self.page(spec)
        self.assertEqual(page.count('<figure class="figure walkthrough">'), 2)
        for fragment in re.findall(r'(?s)<figure class="figure walkthrough">.*?</figure>', page):
            self.assertNotIn(" id=", fragment)
        ids = [attrs["id"] for _, attrs, _ in collect_tags(page) if "id" in attrs]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn("querySelectorAll('figure.walkthrough')", page)
        self.assertEqual(page.count("querySelectorAll('figure.walkthrough')"), 1)

    def test_every_control_is_looked_up_inside_its_own_figure(self):
        script = explain_render.WALKTHROUGH_JS
        self.assertEqual(re.findall(r"document\.querySelector(?:All)?\('([^']*)'\)", script), ["figure.walkthrough"])
        self.assertNotIn("getElementById", script)
        lookups = re.findall(r"([\w\]]+)\.querySelector(?:All)?\('([^']*)'\)", script)
        controls = {selector: owner for owner, selector in lookups if selector != "figure.walkthrough"}
        for selector in (".wt-step", ".wt-number", ".wt-counter", ".wt-nav", ".wt-prev", ".wt-next"):
            self.assertEqual(controls.get(selector), "figure", selector)
        self.assertEqual(controls.get(".wt-count"), "index]")
        self.assertIn("var steps = Array.prototype.slice.call(figure.querySelectorAll('.wt-step'));", script)
        self.assertIn("steps[index].querySelector('.wt-count')", script)

    def test_a_page_with_only_a_walkthrough_loads_no_library_and_keeps_the_policy(self):
        spec = without_interaction(walkthrough_spec())
        self.assertEqual(explain_render.validate_spec(spec), [])
        page = self.page(spec)
        csp = re.search(r'Content-Security-Policy" content="([^"]*)"', page).group(1)
        self.assertEqual(csp, explain_render.CSP)
        for absent in ("mermaid", "bpmn-js", "fig-source", "fig-bpmn", "<iframe"):
            self.assertNotIn(absent, re.sub(r"(?s)<style>.*?</style>", "", page))
        self.assertIn("querySelectorAll('figure.walkthrough')", page)

    def test_a_page_without_walkthrough_does_not_carry_its_script(self):
        page = explain_render.render_html(without_bpmn(), rng=random.Random(1))
        self.assertNotIn("querySelectorAll('figure.walkthrough')", page)

    def test_a_walkthrough_next_to_a_mermaid_figure_keeps_both_scripts(self):
        spec = walkthrough_spec()
        spec["chapters"][1]["figures"] = [phase2_figures()["state"]]
        page = self.page(spec)
        self.assertIn("querySelectorAll('figure.walkthrough')", page)
        self.assertIn("mermaid.render(", page)
        self.assertEqual(re.search(r'Content-Security-Policy" content="([^"]*)"', page).group(1), explain_render._page_csp(True, False))

    def test_the_script_has_no_animation_and_no_automatic_advance(self):
        script = explain_render.WALKTHROUGH_JS
        for absent in ("setInterval", "setTimeout", "requestAnimationFrame", "innerHTML", "animate"):
            self.assertNotIn(absent, script)

    def test_hostile_text_is_escaped_everywhere(self):
        def cell(figure, text):
            figure["steps"][0]["tables"][0]["rows"][0][1] = text

        def column(figure, text):
            figure["steps"][0]["tables"][0]["columns"][1] = text

        def name(figure, text):
            figure["steps"][0]["tables"][0]["name"] = text

        def title(figure, text):
            figure["steps"][0]["title"] = text

        def note(figure, text):
            figure["steps"][0]["note"] = text

        def outputs(spec):
            return self.page(spec), explain_render.render_confluence(spec, rng=random.Random(1))

        def count(markup, tag):
            return [name for name, _, _ in collect_tags(markup)].count(tag)

        for write in (cell, column, name, title, note):
            clean = walkthrough_figure()
            write(clean, "ZZ")
            baseline = outputs(walkthrough_spec(clean))
            for text in HOSTILE_WALKTHROUGH_TEXTS:
                figure = walkthrough_figure()
                write(figure, text)
                spec = walkthrough_spec(figure)
                self.assertEqual(explain_render.validate_spec(spec), [], (write.__name__, text))
                for output, base, scripts in zip(outputs(spec), baseline, (1, 0)):
                    self.assertNoInjectedMarkup(output, scripts, count(base, "svg"), count(base, "iframe"))
                    shape = [[tag for tag, _, _ in collect_tags(markup) if tag != "code"] for markup in (output, base)]
                    self.assertEqual(shape[0], shape[1], (write.__name__, text))
                    self.assertNotIn("<b>x</b>", output)
                    self.assertNotIn("alert(1)</script>", output)

    def test_a_cell_is_literal_text_so_markdown_and_backticks_stay_as_they_are(self):
        figure = walkthrough_figure()
        figure["steps"][0]["tables"][0]["rows"][0][1] = "`a` **b** *c* \"d\""
        step = self.steps(walkthrough_spec(figure))[0]
        self.assertIn("<td>`a` **b** *c* &quot;d&quot;</td>", step)

    def test_a_change_only_of_a_hostile_value_is_still_marked_once(self):
        figure = walkthrough_figure()
        figure["steps"][0]["tables"][0]["rows"][0][1] = "<script>"
        spec = walkthrough_spec(figure)
        second = self.steps(spec)[1]
        self.assertIn('<td class="wt-changed">Ana <span class="wt-mark">mudou</span></td>', second)


class TestWalkthroughOutsideThePage(unittest.TestCase):
    def confluence(self, spec=None):
        return explain_render.render_confluence(spec if spec is not None else walkthrough_spec(), rng=random.Random(1))

    def with_reference(self, label, change):
        spec = walkthrough_spec()
        spec["references"].append({"label": label, "url": "https://example.com/" + label.lower()})
        change(spec["chapters"][0]["figures"][0])
        return spec

    def test_confluence_brings_the_steps_in_sequence_with_the_marks_as_words(self):
        fragment = self.confluence()
        self.assertIn(
            "<h3>O pedido 12 durante a migração</h3>"
            "<h4>Etapa 1 de 4: Antes da migração</h4><p>A tabela ainda não tem prazo.</p>"
            "<p><strong>pedidos</strong></p><table><thead><tr><th>id</th><th>cliente</th></tr></thead>"
            "<tbody><tr><td>12</td><td>Ana</td></tr><tr><td>13</td><td>Rui</td></tr></tbody></table>"
            "<h4>Etapa 2 de 4: A coluna entra vazia</h4>",
            fragment,
        )
        self.assertIn("<th>prazo_dias (mudou)</th>", fragment)
        self.assertIn("<td>7 (mudou)</td>", fragment)
        self.assertIn("<td>14 (mudou)</td><td>Lia (mudou)</td><td>3 (mudou)</td>", fragment)
        self.assertIn("</table><p>Saiu a linha 13 da tabela pedidos.</p><h4>Etapa 4 de 4", fragment)
        self.assertIn("<p><strong>regras</strong></p>", fragment)
        self.assertIn("<p><em>Exemplo ilustrativo. Nada foi executado.</em></p>", fragment)
        for absent in ("wt-", "<button", "aria-live", "mermaid", "class="):
            self.assertNotIn(absent, re.search(r"(?s)<h3>O pedido 12.*?</em></p>", fragment).group(0))

    def test_reading_minutes_count_the_title_and_the_note_of_each_step(self):
        figure = walkthrough_figure()
        for step in figure["steps"]:
            step["title"] = " ".join(["titulo"] * 25)
            step["note"] = " ".join(["nota"] * 25)
            step["tables"][0]["rows"][0][1] = "x" * 5
        spec = {"chapters": [{"title": "", "plain": "", "body": "", "figures": [figure]}]}
        self.assertEqual(explain_render._reading_minutes(spec), 2)
        figure["steps"] = figure["steps"][:3]
        self.assertEqual(explain_render._reading_minutes(spec), 1)

    def test_reading_minutes_do_not_count_the_tables(self):
        figure = walkthrough_figure()
        spec = {"chapters": [{"title": "", "plain": "", "body": "", "figures": [figure]}]}
        before = explain_render._reading_minutes(spec)
        for step in figure["steps"]:
            for table in step["tables"]:
                table["rows"] = [[" ".join(["palavra"] * 60)] + row[1:] for row in table["rows"]]
        self.assertEqual(explain_render._reading_minutes(spec), before)

    def test_a_label_only_in_a_step_title_is_not_shown_text(self):
        spec = self.with_reference("Lote", lambda f: f["steps"][0].update(title="Lote antes da migração"))
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any("não aparece em nenhum texto do documento (Lote)" in e for e in errors), errors)

    def test_the_step_title_gets_no_link_and_the_rest_does(self):
        def change(figure):
            figure["steps"][0]["title"] = "Lote antes da migração"
            figure["steps"][0]["note"] = "O Lote ainda não tem prazo."
            figure["steps"][0]["tables"][0]["rows"][0][1] = "Lote"
            figure["steps"][0]["tables"][0]["columns"][1] = "Lote"
            figure["steps"][0]["tables"][0]["name"] = "Lote"
            figure["caption"] = "Lote ilustrativo."

        spec = self.with_reference("Lote", change)
        self.assertEqual(explain_render.validate_spec(spec), [])
        anchor = '<a href="https://example.com/lote" target="_blank" rel="noopener noreferrer">Lote</a>'
        page = explain_render.render_html(spec, rng=random.Random(1))
        first = re.search(r'(?s)<div class="wt-step">.*?(?=<div class="wt-step">)', walkthrough_fragment(page)).group(0)
        self.assertIn('<p class="wt-step-title">Lote antes da migração</p>', first)
        self.assertIn('<p class="wt-note">O ' + anchor + " ainda não tem prazo.</p>", first)
        self.assertIn("<td>" + anchor + "</td>", first)
        self.assertIn("<th>" + anchor + "</th>", first)
        self.assertIn('<p class="wt-table-name">' + anchor + "</p>", first)
        self.assertIn('aria-label="Lote"', first)
        self.assertIn("<figcaption>" + anchor + " ilustrativo.</figcaption>", page)
        fragment = self.confluence(spec)
        self.assertIn("<h4>Etapa 1 de 4: Lote antes da migração</h4>", fragment)
        self.assertIn("<td>" + anchor + "</td>", fragment)

    def test_a_link_written_in_the_step_title_shows_only_the_text(self):
        figure = walkthrough_figure()
        figure["steps"][0]["title"] = "Antes da [migração](https://example.com/m)"
        spec = walkthrough_spec(figure)
        page = explain_render.render_html(spec, rng=random.Random(1))
        self.assertIn('<p class="wt-step-title">Antes da migração</p>', page)
        self.assertNotIn("example.com/m", page)

    def test_generated_words_are_never_linked(self):
        def change(figure):
            figure["steps"][2]["note"] = "Saiu um pedido e o prazo mudou na Etapa seguinte."

        for label in ("Saiu", "mudou", "Etapa"):
            spec = self.with_reference(label, change)
            self.assertEqual(explain_render.validate_spec(spec), [], label)
            third = re.findall(r'(?s)<div class="wt-step">.*?(?=<div class="wt-step">)', walkthrough_fragment(explain_render.render_html(spec, rng=random.Random(1))))[2]
            note = re.search(r'<p class="wt-note">.*?</p>', third).group(0)
            self.assertIn("<a href", note, label)
            self.assertEqual(third.count("<a href"), 1, label)

    def test_delta_names_the_table_and_the_row_by_its_first_column(self):
        before = walkthrough_spec()
        after = copy.deepcopy(before)
        steps = after["chapters"][0]["figures"][0]["steps"]
        steps[2]["tables"][0]["rows"][0][2] = "9"
        steps[2]["tables"][0]["rows"].insert(0, ["11", "Bia", "5"])
        content, changed = explain_render.document_delta(before, after)
        chapter = before["chapters"][0]["title"]
        place = "figures[O pedido 12 durante a migração].steps[Os pedidos antigos recebem o prazo].tables[pedidos].rows"
        self.assertIn("## " + chapter + " [" + place + "[12][2]]\n-7\n+9", content)
        self.assertIn("## " + chapter + " [" + place + "[11][0]]\n+11", content)
        self.assertNotIn("[14]", content)
        self.assertEqual(changed, 4)

    def test_delta_ignores_a_change_of_table_order(self):
        before = walkthrough_spec()
        after = copy.deepcopy(before)
        tables = after["chapters"][0]["figures"][0]["steps"][3]["tables"]
        tables.reverse()
        self.assertEqual(explain_render.document_delta(before, after), ("", 0))


class TestLanguageAndAudience(unittest.TestCase):
    def assertHasError(self, spec, prefix):
        errors = explain_render.validate_spec(spec)
        self.assertTrue(any(e.startswith(prefix) for e in errors), f"nenhum erro começa com {prefix!r}: {errors}")

    def assertNoError(self, spec, prefix):
        errors = explain_render.validate_spec(spec)
        self.assertFalse(any(e.startswith(prefix) for e in errors), f"erro inesperado {prefix!r}: {errors}")

    def test_lang_and_audience_default_to_pt_br_and_technical(self):
        spec = load_sample()
        self.assertEqual(explain_render.validate_spec(spec), [])
        self.assertEqual(explain_render.spec_lang(spec), "pt-BR")
        self.assertEqual(explain_render.spec_audience(spec), "technical")

    def test_invalid_lang_and_audience_are_errors(self):
        for value in ("pt", "EN", None, 1, ["en"]):
            for field in ("lang", "audience"):
                spec = load_sample()
                spec[field] = value
                self.assertHasError(spec, field)
                self.assertEqual(explain_render.spec_lang(spec), "pt-BR")
                self.assertEqual(explain_render.spec_audience(spec), "technical")

    def test_invalid_lang_in_cli_fails_without_traceback(self):
        spec = load_sample()
        spec["lang"] = "pt"
        out, err = io.StringIO(), io.StringIO()
        old_stdin = sys.stdin
        sys.stdin = io.StringIO(json.dumps(spec))
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = explain_render.main([])
        finally:
            sys.stdin = old_stdin
        self.assertEqual(code, 1)
        self.assertIn("lang:", err.getvalue())
        self.assertNotIn("Traceback", err.getvalue())

    def test_invalid_lang_falls_back_to_pt_br_rules(self):
        spec = load_sample()
        spec["lang"] = "pt"
        spec["chapters"][0]["body"] = "Nesta aula."
        self.assertHasError(spec, "lang")
        self.assertHasError(spec, "chapters[0].body")

    def test_other_audience_requires_a_note(self):
        spec = load_sample()
        spec["audience"] = "other"
        self.assertHasError(spec, "audience_note")
        spec["audience_note"] = ""
        self.assertHasError(spec, "audience_note")
        spec["audience_note"] = "Time de suporte"
        self.assertNoError(spec, "audience_note")
        spec["audience"] = "technical"
        self.assertNoError(spec, "audience_note")

    def test_verification_state_is_optional_and_closed(self):
        spec = load_sample()
        spec["provenance"].pop("verification", None)
        self.assertEqual(explain_render.validate_spec(spec), [])
        for value in explain_render.VERIFICATION_STATES:
            spec["provenance"]["verification"] = value
            self.assertNoError(spec, "provenance.verification")
        spec["provenance"]["verification"] = "done"
        self.assertHasError(spec, "provenance.verification")

    def test_lesson_phrase_follows_the_document_language(self):
        spec = load_sample()
        spec["lang"] = "en"
        spec["chapters"][0]["body"] = "In this lesson we see it."
        self.assertHasError(spec, "chapters[0].body")
        spec["chapters"][0]["body"] = "nesta aula"
        self.assertNoError(spec, "chapters[0].body")
        spec["chapters"][0]["body"] = "this class retries"
        self.assertNoError(spec, "chapters[0].body")
        spec["lang"] = "es"
        spec["chapters"][0]["body"] = "En esta lección vemos."
        self.assertHasError(spec, "chapters[0].body")

    def test_attention_prefix_follows_the_document_language(self):
        spec = load_sample()
        spec["lang"] = "en"
        for body in ("Point to check: x", "**Points to check:** x"):
            spec["chapters"][0]["body"] = body
            self.assertHasError(spec, "chapters[0].body")
        spec["chapters"][0]["body"] = "Ponto para verificar: x"
        self.assertNoError(spec, "chapters[0].body")
        spec["lang"] = "es"
        spec["chapters"][0]["body"] = "Punto a verificar: x"
        self.assertHasError(spec, "chapters[0].body")

    def test_question_cannot_start_with_the_inference_word_of_the_language(self):
        for lang, word in (("en", "Inference"), ("es", "Inferencia")):
            spec = load_sample()
            spec["lang"] = lang
            spec["chapters"][0]["quiz"][0]["question"] = f"{word}: qual?"
            self.assertHasError(spec, "chapters[0].quiz[0].question")

    def test_document_context_restores_previous_values(self):
        with explain_render.document_context({"lang": "es"}):
            with explain_render.document_context({"lang": "en"}):
                self.assertEqual(explain_render.active_lang(), "en")
            self.assertEqual(explain_render.active_lang(), "es")
        self.assertEqual(explain_render.active_lang(), "pt-BR")
        self.assertEqual(explain_render.active_audience(), "technical")


def complete_document():
    """Documento com tudo o que a página e o fragmento escrevem: cada tipo de figura, interação, pontos, consulta, perguntas com inferência e verificações em aberto.

    Os textos trocados da fixture evitam as palavras dos rótulos fixos, para que o teste de idioma não as ignore por aparecerem no JSON.
    """
    spec = fully_populated()
    interaction = spec["chapters"][0]["interactive"][0]
    interaction["js"] = interaction["js"].replace("'Falhas: '", "'Tentativas: '").replace("Próxima espera", "Espera seguinte").replace("'Falha '", "'Tentativa '")
    spec["analysis"]["problem"] = "Erros temporários do destino geravam rajadas de reenvios que agravavam a instabilidade."
    spec["chapters"][0]["quiz"][0]["question"] = "Por que existe o intervalo crescente entre tentativas de reenvio?"
    spec["chapters"][1]["figures"][0]["title"] = "Caminho de uma mensagem que falha"
    spec["points"] = [
        {"chapter": "fila-de-falhas", "text": POINT_TEXT},
        {"chapter": "fila-de-falhas", "text": "se o aviso chega a quem opera o worker."},
        {"chapter": "intervalo-crescente", "text": "se o intervalo máximo vale para todos os destinos."},
    ]
    spec["complexity"]["final"].append({"indicator": "Cobertura de testes", "level": "not_estimated", "reason": "Os testes não foram lidos."})
    figures = phase2_figures()
    walkthrough = walkthrough_figure()
    walkthrough["steps"].append(wt_step(wt_table(rows=(("12", "Ana"), ("14", "Lia"))), title="A coluna sai", note="A regra e a coluna saem."))
    spec["chapters"][0]["figures"] += [figures[kind] for kind in PHASE2_TYPES] + [walkthrough]
    spec["chapters"][1]["figures"].append(
        bpmn_figure(
            nodes=[
                bpmn_node("s", "start", text="Pedido recebido"),
                bpmn_node("p", "parallel", text="Divide"),
                bpmn_node("a", text="Valida o pedido"),
                bpmn_node("b", text="Reserva o estoque"),
                bpmn_node("j", "exclusive", text=""),
                bpmn_node("e", "end", text="Pedido pronto"),
            ],
            flows=[bpmn_link("s", "p"), bpmn_link("p", "a"), bpmn_link("p", "b"), bpmn_link("a", "j"), bpmn_link("b", "j"), bpmn_link("j", "e")],
        )
    )
    spec["chapters"][1]["final_quiz"][0]["inference"] = "por leitura de `services/resend.py`"
    return with_reference_chapter(spec)


class ShownText(HTMLParser):
    """Junta o que o leitor vê ou ouve: o texto fora de script e style, com o código das figuras, e os atributos aria-label e title. Guarda à parte o lang de cada html e o documento de cada srcdoc."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.langs = []
        self.frames = []
        self.code_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style"):
            self.code_depth += 1
        if tag == "html":
            self.langs.append(attrs.get("lang"))
        self.parts += [attrs[name] for name in ("aria-label", "title") if attrs.get(name)]
        if tag == "iframe" and "srcdoc" in attrs:
            self.frames.append(attrs["srcdoc"])

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.code_depth -= 1

    def handle_data(self, data):
        if not self.code_depth:
            self.parts.append(data)


def shown_text(markup):
    """Devolve o texto exibido, com o dos documentos de srcdoc, os lang dos html da marcação e os lang de cada srcdoc."""
    parser = ShownText()
    parser.feed(markup)
    parser.close()
    parts = list(parser.parts)
    frame_langs = []
    for frame in parser.frames:
        text, langs, _ = shown_text(frame)
        parts.append(text)
        frame_langs.append(langs)
    return "\n".join(parts), parser.langs, frame_langs


def whole_word(piece):
    start = r"(?<!\w)" if re.match(r"\w", piece) else ""
    end = r"(?!\w)" if re.search(r"\w$", piece) else ""
    return re.compile(start + re.escape(piece) + end)


def template_fields(value):
    return {field for _, field, _, _ in string.Formatter().parse(value) if field is not None}


class TestTexts(unittest.TestCase):
    def test_every_language_has_the_same_keys_and_placeholders(self):
        texts = explain_render.TEXTS
        self.assertEqual(set(texts), set(explain_render.LANGS))
        keys = set(texts["pt-BR"])
        for lang in explain_render.LANGS:
            self.assertEqual(set(texts[lang]), keys, lang)
            for key in keys:
                self.assertTrue(texts[lang][key].strip(), (lang, key))
                self.assertEqual(template_fields(texts[lang][key]), template_fields(texts["pt-BR"][key]), (lang, key))

    def test_page_without_lang_equals_the_pt_br_page(self):
        explicit = load_sample()
        explicit.update(lang="pt-BR", audience="technical")
        self.assertEqual(
            explain_render.render_html(load_sample(), random.Random(7)), explain_render.render_html(explicit, random.Random(7))
        )
        self.assertEqual(
            explain_render.render_confluence(load_sample(), random.Random(7)), explain_render.render_confluence(explicit, random.Random(7))
        )

    def test_no_portuguese_text_left_in_other_languages(self):
        portuguese = explain_render.TEXTS["pt-BR"]
        for lang in ("en", "es"):
            spec = complete_document()
            spec["lang"] = lang
            body = spec["chapters"][1]["body"]
            spec["chapters"][1]["body"] = body.replace(portuguese["label.inference"], explain_render.TEXTS[lang]["label.inference"])
            self.assertEqual(explain_render.validate_spec(spec), [])
            self.assertEqual({f["type"] for c in spec["chapters"] for f in c["figures"]}, set(explain_render.FIGURE_TYPES))
            written = json.dumps(spec, ensure_ascii=False)
            pieces = {
                piece
                for key, value in portuguese.items()
                if value != explain_render.TEXTS[lang][key]
                for literal, _, _, _ in string.Formatter().parse(value)
                for piece in [literal.strip()]
                if sum(char.isalpha() for char in piece) >= 3 and piece not in written
            }
            page = explain_render.render_html(spec, random.Random(7))
            fragment = explain_render.render_confluence(spec, random.Random(7))
            self.assertEqual(explain_render.active_lang(), "pt-BR")
            for name, output in (("página", page), ("fragmento", fragment)):
                text, _, _ = shown_text(output)
                left = sorted(piece for piece in pieces if whole_word(piece).search(text))
                self.assertEqual(left, [], f"{lang}, {name}")
            _, langs, frame_langs = shown_text(page)
            self.assertEqual(langs, [lang])
            self.assertEqual(frame_langs, [[lang]])

    def test_score_texts_come_from_the_page_language(self):
        spec = load_sample()
        spec["lang"] = "en"
        page = explain_render.render_html(spec, random.Random(7))
        with explain_render.document_context(spec):
            expected = explain_render.t("quiz.score_many", correct=0, total=3)
            templates = {
                role: (explain_render.t("quiz." + role + "_one"), explain_render.t("quiz." + role + "_many")) for role in ("score", "answered")
            }
            verdicts = (explain_render.t("quiz.verdict_correct"), explain_render.t("quiz.verdict_wrong"))
        self.assertEqual(re.search(r'<p id="quiz-score"[^>]*>(.*?)</p>', page).group(1), expected)
        roles = [attrs for _, attrs, _ in collect_tags(page) if attrs.get("data-role") in templates]
        self.assertEqual(len(roles), 4)
        for attrs in roles:
            self.assertEqual((attrs["data-one"], attrs["data-many"]), templates[attrs["data-role"]])
        for literal in ("' de '", "correta", "Respondida"):
            self.assertNotIn(literal, explain_render.PAGE_JS)
        script = re.search(r"(?s)<script>(.*?)</script>", page).group(1)
        for verdict in verdicts:
            self.assertIn(json.dumps(verdict), script)
        self.assertNotIn("Resposta", script)

    def test_braces_in_user_text_stay_literal(self):
        figure = walkthrough_figure()
        figure["steps"] = [
            wt_step(wt_table(name="{table}", columns=("id", "{0}")), title="}{"),
            wt_step(wt_table(name="{table}", columns=("id",), rows=(("12",), ("13",))), title="Sem a coluna"),
            wt_step(wt_table(name="{table}", columns=("id",), rows=(("12",),)), title="Sem a linha"),
        ]
        for lang in explain_render.LANGS:
            spec = walkthrough_spec(copy.deepcopy(figure))
            spec["lang"] = lang
            self.assertEqual(explain_render.validate_spec(spec), [])
            page = explain_render.render_html(spec, random.Random(7))
            fragment = explain_render.render_confluence(spec, random.Random(7))
            removed = re.findall(r'<p class="wt-removed">(.*?)</p>', page)
            self.assertTrue(any("{0}" in sentence and "{table}" in sentence for sentence in removed), (lang, removed))
            self.assertIn('<p class="wt-step-title">}{</p>', page)
            self.assertIn("}{", fragment)
        spec = walkthrough_spec(copy.deepcopy(figure))
        for output in (explain_render.render_html(spec, random.Random(7)), explain_render.render_confluence(spec, random.Random(7))):
            self.assertIn("Saiu a coluna {0} da tabela {table}.", output)
            self.assertIn("Saiu a linha 13 da tabela {table}.", output)


READER_LABEL_FORMS = (
    ("reader.reference", " {}\n"),
    ("reader.figure", "\n{}: "),
    ("reader.lanes", "\n{}: "),
    ("figure.bpmn_join", ": {}\n"),
    ("tone.ok", " {}: "),
    ("tone.warn", " {}: "),
    ("tone.fail", " {}: "),
    ("figure.bpmn_start", "\n- {}: "),
    ("figure.state", "\n- {}: "),
    ("figure.bpmn_end", "\n- {}: "),
    ("figure.entity", "\n- {} "),
    ("figure.class", "\n- {} "),
    ("reader.group", " [{} "),
    ("reader.notation", "\n{}: "),
    ("reader.dashed", "{})"),
    ("walkthrough.count", "\n{}"),
    ("figure.flow_when", "\n  - {}"),
    ("reader.interaction", "\n{}: "),
    ("points.title", "\n## {}\n"),
)


def reader_label_forms(lang):
    """Cada rótulo fixo do texto do leitor na forma em que aparece no arquivo, com o texto do idioma até o primeiro campo."""
    texts = explain_render.TEXTS[lang]
    return {key: form.format(texts[key].split("{")[0]) for key, form in READER_LABEL_FORMS}


def reader_document():
    """Documento completo com os três tons, para que o texto do leitor use todos os rótulos fixos."""
    spec = complete_document()
    state = next(figure for chapter in spec["chapters"] for figure in chapter["figures"] if figure["type"] == "state")
    state["states"][-1]["tone"] = "fail"
    return spec


class TestReaderText(unittest.TestCase):
    def test_the_document_exercises_every_fixed_label_in_pt_br(self):
        spec = reader_document()
        self.assertEqual({f["type"] for c in spec["chapters"] for f in c["figures"]}, set(explain_render.FIGURE_TYPES))
        text = explain_render.reader_text(spec)
        for key, form in reader_label_forms("pt-BR").items():
            self.assertIn(form, text, key)
        self.assertEqual(explain_render.active_lang(), "pt-BR")

    def test_every_fixed_label_follows_the_document_language(self):
        portuguese = reader_label_forms("pt-BR")
        for lang in ("en", "es"):
            spec = reader_document()
            spec["lang"] = lang
            text = explain_render.reader_text(spec)
            for key, form in reader_label_forms(lang).items():
                self.assertIn(form, text, (lang, key))
                if form != portuguese[key]:
                    self.assertNotIn(portuguese[key], text, (lang, key))
            self.assertEqual(explain_render.active_lang(), "pt-BR")

    def test_reference_suffix_and_points_title_follow_the_language(self):
        expected = {
            "pt-BR": ("(consulta)", "Pontos para verificar"),
            "en": ("(reference)", "Points to check"),
            "es": ("(consulta)", "Puntos para verificar"),
        }
        for lang, (suffix, title) in expected.items():
            spec = reader_document()
            spec["lang"] = lang
            reference = next(chapter for chapter in spec["chapters"] if chapter.get("reference"))
            text = explain_render.reader_text(spec)
            self.assertIn(f"\n## {reference['title']} {suffix}\n", text, lang)
            self.assertIn(f"\n## {title}\n", text, lang)
            self.assertEqual(explain_render.TEXTS[lang]["reader.reference"], suffix)

    def test_text_without_lang_or_with_an_invalid_lang_is_the_pt_br_text(self):
        spec = reader_document()
        expected = explain_render.reader_text(spec)
        for value in ("pt-BR", "EN", None):
            spec["lang"] = value
            self.assertEqual(explain_render.reader_text(spec), expected, value)

    def test_braces_in_user_text_stay_literal(self):
        spec = load_sample()
        spec["lang"] = "en"
        flow = next(figure for figure in spec["chapters"][1]["figures"] if figure["type"] == "flow")
        branch = next(step["branch"] for step in flow["steps"] if step.get("branch"))
        branch["when"] = "{when}"
        flow["title"] = "{title} {0}"
        text = explain_render.reader_text(spec)
        self.assertIn("\nFigure: {title} {0}\n", text)
        self.assertIn("  - If {when}: ", text)

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = explain_render.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_cli_writes_the_text_in_utf8_without_validating(self):
        spec = reader_document()
        spec["lang"] = "es"
        del spec["one_line"]
        self.assertNotEqual(explain_render.validate_spec(spec), [])
        with tempfile.TemporaryDirectory() as tmp:
            source, target = Path(tmp) / "doc.json", Path(tmp) / "sub" / "doc.json.reader.txt"
            source.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            code, out, err = self.run_cli(["--reader-text", "--input", str(source), "--out", str(target)])
            self.assertEqual((code, err), (0, ""))
            self.assertEqual(target.read_bytes().decode("utf-8"), explain_render.reader_text(spec))
            self.assertEqual(out.strip(), str(target))

    def test_cli_requires_input_and_out_and_fails_without_traceback(self):
        code, _, err = self.run_cli(["--reader-text", "--input", "doc.json"])
        self.assertEqual(code, 1)
        self.assertIn("--reader-text exige --input", err)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "doc.json"
            source.write_text("{", encoding="utf-8")
            code, _, err = self.run_cli(["--reader-text", "--input", str(source), "--out", str(Path(tmp) / "x.txt")])
            self.assertEqual(code, 1)
            self.assertNotIn("Traceback", err)
            source.write_text(json.dumps({"title": "Doc"}), encoding="utf-8")
            code, _, err = self.run_cli(["--reader-text", "--input", str(source), "--out", str(Path(tmp) / "x.txt")])
            self.assertEqual(code, 1)
            self.assertIn("chapters", err)
            self.assertNotIn("Traceback", err)


class TestAudienceStructure(unittest.TestCase):
    def errors(self, spec):
        return explain_render.validate_spec(spec)

    def assertHasError(self, spec, prefix, containing=""):
        errors = self.errors(spec)
        self.assertTrue(
            any(e.startswith(prefix) and containing in e for e in errors),
            f"nenhum erro começa com {prefix!r} e contém {containing!r}: {errors}",
        )

    def assertNoError(self, spec, prefix):
        errors = self.errors(spec)
        self.assertFalse(any(e.startswith(prefix) for e in errors), errors)

    def non_technical(self, target_type="branch", objective="evaluate", kind="user_impact"):
        spec = load_sample()
        spec["audience"] = "non_technical"
        spec["target"].update(type=target_type, objective=objective)
        spec["closing"]["kind"] = kind
        for chapter in spec["chapters"]:
            for question, axis in zip(chapter.get("quiz", []), ("purpose", "effect", "effect")):
                question["axis"] = axis
            for question in chapter.get("final_quiz", []):
                question["axis"] = "effect"
        for question in spec.get("final_quiz", []):
            question["axis"] = "effect"
        return spec

    def test_every_closing_kind_has_a_label_in_every_language(self):
        kinds = set(explain_render.CLOSING_BY_TARGET.values())
        for by_pair in explain_render.CLOSING_BY_AUDIENCE.values():
            kinds |= set(by_pair.values())
        for lang in explain_render.LANGS:
            for kind in kinds:
                self.assertIn("closing." + kind, explain_render.TEXTS[lang], (lang, kind))

    def test_non_technical_pr_and_branch_close_with_user_impact(self):
        for target_type, objective, old in (("pr", "review", "reading_guide"), ("branch", "evaluate", "local_checklist")):
            spec = self.non_technical(target_type, objective, kind=old)
            self.assertHasError(spec, "closing.kind", "user_impact")
            spec["closing"]["kind"] = "user_impact"
            self.assertNoError(spec, "closing.kind")
            for lang in ("pt-BR", "en"):
                spec["lang"] = lang
                page = explain_render.render_html(spec, rng=random.Random(1))
                section = page[page.index('id="fechamento"'):page.index('id="proveniencia"')]
                self.assertIn(explain_render.TEXTS[lang]["closing.user_impact"], section)
        spec["lang"] = "es"
        self.assertIn(explain_render.TEXTS["es"]["closing.user_impact"], explain_render.render_confluence(spec, rng=random.Random(1)))

    def test_user_impact_is_refused_outside_non_technical(self):
        for audience in ("technical", "mixed", "other"):
            spec = load_sample()
            spec["audience"] = audience
            spec["audience_note"] = "Time de suporte"
            spec["closing"]["kind"] = "user_impact"
            self.assertHasError(spec, "closing.kind", "local_checklist")

    def test_spec_plan_and_ticket_keep_their_closing_for_every_audience(self):
        for audience in explain_render.AUDIENCES:
            for pair, kind in explain_render.CLOSING_BY_TARGET.items():
                if pair in (("pr", "review"), ("branch", "evaluate")):
                    continue
                self.assertEqual(explain_render.expected_closing(pair[0], pair[1], audience), kind)

    def test_non_technical_questions_use_purpose_and_effect(self):
        spec = self.non_technical()
        self.assertNoError(spec, "chapters")
        self.assertNoError(spec, "closing")
        quiz = [q for chapter in spec["chapters"] for q in chapter.get("quiz", [])]
        quiz[1]["axis"] = "purpose"
        quiz[2]["axis"] = "purpose"
        self.assertHasError(spec, "chapters", "effect")
        for axis in ("implementation", "change"):
            spec = self.non_technical()
            spec["chapters"][0]["quiz"][0]["axis"] = axis
            self.assertTrue(any(".axis" in e for e in self.errors(spec)), self.errors(spec))
        spec = load_sample()
        spec["chapters"][0]["quiz"][0]["axis"] = "effect"
        self.assertTrue(any(".axis" in e for e in self.errors(spec)))

    def test_mixed_and_other_keep_the_technical_structure(self):
        for audience in ("mixed", "other"):
            spec = load_sample()
            spec["audience"] = audience
            spec["audience_note"] = "Time de suporte"
            self.assertEqual(self.errors(spec), [])
            self.assertEqual(explain_render.axes_for(audience), explain_render.AXES)

    def expert_quiz(self, axes):
        spec = load_sample()
        spec["audience"] = "expert"
        template = spec["chapters"][1]["final_quiz"][0]
        spec["chapters"][1]["final_quiz"] = []
        for position, axis in enumerate(axes):
            question = json.loads(json.dumps(template))
            question["question"] = f"Pergunta final {position} sobre o reenvio?"
            question["axis"] = axis
            spec["chapters"][1]["final_quiz"].append(question)
        return spec

    def test_expert_keeps_the_technical_structure(self):
        spec = load_sample()
        spec["audience"] = "expert"
        self.assertEqual(self.errors(spec), [])
        self.assertIn("expert", explain_render.AUDIENCES)
        self.assertEqual(explain_render.axes_for("expert"), explain_render.AXES)
        for pair, kind in explain_render.CLOSING_BY_TARGET.items():
            self.assertEqual(explain_render.expected_closing(pair[0], pair[1], "expert"), kind)

    def test_expert_requires_implementation_and_change_and_not_purpose(self):
        self.assertEqual(explain_render.required_axes_for("expert"), ("implementation", "change"))
        self.assertEqual(explain_render.required_axes_for("technical"), explain_render.AXES)
        self.assertEqual(explain_render.required_axes_for("non_technical"), ("purpose", "effect"))
        self.assertNoError(self.expert_quiz(["implementation", "change", "implementation"]), "chapters")
        self.assertHasError(self.expert_quiz(["implementation", "implementation", "purpose"]), "chapters", "change")
        technical = self.expert_quiz(["implementation", "change", "implementation"])
        technical["audience"] = "technical"
        self.assertHasError(technical, "chapters", "purpose")

    def test_audience_change_reports_the_expected_kind_and_axes(self):
        spec = load_sample()
        spec["audience"] = "non_technical"
        self.assertHasError(spec, "closing.kind", "user_impact")
        axis_errors = [e for e in self.errors(spec) if ".axis" in e]
        self.assertGreaterEqual(len(axis_errors), 2)
        for error in axis_errors:
            self.assertIn("purpose, effect", error)

    def test_non_technical_provenance_collapses_only_the_source_lists(self):
        spec = self.non_technical()
        spec["provenance"]["independent"] = False
        spec["provenance"]["open_checks"] = ["Capítulo Fila: `worker.py` não confirma a contagem."]
        page = explain_render.render_html(spec, rng=random.Random(1))
        section = page.split('id="proveniencia"')[1]
        self.assertIn("<h2>Proveniência</h2>", section)
        details_start = section.index('<details class="sources">')
        details = section[details_start:section.index("</details>", details_start)]
        self.assertIn("<summary>" + explain_render.TEXTS["pt-BR"]["provenance.sources"] + "</summary>", details)
        self.assertIn("Fontes lidas", details)
        self.assertIn("Fontes ausentes", details)
        outside = section[:details_start]
        self.assertIn("independência não foi garantida", outside)
        self.assertIn("worker.py", outside)
        self.assertNotIn("worker.py", details)
        self.assertRegex(page, r'<details id="complexidade"(?![^>]*\bopen)')
        technical = explain_render.render_html(load_sample(), rng=random.Random(1))
        self.assertNotIn('class="sources"', technical)
        self.assertRegex(technical, r'<details id="complexidade"(?![^>]*\bopen)')

    def test_source_lists_summary_has_the_evidence_summary_style(self):
        rules = {}
        for selectors, declarations in re.findall(r"([^{}]+)\{([^{}]*)\}", explain_render.PAGE_CSS):
            for selector in selectors.split(","):
                rules.setdefault(selector.strip(), set()).update(part.strip() for part in declarations.split(";") if part.strip())
        for element in ("details.{}", "details.{} summary"):
            self.assertIn(element.format("sources"), rules)
            self.assertEqual(rules[element.format("sources")], rules[element.format("evidence")])
        self.assertIn("font-weight: 600", rules["details.sources summary"])


class TestEnglishTexts(unittest.TestCase):
    def test_reworded_english_texts_keep_the_portuguese_ones(self):
        texts = explain_render.TEXTS
        self.assertEqual(texts["en"]["quiz.approved"], "All answers correct on the last attempt.")
        self.assertEqual(texts["en"]["closing.agent_decisions"], "Decisions to bring to the agent")
        self.assertEqual(texts["pt-BR"]["quiz.approved"], "Todas as respostas certas na última tentativa.")
        self.assertEqual(texts["pt-BR"]["closing.agent_decisions"], "Decisões para levar ao agente")


VIDEO_VTT = "WEBVTT\n\n00:00:00.500 --> 00:00:03.700\nO serviço de reenvio espera mais tempo.\n"


def video_document(spec=None):
    spec = spec if spec is not None else load_sample()
    spec["view"]["formats"].append("video")
    return spec


def sample_video(**changes):
    video = {
        "mp4": "explain-fila.mp4",
        "vtt_text": VIDEO_VTT,
        "scenes": [
            {"id": "abertura", "title": "A pergunta", "chapter": "", "start_s": 0.0, "end_s": 7.0},
            {"id": "caminho", "title": "O caminho da mensagem", "chapter": "intervalo-crescente", "start_s": 7.0, "end_s": 25.5},
            {"id": "tentativas", "title": "A contagem de tentativas", "chapter": "fila-de-falhas", "start_s": 25.5, "end_s": 64.2},
        ],
    }
    video.update(changes)
    return video


def page_csp(page):
    return re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page).group(1)


def video_section(page):
    start = page.index('<section id="video">')
    return page[start:page.index("</section>", start) + len("</section>")]


def toc_targets(page):
    start = page.index('<nav class="toc"')
    return re.findall(r'<li><a href="#([^"]+)">', page[start:page.index("</nav>", start)])


class TestVideoInThePage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = explain_render.main(argv)
        return code, out.getvalue(), err.getvalue()

    def write(self, name, content):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_format_clock(self):
        cases = {0: "0:00", 7.0: "0:07", 59.4: "0:59", 59.6: "1:00", 125: "2:05", 600: "10:00", 3725.2: "1:02:05"}
        for seconds, expected in cases.items():
            self.assertEqual(explain_render.format_clock(seconds), expected, seconds)

    def test_page_without_video_is_unchanged(self):
        for lang in explain_render.LANGS:
            spec = load_sample()
            spec["lang"] = lang
            self.assertNotIn("video", spec["view"]["formats"])
            page = explain_render.render_html(copy.deepcopy(spec), random.Random(7))
            self.assertEqual(explain_render.render_html(copy.deepcopy(spec), random.Random(7), video=None), page)
            self.assertEqual(explain_render.render_html(copy.deepcopy(spec), random.Random(7), video=sample_video()), page)
            for absent in ('id="video"', "<video", "<track", "media-src", 'href="#video"', "video-missing"):
                self.assertNotIn(absent, page, lang)
            self.assertEqual(page_csp(page), explain_render._page_csp(True, True))

    def test_video_section_sits_after_the_header(self):
        for video in (None, sample_video()):
            page = explain_render.render_html(video_document(), random.Random(7), video=video)
            header_end = page.index("</header>") + len("</header>")
            self.assertEqual(page.index('<section id="video">'), header_end)
            self.assertLess(page.index('<section id="video">'), page.index('<nav class="toc"'))
            self.assertEqual(page.count('id="video"'), 1)
            self.assertEqual(toc_targets(page)[:3], ["perguntas", "video", "complexidade"])
            self.assertIn('<li><a href="#video">' + explain_render.TEXTS["pt-BR"]["video.title"] + "</a></li>", page)
            self.assertIn("<h2>" + explain_render.TEXTS["pt-BR"]["video.title"] + "</h2>", video_section(page))
        spec = video_document()
        spec["view"]["formats"].remove("quiz")
        self.assertEqual(explain_render.validate_spec(spec), [])
        self.assertEqual(toc_targets(explain_render.render_html(spec, random.Random(7)))[:2], ["video", "complexidade"])

    def test_video_player_tracks_and_scene_links(self):
        for lang in explain_render.LANGS:
            spec = video_document()
            spec["lang"] = lang
            section = video_section(explain_render.render_html(spec, random.Random(7), video=sample_video()))
            tags = collect_tags(section)
            video = next(attrs for tag, attrs, _ in tags if tag == "video")
            self.assertEqual(video["src"], "explain-fila.mp4")
            self.assertIn("controls", video)
            self.assertEqual(video["preload"], "metadata")
            track, ancestors = next((attrs, ancestors) for tag, attrs, ancestors in tags if tag == "track")
            self.assertEqual(ancestors[-1], "video")
            self.assertEqual(track["kind"], "subtitles")
            self.assertIn("default", track)
            self.assertEqual(track["srclang"], lang)
            self.assertEqual(track["label"], explain_render.TEXTS[lang]["video.track"])
            prefix = "data:text/vtt;base64,"
            self.assertTrue(track["src"].startswith(prefix), track["src"][:40])
            self.assertEqual(base64.b64decode(track["src"][len(prefix):]).decode("utf-8"), VIDEO_VTT)
            self.assertIn("<h3>" + explain_render.TEXTS[lang]["video.scenes"] + "</h3>", section)
            items = re.findall(r"<li>(.*?)</li>", section[section.index("<ol"):])
            self.assertEqual(
                items,
                [
                    '<span class="video-time">0:00</span> A pergunta',
                    '<span class="video-time">0:07</span> <a href="#ch-intervalo-crescente">O caminho da mensagem</a>',
                    '<span class="video-time">0:26</span> <a href="#ch-fila-de-falhas">A contagem de tentativas</a>',
                ],
            )
        hostile = sample_video(mp4='a "b" <c>#d ?.mp4')
        hostile["scenes"][0]["title"] = "<script>x</script>"
        page = explain_render.render_html(video_document(), random.Random(7), video=hostile)
        self.assertNotIn("<script>x", page)
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", video_section(page))
        video = next(attrs for tag, attrs, _ in collect_tags(video_section(page)) if tag == "video")
        self.assertEqual(video["src"], urllib.parse.quote('a "b" <c>#d ?.mp4'))
        self.assertIn(html.escape('a "b" <c>#d ?.mp4'), video_section(page))

    def test_video_not_generated_and_missing_file_texts(self):
        for lang in explain_render.LANGS:
            spec = video_document()
            spec["lang"] = lang
            texts = explain_render.TEXTS[lang]
            page = explain_render.render_html(copy.deepcopy(spec), random.Random(7))
            section = video_section(page)
            self.assertIn("<p>" + texts["video.not_generated"] + "</p>", section)
            self.assertNotIn("<ol", section)
            for absent in ("<video", "<track", "video-missing", "media-src"):
                self.assertNotIn(absent, page, lang)
            page = explain_render.render_html(copy.deepcopy(spec), random.Random(7), video=sample_video())
            self.assertNotIn(texts["video.not_generated"], page)
            missing = re.search(r'<p id="video-missing"( hidden)?>(.*?)</p>', video_section(page))
            self.assertEqual(missing.group(1), " hidden")
            self.assertEqual(html.unescape(missing.group(2)), texts["video.missing"].format(file="explain-fila.mp4"))
            self.assertIn('id="video-player"', video_section(page))
            script = re.search(r"(?s)<script>(.*?)</script>", page).group(1)
            self.assertIn("addEventListener('error'", script)
            self.assertIn("getElementById('video-missing')", script)
            self.assertIn("getElementById('video-player')", script)

    def test_csp_gets_media_src_only_with_a_player(self):
        base = page_csp(explain_render.render_html(load_sample(), random.Random(7)))
        self.assertNotIn("media-src", base)
        self.assertEqual(page_csp(explain_render.render_html(video_document(), random.Random(7))), base)
        with_player = page_csp(explain_render.render_html(video_document(), random.Random(7), video=sample_video()))
        self.assertEqual(with_player, base + "; media-src 'self' data:")
        spec = video_document()
        spec["view"]["formats"].remove("diagram")
        for chapter in spec["chapters"]:
            chapter["figures"] = []
        self.assertEqual(explain_render.validate_spec(spec), [])
        self.assertEqual(page_csp(explain_render.render_html(spec, random.Random(7))), explain_render.CSP)
        self.assertEqual(page_csp(explain_render.render_html(spec, random.Random(7), video=sample_video())), explain_render.CSP + "; media-src 'self' data:")

    def test_confluence_ignores_the_video(self):
        for lang in explain_render.LANGS:
            plain = load_sample()
            plain["lang"] = lang
            spec = video_document()
            spec["lang"] = lang
            self.assertEqual(explain_render.render_confluence(spec, random.Random(7)), explain_render.render_confluence(plain, random.Random(7)))
        spec_file = self.write("spec.json", video_document())
        timing_file = self.write("timeline.json", {"scenes": sample_video()["scenes"]})
        subtitles = self.write("legenda.vtt", VIDEO_VTT)
        out = self.tmp / "fragmento.html"
        argv = ["--input", spec_file, "--out", str(out), "--format", "confluence"]
        code, _, err = self.run_cli(argv + ["--video-timing", timing_file, "--video-subtitles", subtitles])
        self.assertEqual(code, 1)
        self.assertIn("Erro:", err)
        self.assertFalse(out.exists())
        code, _, err = self.run_cli(argv)
        self.assertEqual(code, 0, err)
        self.assertNotIn("video", out.read_text(encoding="utf-8"))

    def test_cli_puts_the_video_from_the_timing_and_subtitles(self):
        timing = {"schema_version": 1, "script_sha256": "0" * 64, "fps": 30, "duration_s": 64.2, "scenes": sample_video()["scenes"], "beats": []}
        spec_file = self.write("spec.json", video_document())
        timing_file = self.write("Google Drive/tempos @x.json", timing)
        subtitles = self.write("Google Drive/legenda ção.vtt", VIDEO_VTT)
        out = self.tmp / "pasta @x" / "explain-fila.html"
        argv = ["--input", spec_file, "--out", str(out)]
        code, printed, err = self.run_cli(argv + ["--video-timing", timing_file, "--video-subtitles", subtitles])
        self.assertEqual(code, 0, err)
        self.assertEqual(printed.splitlines()[-1], str(out))
        section = video_section(out.read_text(encoding="utf-8"))
        tags = collect_tags(section)
        self.assertEqual(next(attrs for tag, attrs, _ in tags if tag == "video")["src"], "explain-fila.mp4")
        track = next(attrs for tag, attrs, _ in tags if tag == "track")
        self.assertEqual(base64.b64decode(track["src"].split(",", 1)[1]).decode("utf-8"), VIDEO_VTT)
        self.assertIn('<a href="#ch-fila-de-falhas">A contagem de tentativas</a>', section)
        with_bom = self.write("bom.vtt", "﻿" + VIDEO_VTT)
        code, _, err = self.run_cli(["--input", spec_file, "--out", str(self.tmp / "pagina"), "--video-timing", timing_file, "--video-subtitles", with_bom])
        self.assertEqual(code, 0, err)
        self.assertIn('src="pagina.mp4"', (self.tmp / "pagina").read_text(encoding="utf-8"))
        code, _, err = self.run_cli(argv + ["--json"])
        self.assertEqual(code, 0, err)
        self.assertIn("<p>" + explain_render.TEXTS["pt-BR"]["video.not_generated"] + "</p>", out.read_text(encoding="utf-8"))

    def test_cli_refuses_incomplete_or_wrong_video_options(self):
        spec_file = self.write("spec.json", video_document())
        timing_file = self.write("timeline.json", {"scenes": sample_video()["scenes"]})
        subtitles = self.write("legenda.vtt", VIDEO_VTT)
        unknown = sample_video()["scenes"]
        unknown[1] = dict(unknown[1], chapter="capitulo-inexistente")
        cases = {
            "só os tempos": ["--video-timing", timing_file],
            "só a legenda": ["--video-subtitles", subtitles],
            "capítulo inexistente": ["--video-timing", self.write("t1.json", {"scenes": unknown}), "--video-subtitles", subtitles],
            "sem cenas": ["--video-timing", self.write("t2.json", {"scenes": "x"}), "--video-subtitles", subtitles],
            "início negativo": ["--video-timing", self.write("t3.json", {"scenes": [dict(unknown[0], start_s=-1)]}), "--video-subtitles", subtitles],
            "título ausente": ["--video-timing", self.write("t4.json", {"scenes": [{"id": "a", "chapter": "", "start_s": 0}]}), "--video-subtitles", subtitles],
            "tempos sem JSON": ["--video-timing", self.write("t5.json", "{"), "--video-subtitles", subtitles],
            "tempos ausentes": ["--video-timing", str(self.tmp / "ausente.json"), "--video-subtitles", subtitles],
            "legenda ausente": ["--video-timing", timing_file, "--video-subtitles", str(self.tmp / "ausente.vtt")],
            "legenda sem WEBVTT": ["--video-timing", timing_file, "--video-subtitles", self.write("legenda.srt", "1\n00:00:00,500 --> 00:00:03,700\nx\n")],
        }
        for name, options in cases.items():
            out = self.tmp / "saida" / (name + ".html")
            code, printed, err = self.run_cli(["--input", spec_file, "--out", str(out)] + options)
            self.assertEqual(code, 1, name)
            self.assertEqual(printed, "", name)
            self.assertTrue(err.startswith("Erro"), (name, err))
            self.assertNotIn("Traceback", err, name)
            self.assertFalse(out.exists(), name)
        code, _, err = self.run_cli(["--input", spec_file, "--out", str(self.tmp / "x.html"), "--video-timing", self.write("t1.json", {"scenes": unknown}), "--video-subtitles", subtitles])
        self.assertIn("capitulo-inexistente", err)
        plain = self.write("plain.json", load_sample())
        code, _, err = self.run_cli(["--input", plain, "--out", str(self.tmp / "y.html"), "--video-timing", timing_file, "--video-subtitles", subtitles])
        self.assertEqual(code, 1)
        self.assertIn("view.formats", err)
        self.assertFalse((self.tmp / "y.html").exists())


class TestBrowser(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = explain_render.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_find_chrome_prefers_the_path(self):
        found = explain_render.find_chrome(
            platform="darwin",
            environ={"PATH": "/usr/bin"},
            which=lambda name, path=None: "/usr/bin/chromium" if name == "chromium" else None,
            is_file=lambda path: True,
            cwd=lambda: "/work/repo",
        )
        self.assertEqual(found, "/usr/bin/chromium")

    def test_find_chrome_on_macos_and_windows(self):
        app = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
        found = explain_render.find_chrome("darwin", {}, lambda name: None, lambda path: path == app)
        self.assertEqual(found, app)
        found = explain_render.find_chrome(
            "win32", {"PROGRAMFILES": "C:\\Program Files"}, lambda name: None, lambda path: True
        )
        self.assertEqual(found, "C:/Program Files/Google/Chrome/Application/chrome.exe")
        found = explain_render.find_chrome(
            "win32", {"LOCALAPPDATA": "C:\\Users\\a\\AppData\\Local"}, lambda name: None, lambda path: True
        )
        self.assertEqual(found, "C:/Users/a/AppData/Local/Google/Chrome/Application/chrome.exe")

    def test_find_chrome_ignores_relative_and_cwd_results(self):
        environ = {"PATH": "/usr/bin"}
        for planted in ("chrome.exe", "./chromium", "/work/repo/chromium", "/work/repo/bin/../chromium"):
            found = explain_render.find_chrome(
                "linux", environ, lambda name, path=None: planted, lambda p: False, cwd=lambda: "/work/repo"
            )
            self.assertIsNone(found, planted)

    def test_find_chrome_drops_empty_and_dot_path_entries(self):
        seen = []

        def which(name, path=None):
            seen.append(path)
            return None

        explain_render.find_chrome("linux", {"PATH": ":/usr/bin:.:"}, which, lambda p: False, cwd=lambda: "/x")
        self.assertTrue(seen)
        for path in seen:
            self.assertEqual(path.split(os.pathsep), ["/usr/bin"])
        seen.clear()
        explain_render.find_chrome("linux", {"PATH": ":.:"}, which, lambda p: False, cwd=lambda: "/x")
        self.assertEqual(seen, [])

    def test_find_chrome_returns_none_without_browser(self):
        for platform in ("linux", "darwin", "win32"):
            self.assertIsNone(explain_render.find_chrome(platform, {}, lambda name: None, lambda path: False))

    def test_browser_dump_without_chrome_exits_1(self):
        with mock.patch.object(explain_render, "find_chrome", return_value=None):
            code, _, err = self.run_cli(["--browser-dump", "p.html", "--profile", "perfil", "--log", "log.txt"])
        self.assertEqual(code, 1)
        self.assertIn("navegador não encontrado", err)

    @unittest.skipIf(os.name != "posix", "executável falso só em POSIX")
    def test_browser_dump_writes_chrome_stderr_to_the_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "chrome"
            fake.write_text("#!/bin/sh\necho 'CONSOLE x' >&2\necho '<html>' \nexit 0\n", encoding="utf-8")
            fake.chmod(0o755)
            log = Path(tmp) / "chrome.log"
            with mock.patch.object(explain_render, "find_chrome", return_value=str(fake)):
                code = explain_render.browser_dump("p.html", str(Path(tmp) / "perfil"), str(log))
            self.assertEqual(code, 0)
            self.assertIn("CONSOLE x", log.read_text(encoding="utf-8"))

    def test_browser_dump_timeout_returns_124(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(explain_render, "find_chrome", return_value="chrome"), mock.patch.object(
                explain_render.subprocess, "run", side_effect=subprocess.TimeoutExpired("chrome", 60)
            ):
                code = explain_render.browser_dump("p.html", "perfil", str(Path(tmp) / "log.txt"))
        self.assertEqual(code, 124)


if __name__ == "__main__":
    unittest.main()
