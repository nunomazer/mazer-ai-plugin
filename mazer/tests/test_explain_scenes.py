#!/usr/bin/env python3
import base64
import contextlib
import copy
import html
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS_DIR.parent / "scripts"))
sys.path.insert(0, str(TESTS_DIR))

import explain_render
import explain_scenes
import explain_video
from test_explain_render import load_sample, shown_text, walkthrough_figure, with_points, with_reference_chapter, wt_table

SPEC_NAME = "explain-sample.json"
TEXT = "O serviço de reenvio espera mais tempo depois de cada falha."
BODY = "chapters[intervalo-crescente].body"


def video_spec(**changes):
    spec = load_sample()
    spec["view"]["formats"].append("video")
    spec.update(changes)
    return spec


def beat(beat_id, do, target, sentence=TEXT, source=None, pause=None, **action):
    item = {"id": beat_id, "text": sentence, "source": list(source or [BODY]), "action": {"do": do, "target": target, **action}}
    if pause is not None:
        item["pause"] = pause
    return item


def opening():
    return {
        "id": "abertura",
        "title": "A pergunta",
        "chapter": "",
        "kind": "question",
        "data": {"text": "Por que esperar antes de tentar de novo?"},
        "beats": [
            beat("b1", "show", "question", "O destino falha e o serviço tenta de novo na mesma hora.", ["analysis.problem"], at_word=3),
            beat("b2", "show", "question", "Por que esperar mais a cada falha ajuda o destino a se recuperar?", ["analysis.problem"]),
        ],
    }


def boxes_scene():
    return {
        "id": "caminho",
        "title": "O caminho da mensagem",
        "chapter": "intervalo-crescente",
        "kind": "boxes",
        "data": {
            "boxes": [{"id": "servico", "label": "Serviço de reenvio"}, {"id": "destino", "label": "Destino"}],
            "arrows": [{"id": "envio", "from": "servico", "to": "destino", "label": "reenvio"}],
        },
        "beats": [
            beat("b1", "show", "servico", "O serviço de reenvio guarda cada mensagem que não foi entregue."),
            beat("b2", "add", "destino", "Do outro lado fica o destino externo, que às vezes fica instável.", ["analysis.problem"], at_word=5),
            beat("b3", "add", "envio", "Cada nova tentativa sai do serviço e segue até o destino."),
            beat("b4", "send", "envio", "Agora cada tentativa só sai depois de uma espera que cresce.", ["analysis.insight"], pause=True),
            beat("b5", "tone", "destino", "Com mais tempo entre as tentativas, o destino consegue se recuperar.", ["analysis.insight"], tone="ok"),
        ],
    }


def cells_scene():
    return {
        "id": "tentativas",
        "title": "A contagem de tentativas",
        "chapter": "fila-de-falhas",
        "kind": "cells",
        "data": {
            "cells": [
                {"id": "primeira", "label": "Primeira falha"},
                {"id": "segunda", "label": "Segunda falha"},
                {"id": "fila", "label": "Fila de falhas"},
            ]
        },
        "beats": [
            beat("b1", "show", "primeira", "Cada falha soma um na contagem guardada junto da mensagem.", ["analysis.key_decision"]),
            beat("b2", "add", "segunda", "A espera até a próxima tentativa cresce junto com essa contagem.", ["analysis.mechanism"]),
            beat("b3", "add", "fila", "Quando a contagem chega ao limite, a mensagem vai para a fila de falhas.", ["chapters[fila-de-falhas].body"], pause=True),
            beat("b4", "label", "fila", "Ali ela espera por uma análise feita por uma pessoa, sem novas tentativas.", ["analysis.objection"], text="análise manual"),
        ],
    }


def sample_script(spec=None, **changes):
    spec = spec if spec is not None else video_spec()
    script = {
        "schema_version": 1,
        "lang": explain_render.spec_lang(spec),
        "audience": explain_render.spec_audience(spec),
        "mode": "with_page",
        "source": {"json": SPEC_NAME, "sha256": explain_scenes.canonical_sha256(spec)},
        "target_minutes": 3,
        "pronunciations": [],
        "scenes": [opening(), boxes_scene(), cells_scene()],
        "open_checks": [],
    }
    script.update(changes)
    return script


def errors_of(script, spec):
    return explain_scenes.validate_script(script, spec, SPEC_NAME)


def labeled(prefix, count, length=None, key="label"):
    return [{"id": f"{prefix}{n}", key: ("x" * length if length else f"Rótulo {n}")} for n in range(1, count + 1)]


def kind_scene(kind, data, target, chapter="intervalo-crescente", beats=None):
    return {
        "id": "cena",
        "title": "Uma cena",
        "chapter": chapter,
        "kind": kind,
        "data": data,
        "beats": beats if beats is not None else [beat("b1", "show", target)],
    }


def wide_walkthrough():
    figure = walkthrough_figure()
    rows = (("12", "Ana"), ("13", "Rui"), ("15", "Eva"), ("16", "Teo"), ("17", "Gil"), ("18", "Bia"))
    figure["steps"][0]["tables"] = [wt_table(rows=rows)]
    figure["steps"][3]["tables"][1] = wt_table(name="regras", columns=("nome", "valor"), rows=(("prazo obrigatório", "sim"),))
    figure["steps"][3]["tables"].append(wt_table(name="itens", columns=("id", "pedido"), rows=(("1", "12"),)))
    return figure


def steps_spec():
    spec = video_spec()
    spec["chapters"][0]["figures"].append(wide_walkthrough())
    return spec


def steps_data(**changes):
    data = {
        "figure": "chapters[intervalo-crescente].figures[1]",
        "steps": [0, 2, 3],
        "tables": ["pedidos", "regras"],
        "rows": {"pedidos": ["12", "13", "14"], "regras": ["prazo obrigatório"]},
    }
    data.update(changes)
    return data


def timing_for(script, seconds=3.0):
    durations = {f"{scene['id']}/{item['id']}": seconds for scene in script["scenes"] for item in scene["beats"]}
    return explain_video.build_timeline(script, durations)


def attributes(text):
    found = {name: "" for name in re.findall(r'(?:^|\s)([a-z-]+)(?=\s|$)', text)}
    found.update(re.findall(r'([a-z-]+)="([^"]*)"', text))
    return found


def kind_scenes():
    """A abertura e uma cena de cada tipo, com points no fim, para o modo video_only sobre steps_spec()."""

    def scene(scene_id, kind, data, beats, chapter="intervalo-crescente"):
        return {"id": scene_id, "title": "Uma cena", "chapter": chapter, "kind": kind, "data": data, "beats": beats}

    def side(side_id, title):
        return {"id": side_id, "title": title, "items": labeled(side_id + "-item", 2)}

    lane_events = [{"id": "ev1", "lane": "raia1", "label": "Lê o saldo"}, {"id": "ev2", "lane": "raia2", "label": "Grava o saldo"}]
    table = {"columns": labeled("coluna", 2), "rows": [{"id": "linha1", "cells": ["12", "Ana"]}, {"id": "linha2", "cells": ["13", "Rui"]}]}
    code = {"file": "servico/reenvio.py", "lines": [{"id": "l1", "text": "def esperar(tentativa):"}, {"id": "l2", "text": "    return 2 ** tentativa"}]}
    return [
        opening(),
        boxes_scene(),
        cells_scene(),
        scene("fila", "queue", {"entry": "Chegada", "exit": "Envio", "items": labeled("item", 3)},
              [beat("b1", "show", "item1"), beat("b2", "add", "item2"), beat("b3", "tone", "item2", tone="changed")]),
        scene("linha", "timeline", {"events": labeled("evento", 4)},
              [beat("b1", "show", "evento1"), beat("b2", "add", "evento2"), beat("b3", "highlight", "evento2"), beat("b4", "label", "evento1", text="primeira")]),
        scene("decisao", "split", {"decision": {"id": "falhou", "label": "Falhou de novo?"}, "outcomes": labeled("saida", 2)},
              [beat("b1", "show", "falhou"), beat("b2", "add", "saida1"), beat("b3", "add", "saida2"), beat("b4", "tone", "saida2", tone="fail")]),
        scene("raias", "lanes", {"lanes": labeled("raia", 2), "events": lane_events},
              [beat("b1", "show", "raia1"), beat("b2", "add", "raia2"), beat("b3", "add", "ev1"), beat("b4", "add", "ev2")]),
        scene("antes-depois", "before_after", {"before": side("antes", "Antes"), "after": side("depois", "Depois")},
              [beat("b1", "show", "antes"), beat("b2", "add", "antes-item1"), beat("b3", "add", "depois"), beat("b4", "add", "depois-item1"), beat("b5", "fade", "antes")]),
        scene("tabela", "table", table,
              [beat("b1", "show", "coluna1"), beat("b2", "add", "coluna2"), beat("b3", "add", "linha1"), beat("b4", "add", "linha2"), beat("b5", "label", "linha2", text="nova")]),
        scene("codigo", "code", code, [beat("b1", "show", "l1"), beat("b2", "show", "l2"), beat("b3", "highlight", "l2")]),
        scene("etapas", "steps", steps_data(),
              [beat("b1", "show", "bar"), beat("b2", "step", "bar"), beat("b3", "highlight", "pedidos/12"), beat("b4", "step", "bar"), beat("b5", "label", "pedidos/14", text="pedido novo")]),
        scene("pontos", "points", {"points": labeled("ponto", 2, key="text")}, [beat("b1", "show", "ponto1"), beat("b2", "add", "ponto2")], chapter=""),
    ]


URL_TEXTS = ("url(x)", "url('/home')", "@import url(x)", "background:url(x)")
SCREEN_KEYS = ("label", "text", "title", "entry", "exit", "file", "cells")


def with_url_screen_texts(script, spec):
    """Põe url(, @import e background:url( em cada texto da tela do roteiro e numa célula da figura do steps, nos limites."""
    payloads = iter(URL_TEXTS * 100)

    def fill(node, key=None):
        if isinstance(node, dict):
            return {name: fill(value, name) for name, value in node.items()}
        if isinstance(node, list):
            return [fill(value, key) for value in node]
        return next(payloads) if isinstance(node, str) and key in SCREEN_KEYS else node

    for scene in script["scenes"]:
        scene["title"] = "@import url('/home') background:url(x)"
        scene["data"] = fill(scene["data"])
        if scene["kind"] == "code":
            scene["data"]["lines"][0]["text"] = "return redirect(url('/home'));"
            scene["data"]["lines"][1]["text"] = "background: URL(img.png);"
        for item in scene["beats"]:
            if item["action"]["do"] == "label":
                item["action"]["text"] = "url(x) @import"
    for chapter in spec["chapters"]:
        for figure in chapter.get("figures", []):
            for step in figure.get("steps", []) if figure.get("type") == "walkthrough" else []:
                for table in step["tables"]:
                    for row in table["rows"]:
                        if row[0] == "12" and len(row) > 1:
                            row[1] = "url(x)"


def run_cli(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = explain_scenes.main(argv)
    return code, out.getvalue(), err.getvalue()


class ScriptChecks:
    def assertRefused(self, errors, path):
        self.assertTrue(any(error.startswith(path + ":") for error in errors), f"sem erro em {path}: {errors}")

    def assertOnlyAt(self, errors, path):
        self.assertTrue(errors, f"sem erro em {path}")
        self.assertEqual([error for error in errors if not error.startswith(path + ":")], [], path)


class TestScriptContract(ScriptChecks, unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, data, **dump):
        path = self.tmp / name
        path.write_text(json.dumps(data, ensure_ascii=False, **dump), encoding="utf-8")
        return path

    def test_valid_script_has_no_errors(self):
        spec = video_spec()
        self.assertEqual(explain_render.validate_spec(spec), [])
        script = sample_script(spec)
        self.assertEqual(errors_of(script, spec), [])
        self.assertEqual(explain_render.active_lang(), "pt-BR")
        spec_file = self.write(SPEC_NAME, spec)
        script_file = self.write("explain-sample.script.json", script)
        code, out, err = run_cli(["validate", "--script", str(script_file), "--spec", str(spec_file), "--json"])
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        words = sum(len(explain_scenes.narration_words(b["text"])) for s in script["scenes"] for b in s["beats"])
        self.assertEqual(result["words"], words)
        self.assertEqual(result["limit"], 3 * 140)
        self.assertEqual(result["over"], 0)
        self.assertEqual(result["scenes"], 3)
        self.assertEqual(result["beats"], 11)
        code, out, err = run_cli(["validate", "--script", str(script_file), "--spec", str(spec_file)])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.strip())

    def test_validate_cli_reports_errors_on_stderr(self):
        spec = video_spec()
        script = sample_script(spec, target_minutes=9)
        spec_file = self.write(SPEC_NAME, spec)
        script_file = self.write("roteiro.json", script)
        code, out, err = run_cli(["validate", "--script", str(script_file), "--spec", str(spec_file), "--json"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("target_minutes:", err)
        broken = self.tmp / "quebrado.json"
        broken.write_text("{", encoding="utf-8")
        for argv in (
            ["validate", "--script", str(broken), "--spec", str(spec_file)],
            ["validate", "--script", str(self.tmp / "ausente.json"), "--spec", str(spec_file)],
            ["validate", "--spec", str(spec_file)],
            ["hash", "--spec", str(broken)],
            [],
        ):
            code, _, err = run_cli(argv)
            self.assertEqual(code, 1, argv)
            self.assertTrue(err.strip(), argv)
            self.assertNotIn("Traceback", err)

    def test_hash_ignores_formatting_but_not_content(self):
        spec = video_spec()
        spec["provenance"]["verification"] = "concluded"
        first = self.write("a.json", spec, indent=2)
        second = self.write("b.json", spec, indent=4, sort_keys=True)
        rewritten = json.loads(second.read_text(encoding="utf-8"))
        rewritten["provenance"]["verification"] = "concluded"
        third = self.write("c.json", rewritten, indent=2)
        digests = set()
        for path in (first, second, third):
            code, out, err = run_cli(["hash", "--spec", str(path)])
            self.assertEqual(code, 0, err)
            digests.add(out.strip())
        self.assertEqual(digests, {explain_scenes.canonical_sha256(spec)})
        self.assertRegex(digests.pop(), r"^[0-9a-f]{64}$")
        changed = copy.deepcopy(spec)
        changed["chapters"][0]["body"] = changed["chapters"][0]["body"].replace("dobra", "triplica", 1)
        self.assertNotEqual(explain_scenes.canonical_sha256(changed), explain_scenes.canonical_sha256(spec))
        script = sample_script(spec)
        self.assertEqual(errors_of(script, spec), [])
        self.assertOnlyAt(errors_of(script, changed), "source.sha256")

    def test_lang_audience_and_minutes_must_match(self):
        spec = video_spec()
        self.assertOnlyAt(errors_of(sample_script(spec, lang="en"), spec), "lang")
        self.assertOnlyAt(errors_of(sample_script(spec, audience="mixed"), spec), "audience")
        for minutes in (0, 7, True, "3", 2.5):
            self.assertOnlyAt(errors_of(sample_script(spec, target_minutes=minutes), spec), "target_minutes")
        for minutes in (1, 6):
            self.assertEqual(errors_of(sample_script(spec, target_minutes=minutes), spec), [])
        self.assertOnlyAt(errors_of(sample_script(spec, mode="slides"), spec), "mode")
        self.assertOnlyAt(errors_of(sample_script(spec, schema_version=2), spec), "schema_version")
        script = sample_script(spec)
        script["source"]["json"] = "explain-outro.json"
        self.assertOnlyAt(errors_of(script, spec), "source.json")
        english = video_spec(lang="en", audience="mixed")
        self.assertEqual(errors_of(sample_script(english), english), [])

    def test_pronunciations_do_not_repeat_ignoring_case(self):
        spec = video_spec()
        pronunciations = [{"word": "Vetzer", "respelling": "Vétzer"}, {"word": "vetzer", "respelling": "vétzer"}]
        self.assertOnlyAt(errors_of(sample_script(spec, pronunciations=pronunciations), spec), "pronunciations[1].word")
        self.assertOnlyAt(errors_of(sample_script(spec, pronunciations=[{"word": "Vetzer"}]), spec), "pronunciations[0].respelling")

    def test_ids_follow_the_pattern_and_do_not_repeat(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][2]["id"] = "caminho"
        self.assertOnlyAt(errors_of(script, spec), "scenes[2].id")
        script = sample_script(spec)
        script["scenes"][1]["beats"][1]["id"] = "b1"
        self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[1].id")
        script = sample_script(spec)
        script["scenes"][1]["data"]["boxes"][1]["id"] = "servico"
        self.assertRefused(errors_of(script, spec), "scenes[1].data.boxes[1].id")
        for bad in ("Caminho", "-caminho", "caminho_1", "a" * 41, "caminho\n"):
            script = sample_script(spec)
            script["scenes"][1]["id"] = bad
            self.assertOnlyAt(errors_of(script, spec), "scenes[1].id")
        script = sample_script(spec)
        script["scenes"][1]["id"] = "a" * 40
        self.assertEqual(errors_of(script, spec), [])

    def test_scene_chapter_must_be_a_content_chapter(self):
        spec = with_reference_chapter(video_spec())
        for chapter in ("", "nao-existe", "decisoes-de-consulta"):
            script = sample_script(spec)
            script["scenes"][1]["chapter"] = chapter
            self.assertOnlyAt(errors_of(script, spec), "scenes[1].chapter")
        script = sample_script(spec)
        script["scenes"][0]["chapter"] = "intervalo-crescente"
        self.assertOnlyAt(errors_of(script, spec), "scenes[0].chapter")

    def test_source_paths_must_exist_and_skip_reference_chapters(self):
        spec = with_reference_chapter(with_points(video_spec(), "o limite de tentativas é fixo.", "a fila não esvazia sozinha.", chapters=["fila-de-falhas", "decisoes-de-consulta"]))
        self.assertEqual(explain_render.validate_spec(spec), [])
        for path in (
            "chapters[nao-existe].body",
            "chapters[intervalo-crescente].evidence",
            "chapters[decisoes-de-consulta].body",
            "chapters[decisoes-de-consulta].title",
            "chapters[fila-de-falhas].plain",
            "chapters[intervalo-crescente].figures[1]",
            "analysis.nao_existe",
            "closing.items[3]",
            "points[2]",
            "points[1]",
            "chapters[0].body",
            "provenance.sources_read",
            "",
        ):
            script = sample_script(spec)
            script["scenes"][1]["beats"][0]["source"] = [BODY, path]
            self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[0].source[1]")
        for path in (
            "chapters[intervalo-crescente].title",
            "chapters[intervalo-crescente].plain",
            "chapters[intervalo-crescente].figures[0]",
            "chapters[fila-de-falhas].figures[1]",
            "analysis.example",
            "analysis.limits",
            "points[0]",
            "closing.items[2]",
        ):
            script = sample_script(spec)
            script["scenes"][1]["beats"][0]["source"] = [path]
            self.assertEqual(errors_of(script, spec), [], path)
        for value in ([], "analysis.example", None):
            script = sample_script(spec)
            script["scenes"][1]["beats"][0]["source"] = value
            self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[0].source")

    def test_each_kind_enforces_its_limits(self):
        spec = video_spec()
        pairs = ((1, 2), (2, 1), (2, 3), (3, 2), (3, 4), (4, 3), (1, 2))
        arrows = [{"id": f"seta{n}", "from": f"caixa{a}", "to": f"caixa{b}"} for n, (a, b) in enumerate(pairs, 1)]
        lane_events = [{"id": f"evento{n}", "lane": "raia1", "label": "x" * 20} for n in range(1, 6)]
        table_rows = [{"id": f"linha{n}", "cells": ["x" * 30] * 3} for n in range(1, 5)]

        def side(side_id, count, title="x" * 20, length=20):
            return {"id": side_id, "title": title, "items": labeled(side_id + "-item", count, length=length)}

        cases = {
            "boxes": (
                {"boxes": labeled("caixa", 4, length=20), "arrows": arrows[:6]},
                "caixa1",
                [
                    ({"boxes": labeled("caixa", 5), "arrows": []}, "data.boxes"),
                    ({"boxes": labeled("caixa", 2, length=21), "arrows": []}, "data.boxes[0].label"),
                    ({"boxes": labeled("caixa", 1), "arrows": []}, "data.boxes"),
                    ({"boxes": labeled("caixa", 4), "arrows": arrows}, "data.arrows"),
                    ({"boxes": labeled("caixa", 2), "arrows": [{"id": "seta", "from": "caixa1", "to": "caixa9"}]}, "data.arrows[0].to"),
                    ({"boxes": labeled("caixa", 3), "arrows": [{"id": "seta", "from": "caixa1", "to": "caixa3"}]}, "data.arrows[0]"),
                    ({"boxes": labeled("caixa", 2), "arrows": [{"id": "seta", "from": "caixa1", "to": "caixa1"}]}, "data.arrows[0]"),
                    ({"boxes": labeled("caixa", 2), "arrows": [arrows[0], dict(arrows[0], id="outra")]}, "data.arrows[1]"),
                ],
            ),
            "cells": (
                {"cells": labeled("celula", 5) + labeled("longa", 1, length=40)},
                "celula1",
                [
                    ({"cells": labeled("celula", 7)}, "data.cells"),
                    ({"cells": labeled("celula", 1)}, "data.cells"),
                    ({"cells": labeled("celula", 1) + labeled("longa", 1, length=41)}, "data.cells[1].label"),
                ],
            ),
            "queue": (
                {"entry": "Entrada", "exit": "Saída", "items": labeled("item", 6)},
                "item1",
                [
                    ({"entry": "Entrada", "exit": "Saída", "items": labeled("item", 7)}, "data.items"),
                    ({"entry": "Entrada", "items": labeled("item", 2)}, "data.exit"),
                ],
            ),
            "timeline": (
                {"events": labeled("evento", 6)},
                "evento1",
                [({"events": labeled("evento", 7)}, "data.events"), ({"events": labeled("evento", 1)}, "data.events")],
            ),
            "split": (
                {"decision": {"id": "decisao", "label": "Falhou de novo"}, "outcomes": labeled("saida", 3)},
                "decisao",
                [
                    ({"decision": {"id": "decisao", "label": "Falhou de novo"}, "outcomes": labeled("saida", 4)}, "data.outcomes"),
                    ({"outcomes": labeled("saida", 2)}, "data.decision"),
                ],
            ),
            "lanes": (
                {"lanes": labeled("raia", 2, length=24), "events": lane_events[:4]},
                "raia1",
                [
                    ({"lanes": labeled("raia", 2), "events": lane_events}, "data.events"),
                    ({"lanes": labeled("raia", 2), "events": [dict(lane_events[0], label="x" * 21), lane_events[1]]}, "data.events[0].label"),
                    ({"lanes": labeled("raia", 1, length=25) + labeled("outra", 1), "events": lane_events[:2]}, "data.lanes[0].label"),
                    ({"lanes": labeled("raia", 3), "events": lane_events[:2]}, "data.lanes"),
                    ({"lanes": labeled("raia", 2), "events": [dict(lane_events[0], lane="raia9"), lane_events[1]]}, "data.events[0].lane"),
                ],
            ),
            "before_after": (
                {"before": side("antes", 3), "after": side("depois", 3)},
                "antes",
                [
                    ({"before": side("antes", 4), "after": side("depois", 1)}, "data.before.items"),
                    ({"before": side("antes", 1), "after": side("depois", 0)}, "data.after.items"),
                    ({"before": side("antes", 1, title="x" * 21), "after": side("depois", 1)}, "data.before.title"),
                    ({"before": side("antes", 1), "after": side("depois", 1, length=21)}, "data.after.items[0].label"),
                ],
            ),
            "table": (
                {"columns": labeled("coluna", 3, length=24), "rows": table_rows[:3]},
                "linha1",
                [
                    ({"columns": labeled("coluna", 4), "rows": [{"id": "linha1", "cells": ["x"] * 4}]}, "data.columns"),
                    ({"columns": labeled("coluna", 3), "rows": table_rows}, "data.rows"),
                    ({"columns": labeled("coluna", 3), "rows": [{"id": "linha1", "cells": ["x" * 31] + ["x"] * 2}]}, "data.rows[0].cells[0]"),
                    ({"columns": labeled("coluna", 3), "rows": [{"id": "linha1", "cells": ["x"] * 2}]}, "data.rows[0].cells"),
                    ({"columns": labeled("coluna", 1, length=25), "rows": [{"id": "linha1", "cells": ["x"]}]}, "data.columns[0].label"),
                ],
            ),
            "code": (
                {"file": "servico/reenvio.py", "lines": labeled("linha", 8, length=48, key="text")},
                "linha1",
                [
                    ({"file": "servico/reenvio.py", "lines": labeled("linha", 9, key="text")}, "data.lines"),
                    ({"file": "servico/reenvio.py", "lines": labeled("linha", 1, length=49, key="text")}, "data.lines[0].text"),
                ],
            ),
        }
        for kind, (at_limit, target, refused) in cases.items():
            script = sample_script(spec, scenes=[opening(), kind_scene(kind, at_limit, target)])
            self.assertEqual(errors_of(script, spec), [], kind)
            for data, path in refused:
                script = sample_script(spec, scenes=[opening(), kind_scene(kind, data, target)])
                self.assertRefused(errors_of(script, spec), "scenes[1]." + path)

        script = sample_script(spec)
        script["scenes"][0]["data"]["text"] = "x" * 89 + "?"
        self.assertEqual(errors_of(script, spec), [])
        script["scenes"][0]["data"]["text"] = "x" * 90 + "?"
        self.assertOnlyAt(errors_of(script, spec), "scenes[0].data.text")

        walkthrough = steps_spec()
        self.assertEqual(explain_render.validate_spec(walkthrough), [])
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar")])
        self.assertEqual(errors_of(script, walkthrough), [])
        for changes, path in (
            ({"tables": ["pedidos", "regras", "itens"]}, "data.tables"),
            ({"rows": {"pedidos": ["12", "13", "14", "15", "16"]}}, "data.rows"),
            ({"rows": {"pedidos": ["12", "13", "14", "15"], "regras": ["prazo obrigatório"]}}, "data.rows"),
            ({"rows": {"pedidos": ["99"]}}, "data.rows.pedidos[0]"),
            ({"rows": {"itens": ["1"]}}, "data.rows.itens"),
            ({"tables": ["clientes"], "rows": {}}, "data.tables[0]"),
            ({"steps": [0]}, "data.steps"),
            ({"steps": [2, 1]}, "data.steps"),
            ({"steps": [0, 9]}, "data.steps"),
            ({"figure": "chapters[intervalo-crescente].figures[0]"}, "data.figure"),
            ({"figure": "chapters[intervalo-crescente].figures[5]"}, "data.figure"),
        ):
            script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(**changes), "bar")])
            self.assertRefused(errors_of(script, walkthrough), "scenes[1]." + path)
        wide = steps_spec()
        extra = (wt_table(name="largas", columns=("a", "b", "c", "d"), rows=(("1", "2", "3", "4"),)),
                 wt_table(name="longas", columns=("id", "texto"), rows=(("1", "x" * 19), ("2", "curto"))))
        for index in (0, 2):
            wide["chapters"][0]["figures"][1]["steps"][index]["tables"] += [copy.deepcopy(table) for table in extra]
        self.assertEqual(explain_render.validate_spec(wide), [])
        for changes, path in (
            ({"tables": ["largas"], "rows": {"largas": ["1"]}}, "data.tables[0]"),
            ({"tables": ["pedidos", "longas"], "rows": {"longas": ["1"]}}, "data.tables[1]"),
        ):
            script = sample_script(wide, scenes=[opening(), kind_scene("steps", steps_data(**changes), "bar")])
            self.assertOnlyAt(errors_of(script, wide), "scenes[1]." + path)
        script = sample_script(wide, scenes=[opening(), kind_scene("steps", steps_data(tables=["longas"], rows={"longas": ["2"]}), "bar")])
        self.assertEqual(errors_of(script, wide), [])
        reference = with_reference_chapter(video_spec(), figures=[wide_walkthrough()])
        data = steps_data(figure="chapters[decisoes-de-consulta].figures[0]")
        script = sample_script(reference, scenes=[opening(), kind_scene("steps", data, "bar")])
        self.assertOnlyAt(errors_of(script, reference), "scenes[1].data.figure")

        points = {"points": labeled("ponto", 3, length=80, key="text")}
        script = sample_script(spec, mode="video_only", scenes=[opening(), boxes_scene(), kind_scene("points", points, "ponto1", chapter="")])
        self.assertEqual(errors_of(script, spec), [])
        for data, path in (
            ({"points": labeled("ponto", 4, key="text")}, "data.points"),
            ({"points": labeled("ponto", 1, length=81, key="text")}, "data.points[0].text"),
        ):
            script = sample_script(spec, mode="video_only", scenes=[opening(), boxes_scene(), kind_scene("points", data, "ponto1", chapter="")])
            self.assertOnlyAt(errors_of(script, spec), "scenes[2]." + path)

        code = {"file": "reenvio.py", "lines": labeled("linha", 2, key="text")}
        lay = video_spec(audience="non_technical")
        script = sample_script(lay, scenes=[opening(), kind_scene("code", code, "linha1")])
        self.assertOnlyAt(errors_of(script, lay), "scenes[1].kind")
        mixed = video_spec(audience="mixed")
        script = sample_script(mixed, scenes=[opening(), kind_scene("code", code, "linha1")])
        self.assertEqual(errors_of(script, mixed), [])
        second = dict(kind_scene("code", code, "linha1"), id="outra")
        script = sample_script(mixed, scenes=[opening(), kind_scene("code", code, "linha1"), second])
        self.assertOnlyAt(errors_of(script, mixed), "scenes[2].kind")
        other = video_spec(audience="other", audience_note="Equipe de suporte que conhece o produto e não lê código.")
        script = sample_script(other, scenes=[opening(), kind_scene("code", code, "linha1")])
        self.assertEqual(errors_of(script, other), [])
        script = sample_script(other, scenes=[opening(), kind_scene("code", code, "linha1"), second])
        self.assertOnlyAt(errors_of(script, other), "scenes[2].kind")
        script = sample_script(spec, scenes=[opening(), kind_scene("code", code, "linha1"), second])
        self.assertEqual(errors_of(script, spec), [])

    def test_text_fields_refuse_control_characters_and_lone_surrogates(self):
        walkthrough = steps_spec()
        fields = (
            "scenes[0].data.text", "scenes[1].title", "scenes[1].beats[0].text", "scenes[1].data.boxes[0].label",
            "scenes[1].data.arrows[0].label", "scenes[2].data.cells[0].label", "scenes[2].beats[3].action.text",
            "scenes[3].data.entry", "scenes[3].data.exit", "scenes[3].data.items[0].label", "scenes[4].data.events[0].label",
            "scenes[5].data.decision.label", "scenes[5].data.outcomes[0].label", "scenes[6].data.lanes[0].label",
            "scenes[6].data.events[0].label", "scenes[7].data.before.title", "scenes[7].data.before.items[0].label",
            "scenes[8].data.columns[0].label", "scenes[8].data.rows[0].cells[1]", "scenes[9].data.file",
            "scenes[9].data.lines[1].text", "scenes[11].data.points[0].text",
        )

        def parts(path):
            return [int(part) if part.isdigit() else part for part in re.findall(r"[^.\[\]]+", path)]

        def changed(path, char):
            script = sample_script(walkthrough, mode="video_only", scenes=kind_scenes())
            *parent, key = parts(path)
            node = script
            for part in parent:
                node = node[part]
            node[key] = node[key][:1] + char + node[key][1:]
            return script

        for char in ("\x00", "\n", "\t", "\r", "\x1f", "\x7f", "\ud800", "\udfff"):
            for path in fields:
                with self.subTest(path=path, char=hex(ord(char))):
                    errors = errors_of(changed(path, char), walkthrough)
                    self.assertOnlyAt(errors, path)
                    self.assertIn(f"U+{ord(char):04X}", errors[0])
            for path in ("scenes[10].data.tables[0]", "scenes[10].data.rows.pedidos[0]"):
                with self.subTest(path=path, char=hex(ord(char))):
                    errors = errors_of(changed(path, char), walkthrough)
                    self.assertTrue(any(error.startswith(path + ":") and f"U+{ord(char):04X}" in error for error in errors), errors)
        for char in ("é", "—", "…", "¿", " ", "😀"):
            for path in fields:
                with self.subTest(path=path, accepted=char):
                    self.assertEqual(errors_of(changed(path, char), walkthrough), [])

        shown = steps_spec()
        shown["chapters"][0]["figures"][1]["steps"][2]["tables"][0]["rows"][0][1] = "A\x00na"
        script = sample_script(shown, mode="video_only", scenes=kind_scenes())
        errors = errors_of(script, shown)
        self.assertOnlyAt(errors, "scenes[10].data.tables[0]")
        self.assertIn("U+0000", errors[0])

    def test_unknown_keys_are_refused_at_every_level(self):
        spec = video_spec()

        def refused(change, path, only=True):
            script = sample_script(spec)
            change(script)
            errors = errors_of(script, spec)
            if only:
                self.assertOnlyAt(errors, path)
            self.assertTrue(any(error.startswith(path + ": campo desconhecido") for error in errors), errors)

        refused(lambda script: script.update(extra=1), "extra")
        refused(lambda script: script["source"].update(path="x"), "source.path")
        refused(lambda script: script.update(pronunciations=[{"word": "api", "respelling": "a pê í", "lang": "pt-BR"}]), "pronunciations[0].lang")
        refused(lambda script: script["scenes"][1].update(pasue=True), "scenes[1].pasue")
        refused(lambda script: script["scenes"][1]["beats"][0].update(pasue=True), "scenes[1].beats[0].pasue")
        refused(lambda script: script["scenes"][1]["beats"][0].update(inferance=True), "scenes[1].beats[0].inferance")
        refused(lambda script: script["scenes"][1]["data"].update(arrow=script["scenes"][1]["data"].pop("arrows")), "scenes[1].data.arrow", only=False)

        walkthrough = steps_spec()
        scenes = kind_scenes()
        for index, scene in enumerate(scenes):
            places = [(scene["data"], f"scenes[{index}].data")]
            for key, value in scene["data"].items():
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    places.append((value[0], f"scenes[{index}].data.{key}[0]"))
                elif isinstance(value, dict) and "id" in value:
                    places.append((value, f"scenes[{index}].data.{key}"))
                    places += [(value["items"][0], f"scenes[{index}].data.{key}.items[0]")] if "items" in value else []
            for place, path in places:
                with self.subTest(kind=scene["kind"], path=path):
                    script = sample_script(walkthrough, mode="video_only", scenes=copy.deepcopy(scenes))
                    target = script["scenes"][index]["data"]
                    for part in re.findall(r"[^.\[\]]+", path)[3:]:
                        target = target[int(part)] if part.isdigit() else target[part]
                    target["extra"] = 1
                    errors = errors_of(script, walkthrough)
                    self.assertOnlyAt(errors, path + ".extra")
                    self.assertIn("campo desconhecido", errors[0])
        self.assertEqual(errors_of(sample_script(walkthrough, mode="video_only", scenes=scenes), walkthrough), [])

    def test_actions_need_a_declared_and_visible_target(self):
        spec = video_spec()

        def refused(change, path):
            script = sample_script(spec)
            change(script["scenes"][1]["beats"])
            self.assertOnlyAt(errors_of(script, spec), path)

        refused(lambda beats: beats[0]["action"].update(target="fantasma"), "scenes[1].beats[0].action.target")
        refused(lambda beats: beats[0].update(action={"do": "tone", "target": "servico", "tone": "warn"}), "scenes[1].beats[0].action.target")
        refused(lambda beats: beats[3].update(action={"do": "send", "target": "destino"}), "scenes[1].beats[3].action.target")
        refused(lambda beats: beats[0]["action"].update(at_word=11), "scenes[1].beats[0].action.at_word")
        refused(lambda beats: beats[0]["action"].update(at_word=-1), "scenes[1].beats[0].action.at_word")
        refused(lambda beats: beats[4]["action"].pop("tone"), "scenes[1].beats[4].action.tone")
        refused(lambda beats: beats[4]["action"].update(tone="red"), "scenes[1].beats[4].action.tone")
        refused(lambda beats: beats[0]["action"].update(tone="ok"), "scenes[1].beats[0].action.tone")
        refused(lambda beats: beats[4].update(action={"do": "label", "target": "destino"}), "scenes[1].beats[4].action.text")
        refused(lambda beats: beats[4].update(action={"do": "label", "target": "destino", "text": "um dois três quatro cinco seis"}), "scenes[1].beats[4].action.text")
        refused(lambda beats: beats[0]["action"].update(text="rótulo"), "scenes[1].beats[0].action.text")
        refused(lambda beats: beats[0]["action"].update(do="step"), "scenes[1].beats[0].action.do")
        refused(lambda beats: beats[0].update(action=[{"do": "show", "target": "servico"}]), "scenes[1].beats[0].action")
        refused(lambda beats: beats[0].pop("action"), "scenes[1].beats[0].action")
        script = sample_script(spec)
        script["scenes"][1]["beats"][0]["action"]["at_word"] = 10
        self.assertEqual(errors_of(script, spec), [])

        code = {"file": "reenvio.py", "lines": labeled("linha", 2, key="text")}
        script = sample_script(spec, scenes=[opening(), kind_scene("code", code, "linha1", beats=[beat("b1", "add", "linha1")])])
        self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[0].action.do")

        walkthrough = steps_spec()
        beats = [beat("b1", "step", "bar")]
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar", beats=beats)])
        self.assertOnlyAt(errors_of(script, walkthrough), "scenes[1].beats[0].action.target")
        beats = [beat("b1", "show", "pedidos/12")]
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar", beats=beats)])
        self.assertOnlyAt(errors_of(script, walkthrough), "scenes[1].beats[0].action.target")
        beats = [
            beat("b1", "show", "bar"),
            beat("b2", "step", "bar"),
            beat("b3", "highlight", "pedidos/12"),
            beat("b4", "step", "bar"),
            beat("b5", "label", "pedidos/14", text="pedido novo"),
        ]
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar", beats=beats)])
        self.assertEqual(errors_of(script, walkthrough), [])
        beats.append(beat("b6", "step", "bar"))
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar", beats=beats)])
        self.assertOnlyAt(errors_of(script, walkthrough), "scenes[1].beats[5].action.do")

    def test_all_is_reserved_and_only_shows(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][2]["data"]["cells"].append({"id": "all", "label": "Todas"})
        self.assertOnlyAt(errors_of(script, spec), "scenes[2].data.cells[3].id")
        script = sample_script(spec)
        script["scenes"][1]["beats"][4]["action"] = {"do": "tone", "target": "all", "tone": "ok"}
        self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[4].action.target")
        for do, extra in (("fade", {}), ("highlight", {}), ("label", {"text": "tudo"}), ("add", {})):
            script = sample_script(spec)
            script["scenes"][1]["beats"][4]["action"] = {"do": do, "target": "all", **extra}
            self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[4].action.target")
        script = sample_script(spec)
        script["scenes"][2]["beats"] = [
            beat("b1", "show", "all"),
            beat("b2", "tone", "fila", tone="warn"),
            beat("b3", "label", "segunda", text="espera dobrada"),
        ]
        self.assertEqual(errors_of(script, spec), [])
        walkthrough = steps_spec()
        beats = [beat("b1", "show", "all"), beat("b2", "step", "bar"), beat("b3", "highlight", "pedidos/12")]
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar", beats=beats)])
        self.assertEqual(errors_of(script, walkthrough), [])

    def test_action_label_is_short(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][2]["beats"][3]["action"]["text"] = "x" * explain_scenes.LABEL_ACTION_MAX_LENGTH
        self.assertEqual(errors_of(script, spec), [])
        script["scenes"][2]["beats"][3]["action"]["text"] = "x" * (explain_scenes.LABEL_ACTION_MAX_LENGTH + 1)
        self.assertOnlyAt(errors_of(script, spec), "scenes[2].beats[3].action.text")
        self.assertEqual(explain_scenes.LABEL_ACTION_MAX_LENGTH, 16)

    def test_opening_and_points_rules(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"] = script["scenes"][1:]
        self.assertOnlyAt(errors_of(script, spec), "scenes[0].kind")
        script = sample_script(spec)
        script["scenes"][0]["beats"][1]["text"] = "Esperar mais a cada falha ajuda o destino a se recuperar."
        self.assertOnlyAt(errors_of(script, spec), "scenes[0].beats[1].text")
        script = sample_script(spec)
        script["scenes"].append(dict(opening(), id="outra-pergunta"))
        self.assertOnlyAt(errors_of(script, spec), "scenes[3].kind")
        points = kind_scene("points", {"points": labeled("ponto", 2, key="text")}, "ponto1", chapter="")
        script = sample_script(spec)
        script["scenes"].append(points)
        self.assertOnlyAt(errors_of(script, spec), "scenes[3].kind")
        self.assertOnlyAt(errors_of(sample_script(spec, mode="video_only"), spec), "scenes")
        script = sample_script(spec, mode="video_only")
        script["scenes"].append(points)
        self.assertEqual(errors_of(script, spec), [])
        script = sample_script(spec, mode="video_only")
        script["scenes"].insert(1, points)
        errors = errors_of(script, spec)
        self.assertRefused(errors, "scenes[1].kind")
        self.assertRefused(errors, "scenes")
        script = sample_script(spec, mode="video_only")
        script["scenes"].append(dict(points, chapter="fila-de-falhas"))
        self.assertOnlyAt(errors_of(script, spec), "scenes[3].chapter")

    def test_word_count_and_budget(self):
        spec = video_spec()
        for count, accepted in ((5, False), (6, True), (25, True), (26, False)):
            script = sample_script(spec)
            script["scenes"][1]["beats"][0]["text"] = " ".join(["palavra"] * count) + "."
            if accepted:
                self.assertEqual(errors_of(script, spec), [], count)
            else:
                self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[0].text")
        self.assertEqual(explain_scenes.narration_words("Ele — espera… e tenta ¿de novo? 3 vezes"), ["Ele", "espera…", "e", "tenta", "¿de", "novo?", "vezes"])
        self.assertEqual(explain_scenes.script_budget(sample_script(spec))["over"], 0)
        lay = video_spec(audience="non_technical")
        script = sample_script(lay, target_minutes=1)
        for scene in script["scenes"]:
            for item in scene["beats"]:
                item["text"] = " ".join(["palavra"] * 12)
        self.assertEqual(sum(len(scene["beats"]) for scene in script["scenes"]), 11)
        self.assertEqual(explain_scenes.script_budget(script), {"words": 132, "limit": 110, "over": 0.2})
        self.assertEqual(explain_scenes.script_budget(sample_script(lay, target_minutes=2))["limit"], 220)


class TestScriptEar(ScriptChecks, unittest.TestCase):
    def test_ear_rule_accepts_valid_punctuation(self):
        spanish = video_spec(lang="es")
        script = sample_script(spanish)
        script["scenes"][0]["beats"][1]["text"] = "¿Qué pasa cuando el pago falla otra vez?"
        script["scenes"][1]["beats"][0]["text"] = "¡Cuidado! El reintento llega antes de que el destino se recupere."
        self.assertEqual(errors_of(script, spanish), [])
        english = video_spec(lang="en")
        script = sample_script(english)
        script["scenes"][1]["beats"][0]["text"] = "It doesn't retry — it waits… then tries again"
        script["scenes"][1]["beats"][1]["text"] = "A well-known pattern waits longer – and the service's queue stays calm."
        self.assertEqual(errors_of(script, english), [])

    def test_ear_rule_refuses_symbols_digits_and_identifiers(self):
        spec = video_spec()
        for text in (
            "O serviço tenta 3 vezes antes de desistir de vez.",
            "O serviço espera (depois) e tenta mais uma vez.",
            "O serviço escolhe a/b antes de tentar mais uma vez.",
            "A fila_retry guarda a mensagem que falhou antes.",
            "O campo `x` guarda a contagem de tentativas feitas.",
            "O portal exemplo.com recebe a mensagem logo depois disso.",
            "O campo retryCount guarda a contagem de tentativas feitas.",
            "A API recebe a mensagem e responde logo depois.",
            "O serviço guarda 50% das mensagens que falharam antes.",
            "O serviço manda a mensagem para o time @suporte depois.",
        ):
            script = sample_script(spec)
            script["scenes"][1]["beats"][0]["text"] = text
            self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[0].text")
        script = sample_script(spec, pronunciations=[{"word": "api", "respelling": "a pê í"}])
        script["scenes"][1]["beats"][0]["text"] = "A API recebe a mensagem e responde logo depois."
        self.assertEqual(errors_of(script, spec), [])
        script = sample_script(spec, pronunciations=[{"word": "retryCount", "respelling": "retrai caunt"}])
        script["scenes"][1]["beats"][0]["text"] = "O campo retryCount guarda a contagem de tentativas feitas."
        self.assertEqual(errors_of(script, spec), [])
        script = sample_script(spec, pronunciations=[{"word": "exemplo", "respelling": "exemplo"}])
        script["scenes"][1]["beats"][0]["text"] = "O portal exemplo.com recebe a mensagem logo depois disso."
        self.assertOnlyAt(errors_of(script, spec), "scenes[1].beats[0].text")

    def test_screen_text_is_not_held_to_the_ear_rule(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][1]["data"]["boxes"][0]["label"] = "retry_worker (API)"
        script["scenes"][2]["beats"][3]["action"]["text"] = "3x / API"
        self.assertEqual(errors_of(script, spec), [])


class TestNarrationText(unittest.TestCase):
    def test_narration_text_follows_the_document_language(self):
        spec = video_spec(lang="en")
        script = sample_script(spec)
        text = explain_scenes.narration_text(script)
        self.assertIn(explain_render.TEXTS["en"]["script.scene"].format(number=1, total=3), text)
        self.assertNotIn(explain_render.TEXTS["pt-BR"]["script.scene"].format(number=1, total=3), text)
        self.assertEqual(explain_render.active_lang(), "pt-BR")
        lines = text.splitlines()
        headings = [line for line in lines if line.startswith("## ")]
        self.assertEqual(len(headings), 3)
        for number, scene in enumerate(script["scenes"], 1):
            heading = headings[number - 1]
            self.assertTrue(heading.startswith("## " + explain_render.TEXTS["en"]["script.scene"].format(number=number, total=3)))
            self.assertTrue(heading.endswith(scene["title"]))
            start = lines.index(heading) + 1
            self.assertEqual(lines[start : start + len(scene["beats"])], [item["text"] for item in scene["beats"]])

    def test_narration_cli_writes_the_text_after_validating(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "Google Drive" / "ação @x"
            folder.mkdir(parents=True)
            spec = video_spec(lang="es")
            script = sample_script(spec)
            spec_file = folder / SPEC_NAME
            spec_file.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
            script_file = folder / "roteiro.json"
            script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
            out_file = folder / "narracao.txt"
            code, out, err = run_cli(["narration", "--script", str(script_file), "--spec", str(spec_file), "--out", str(out_file)])
            self.assertEqual(code, 0, err)
            self.assertEqual(out_file.read_text(encoding="utf-8"), explain_scenes.narration_text(script))
            self.assertIn(explain_render.TEXTS["es"]["script.scene"].format(number=2, total=3), out_file.read_text(encoding="utf-8"))
            out_file.unlink()
            script["target_minutes"] = 0
            script_file.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
            code, _, err = run_cli(["narration", "--script", str(script_file), "--spec", str(spec_file), "--out", str(out_file)])
            self.assertEqual(code, 1)
            self.assertIn("target_minutes:", err)
            self.assertFalse(out_file.exists())


class TestScriptDelta(unittest.TestCase):
    def test_script_delta_reports_changed_new_and_data(self):
        before = sample_script()
        self.assertEqual(explain_scenes.script_delta(before, copy.deepcopy(before)), [])
        after = copy.deepcopy(before)
        after["scenes"][1]["beats"][0]["text"] = "O serviço de reenvio guarda cada mensagem que ainda não saiu."
        after["scenes"][1]["beats"][3]["pause"] = False
        after["scenes"][1]["beats"][2]["pause"] = False
        after["scenes"][2]["data"]["cells"][0]["label"] = "Falha inicial"
        new_beat = beat("b5", "highlight", "fila", "A fila de falhas guarda a mensagem até alguém olhar para ela.")
        after["scenes"][2]["beats"].append(new_beat)
        self.assertEqual(
            explain_scenes.script_delta(before, after),
            [
                {"scene": "caminho", "beat": "b1", "text": after["scenes"][1]["beats"][0]["text"], "fields": ["text"]},
                {"scene": "caminho", "beat": "b4", "text": after["scenes"][1]["beats"][3]["text"], "fields": ["pause"]},
                {"scene": "tentativas", "beat": None, "text": "", "fields": ["data"]},
                {"scene": "tentativas", "beat": "b5", "text": new_beat["text"], "fields": ["new"]},
            ],
        )
        after = copy.deepcopy(before)
        after["scenes"][2]["beats"][0]["action"] = {"do": "show", "target": "segunda"}
        after["scenes"][2]["beats"][0]["source"] = ["analysis.example"]
        extra = dict(cells_scene(), id="extra", beats=[beat("b1", "show", "primeira")])
        after["scenes"].append(extra)
        self.assertEqual(
            explain_scenes.script_delta(before, after),
            [
                {"scene": "tentativas", "beat": "b1", "text": before["scenes"][2]["beats"][0]["text"], "fields": ["source", "action"]},
                {"scene": "extra", "beat": None, "text": "", "fields": ["new"]},
                {"scene": "extra", "beat": "b1", "text": TEXT, "fields": ["new"]},
            ],
        )

    def test_script_delta_reports_removed_beats_and_scenes(self):
        before = sample_script()
        after = copy.deepcopy(before)
        after["scenes"][1]["beats"][0]["text"] = "O serviço de reenvio guarda cada mensagem que ainda não saiu."
        removed_beat = after["scenes"][1]["beats"].pop(2)
        removed_scene = after["scenes"].pop(2)
        self.assertEqual(
            explain_scenes.script_delta(before, after),
            [
                {"scene": "caminho", "beat": "b1", "text": after["scenes"][1]["beats"][0]["text"], "fields": ["text"]},
                {"scene": "caminho", "beat": "b3", "text": removed_beat["text"], "fields": ["removed"]},
                {"scene": "tentativas", "beat": None, "text": "", "fields": ["removed"]},
            ]
            + [{"scene": "tentativas", "beat": item["id"], "text": item["text"], "fields": ["removed"]} for item in removed_scene["beats"]],
        )
        self.assertEqual(len(removed_scene["beats"]), 4)
        after = copy.deepcopy(before)
        after["scenes"][2]["beats"] = after["scenes"][2]["beats"][:1]
        self.assertEqual(
            [(item["scene"], item["beat"], item["fields"]) for item in explain_scenes.script_delta(before, after)],
            [("tentativas", "b2", ["removed"]), ("tentativas", "b3", ["removed"]), ("tentativas", "b4", ["removed"])],
        )

    def test_delta_cli_prints_the_list(self):
        before = sample_script()
        after = copy.deepcopy(before)
        after["scenes"][1]["beats"][0]["text"] = "O serviço de reenvio guarda cada mensagem que ainda não saiu."
        with tempfile.TemporaryDirectory() as tmp:
            first, second = Path(tmp) / "antes.json", Path(tmp) / "depois.json"
            first.write_text(json.dumps(before), encoding="utf-8")
            second.write_text(json.dumps(after), encoding="utf-8")
            code, out, err = run_cli(["delta", "--before", str(first), "--after", str(second)])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out), explain_scenes.script_delta(before, after))
            second.write_text(json.dumps({"scenes": [{"id": "x", "beats": "nada"}]}), encoding="utf-8")
            code, _, err = run_cli(["delta", "--before", str(first), "--after", str(second)])
            self.assertEqual(code, 1)
            self.assertNotIn("Traceback", err)


class TestScriptConstants(unittest.TestCase):
    def test_contract_constants(self):
        self.assertEqual(
            explain_scenes.SCENE_KINDS,
            ("question", "boxes", "cells", "queue", "timeline", "split", "lanes", "before_after", "table", "code", "steps", "points"),
        )
        self.assertEqual(explain_scenes.ACTIONS, ("show", "add", "tone", "fade", "highlight", "label", "step", "send"))
        self.assertEqual(set(explain_scenes.ACTIONS_BY_KIND), set(explain_scenes.SCENE_KINDS))
        for actions in explain_scenes.ACTIONS_BY_KIND.values():
            self.assertTrue(set(actions) <= set(explain_scenes.ACTIONS))
        self.assertEqual(explain_scenes.ACTIONS_BY_KIND["question"], ("show",))
        self.assertIn("send", explain_scenes.ACTIONS_BY_KIND["boxes"])
        self.assertEqual(set(explain_scenes.ACTIONS_BY_KIND["code"]), {"show", "highlight", "fade", "label"})
        self.assertEqual(set(explain_scenes.ACTIONS_BY_KIND["steps"]), {"show", "step", "highlight", "label"})
        self.assertEqual(set(explain_scenes.ACTIONS_BY_KIND["points"]), {"show", "add", "highlight"})
        self.assertEqual(explain_scenes.SCENE_TONES, ("normal", "ok", "warn", "fail", "changed"))
        self.assertEqual(explain_scenes.SCRIPT_MODES, ("with_page", "video_only"))
        self.assertEqual(explain_scenes.WORDS_PER_MINUTE, {"technical": 140, "mixed": 125, "other": 125, "non_technical": 110, "expert": 150})
        self.assertEqual(set(explain_scenes.WORDS_PER_MINUTE), set(explain_render.AUDIENCES))
        self.assertEqual(explain_scenes.BUDGET_TOLERANCE, 0.2)
        self.assertEqual((explain_scenes.MIN_MINUTES, explain_scenes.MAX_MINUTES, explain_scenes.DEFAULT_MINUTES), (1, 6, 3))
        self.assertEqual(explain_render.FORMATS[-1], "video")

    def test_canonical_sha256_is_the_sorted_compact_utf8_dump(self):
        import hashlib

        data = {"b": "ação", "a": [1, {"d": None, "c": True}]}
        expected = hashlib.sha256('{"a":[1,{"c":true,"d":null}],"b":"ação"}'.encode("utf-8")).hexdigest()
        self.assertEqual(explain_scenes.canonical_sha256(data), expected)


class TestScenes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, data):
        path = self.tmp / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def kind_script(self):
        spec = steps_spec()
        script = sample_script(spec, mode="video_only", scenes=kind_scenes())
        self.assertEqual(errors_of(script, spec), [])
        return spec, script

    def test_composition_has_root_scenes_and_audio(self):
        spec = video_spec()
        script = sample_script(spec)
        timing = timing_for(script)
        files = explain_scenes.composition_files(script, spec, timing)
        self.assertEqual(set(files), {"index.html"} | {f"compositions/{scene['id']}.html" for scene in script["scenes"]})
        index = files["index.html"]
        root = attributes(re.search(r'<div id="root"([^>]*)>', index).group(1))
        self.assertEqual(root["data-composition-id"], "main")
        self.assertEqual(root["data-start"], "0")
        self.assertAlmostEqual(float(root["data-duration"]), timing["duration_s"], places=3)
        self.assertEqual((root["data-fps"], root["data-width"], root["data-height"]), ("30", "1920", "1080"))
        hosts = [attributes(found) for found in re.findall(r"<div ([^>]*data-composition-src[^>]*)>", index)]
        self.assertEqual(len(hosts), len(timing["scenes"]))
        for host, scene in zip(hosts, timing["scenes"]):
            self.assertEqual(host["data-composition-src"], f"compositions/{scene['id']}.html")
            self.assertAlmostEqual(float(host["data-start"]), scene["start_s"], places=3)
            self.assertAlmostEqual(float(host["data-duration"]), scene["end_s"] - scene["start_s"], places=3)
            self.assertIn("data-no-timeline", host)
            composition = files[host["data-composition-src"]]
            self.assertTrue(composition.startswith("<template"))
            inner = attributes(re.search(r"<template[^>]*>\s*<div ([^>]*)>", composition).group(1))
            self.assertEqual(inner["data-composition-id"], host["data-composition-id"])
            self.assertIn("data-no-timeline", inner)
            self.assertLess(composition.index("<style>"), composition.index("</template>"))
            self.assertLess(composition.index("<script>"), composition.index("</template>"))
            for forbidden in ("requestAnimationFrame", "setTimeout", "setInterval", "Math.random", "Date.now", "new Date", "fetch", "gsap"):
                self.assertNotIn(forbidden, composition)
        audios = [attributes(found) for found in re.findall(r"<audio ([^>]*)>", index)]
        self.assertEqual(len(audios), len(timing["beats"]))
        for audio, item in zip(audios, timing["beats"]):
            self.assertEqual(audio["src"], item["audio"])
            self.assertAlmostEqual(float(audio["data-start"]), item["start_s"], places=3)

    def test_audio_ids_do_not_collide_when_scene_and_beat_ids_join_alike(self):
        spec = video_spec()
        first, second = boxes_scene(), cells_scene()
        first["id"], first["beats"][0]["id"] = "a", "b-c"
        second["id"], second["beats"][0]["id"] = "a-b", "c"
        script = sample_script(spec, scenes=[opening(), first, second])
        self.assertEqual(errors_of(script, spec), [])
        index = explain_scenes.composition_files(script, spec, timing_for(script))["index.html"]
        ids = [attributes(found)["id"] for found in re.findall(r"<audio ([^>]*)>", index)]
        self.assertEqual(len(ids), sum(len(scene["beats"]) for scene in script["scenes"]))
        self.assertEqual(len(set(ids)), len(ids), ids)
        self.assertEqual(ids, [f"audio-{n}" for n in range(1, len(ids) + 1)])
        out = self.tmp / "ids parecidos"
        explain_scenes.write_composition(script, spec, timing_for(script), out)
        self.assertEqual(explain_video.check_composition(out), [])

    def test_scene_text_is_escaped(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][1]["data"]["arrows"][0]["label"] = "<script>alert(1)</script>"
        script["scenes"][1]["data"]["boxes"][1]["label"] = '"&"'
        script["scenes"][2]["beats"][3]["action"]["text"] = "<b>x</b>"
        self.assertEqual(errors_of(script, spec), [])
        files = explain_scenes.composition_files(script, spec, timing_for(script))
        frame = explain_scenes.final_frame(script, spec, "caminho", "#frame-caminho")
        for content in (files["compositions/caminho.html"], frame):
            self.assertNotIn("<script>alert", content)
            self.assertIn("&lt;script&gt;alert&#40;1&#41;&lt;", content)
            self.assertIn("&quot;&amp;&quot;", content)
        self.assertNotIn("<script", frame)
        labels = files["compositions/tentativas.html"]
        self.assertNotIn("<b>x", labels)
        self.assertIn("&lt;b&gt;x&lt;", labels)

    def test_no_external_address_and_only_declared_fonts(self):
        spec, script = self.kind_script()
        code = next(scene for scene in script["scenes"] if scene["kind"] == "code")
        code["data"]["file"] = "https://exemplo.invalid/a.py"
        code["data"]["lines"][0]["text"] = "url = 'http://exemplo.invalid' // @import x"
        script["scenes"][1]["data"]["boxes"][0]["label"] = "//cdn.invalid"
        self.assertEqual(errors_of(script, spec), [])
        out = self.tmp / "Google Drive" / "composição @x"
        index = explain_scenes.write_composition(script, spec, timing_for(script), out)
        self.assertEqual(index, out / "index.html")
        generated = sorted(out.rglob("*.html"))
        self.assertEqual(len(generated), 1 + len(script["scenes"]))
        for path in generated:
            text = path.read_text(encoding="utf-8")
            for forbidden in ("http:", "https:", "//", "@import"):
                self.assertNotIn(forbidden, text, path.name)
            declared = set(re.findall(r'@font-face\{font-family:"([^"]+)"', text))
            self.assertEqual(declared, {"LessonSans", "LessonMono"}, path.name)
            for value in re.findall(r"font-family:([^;}]+)", text):
                families = {name.strip().strip('"') for name in value.split(",")} - {"sans-serif", "monospace"}
                self.assertLessEqual(families, declared, (path.name, value))
            for name in re.findall(r'url\("([^"]+)"\)', text):
                self.assertTrue(name.startswith("fonts/"), name)
                self.assertTrue((out / name).is_file(), name)
        shipped = {path.name for path in explain_scenes.FONTS_DIR.iterdir()}
        self.assertEqual(shipped, {"Inter-Regular.otf", "Inter-SemiBold.otf", "DejaVuSansMono.ttf", "LICENSE-Inter.txt", "LICENSE-DejaVu.txt"})
        self.assertEqual({path.name for path in (out / "fonts").iterdir()}, shipped)

    def test_compositions_pass_the_montage_check_in_every_language(self):
        for lang in explain_render.LANGS:
            for mode in ("with_page", "video_only"):
                with self.subTest(lang=lang, mode=mode):
                    if mode == "video_only":
                        spec, script = self.kind_script()
                    else:
                        spec = video_spec()
                        script = sample_script(spec)
                    spec["lang"] = lang
                    script.update(lang=lang, source={"json": SPEC_NAME, "sha256": explain_scenes.canonical_sha256(spec)})
                    script["scenes"][1]["beats"][1]["inference"] = True
                    self.assertEqual(errors_of(script, spec), [])
                    out = self.tmp / f"composição {lang} {mode}"
                    explain_scenes.write_composition(script, spec, timing_for(script), out)
                    self.assertEqual(explain_video.check_composition(out), [])
                    tags = set(re.findall(r"<([a-z][a-z0-9]*)", "".join(path.read_text(encoding="utf-8") for path in out.rglob("*.html"))))
                    self.assertLessEqual(tags, set(explain_video.ALLOWED_ATTRIBUTES))
                with self.subTest(lang=lang, mode=mode, texts="url("):
                    with_url_screen_texts(script, spec)
                    script["source"]["sha256"] = explain_scenes.canonical_sha256(spec)
                    self.assertEqual(errors_of(script, spec), [])
                    out = self.tmp / f"composição url {lang} {mode}"
                    explain_scenes.write_composition(script, spec, timing_for(script), out)
                    self.assertEqual(explain_video.check_composition(out), [])
                    shown = "".join(path.read_text(encoding="utf-8") for path in (out / "compositions").glob("*.html"))
                    self.assertIn("url&#40;", shown)
                    if mode == "video_only":
                        self.assertIn("redirect&#40;url&#40;", shown)

    def test_minimum_text_size(self):
        spec, script = self.kind_script()
        files = explain_scenes.composition_files(script, spec, timing_for(script))
        frames = [explain_scenes.final_frame(script, spec, scene["id"], "#quadro") for scene in script["scenes"]]
        sizes = []
        for content in list(files.values()) + frames:
            self.assertNotRegex(content, r"font-size:\s*[\d.]+(?!px)[a-z%]")
            self.assertNotRegex(content, r"[;{\s]font:")
            sizes += [float(value) for value in re.findall(r"font-size:\s*([\d.]+)px", content)]
        self.assertTrue(sizes)
        self.assertGreaterEqual(min(sizes), 32)
        css = explain_scenes.scene_css("#quadro")
        for size in (64, 48, 40, 32):
            self.assertIn(f"font-size:{size}px", css)

    def test_tokens_match_the_page_dark_theme(self):
        css = explain_render.COLOR_TOKENS_CSS
        names = ("bg", "fg", "muted", "border", "surface", "accent", "ok", "bad", "attn-border", "warn-bg", "warn-fg")
        self.assertEqual(tuple(explain_scenes.SCENE_TOKENS), names)
        media = css.index("@media (prefers-color-scheme: dark)")
        forced = css.index(':root[data-theme="dark"]')
        for block in (css[media:forced], css[forced:]):
            dark = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-f]{6})", block))
            self.assertEqual(explain_scenes.SCENE_TOKENS, {name: dark[name] for name in names})
        scoped = explain_scenes.scene_css("#quadro")
        for name, value in explain_scenes.SCENE_TOKENS.items():
            self.assertIn(f"--{name}:{value}", scoped)

    def test_steps_scene_uses_the_figure_state(self):
        spec = video_spec()
        figure = walkthrough_figure()
        spec["chapters"][0]["figures"].append(figure)
        data = {"figure": "chapters[intervalo-crescente].figures[1]", "steps": [0, 2], "tables": ["pedidos"], "rows": {"pedidos": ["12", "14"]}}
        script = sample_script(spec, scenes=[opening(), kind_scene("steps", data, "bar", beats=[beat("b1", "show", "bar"), beat("b2", "step", "bar")])])
        self.assertEqual(errors_of(script, spec), [])
        frame = explain_scenes.final_frame(script, spec, "cena", "#frame-cena")
        states = re.findall(r'class="(panel|bstate)" data-panel="p(\d)" style="([^"]*)"', frame)
        self.assertEqual(
            sorted((kind, number, "opacity:0" in style) for kind, number, style in states),
            [("bstate", "0", True), ("bstate", "1", False), ("panel", "0", True), ("panel", "1", False)],
        )
        count = explain_render.TEXTS["pt-BR"]["walkthrough.count"]
        self.assertRegex(frame, r'data-panel="p1" style="[^"]*"><span class="count">' + re.escape(count.format(number=3, total=4)) + "<")
        self.assertRegex(frame, r'data-panel="p0" style="[^"]*"><span class="count">' + re.escape(count.format(number=1, total=4)) + "<")
        marks, _ = explain_render._walkthrough_changes(figure["steps"][0], figure["steps"][2])
        self.assertIn((0, explain_render.WALKTHROUGH_HEADER_ROW, 2), marks)
        expected = [(0, explain_render.WALKTHROUGH_HEADER_ROW, column) in marks for column in range(3)]
        expected += [(0, row, column) in marks for row in (0, 1) for column in range(3)]
        last = frame[frame.index('<div class="panel" data-panel="p1"'):]
        cells = re.findall(r'<span class="(?:h?cell)( chg)?">([^<]*)', last)
        self.assertEqual([text for _, text in cells], ["id", "cliente", "prazo_dias", "12", "Ana", "7", "14", "Lia", "3"])
        self.assertEqual([bool(changed) for changed, _ in cells], expected)
        legend = '<span class="legend">' + explain_render.TEXTS["pt-BR"]["walkthrough.changed"] + "</span>"
        bars = dict(re.findall(r'<span class="bstate" data-panel="(p\d)" style="[^"]*">(.*?)</span></span>', frame))
        self.assertNotIn(legend, bars["p0"] + "</span>")
        self.assertIn(legend, frame[frame.index('class="bstate" data-panel="p1"'):frame.index('<div class="panel"')])
        self.assertEqual(frame.count(legend), 1)
        first = frame[frame.index('<div class="panel" data-panel="p0"'):frame.index('<div class="panel" data-panel="p1"')]
        self.assertNotIn(" chg", first)
        self.assertNotIn("Rui", frame)

    def test_final_frame_applies_every_action_in_order(self):
        spec, script = self.kind_script()
        frame = explain_scenes.final_frame(script, spec, "caminho", "#f")
        destino = re.search(r'<div class="box[^"]*" data-el="(e\d+)" style="([^"]*)">Destino', frame)
        self.assertIn("border-color:" + explain_scenes.SCENE_TOKENS["ok"], destino.group(2))
        self.assertNotIn("opacity", destino.group(2))
        frame = explain_scenes.final_frame(script, spec, "antes-depois", "#f")
        self.assertRegex(frame, r'data-el="e\d+" style="opacity:0.3[;"][^>]*>Antes')
        self.assertRegex(frame, r'data-el="e\d+" style="opacity:0;[^"]*"[^>]*>Rótulo 2')
        frame = explain_scenes.final_frame(script, spec, "tentativas", "#f")
        self.assertRegex(frame, r'<span class="lbl" data-lb="l\d+" style="">análise manual</span>')
        frame = explain_scenes.final_frame(script, spec, "fila", "#f")
        self.assertRegex(frame, r'<span class="mark" data-mk="e\d+" style="">' + explain_render.TEXTS["pt-BR"]["walkthrough.changed"])
        for scene in script["scenes"]:
            self.assertNotIn("<script", explain_scenes.final_frame(script, spec, scene["id"], "#f"))

    def test_show_all_reveals_every_element_at_once(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][2]["beats"] = [
            beat("b1", "show", "all", at_word=2),
            beat("b2", "tone", "fila", tone="warn"),
            beat("b3", "label", "segunda", text="espera dobrada"),
        ]
        self.assertEqual(errors_of(script, spec), [])
        frame = explain_scenes.final_frame(script, spec, "tentativas", "#f")
        nodes = re.findall(r'data-el="e\d+" style="([^"]*)"', frame)
        self.assertEqual(len(nodes), 3)
        self.assertFalse([style for style in nodes if "opacity" in style], nodes)
        self.assertIn("border-color:" + explain_scenes.SCENE_TOKENS["attn-border"], frame)
        self.assertRegex(frame, r'<span class="lbl" data-lb="l2" style="">espera dobrada</span>')
        timing = timing_for(script)
        item = next(entry for entry in timing["beats"] if (entry["scene"], entry["id"]) == ("tentativas", "b1"))
        composition = explain_scenes.composition_files(script, spec, timing)["compositions/tentativas.html"]
        plan = json.loads(re.search(r"var plan = (\[.*?\]);\n", composition, re.S).group(1))
        shown = [entry for entry in plan if entry[1][-1].get("opacity") == "1" and "data-fl" in entry[0]]
        self.assertEqual(len(shown), 3)
        self.assertEqual({entry[2] for entry in shown}, {round(item["action_s"] * 1000, 3)})
        walkthrough = steps_spec()
        beats = [beat("b1", "show", "all"), beat("b2", "step", "bar")]
        script = sample_script(walkthrough, scenes=[opening(), kind_scene("steps", steps_data(), "bar", beats=beats)])
        frame = explain_scenes.final_frame(script, walkthrough, "cena", "#f")
        self.assertNotRegex(frame, r'data-(el|fl)="e0" style="[^"]*opacity')

    def test_changed_arrow_keeps_its_wire_visible(self):
        spec = video_spec()
        script = sample_script(spec)
        script["scenes"][1]["beats"][4]["action"] = {"do": "tone", "target": "envio", "tone": "changed"}
        self.assertEqual(errors_of(script, spec), [])
        frame = explain_scenes.final_frame(script, spec, "caminho", "#f")
        wire = re.search(r'<g class="wire" data-el="(e\d+)" style="([^"]*)">', frame)
        self.assertIn("color:" + explain_scenes.SCENE_TOKENS["warn-fg"], wire.group(2))
        self.assertNotIn(f'data-mk="{wire.group(1)}"', frame)
        composition = explain_scenes.composition_files(script, spec, timing_for(script))["compositions/caminho.html"]
        self.assertNotIn(f'data-mk="{wire.group(1)}"', composition)
        self.assertNotIn(f"[data-mk={wire.group(1)}]", composition)
        script["scenes"][1]["beats"][4]["action"] = {"do": "tone", "target": "envio", "tone": "warn"}
        frame = explain_scenes.final_frame(script, spec, "caminho", "#f")
        self.assertIn("color:" + explain_scenes.SCENE_TOKENS["attn-border"], re.search(r'<g class="wire"[^>]*>', frame).group(0))

    def test_action_starts_at_its_time(self):
        spec = video_spec()
        script = sample_script(spec)
        timing = timing_for(script)
        beats = {(item["scene"], item["id"]): item for item in timing["beats"]}
        scene_start = next(scene["start_s"] for scene in timing["scenes"] if scene["id"] == "caminho")
        self.assertGreater(scene_start, 0)
        self.assertGreater(beats[("caminho", "b2")]["action_s"], beats[("caminho", "b2")]["start_s"])
        composition = explain_scenes.composition_files(script, spec, timing)["compositions/caminho.html"]
        plan = json.loads(re.search(r"var plan = (\[.*?\]);\n", composition, re.S).group(1))

        def starts(label):
            element = re.search(r'data-el="(e\d+)"[^>]*>' + label + "<", composition).group(1)
            return [entry for entry in plan if f"[data-el={element}]" in entry[0].split(",")]

        added = starts("Destino")[0]
        self.assertEqual(added[2], round(beats[("caminho", "b2")]["action_s"] * 1000, 3))
        self.assertEqual((added[1][0]["opacity"], added[1][-1]["opacity"]), ("0", "1"))
        self.assertEqual(added[3], 600)
        shown = starts("Serviço de reenvio")[0]
        self.assertEqual(shown[2], round(beats[("caminho", "b1")]["start_s"] * 1000, 3))
        fade = [entry for entry in plan if entry[0] == ".stage"]
        scene_end = next(scene["end_s"] for scene in timing["scenes"] if scene["id"] == "caminho")
        self.assertEqual([(entry[2], entry[3]) for entry in fade], [(round((scene_end - 0.5) * 1000, 3), 500)])
        self.assertIn('fill: "forwards"', composition)
        self.assertIn(".pause()", composition)

    def test_timing_from_another_script_is_refused(self):
        spec = video_spec()
        script = sample_script(spec)
        other = copy.deepcopy(script)
        other["scenes"][1]["beats"][0]["text"] = "O serviço de reenvio guarda cada mensagem que ainda não saiu."
        spec_file = self.write(SPEC_NAME, spec)
        script_file = self.write("roteiro.json", script)
        out = self.tmp / "composição"
        argv = ["scenes", "--script", script_file, "--spec", spec_file, "--out", str(out), "--timing"]
        code, printed, err = run_cli(argv + [self.write("outros.json", timing_for(other))])
        self.assertEqual(code, 1)
        self.assertEqual(printed, "")
        self.assertIn("Erro:", err)
        self.assertFalse(out.exists())
        timing_file = self.write("timeline.json", timing_for(script))
        code, printed, err = run_cli(argv + [timing_file])
        self.assertEqual(code, 0, err)
        self.assertEqual(printed.strip(), str(out / "index.html"))
        self.assertTrue((out / "fonts" / "Inter-Regular.otf").is_file())
        bad_script = self.write("ruim.json", sample_script(spec, target_minutes=9))
        code, _, err = run_cli(["scenes", "--script", bad_script, "--spec", spec_file, "--out", str(self.tmp / "x"), "--timing", timing_file])
        self.assertEqual(code, 1)
        self.assertIn("Erro:", err)
        self.assertIn("target_minutes:", err)
        self.assertFalse((self.tmp / "x").exists())
        for broken in (self.write("sem-forma.json", {"script_sha256": explain_scenes.canonical_sha256(script)}), str(self.tmp / "ausente.json")):
            code, _, err = run_cli(["scenes", "--script", script_file, "--spec", spec_file, "--out", str(self.tmp / "y"), "--timing", broken])
            self.assertEqual(code, 1)
            self.assertIn("Erro", err)
            self.assertNotIn("Traceback", err)
        code, _, err = run_cli(["scenes", "--script", script_file, "--spec", spec_file])
        self.assertEqual(code, 1)
        self.assertIn("Erro:", err)

    def test_inference_mark_only_in_video_only(self):
        for lang in ("pt-BR", "en"):
            spec = video_spec(lang=lang)
            word = explain_render.TEXTS[lang]["label.inference"]
            points = kind_scene("points", {"points": labeled("ponto", 2, key="text")}, "ponto1", chapter="")
            for mode, scenes in (("video_only", [opening(), boxes_scene(), points]), ("with_page", [opening(), boxes_scene()])):
                script = sample_script(spec, mode=mode, scenes=scenes)
                script["scenes"][1]["beats"][1]["inference"] = True
                self.assertEqual(errors_of(script, spec), [])
                timing = timing_for(script)
                files = explain_scenes.composition_files(script, spec, timing)
                found = [name for name, content in files.items() if word in content]
                self.assertEqual(found, ["compositions/caminho.html"] if mode == "video_only" else [], (lang, mode))
                self.assertNotIn(word, explain_scenes.final_frame(script, spec, "caminho", "#f"))
                if mode == "video_only":
                    plan = json.loads(re.search(r"var plan = (\[.*?\]);\n", files["compositions/caminho.html"], re.S).group(1))
                    item = next(entry for entry in timing["beats"] if (entry["scene"], entry["id"]) == ("caminho", "b2"))
                    marks = [(entry[2], entry[1][-1]["opacity"]) for entry in plan if entry[0] == ".inference"]
                    self.assertEqual(marks[0], (round(item["start_s"] * 1000, 3), "1"))
                    self.assertEqual(marks[-1][1], "0")
                    self.assertIn(explain_render.TEXTS[lang]["video.points"], files["compositions/cena.html"])


SCRIPT_PAGE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src 'self'"
OPEN_CHECK = "A contagem de tentativas não foi confirmada em `worker.py`."


def scene_sections(page):
    return re.findall(r'(?s)<section class="sp-scene" id="scene-([a-z0-9-]+)">(.*?)</section>', page)


def page_faces(page):
    return re.findall(r'@font-face\{font-family:"([^"]+)";src:url\("data:([^;"]+);base64,([A-Za-z0-9+/=]+)"\)[^}]*font-weight:(\d+);', page)


class TestScriptPage(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def write(self, name, data):
        path = self.tmp / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def test_script_page_lists_scenes_frames_audio_and_open_checks(self):
        spec = video_spec()
        script = sample_script(spec, open_checks=[OPEN_CHECK])
        timing = timing_for(script, 3.2)
        texts = explain_render.TEXTS["pt-BR"]
        audio_dir = "Google Drive/áudio @x"
        page = explain_scenes.script_page(script, spec, timing, 150.0, audio_dir, None)
        self.assertTrue(page.startswith("<!doctype html>\n<html lang=\"pt-BR\">"))
        csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page).group(1)
        self.assertEqual(csp, SCRIPT_PAGE_CSP)
        self.assertNotIn("<script", page)
        header = page[:page.index("<section")]
        self.assertIn("<h1>" + texts["script.title"] + "</h1>", header)
        self.assertIn(texts["script.duration"].format(duration=explain_render.format_clock(timing["duration_s"])), header)
        self.assertIn(texts["script.estimate"].format(duration="2:30"), header)
        sections = scene_sections(page)
        self.assertEqual([scene_id for scene_id, _ in sections], [scene["id"] for scene in script["scenes"]])
        chapters = {chapter["id"]: chapter["title"] for chapter in spec["chapters"]}
        windows = {item["id"]: item for item in timing["scenes"]}
        for number, (scene, (_, body)) in enumerate(zip(script["scenes"], sections), 1):
            heading = texts["script.scene"].format(number=number, total=len(script["scenes"])) + ": " + scene["title"]
            self.assertIn("<h2>" + html.escape(heading) + "</h2>", body)
            meta = re.search(r'<p class="sp-meta">(.*?)</p>', body).group(1)
            self.assertIn("<code>" + scene["kind"] + "</code>", meta)
            if scene["chapter"]:
                self.assertIn(chapters[scene["chapter"]], meta)
            else:
                self.assertFalse([title for title in chapters.values() if title in meta])
            window = windows[scene["id"]]
            self.assertIn(texts["script.duration"].format(duration=explain_render.format_clock(window["end_s"] - window["start_s"])), meta)
            frame = explain_scenes.final_frame(script, spec, scene["id"], "#frame-" + scene["id"])
            self.assertIn(f'<div class="sp-box"><div id="frame-{scene["id"]}" class="sp-stage">' + frame + "</div></div>", body)
            self.assertIn("<figcaption>" + texts["script.final_frame"] + "</figcaption>", body)
            audios = [attributes(found) for found in re.findall(r"<audio ([^>]*)>", body)]
            self.assertEqual([audio["src"] for audio in audios], [f"{audio_dir}/{scene['id']}/{item['id']}.wav" for item in scene["beats"]])
            for audio in audios:
                self.assertIn("controls", audio)
                self.assertEqual(audio["preload"], "none")
            for item in scene["beats"]:
                self.assertIn('<p class="sp-text">' + html.escape(item["text"]) + "</p>", body)
            self.assertEqual(body.count(">3,2 s<"), len(scene["beats"]))
            self.assertNotIn(texts["script.no_audio"], body)
        css = re.search(r"(?s)<style>(.*?)</style>", page).group(1)
        self.assertRegex(css, r"\.sp-box \{[^}]*width: 768px; height: 432px;")
        self.assertRegex(css, r"\.sp-stage \{[^}]*width: 1920px; height: 1080px; transform: scale\(0\.4\); transform-origin: 0 0;")
        closing = page[page.index('<section id="open-checks">'):]
        self.assertGreater(page.index('<section id="open-checks">'), page.rindex('<section class="sp-scene"'))
        self.assertIn("<h2>" + texts["script.open_checks"] + "</h2>", closing)
        self.assertIn("<li>A contagem de tentativas não foi confirmada em <code>worker.py</code>.</li>", closing)

        script = sample_script(spec)
        page = explain_scenes.script_page(script, spec, timing_for(script, 3.2), None, None, None)
        beats = sum(len(scene["beats"]) for scene in script["scenes"])
        self.assertNotIn("<audio", page)
        self.assertEqual(page.count(texts["script.no_audio"]), beats)
        self.assertEqual(page.count(">3,2 s<"), beats)
        self.assertNotIn(texts["script.estimate"].split("{")[0], page)
        self.assertIn("<p>" + texts["page.none_recorded"] + "</p>", page[page.index('<section id="open-checks">'):])

    def test_script_page_embeds_the_fonts(self):
        spec = video_spec()
        script = sample_script(spec)
        timing = timing_for(script)
        page = explain_scenes.script_page(script, spec, timing, None, None, None)
        faces = page_faces(page)
        self.assertEqual([(family, kind, weight) for family, kind, _, weight in faces], [("LessonSans", "font/otf", "400"), ("LessonSans", "font/otf", "600"), ("LessonMono", "font/ttf", "400")])
        for (_, _, data, _), (_, name, _) in zip(faces, explain_scenes.FONT_FACES):
            self.assertEqual(base64.b64decode(data), (explain_scenes.FONTS_DIR / name).read_bytes())
        for forbidden in ("http:", "https:", 'url("fonts/'):
            self.assertNotIn(forbidden, page)
        own = self.tmp / "fontes próprias @x"
        own.mkdir()
        for _, name, _ in explain_scenes.FONT_FACES:
            (own / name).write_bytes(b"fonte " + name.encode("ascii"))
        faces = page_faces(explain_scenes.script_page(script, spec, timing, None, None, str(own)))
        self.assertEqual([base64.b64decode(data) for _, _, data, _ in faces], [b"fonte " + name.encode("ascii") for _, name, _ in explain_scenes.FONT_FACES])
        with self.assertRaises(OSError):
            explain_scenes.script_page(script, spec, timing, None, None, str(self.tmp / "sem fontes"))

    def test_script_page_follows_the_document_language(self):
        portuguese = explain_render.TEXTS["pt-BR"]
        for lang, mark, other in (("es", ",", "."), ("en", ".", ",")):
            spec = video_spec(lang=lang)
            script = sample_script(spec)
            timing = timing_for(script, 3.2)
            page = explain_scenes.script_page(script, spec, timing, 95.0, None, None)
            self.assertIn(f'<html lang="{lang}">', page)
            texts = explain_render.TEXTS[lang]
            expected = [
                texts["script.title"],
                texts["script.scene"].format(number=1, total=3),
                texts["script.duration"].format(duration=explain_render.format_clock(timing["duration_s"])),
                texts["script.estimate"].format(duration="1:35"),
                texts["script.final_frame"],
                texts["script.open_checks"],
                texts["script.no_audio"],
                texts["page.none_recorded"],
            ]
            for text in expected:
                self.assertIn(html.escape(text), page, (lang, text))
            shown, langs, _ = shown_text(page)
            self.assertEqual(langs, [lang])
            for key, value in portuguese.items():
                if key.startswith("script.") and value != texts[key]:
                    self.assertNotIn(value.split("{")[0].strip(), shown, (lang, key))
            self.assertIn(f">3{mark}2 s<", page)
            self.assertNotIn(f">3{other}2 s<", page)
        self.assertEqual(set(explain_scenes.DECIMAL_MARKS), set(explain_render.LANGS))

    def test_page_cli_validates_and_refuses_other_timing(self):
        spec = video_spec()
        script = sample_script(spec)
        timing = timing_for(script, 3.2)
        spec_file = self.write(SPEC_NAME, spec)
        script_file = self.write("roteiro.json", script)
        timing_file = self.write("timeline.json", timing)
        out = self.tmp / "Google Drive" / "explain-fila.roteiro @x.html"
        argv = ["page", "--script", script_file, "--spec", spec_file, "--out", str(out)]
        code, printed, err = run_cli(argv + ["--timing", timing_file, "--estimate", "150", "--audio-dir", "audio"])
        self.assertEqual(code, 0, err)
        self.assertEqual(printed.strip(), str(out))
        self.assertEqual(out.read_text(encoding="utf-8"), explain_scenes.script_page(script, spec, timing, 150.0, "audio", None))
        other = copy.deepcopy(script)
        other["scenes"][1]["beats"][0]["text"] = "O serviço de reenvio guarda cada mensagem que ainda não saiu."
        refused = self.tmp / "recusada.html"
        argv = ["page", "--script", script_file, "--spec", spec_file, "--out", str(refused)]
        cases = {
            "tempos de outro roteiro": ["--timing", self.write("outros.json", timing_for(other))],
            "tempos sem forma": ["--timing", self.write("sem-forma.json", {"script_sha256": explain_scenes.canonical_sha256(script)})],
            "tempos ausentes": ["--timing", str(self.tmp / "ausente.json")],
            "estimativa não numérica": ["--timing", timing_file, "--estimate", "x"],
            "estimativa negativa": ["--timing", timing_file, "--estimate", "-1"],
            "estimativa infinita": ["--timing", timing_file, "--estimate", "inf"],
            "sem fontes": ["--timing", timing_file, "--fonts-dir", str(self.tmp / "sem fontes")],
            "sem tempos": [],
        }
        for name, options in cases.items():
            code, printed, err = run_cli(argv + options)
            self.assertEqual(code, 1, name)
            self.assertEqual(printed, "", name)
            self.assertTrue(err.startswith("Erro"), (name, err))
            self.assertNotIn("Traceback", err, name)
            self.assertFalse(refused.exists(), name)
        code, _, err = run_cli(argv + ["--timing", self.write("outros.json", timing_for(other))])
        self.assertIn("outro roteiro", err)
        bad_script = self.write("ruim.json", sample_script(spec, target_minutes=9))
        code, _, err = run_cli(["page", "--script", bad_script, "--spec", spec_file, "--out", str(refused), "--timing", timing_file])
        self.assertEqual(code, 1)
        self.assertIn("Erro:", err)
        self.assertIn("target_minutes:", err)
        self.assertFalse(refused.exists())


if __name__ == "__main__":
    unittest.main()
