#!/usr/bin/env python3
"""
explain_scenes.py — Valida o roteiro do vídeo de um documento (mazer-explain) contra o JSON dele e gera as cenas.

Contém o contrato do roteiro e a validação dele, com a regra do ouvido e o orçamento de
palavras, o texto do leitor novo da narração, a diferença entre dois roteiros, as cenas em
HTML que o HyperFrames captura e a linha de comando. Importa explain_render como módulo, para
usar o mesmo contexto de idioma; o explain_render nunca importa este módulo.
"""

import argparse
import base64
import hashlib
import html
import json
import math
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

import explain_render
from explain_render import document_context, format_clock, spec_audience, spec_lang, t

SCENE_KINDS = ("question", "boxes", "cells", "queue", "timeline", "split", "lanes", "before_after", "table", "code", "steps", "points")
ACTIONS = ("show", "add", "tone", "fade", "highlight", "label", "step", "send")
ELEMENT_ACTIONS = ("show", "add", "tone", "fade", "highlight", "label")
ACTIONS_BY_KIND: Dict[str, Tuple[str, ...]] = {
    "question": ("show",),
    "boxes": ELEMENT_ACTIONS + ("send",),
    "cells": ELEMENT_ACTIONS,
    "queue": ELEMENT_ACTIONS,
    "timeline": ELEMENT_ACTIONS,
    "split": ELEMENT_ACTIONS,
    "lanes": ELEMENT_ACTIONS,
    "before_after": ELEMENT_ACTIONS,
    "table": ELEMENT_ACTIONS,
    "code": ("show", "highlight", "fade", "label"),
    "steps": ("show", "step", "highlight", "label"),
    "points": ("show", "add", "highlight"),
}
SCENE_TONES = ("normal", "ok", "warn", "fail", "changed")
SCRIPT_MODES = ("with_page", "video_only")
WORDS_PER_MINUTE = {"technical": 140, "mixed": 125, "other": 125, "non_technical": 110, "expert": 150}
BUDGET_TOLERANCE = 0.2
MIN_MINUTES = 1
MAX_MINUTES = 6
DEFAULT_MINUTES = 3

SCRIPT_ID_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
BEAT_WORD_RANGE = (6, 25)
LABEL_MAX_LENGTH = 40
LABEL_ACTION_MAX_LENGTH = 16
BOX_LABEL_MAX_LENGTH = 20
LABEL_ACTION_MAX_WORDS = 5
QUESTION_MAX_LENGTH = 90
POINT_MAX_LENGTH = 80
SIDE_TEXT_MAX_LENGTH = 20
LANE_NAME_MAX_LENGTH = 24
LANE_EVENT_MAX_LENGTH = 20
TABLE_COLUMN_MAX_LENGTH = 24
TABLE_CELL_MAX_LENGTH = 30
CODE_LINE_MAX_LENGTH = 48
STEPS_ROW_LIMIT = 4
STEPS_COLUMN_LIMIT = 3
STEPS_TEXT_MAX_LENGTH = 18
ALL_TARGET = "all"
ACTION_KEYS = ("do", "target", "tone", "text", "at_word")
TARGET_ROLES = {("boxes", "send"): ("arrow", "seta"), ("steps", "show"): ("bar", "bar"), ("steps", "step"): ("bar", "bar")}

CONTROL_RE = re.compile(r"[\x00-\x1f\x7f\ud800-\udfff]")
EAR_SYMBOLS = "()[]{}<>/\\|_*#@%&=+~^$`"
DOTTED_RE = re.compile(r"[^\W\d_]\.[^\W\d_]")
LETTERS_RE = re.compile(r"[^\W\d_]+")

INDEX = r"(0|[1-9][0-9]*)"
CHAPTER_TEXT_PATH_RE = re.compile(r"chapters\[([^\[\]]*)\]\.(title|plain|body)")
FIGURE_PATH_RE = re.compile(r"chapters\[([^\[\]]*)\]\.figures\[" + INDEX + r"\]")
ANALYSIS_PATH_RE = re.compile(r"analysis\.([a-z_]+)")
POINT_PATH_RE = re.compile(r"points\[" + INDEX + r"\]")
CLOSING_PATH_RE = re.compile(r"closing\.items\[" + INDEX + r"\]")
SOURCE_FORMS = "chapters[<id>].title, .plain, .body, .figures[<n>], analysis.<field>, points[<n>] ou closing.items[<n>]"

SCENE_FIELDS = ("title", "chapter", "kind", "data")
BEAT_FIELDS = ("text", "source", "action", "pause", "inference")
BEAT_DEFAULTS = {"pause": False, "inference": False}
SCRIPT_KEYS = ("schema_version", "lang", "audience", "mode", "source", "target_minutes", "pronunciations", "scenes", "open_checks")
SOURCE_KEYS = ("json", "sha256")
PRONUNCIATION_KEYS = ("word", "respelling")
SCENE_KEYS = ("id",) + SCENE_FIELDS + ("beats",)
BEAT_KEYS = ("id",) + BEAT_FIELDS
DATA_KEYS: Dict[str, Tuple[str, ...]] = {
    "question": ("text",),
    "boxes": ("boxes", "arrows"),
    "cells": ("cells",),
    "queue": ("entry", "exit", "items"),
    "timeline": ("events",),
    "split": ("decision", "outcomes"),
    "lanes": ("lanes", "events"),
    "before_after": ("before", "after"),
    "table": ("columns", "rows"),
    "code": ("file", "lines"),
    "steps": ("figure", "steps", "tables", "rows"),
    "points": ("points",),
}

_fail = explain_render._fail


def canonical_sha256(data: Any) -> str:
    """sha256 do JSON na forma canônica: chaves em ordem, sem espaços e em UTF-8, para que a formatação não mude o hash."""
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def narration_words(text: str) -> List[str]:
    """Palavras da narração: os trechos separados por espaço que têm ao menos uma letra."""
    return [token for token in text.split() if any(char.isalpha() for char in token)]


def _chapters_by_id(spec: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    chapters = spec.get("chapters")
    if not isinstance(chapters, list):
        return {}
    return {chapter["id"]: chapter for chapter in chapters if isinstance(chapter, dict) and isinstance(chapter.get("id"), str)}


def _content_chapter(spec: Dict[str, Any], chapter_id: Any) -> Optional[Dict[str, Any]]:
    """Capítulo do JSON com o id dado, quando existe e não é de consulta."""
    chapter = _chapters_by_id(spec).get(chapter_id) if isinstance(chapter_id, str) else None
    return None if chapter is None or explain_render._is_reference(chapter) else chapter


def _check_id(value: Any, path: str, seen: Set[str], errors: List[str]) -> bool:
    if not isinstance(value, str) or not SCRIPT_ID_RE.fullmatch(value):
        errors.append(f"{path}: deve ser texto no formato ^[a-z0-9][a-z0-9-]{{0,39}}$")
        return False
    if value == ALL_TARGET:
        errors.append(f"{path}: {ALL_TARGET} é reservado para mostrar todos os elementos da cena")
        return False
    if value in seen:
        errors.append(f"{path}: repetido ({value})")
        return False
    seen.add(value)
    return True


def _control_problem(value: str) -> Optional[str]:
    """Por que o texto não vai ao arquivo como está, ou None: caractere de controle, que quebra a linha ou o arquivo, ou
    metade de um par substituto, que não existe em UTF-8."""
    found = CONTROL_RE.search(value)
    if found is None:
        return None
    code = ord(found.group(0))
    if code >= 0xD800:
        return f"tem U+{code:04X}, metade de um par substituto sem a outra, que não é texto em UTF-8"
    return f"tem o caractere de controle U+{code:04X}, como quebra de linha, tabulação ou nulo; o texto fica numa linha só, com espaços"


def _check_keys(obj: Dict[str, Any], allowed: Tuple[str, ...], path: str, errors: List[str]) -> None:
    """Recusa, com o caminho, cada campo do objeto fora da lista fechada dele, como o erro de digitação em pause."""
    for key in obj:
        if key not in allowed:
            errors.append(f"{path + '.' if path else ''}{key}: campo desconhecido; os campos são {', '.join(allowed)}")


def _check_control(value: str, path: str, errors: List[str]) -> None:
    problem = _control_problem(value)
    if problem:
        errors.append(f"{path}: {problem}")


def _check_text(
    obj: Dict[str, Any], key: str, path: str, max_length: int, errors: List[str], optional: bool = False, allow_empty: bool = False
) -> None:
    if key not in obj:
        if not optional:
            errors.append(f"{path}: campo obrigatório ausente")
        return
    value = obj[key]
    if not isinstance(value, str):
        errors.append(f"{path}: deve ser texto")
        return
    if not value.strip() and not allow_empty:
        errors.append(f"{path}: não pode ser vazio")
    elif len(value) > max_length:
        errors.append(f"{path}: deve ter no máximo {max_length} caracteres")
    _check_control(value, path, errors)


def _check_size(count: int, size: Tuple[int, int], noun: str, path: str, errors: List[str]) -> None:
    low, high = size
    if low <= count <= high:
        return
    if low == high:
        expected = f"{low} {noun}"
    elif low == 0:
        expected = f"no máximo {high} {noun}"
    else:
        expected = f"de {low} a {high} {noun}"
    errors.append(f"{path}: deve ter {expected}")


class _SceneCheck:
    """Conferência de uma cena: ids e alvos declarados em data, alvos já mostrados e etapas avançadas."""

    def __init__(self, kind: Optional[str], errors: List[str]) -> None:
        self.kind = kind
        self.errors = errors
        self.ids: Set[str] = set()
        self.targets: Dict[str, str] = {}
        self.shown: Set[str] = set()
        self.step_limit: Optional[int] = None
        self.steps_taken = 0
        self.checks_actions = False

    def declare(self, item: Dict[str, Any], path: str, role: str) -> None:
        if _check_id(item.get("id"), f"{path}.id", self.ids, self.errors):
            self.targets[item["id"]] = role

    def role_ids(self, role: str) -> Set[str]:
        return {target for target, target_role in self.targets.items() if target_role == role}

    def element(
        self,
        data: Dict[str, Any],
        key: str,
        path: str,
        role: str,
        text_key: str = "label",
        max_length: int = LABEL_MAX_LENGTH,
        keys: Optional[Tuple[str, ...]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Elemento único de data, como a decisão do split e os lados do before_after; `keys` é a lista fechada de campos dele."""
        if key not in data:
            self.errors.append(f"{path}: campo obrigatório ausente")
            return None
        value = data[key]
        if not isinstance(value, dict):
            self.errors.append(f"{path}: deve ser um objeto com id e {text_key}")
            return None
        _check_keys(value, keys or ("id", text_key), path, self.errors)
        self.declare(value, path, role)
        _check_text(value, text_key, f"{path}.{text_key}", max_length, self.errors)
        return value

    def elements(
        self,
        data: Dict[str, Any],
        key: str,
        path: str,
        size: Tuple[int, int],
        noun: str,
        role: str,
        text_key: Optional[str] = "label",
        max_length: int = LABEL_MAX_LENGTH,
        optional_text: bool = False,
        allow_empty: bool = False,
        keys: Optional[Tuple[str, ...]] = None,
    ) -> List[Tuple[int, Dict[str, Any]]]:
        """Lista de elementos de data com id e texto; devolve os objetos com o índice de cada um.

        `keys` é a lista fechada de campos de cada elemento; sem ela, os campos são id e `text_key`.
        """
        allowed = keys or (("id", text_key) if text_key is not None else ("id",))
        if key not in data:
            self.errors.append(f"{path}: campo obrigatório ausente")
            return []
        items = data[key]
        if not isinstance(items, list):
            self.errors.append(f"{path}: deve ser uma lista")
            return []
        _check_size(len(items), size, noun, path, self.errors)
        found: List[Tuple[int, Dict[str, Any]]] = []
        for index, item in enumerate(items):
            item_path = f"{path}[{index}]"
            if not isinstance(item, dict):
                self.errors.append(f"{item_path}: deve ser um objeto")
                continue
            _check_keys(item, allowed, item_path, self.errors)
            self.declare(item, item_path, role)
            if text_key is not None:
                _check_text(item, text_key, f"{item_path}.{text_key}", max_length, self.errors, optional=optional_text, allow_empty=allow_empty)
            found.append((index, item))
        return found

    def action(self, action: Dict[str, Any], path: str, words: Optional[int]) -> None:
        """Confere a ação de uma frase contra os alvos da cena e o que as frases anteriores já mostraram."""
        errors = self.errors
        for key in action:
            if key not in ACTION_KEYS:
                errors.append(f"{path}.{key}: campo desconhecido na ação; os campos são {', '.join(ACTION_KEYS)}")
        allowed = ACTIONS_BY_KIND[self.kind]
        do = action.get("do")
        if not isinstance(do, str) or do not in allowed:
            errors.append(f"{path}.do: deve ser um de {', '.join(allowed)} na cena {self.kind}")
            return
        _check_action_fields(action, path, do, words, errors)
        target = action.get("target")
        if target == ALL_TARGET:
            if do == "show":
                self.shown.update(self.targets)
            else:
                errors.append(f"{path}.target: {ALL_TARGET} só vale com show, que mostra todos os elementos de data de uma vez")
            return
        if not isinstance(target, str) or target not in self.targets:
            errors.append(f"{path}.target: deve ser um alvo declarado em data ({', '.join(self.targets) or 'nenhum'})")
            return
        role, role_name = TARGET_ROLES.get((self.kind, do), (None, None))
        if role is not None and self.targets[target] != role:
            errors.append(f"{path}.target: {do} só vale em {role_name} na cena {self.kind}")
            return
        if do in ("show", "add"):
            self.shown.update(self.targets if self.kind == "steps" and target == "bar" else (target,))
        elif target not in self.shown:
            errors.append(f"{path}.target: {do} exige o alvo já mostrado por show ou add ({target})")
        elif do == "step":
            self.steps_taken += 1
            if self.step_limit is not None and self.steps_taken > self.step_limit:
                errors.append(f"{path}.do: mais step do que etapas para avançar; o máximo é {self.step_limit}")


def _check_action_fields(action: Dict[str, Any], path: str, do: str, words: Optional[int], errors: List[str]) -> None:
    if do == "tone":
        if not isinstance(action.get("tone"), str) or action["tone"] not in SCENE_TONES:
            errors.append(f"{path}.tone: deve ser um de {', '.join(SCENE_TONES)}")
    elif "tone" in action:
        errors.append(f"{path}.tone: só vale com do tone")
    if do == "label":
        text = action.get("text")
        if not isinstance(text, str) or not text.strip():
            errors.append(f"{path}.text: obrigatório com do label, como texto não vazio")
        else:
            if len(text) > LABEL_ACTION_MAX_LENGTH or len(text.split()) > LABEL_ACTION_MAX_WORDS:
                errors.append(f"{path}.text: deve ter no máximo {LABEL_ACTION_MAX_LENGTH} caracteres e {LABEL_ACTION_MAX_WORDS} palavras")
            _check_control(text, f"{path}.text", errors)
    elif "text" in action:
        errors.append(f"{path}.text: só vale com do label")
    if "at_word" in action:
        value = action["at_word"]
        if type(value) is not int or value < 0:
            errors.append(f"{path}.at_word: deve ser um inteiro a partir de 0")
        elif words is not None and value >= words:
            errors.append(f"{path}.at_word: deve ser menor que {words}, o número de palavras da frase")


def _question_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    _check_text(data, "text", f"{path}.text", QUESTION_MAX_LENGTH, check.errors)
    check.targets["question"] = "question"


def _boxes_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    found = check.elements(data, "boxes", f"{path}.boxes", (2, 4), "caixas", "box", max_length=BOX_LABEL_MAX_LENGTH)
    order = {box["id"]: index for index, box in found if isinstance(box.get("id"), str)}
    boxes = check.role_ids("box")
    arrows = check.elements(
        data, "arrows", f"{path}.arrows", (0, 6), "setas", "arrow", optional_text=True, keys=("id", "from", "to", "label"),
    ) if "arrows" in data else []
    pairs: Set[Tuple[str, str]] = set()
    for index, arrow in arrows:
        ends = [arrow.get(end) for end in ("from", "to")]
        for end, value in zip(("from", "to"), ends):
            if not isinstance(value, str) or value not in boxes:
                check.errors.append(f"{path}.arrows[{index}].{end}: deve ser o id de uma caixa")
        if all(isinstance(value, str) and value in boxes for value in ends):
            if abs(order[ends[0]] - order[ends[1]]) != 1:
                check.errors.append(f"{path}.arrows[{index}]: deve ligar duas caixas vizinhas na ordem de boxes")
            elif tuple(ends) in pairs:
                check.errors.append(f"{path}.arrows[{index}]: repetida, com a mesma origem e o mesmo destino de outra seta")
            pairs.add((ends[0], ends[1]))


def _cells_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    check.elements(data, "cells", f"{path}.cells", (2, 6), "células", "cell")


def _queue_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    for key in ("entry", "exit"):
        _check_text(data, key, f"{path}.{key}", LABEL_MAX_LENGTH, check.errors)
    check.elements(data, "items", f"{path}.items", (1, 6), "itens", "item")


def _timeline_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    check.elements(data, "events", f"{path}.events", (2, 6), "eventos", "event")


def _split_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    check.element(data, "decision", f"{path}.decision", "decision")
    check.elements(data, "outcomes", f"{path}.outcomes", (2, 3), "saídas", "outcome")


def _lanes_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    check.elements(data, "lanes", f"{path}.lanes", (2, 2), "raias", "lane", max_length=LANE_NAME_MAX_LENGTH)
    lanes = check.role_ids("lane")
    events = check.elements(data, "events", f"{path}.events", (2, 4), "eventos", "event", max_length=LANE_EVENT_MAX_LENGTH, keys=("id", "lane", "label"))
    for index, event in events:
        if not isinstance(event.get("lane"), str) or event["lane"] not in lanes:
            check.errors.append(f"{path}.events[{index}].lane: deve ser o id de uma raia")


def _before_after_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    for key in ("before", "after"):
        side = check.element(data, key, f"{path}.{key}", "side", text_key="title", max_length=SIDE_TEXT_MAX_LENGTH, keys=("id", "title", "items"))
        if side is not None:
            check.elements(side, "items", f"{path}.{key}.items", (1, 3), "itens", "item", max_length=SIDE_TEXT_MAX_LENGTH)


def _table_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    check.elements(data, "columns", f"{path}.columns", (1, 3), "colunas", "column", max_length=TABLE_COLUMN_MAX_LENGTH)
    width = len(data["columns"]) if isinstance(data.get("columns"), list) else None
    for index, row in check.elements(data, "rows", f"{path}.rows", (1, 3), "linhas", "row", text_key=None, keys=("id", "cells")):
        cells_path = f"{path}.rows[{index}].cells"
        cells = row.get("cells")
        if not isinstance(cells, list):
            check.errors.append(f"{cells_path}: deve ser uma lista de textos")
            continue
        if width is not None and len(cells) != width:
            check.errors.append(f"{cells_path}: deve ter {width} células, uma por coluna")
        for k, cell in enumerate(cells):
            if not isinstance(cell, str):
                check.errors.append(f"{cells_path}[{k}]: deve ser texto")
                continue
            if len(cell) > TABLE_CELL_MAX_LENGTH:
                check.errors.append(f"{cells_path}[{k}]: deve ter no máximo {TABLE_CELL_MAX_LENGTH} caracteres")
            _check_control(cell, f"{cells_path}[{k}]", check.errors)


def _code_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    _check_text(data, "file", f"{path}.file", LABEL_MAX_LENGTH, check.errors)
    check.elements(data, "lines", f"{path}.lines", (1, 8), "linhas", "line", text_key="text", max_length=CODE_LINE_MAX_LENGTH, allow_empty=True)


def _points_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    check.elements(data, "points", f"{path}.points", (1, 3), "pontos", "point", text_key="text", max_length=POINT_MAX_LENGTH)


def _walkthrough_at(spec: Dict[str, Any], value: Any) -> Optional[Dict[str, Any]]:
    """Figura walkthrough apontada por chapters[<id>].figures[<n>], em capítulo que não é de consulta."""
    match = FIGURE_PATH_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        return None
    chapter = _content_chapter(spec, match.group(1))
    figures = chapter.get("figures") if chapter is not None else None
    if not isinstance(figures, list) or int(match.group(2)) >= len(figures):
        return None
    figure = figures[int(match.group(2))]
    if isinstance(figure, dict) and figure.get("type") == "walkthrough" and isinstance(figure.get("steps"), list) and figure["steps"]:
        return figure
    return None


def _step_rows(steps: List[Any]) -> Dict[str, Set[str]]:
    """Chaves de linha de cada tabela presentes nas etapas dadas, na forma comparada do percurso."""
    key = explain_render._walkthrough_key
    rows: Dict[str, Set[str]] = {}
    for step in steps:
        tables = step.get("tables") if isinstance(step, dict) else None
        for table in tables if isinstance(tables, list) else []:
            if not isinstance(table, dict) or not isinstance(table.get("name"), str):
                continue
            found = rows.setdefault(key(table["name"]), set())
            table_rows = table.get("rows")
            for row in table_rows if isinstance(table_rows, list) else []:
                if isinstance(row, list) and row and isinstance(row[0], str):
                    found.add(key(row[0]))
    return rows


def _steps_data(data: Dict[str, Any], check: _SceneCheck, spec: Dict[str, Any], path: str) -> None:
    errors = check.errors
    check.targets["bar"] = "bar"
    figure = _walkthrough_at(spec, data.get("figure"))
    if figure is None:
        errors.append(f"{path}.figure: deve apontar para uma figura walkthrough de capítulo que não é de consulta, como chapters[<id>].figures[<n>]")
    steps = data.get("steps")
    available: Optional[Dict[str, Set[str]]] = None
    if not isinstance(steps, list) or len(steps) < 2 or any(type(step) is not int for step in steps) or any(a >= b for a, b in zip(steps, steps[1:])):
        errors.append(f"{path}.steps: deve ter 2 ou mais índices de etapa da figura, inteiros e em ordem crescente")
    else:
        check.step_limit = len(steps) - 1
        if figure is not None:
            total = len(figure["steps"])
            if steps[0] < 0 or steps[-1] >= total:
                errors.append(f"{path}.steps: os índices vão de 0 a {total - 1}, as etapas da figura")
            else:
                available = _step_rows([figure["steps"][step] for step in steps])
    tables = _steps_tables(data, path, available, errors)
    _steps_rows(data, path, tables, available, check)
    if available is not None:
        _steps_fit(data, [figure["steps"][step] for step in steps], tables, path, errors)


def _steps_tables(data: Dict[str, Any], path: str, available: Optional[Dict[str, Set[str]]], errors: List[str]) -> List[str]:
    tables = data.get("tables")
    if not isinstance(tables, list) or not all(isinstance(name, str) and name.strip() for name in tables):
        errors.append(f"{path}.tables: deve ser uma lista de nomes de tabela da figura")
        return []
    _check_size(len(tables), (1, 2), "tabelas", f"{path}.tables", errors)
    key = explain_render._walkthrough_key
    seen: Set[str] = set()
    for index, name in enumerate(tables):
        if key(name) in seen:
            errors.append(f"{path}.tables[{index}]: repetida ({name})")
        elif available is not None and key(name) not in available:
            errors.append(f"{path}.tables[{index}]: tabela ausente das etapas escolhidas da figura ({name})")
        _check_control(name, f"{path}.tables[{index}]", errors)
        seen.add(key(name))
    return tables


def _steps_rows(data: Dict[str, Any], path: str, tables: List[str], available: Optional[Dict[str, Set[str]]], check: _SceneCheck) -> None:
    errors = check.errors
    if "rows" not in data:
        errors.append(f"{path}.rows: campo obrigatório ausente")
        return
    rows = data["rows"]
    if not isinstance(rows, dict):
        errors.append(f"{path}.rows: deve ser um objeto com a lista de chaves de linha de cada tabela")
        return
    key = explain_render._walkthrough_key
    total = 0
    for name, keys in rows.items():
        rows_path = f"{path}.rows.{name}"
        if name not in tables:
            errors.append(f"{rows_path}: tabela fora de tables")
            continue
        if not isinstance(keys, list) or not all(isinstance(row_key, str) and row_key.strip() for row_key in keys):
            errors.append(f"{rows_path}: deve ser uma lista de chaves de linha, o valor da primeira coluna")
            continue
        total += len(keys)
        for index, row_key in enumerate(keys):
            target = f"{name}/{row_key}"
            _check_control(row_key, f"{rows_path}[{index}]", errors)
            if target in check.targets:
                errors.append(f"{rows_path}[{index}]: repetida ({row_key})")
            elif available is not None and key(row_key) not in available.get(key(name), set()):
                errors.append(f"{rows_path}[{index}]: linha ausente da tabela nas etapas escolhidas da figura ({row_key})")
            else:
                check.targets[target] = "row"
    if total > STEPS_ROW_LIMIT:
        errors.append(f"{path}.rows: deve ter no máximo {STEPS_ROW_LIMIT} linhas, somadas as tabelas")


def _steps_fit(data: Dict[str, Any], chosen: List[Dict[str, Any]], tables: List[str], path: str, errors: List[str]) -> None:
    """Confere que cada tabela escolhida cabe na cena em todas as etapas escolhidas: colunas e texto das linhas de data.rows."""
    key = explain_render._walkthrough_key
    rows = data.get("rows") if isinstance(data.get("rows"), dict) else {}
    for index, name in enumerate(tables):
        keys = rows.get(name)
        wanted = {key(row_key) for row_key in keys if isinstance(row_key, str)} if isinstance(keys, list) else set()
        widest, longest, control = 0, "", None
        for step in chosen:
            for table in step.get("tables", []):
                if not isinstance(table, dict) or not isinstance(table.get("name"), str) or key(table["name"]) != key(name):
                    continue
                columns = table.get("columns") if isinstance(table.get("columns"), list) else []
                widest = max(widest, len(columns))
                shown = list(columns) + [value for row in table.get("rows", []) if isinstance(row, list) and row and key(str(row[0])) in wanted for value in row]
                longest = max([longest] + [value for value in shown if isinstance(value, str)], key=len)
                for value in shown:
                    if control is None and isinstance(value, str):
                        control = _control_problem(value)
        if control:
            errors.append(f"{path}.tables[{index}]: o cabeçalho ou uma linha escolhida, numa das etapas escolhidas da figura, {control}; use outro tipo de cena")
        if widest > STEPS_COLUMN_LIMIT:
            errors.append(f"{path}.tables[{index}]: a tabela tem {widest} colunas numa das etapas escolhidas; a cena mostra no máximo {STEPS_COLUMN_LIMIT}")
        if len(longest) > STEPS_TEXT_MAX_LENGTH:
            errors.append(
                f"{path}.tables[{index}]: o cabeçalho ou uma linha escolhida tem texto com mais de {STEPS_TEXT_MAX_LENGTH} caracteres "
                f"numa das etapas escolhidas ({longest})"
            )


DATA_CHECKS: Dict[str, Callable[[Dict[str, Any], _SceneCheck, Dict[str, Any], str], None]] = {
    "question": _question_data,
    "boxes": _boxes_data,
    "cells": _cells_data,
    "queue": _queue_data,
    "timeline": _timeline_data,
    "split": _split_data,
    "lanes": _lanes_data,
    "before_after": _before_after_data,
    "table": _table_data,
    "code": _code_data,
    "steps": _steps_data,
    "points": _points_data,
}


def _filled(value: Any) -> Optional[str]:
    if (isinstance(value, str) and value.strip()) or (isinstance(value, (list, dict)) and value):
        return None
    return "campo ausente ou vazio no JSON"


def _listed(items: Any, index: str) -> Optional[str]:
    if not isinstance(items, list) or int(index) >= len(items):
        return "índice fora da lista do JSON"
    return _filled(items[int(index)])


def _source_problem(value: Any, spec: Dict[str, Any]) -> Optional[str]:
    """Motivo da recusa de um caminho de source; None quando o caminho existe no JSON, fora de capítulo de consulta."""
    if not isinstance(value, str):
        return "deve ser texto"
    chapters = _chapters_by_id(spec)
    for pattern in (CHAPTER_TEXT_PATH_RE, FIGURE_PATH_RE):
        match = pattern.fullmatch(value)
        if match:
            chapter = chapters.get(match.group(1))
            if chapter is None:
                return f"capítulo inexistente no JSON ({match.group(1)})"
            if explain_render._is_reference(chapter):
                return "capítulo de consulta fica fora do vídeo"
            if pattern is FIGURE_PATH_RE:
                return _listed(chapter.get("figures"), match.group(2))
            return _filled(chapter.get(match.group(2)))
    match = ANALYSIS_PATH_RE.fullmatch(value)
    if match:
        analysis = spec.get("analysis")
        return _filled(analysis.get(match.group(1)) if isinstance(analysis, dict) else None)
    match = POINT_PATH_RE.fullmatch(value)
    if match:
        problem = _listed(spec.get("points"), match.group(1))
        point = spec["points"][int(match.group(1))] if problem is None else None
        chapter = chapters.get(point["chapter"]) if isinstance(point, dict) and isinstance(point.get("chapter"), str) else None
        if chapter is not None and explain_render._is_reference(chapter):
            return "ponto de capítulo de consulta fica fora do vídeo"
        return problem
    match = CLOSING_PATH_RE.fullmatch(value)
    if match:
        closing = spec.get("closing")
        return _listed(closing.get("items") if isinstance(closing, dict) else None, match.group(1))
    return f"caminho fora das formas aceitas: {SOURCE_FORMS}"


def _needs_respelling(word: str) -> bool:
    """Diz se a palavra tem duas maiúsculas seguidas ou minúscula seguida de maiúscula, como sigla e identificador."""
    return any(current.isupper() and (previous.isupper() or previous.islower()) for previous, current in zip(word, word[1:]))


def _ear_problems(text: str, pronounced: Set[str]) -> List[str]:
    """O que a regra do ouvido recusa na frase, com a sigla e o identificador aceitos quando têm entrada em pronunciations."""
    problems: List[str] = []
    if any(char.isdigit() for char in text):
        problems.append("tem dígito; escreva o número como se diz")
    symbols = list(dict.fromkeys(char for char in text if char in EAR_SYMBOLS))
    if symbols:
        problems.append("tem símbolo que a voz não lê: " + " ".join(symbols))
    if DOTTED_RE.search(text):
        problems.append("tem ponto entre letras, como em endereço ou nome de arquivo; escreva como se fala")
    unknown = [word for word in dict.fromkeys(LETTERS_RE.findall(text)) if _needs_respelling(word) and word.casefold() not in pronounced]
    if unknown:
        problems.append("tem sigla ou identificador; escreva como se fala ou registre a palavra em pronunciations: " + ", ".join(unknown))
    return problems


def _check_beat_text(beat: Dict[str, Any], path: str, pronounced: Set[str], errors: List[str]) -> Optional[int]:
    """Confere o texto da frase e devolve o número de palavras dele, ou None quando não há texto."""
    explain_render._require_text(beat, "text", f"{path}.text", errors)
    text = beat.get("text")
    if not isinstance(text, str) or not text.strip():
        return None
    count = len(narration_words(text))
    low, high = BEAT_WORD_RANGE
    if not low <= count <= high:
        errors.append(f"{path}.text: deve ter de {low} a {high} palavras; tem {count}")
    errors.extend(f"{path}.text: {problem}" for problem in _ear_problems(text, pronounced))
    _check_control(text, f"{path}.text", errors)
    return count


def _check_sources(beat: Dict[str, Any], path: str, spec: Dict[str, Any], errors: List[str]) -> None:
    sources = beat.get("source")
    if not isinstance(sources, list) or not sources:
        errors.append(f"{path}.source: deve ser uma lista não vazia de caminhos do JSON")
        return
    for index, value in enumerate(sources):
        problem = _source_problem(value, spec)
        if problem:
            errors.append(f"{path}.source[{index}]: {problem}")


def _check_beats(scene: Dict[str, Any], path: str, check: _SceneCheck, spec: Dict[str, Any], pronounced: Set[str], errors: List[str]) -> None:
    beats = scene.get("beats")
    if not isinstance(beats, list) or not beats:
        errors.append(f"{path}.beats: deve ser uma lista não vazia")
        return
    for index, beat in enumerate(beats):
        beat_path = f"{path}.beats[{index}]"
        if not isinstance(beat, dict):
            errors.append(f"{beat_path}: deve ser um objeto")
            continue
        _check_keys(beat, BEAT_KEYS, beat_path, errors)
        _check_id(beat.get("id"), f"{beat_path}.id", check.ids, errors)
        words = _check_beat_text(beat, beat_path, pronounced, errors)
        _check_sources(beat, beat_path, spec, errors)
        for flag in ("pause", "inference"):
            if flag in beat and not isinstance(beat[flag], bool):
                errors.append(f"{beat_path}.{flag}: deve ser booleano")
        if "action" not in beat:
            errors.append(f"{beat_path}.action: campo obrigatório ausente")
        elif not isinstance(beat["action"], dict):
            errors.append(f"{beat_path}.action: deve ser um objeto com uma só ação")
        elif check.checks_actions:
            check.action(beat["action"], f"{beat_path}.action", words)
    last = beats[-1]
    if check.kind == "question" and isinstance(last, dict) and isinstance(last.get("text"), str) and last["text"].strip():
        if not last["text"].rstrip().endswith("?"):
            errors.append(f"{path}.beats[{len(beats) - 1}].text: a última frase da abertura deve terminar em ?")


def _check_place(kind: str, index: int, total: int, mode: Any, audience: str, code_scenes: int, path: str, errors: List[str]) -> None:
    """Confere a posição da cena no roteiro e o tipo dela diante do modo e do público."""
    if index == 0 and kind != "question":
        errors.append(f"{path}.kind: a primeira cena deve ser question")
    elif index > 0 and kind == "question":
        errors.append(f"{path}.kind: question só vale na primeira cena")
    if kind == "points":
        if mode != "video_only":
            errors.append(f"{path}.kind: points só vale em video_only; em with_page a página já traz os pontos")
        elif index != total - 1:
            errors.append(f"{path}.kind: points só vale na última cena")
    if kind == "code":
        if audience == "non_technical":
            errors.append(f"{path}.kind: code não vale no público non_technical")
        elif audience in ("mixed", "other") and code_scenes > 1:
            errors.append(f"{path}.kind: no máximo uma cena code no público {audience}")


def _check_chapter(scene: Dict[str, Any], kind: str, path: str, spec: Dict[str, Any], errors: List[str]) -> None:
    chapter = scene.get("chapter")
    if kind in ("question", "points"):
        if chapter != "":
            errors.append(f'{path}.chapter: deve ser "" em question e points')
    elif _content_chapter(spec, chapter) is None:
        errors.append(f"{path}.chapter: deve ser o id de um capítulo do JSON que não é de consulta")


def _check_scenes(script: Dict[str, Any], spec: Dict[str, Any], pronounced: Set[str], errors: List[str]) -> None:
    scenes = script.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append("scenes: deve ser uma lista não vazia")
        return
    mode = script.get("mode")
    audience = spec_audience(spec)
    scene_ids: Set[str] = set()
    code_scenes = 0
    for index, scene in enumerate(scenes):
        path = f"scenes[{index}]"
        if not isinstance(scene, dict):
            errors.append(f"{path}: deve ser um objeto")
            continue
        _check_keys(scene, SCENE_KEYS, path, errors)
        _check_id(scene.get("id"), f"{path}.id", scene_ids, errors)
        _check_text(scene, "title", f"{path}.title", LABEL_MAX_LENGTH, errors)
        kind = scene.get("kind")
        if not isinstance(kind, str) or kind not in SCENE_KINDS:
            errors.append(f"{path}.kind: deve ser um de {', '.join(SCENE_KINDS)}")
            kind = None
        else:
            if kind == "code":
                code_scenes += 1
            _check_place(kind, index, len(scenes), mode, audience, code_scenes, path, errors)
            _check_chapter(scene, kind, path, spec, errors)
        check = _SceneCheck(kind, errors)
        if kind is not None:
            data = scene.get("data")
            if isinstance(data, dict):
                _check_keys(data, DATA_KEYS[kind], f"{path}.data", errors)
                DATA_CHECKS[kind](data, check, spec, f"{path}.data")
                check.checks_actions = True
            else:
                errors.append(f"{path}.data: deve ser um objeto")
        _check_beats(scene, path, check, spec, pronounced, errors)
    last = scenes[-1]
    if mode == "video_only" and not (isinstance(last, dict) and last.get("kind") == "points"):
        errors.append("scenes: em video_only, a última cena deve ser points, com os pontos que mudam a decisão")


def _check_source(script: Dict[str, Any], spec: Dict[str, Any], spec_name: str, errors: List[str]) -> None:
    source = script.get("source")
    if not isinstance(source, dict):
        errors.append("source: deve ser um objeto com json e sha256")
        return
    _check_keys(source, SOURCE_KEYS, "source", errors)
    if source.get("json") != spec_name:
        errors.append(f"source.json: deve ser {spec_name}, o nome do arquivo do JSON")
    if source.get("sha256") != canonical_sha256(spec):
        errors.append("source.sha256: não é o hash do JSON; o roteiro foi escrito sobre outro conteúdo")


def _check_pronunciations(script: Dict[str, Any], errors: List[str]) -> Set[str]:
    """Confere a lista de pronúncias e devolve as palavras dela, sem diferença de maiúsculas."""
    if "pronunciations" not in script:
        errors.append("pronunciations: campo obrigatório ausente")
        return set()
    items = script["pronunciations"]
    if not isinstance(items, list):
        errors.append("pronunciations: deve ser uma lista")
        return set()
    words: Set[str] = set()
    for index, item in enumerate(items):
        path = f"pronunciations[{index}]"
        if not isinstance(item, dict):
            errors.append(f"{path}: deve ser um objeto")
            continue
        _check_keys(item, PRONUNCIATION_KEYS, path, errors)
        explain_render._require_text(item, "word", f"{path}.word", errors)
        explain_render._require_text(item, "respelling", f"{path}.respelling", errors)
        word = item.get("word")
        if isinstance(word, str) and word.strip():
            folded = word.strip().casefold()
            if folded in words:
                errors.append(f"{path}.word: repetida, sem diferença de maiúsculas ({word})")
            words.add(folded)
    return words


def validate_script(script: Any, spec: Dict[str, Any], spec_name: str) -> List[str]:
    """Devolve mensagens "caminho: problema" do roteiro conferido contra o JSON do documento; lista vazia quando válido.

    `spec_name` é o nome do arquivo do JSON. O JSON é usado como veio, sem passar de novo pela validação dele.
    """
    if not isinstance(spec, dict):
        return ["spec: deve ser um objeto JSON"]
    if not isinstance(script, dict):
        return ["roteiro: deve ser um objeto JSON"]
    with document_context(spec):
        return _validate_script(script, spec, spec_name)


def _validate_script(script: Dict[str, Any], spec: Dict[str, Any], spec_name: str) -> List[str]:
    errors: List[str] = []
    _check_keys(script, SCRIPT_KEYS, "", errors)
    if type(script.get("schema_version")) is not int or script["schema_version"] != 1:
        errors.append("schema_version: deve ser o inteiro 1")
    for key, expected, meaning in (("lang", spec_lang(spec), "o idioma"), ("audience", spec_audience(spec), "o público")):
        if script.get(key) != expected:
            errors.append(f"{key}: deve ser {expected}, {meaning} do JSON")
    if not isinstance(script.get("mode"), str) or script["mode"] not in SCRIPT_MODES:
        errors.append(f"mode: deve ser um de {', '.join(SCRIPT_MODES)}")
    _check_source(script, spec, spec_name, errors)
    minutes = script.get("target_minutes")
    if type(minutes) is not int or not MIN_MINUTES <= minutes <= MAX_MINUTES:
        errors.append(f"target_minutes: deve ser um inteiro de {MIN_MINUTES} a {MAX_MINUTES}")
    pronounced = _check_pronunciations(script, errors)
    _check_scenes(script, spec, pronounced, errors)
    explain_render._text_list(script, "open_checks", "open_checks", errors, non_empty_items=True)
    return errors


def script_budget(script: Dict[str, Any]) -> Dict[str, float]:
    """Palavras da narração, limite do orçamento e quanto o roteiro passa dele, em fração do limite, com 3 casas."""
    words = sum(len(narration_words(beat["text"])) for scene in script["scenes"] for beat in scene["beats"])
    limit = script["target_minutes"] * WORDS_PER_MINUTE[script["audience"]]
    return {"words": words, "limit": limit, "over": round(max(0.0, words / limit - 1), 3)}


def narration_text(script: Dict[str, Any]) -> str:
    """Texto do leitor novo da narração: por cena, o cabeçalho no idioma do roteiro, que é o do documento, e uma frase por linha."""
    scenes = script["scenes"]
    blocks: List[str] = []
    with document_context(script):
        for number, scene in enumerate(scenes, 1):
            heading = f"## {t('script.scene', number=number, total=len(scenes))}: {scene['title']}"
            blocks.append("\n".join([heading] + [beat["text"] for beat in scene["beats"]]))
    return "\n\n".join(blocks) + "\n"


def _beat_value(beat: Dict[str, Any], field: str) -> Any:
    return beat.get(field, BEAT_DEFAULTS.get(field))


def script_delta(before: Dict[str, Any], after: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Diferença entre dois roteiros, por cena e por frase; cenas e frases são casadas pelo id.

    Cada item traz scene, beat, text e fields. A frase nova vem com fields ["new"], a alterada com os campos que mudaram,
    e a removida com ["removed"] e o texto de antes. A cena nova, removida ou com título, capítulo, tipo ou data alterado
    gera, antes das frases dela, um item com beat None e text "".

    A ordem é a do roteiro novo, com as frases removidas depois das frases da cena; as cenas removidas vêm no fim, na
    ordem do roteiro de antes.
    """
    old_scenes = {scene["id"]: scene for scene in before["scenes"]}
    new_ids = {scene["id"] for scene in after["scenes"]}
    delta: List[Dict[str, Any]] = []
    for scene in after["scenes"]:
        old = old_scenes.get(scene["id"])
        changed = ["new"] if old is None else [field for field in SCENE_FIELDS if old.get(field) != scene.get(field)]
        if changed:
            delta.append({"scene": scene["id"], "beat": None, "text": "", "fields": changed})
        old_beats = {beat["id"]: beat for beat in old["beats"]} if old is not None else {}
        for beat in scene["beats"]:
            previous = old_beats.get(beat["id"])
            if previous is None:
                fields = ["new"]
            else:
                fields = [field for field in BEAT_FIELDS if _beat_value(previous, field) != _beat_value(beat, field)]
            if fields:
                delta.append({"scene": scene["id"], "beat": beat["id"], "text": beat["text"], "fields": fields})
        kept = {beat["id"] for beat in scene["beats"]}
        delta += _removed_beats(scene["id"], [beat for beat in old_beats.values() if beat["id"] not in kept])
    for scene in before["scenes"]:
        if scene["id"] not in new_ids:
            delta.append({"scene": scene["id"], "beat": None, "text": "", "fields": ["removed"]})
            delta += _removed_beats(scene["id"], scene["beats"])
    return delta


def _removed_beats(scene_id: str, beats: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [{"scene": scene_id, "beat": beat["id"], "text": beat["text"], "fields": ["removed"]} for beat in beats]


SCENE_TOKENS: Dict[str, str] = {
    "bg": "#0d1117",
    "fg": "#e6edf3",
    "muted": "#9da7b3",
    "border": "#30363d",
    "surface": "#161b22",
    "accent": "#6cb0ff",
    "ok": "#56d364",
    "bad": "#ff7b72",
    "attn-border": "#d29922",
    "warn-bg": "#3a2d00",
    "warn-fg": "#f2d675",
}
FRAME_WIDTH, FRAME_HEIGHT = 1920, 1080
CONTENT_WIDTH, CONTENT_HEIGHT = 1600, 720
FONTS_DIR = Path(__file__).resolve().parent.parent / "video" / "fonts"
FONT_FACES = (("LessonSans", "Inter-Regular.otf", 400), ("LessonSans", "Inter-SemiBold.otf", 600), ("LessonMono", "DejaVuSansMono.ttf", 400))
ACTION_SECONDS = {"show": 0.6, "add": 0.6, "tone": 0.4, "fade": 0.5, "highlight": 0.4, "label": 0.4, "send": 0.8, "step": 0.5}
SCENE_FADE_S = 0.5
INFERENCE_FADE_S = 0.3
HIDDEN_SHIFT, LABEL_SHIFT, RESTING_SHIFT = "0px 24px", "0px 12px", "0px 0px"
FADED_OPACITY = "0.3"
HIGHLIGHT_SCALE = "1.04"
TONE_TINT = 0.18


def _mix(color: str, base: str, amount: float) -> str:
    """Cor `amount` de `color` sobre `base`, em hexadecimal, para o fundo dos tons que a página não tem no tema escuro."""
    pairs = [(int(color[i:i + 2], 16), int(base[i:i + 2], 16)) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(top * amount + bottom * (1 - amount)):02x}" for top, bottom in pairs)


TONE_FACES: Dict[str, Tuple[str, str, str]] = {
    "normal": (SCENE_TOKENS["border"], SCENE_TOKENS["surface"], SCENE_TOKENS["fg"]),
    "ok": (SCENE_TOKENS["ok"], _mix(SCENE_TOKENS["ok"], SCENE_TOKENS["surface"], TONE_TINT), SCENE_TOKENS["fg"]),
    "warn": (SCENE_TOKENS["attn-border"], SCENE_TOKENS["warn-bg"], SCENE_TOKENS["fg"]),
    "fail": (SCENE_TOKENS["bad"], _mix(SCENE_TOKENS["bad"], SCENE_TOKENS["surface"], TONE_TINT), SCENE_TOKENS["fg"]),
    "changed": (SCENE_TOKENS["attn-border"], SCENE_TOKENS["warn-bg"], SCENE_TOKENS["warn-fg"]),
}
WIRE_COLORS = {
    "normal": SCENE_TOKENS["muted"], "ok": SCENE_TOKENS["ok"], "warn": SCENE_TOKENS["attn-border"],
    "fail": SCENE_TOKENS["bad"], "changed": SCENE_TOKENS["warn-fg"],
}
NODE_KINDS = {"question": "text", "arrow": "wire", "lane": "band", "line": "line", "bar": "line"}

SCENE_RULES: Tuple[Tuple[str, str], ...] = (
    (".stage", 'position:relative;width:1920px;height:1080px;overflow:hidden;background:var(--bg);color:var(--fg);'
               'font-family:"LessonSans",sans-serif;font-size:40px;font-weight:400;line-height:1.2;'),
    (".stage *", "box-sizing:border-box;"),
    (".title", "position:absolute;left:160px;top:64px;width:1280px;font-size:48px;font-weight:600;"),
    (".inference", "position:absolute;right:160px;top:64px;font-size:32px;font-weight:600;color:var(--warn-fg);"
                   "background:var(--warn-bg);border:3px solid var(--attn-border);border-radius:12px;padding:6px 18px;"),
    (".content", "position:absolute;left:160px;top:180px;width:1600px;height:720px;"),
    (".center", "position:absolute;left:0;top:0;width:100%;height:100%;display:flex;align-items:safe center;justify-content:safe center;"),
    (".q", "max-width:1400px;font-size:64px;font-weight:600;line-height:1.25;text-align:center;"),
    (".box", "position:relative;border:3px solid var(--border);border-radius:16px;background:var(--surface);color:var(--fg);"
             "outline:4px solid transparent;outline-offset:6px;"),
    (".box.band", "background:var(--bg);display:flex;align-items:flex-start;padding:28px 28px 16px;"),
    (".band > .mark", "right:auto;left:20px;"),
    (".ln", "position:relative;border-radius:10px;outline:4px solid transparent;outline-offset:4px;"),
    (".abs", "position:absolute;"),
    (".tile", "display:flex;align-items:center;justify-content:center;text-align:center;padding:26px 24px 16px;overflow-wrap:anywhere;"),
    (".rowbox", "display:flex;align-items:center;gap:24px;padding:26px 24px 12px;overflow-wrap:anywhere;"),
    (".lbls", "display:grid;justify-items:center;"),
    (".lbls > *", "grid-area:1/1;"),
    (".lbls.below", "position:absolute;left:50%;top:calc(100% + 16px);transform:translateX(-50%);width:max-content;max-width:720px;"),
    (".lbls.above", "position:absolute;left:50%;bottom:calc(100% + 30px);transform:translateX(-50%);width:max-content;max-width:720px;"),
    (".lbls.side", "flex:none;margin-left:auto;justify-items:end;"),
    (".lbls.col", "justify-items:start;padding-left:24px;"),
    (".lbls.under", "justify-items:start;"),
    (".lbls.at", "position:absolute;width:max-content;"),
    (".lbls.at.down", "transform:translate(-50%,0);align-items:start;"),
    (".lbls.at.up", "transform:translate(-50%,-100%);align-items:end;"),
    (".lbls.at.right", "transform:translate(0,-50%);justify-items:start;"),
    (".lbls.at.left", "transform:translate(-100%,-50%);justify-items:end;"),
    (".lbl", "font-size:40px;font-weight:600;line-height:1.2;color:var(--fg);background:var(--bg);border:3px solid var(--accent);"
             "border-radius:12px;padding:8px 20px;text-align:center;overflow-wrap:anywhere;"),
    (".mark", "position:absolute;top:-24px;right:20px;font-size:32px;font-weight:600;line-height:1.2;color:var(--warn-fg);"
              "background:var(--warn-bg);border:3px solid var(--attn-border);border-radius:10px;padding:2px 12px;white-space:nowrap;"),
    (".wires", "position:absolute;left:0;top:0;overflow:visible;"),
    (".wire", "color:var(--muted);transform-box:fill-box;transform-origin:center;"),
    (".wire path", "fill:none;stroke:currentColor;stroke-width:4px;stroke-linecap:round;"),
    (".wire polygon", "fill:currentColor;"),
    (".anchor", "position:absolute;width:0;height:0;"),
    (".wlabel", "font-size:32px;color:var(--muted);background:var(--bg);border-radius:8px;padding:2px 10px;text-align:center;"
                "overflow-wrap:anywhere;"),
    (".dot", "position:absolute;width:28px;height:28px;border-radius:50%;background:var(--accent);"),
    (".cells", "display:flex;flex-wrap:wrap;justify-content:center;gap:166px 32px;padding:24px 0 134px;"),
    (".cell-box", "min-height:180px;"),
    (".queue", "display:flex;flex-direction:column;gap:28px;width:1600px;padding-bottom:134px;"),
    (".qends", "display:flex;align-items:center;gap:24px;"),
    (".qend", "max-width:600px;font-weight:600;color:var(--muted);"),
    (".qflow", "flex:1;position:relative;height:4px;background:var(--border);"),
    (".qflow::after", 'content:"";position:absolute;right:-4px;top:-12px;border-left:24px solid var(--border);'
                      "border-top:14px solid transparent;border-bottom:14px solid transparent;"),
    (".pipe", "display:flex;justify-content:center;align-items:center;gap:24px;min-height:228px;padding:24px;"
              "border:3px dashed var(--border);border-radius:20px;"),
    (".qitem", "min-height:160px;"),
    (".axis", "position:absolute;left:0;top:358px;width:100%;height:4px;background:var(--border);"),
    (".tdot", "position:absolute;top:346px;width:28px;height:28px;border-radius:50%;background:var(--accent);"),
    (".stem", "position:absolute;width:4px;height:42px;background:var(--border);"),
    (".stem.up", "top:304px;"),
    (".stem.down", "top:374px;"),
    (".lhead", "display:flex;flex-direction:column;align-items:flex-start;gap:12px;width:300px;overflow-wrap:anywhere;"),
    (".lname", "font-weight:600;"),
    (".ba", "position:absolute;left:0;top:0;width:100%;height:100%;display:grid;grid-template-columns:1fr 4px 1fr;"
            "column-gap:56px;align-items:start;align-content:safe center;"),
    (".bcol", "display:flex;flex-direction:column;gap:28px;padding-top:24px;"),
    (".side", "font-weight:600;"),
    (".divider", "align-self:stretch;background:var(--border);"),
    (".tbl", "display:grid;column-gap:12px;row-gap:24px;max-width:1600px;padding-top:100px;"),
    (".trow", "display:grid;grid-column:1/-1;grid-template-columns:subgrid;align-items:center;"),
    (".th", "padding:26px 20px 10px;font-size:32px;font-weight:600;"),
    (".box.trow", "padding-top:16px;"),
    (".td", "padding:10px 20px;font-size:32px;"),
    (".trow > .mark", "top:-22px;"),
    (".code", "max-width:1600px;padding:28px 36px;border:3px solid var(--border);border-radius:16px;background:var(--surface);"),
    (".file", 'margin-bottom:18px;font-family:"LessonMono",monospace;font-size:32px;color:var(--muted);'),
    (".lines", "display:grid;row-gap:4px;"),
    (".cline", "display:grid;grid-column:1/-1;grid-template-columns:subgrid;align-items:center;padding:2px 12px;"),
    (".src", 'font-family:"LessonMono",monospace;font-size:36px;line-height:1.45;white-space:pre;'),
    (".steps", "display:flex;flex-direction:column;align-items:center;gap:36px;max-width:1600px;"),
    (".bar", "display:flex;align-items:center;gap:24px;padding:8px 16px;"),
    (".stack", "display:grid;"),
    (".stack > *", "grid-area:1/1;"),
    (".bstate", "display:flex;align-items:center;gap:24px;"),
    (".count", "font-size:32px;font-weight:600;color:var(--muted);"),
    (".segs", "display:flex;gap:10px;"),
    (".seg", "display:block;width:56px;height:12px;border-radius:6px;background:var(--border);"),
    (".seg.done", "background:var(--muted);"),
    (".seg.now", "background:var(--accent);"),
    (".wtables", "display:flex;flex-direction:column;align-items:flex-start;gap:24px;"),
    (".wt", "display:flex;flex-direction:column;gap:12px;min-width:0;"),
    (".wname", "font-size:32px;font-weight:600;color:var(--muted);"),
    (".wgrid", "display:grid;row-gap:6px;"),
    (".wrow", "display:grid;grid-column:1/-1;grid-template-columns:subgrid;align-items:center;"),
    (".hcell", "padding:10px 20px;font-size:32px;font-weight:600;color:var(--muted);border-bottom:3px solid var(--border);"),
    (".cell", "padding:10px 20px;font-size:32px;"),
    (".chg", "border-radius:8px;background:var(--warn-bg);color:var(--warn-fg);font-weight:600;"),
    (".legend", "padding:2px 12px;border-radius:8px;background:var(--warn-bg);color:var(--warn-fg);font-size:32px;font-weight:600;"),
    (".points", "display:flex;flex-direction:column;gap:28px;width:1400px;"),
    (".phead", "font-weight:600;color:var(--muted);"),
)

# Uma animação por ação, criada em ordem de tempo e pausada; o HyperFrames posiciona cada uma no tempo da composição.
# Usa fill "forwards", e não "both": com "both", a ação seguinte no mesmo nó aplicaria o quadro inicial dela antes de
# começar e apagaria a anterior, porque a animação criada depois prevalece. O estado inicial vem do estilo do nó.
SCENE_SCRIPT = """(function () {
  var root = document.getElementById("__ROOT__");
  var plan = __PLAN__;
  for (var i = 0; i < plan.length; i += 1) {
    var nodes = root.querySelectorAll(plan[i][0]);
    for (var k = 0; k < nodes.length; k += 1) {
      nodes[k].animate(plan[i][1], {duration: plan[i][3], delay: plan[i][2], fill: "forwards", easing: plan[i][4]}).pause();
    }
  }
})();"""


def _font_face_css() -> str:
    return "".join(
        f'@font-face{{font-family:"{family}";src:url("fonts/{name}");font-weight:{weight};font-style:normal;}}'
        for family, name, weight in FONT_FACES
    )


def scene_css(root: str) -> str:
    """CSS das cenas sob o seletor `root`, com os tokens do tema escuro como variáveis; não traz @font-face."""
    tokens = ";".join(f"--{name}:{value}" for name, value in SCENE_TOKENS.items())
    rules = [f"{root}{{{tokens};}}"]
    for selector, body in SCENE_RULES:
        rules.append(",".join(f"{root} {part.strip()}" for part in selector.split(",")) + "{" + body + "}")
    return "\n".join(rules)


TEXT_ENTITIES = str.maketrans({"/": "&#47;", ":": "&#58;", "@": "&#64;", "\\": "&#92;", "(": "&#40;", ")": "&#41;"})


def _text(value: str) -> str:
    """Escape de HTML do texto do roteiro, com /, :, @, \\ e os parênteses em entidade, para que nenhum endereço, //,
    @import, barra invertida ou url( saia no arquivo, que a conferência da composição recusaria."""
    return html.escape(value).translate(TEXT_ENTITIES)


def _px(value: float) -> str:
    return f"{round(value, 1) + 0.0:g}px"


def _num(value: float) -> str:
    return f"{round(value, 1) + 0.0:g}"


def _seconds(value: float) -> str:
    return f"{float(value):.4f}".rstrip("0").rstrip(".")


def _css_props(props: Dict[str, str]) -> str:
    return ";".join(re.sub(r"[A-Z]", lambda m: "-" + m.group(0).lower(), name) + ":" + value for name, value in props.items())


def _changed(props: Dict[str, str], base: Dict[str, str]) -> Dict[str, str]:
    return {name: value for name, value in props.items() if base.get(name) != value}


@dataclass
class _Look:
    """Estado visível de um alvo: mostrado, esmaecido, tom, destaque e o rótulo atual."""

    shown: bool = False
    faded: bool = False
    tone: str = "normal"
    focus: bool = False
    label: Optional[str] = None


def _presence(look: _Look) -> Dict[str, str]:
    if not look.shown:
        return {"opacity": "0", "translate": HIDDEN_SHIFT}
    return {"opacity": FADED_OPACITY if look.faded else "1", "translate": RESTING_SHIFT}


def _face(look: _Look, kind: str) -> Dict[str, str]:
    """Propriedades de tom e destaque do nó, pelo tipo dele: caixa, faixa, seta, linha ou texto."""
    accent = SCENE_TOKENS["accent"]
    if kind == "text":
        return {}
    if kind == "wire":
        return {"color": accent if look.focus else WIRE_COLORS[look.tone]}
    outline = {"outlineColor": accent if look.focus else "transparent"}
    if kind == "line":
        return outline
    border, background, text = TONE_FACES[look.tone]
    if kind == "band" and look.tone == "normal":
        background = SCENE_TOKENS["bg"]
    return {"borderColor": border, "backgroundColor": background, "color": text, **outline}


VISIBLE = _presence(_Look(shown=True))
HIDDEN_LABEL = {"opacity": "0", "translate": LABEL_SHIFT}

Point = Tuple[float, float]
Rect = Tuple[float, float, float, float]
BOX_HEIGHT, BOX_MAX_WIDTH, BOX_MIN_GAP, BOX_TOP = 240, 420, 140, 170
BOX_WIRE_INSET = 70
WIRE_GAP = 14
HEAD_LENGTH, HEAD_HALF = 26, 13
LABEL_TIER = 134
MARK_CLEARANCE = 36


class _Wire(NamedTuple):
    points: List[Point]
    path: str
    head: List[Point]
    middle: Point
    forward: bool


def _box_rects(count: int) -> List[Rect]:
    """Caixas numa fileira, cada uma no centro da sua fatia da largura."""
    pitch = CONTENT_WIDTH / count
    width = min(BOX_MAX_WIDTH, pitch - BOX_MIN_GAP)
    return [(pitch * (index + 0.5) - width / 2, BOX_TOP, width, BOX_HEIGHT) for index in range(count)]


def _head(tip: Point, ux: float, uy: float) -> Tuple[Point, List[Point]]:
    base = (tip[0] - ux * HEAD_LENGTH, tip[1] - uy * HEAD_LENGTH)
    return base, [tip, (base[0] - uy * HEAD_HALF, base[1] + ux * HEAD_HALF), (base[0] + uy * HEAD_HALF, base[1] - ux * HEAD_HALF)]


def _boxes_geometry(data: Dict[str, Any]) -> Tuple[Dict[str, Rect], Dict[str, _Wire]]:
    """Retângulo de cada caixa e seta entre caixas vizinhas: a que segue a ordem de boxes passa no alto, a de volta, embaixo."""
    ids = [box["id"] for box in data["boxes"]]
    rects = dict(zip(ids, _box_rects(len(ids))))
    wires: Dict[str, _Wire] = {}
    for arrow in data.get("arrows", []):
        source, target = rects[arrow["from"]], rects[arrow["to"]]
        forward = ids.index(arrow["from"]) < ids.index(arrow["to"])
        y = source[1] + (BOX_WIRE_INSET if forward else source[3] - BOX_WIRE_INSET)
        if forward:
            start, end, ux = (source[0] + source[2] + WIRE_GAP, y), (target[0] - WIRE_GAP, y), 1.0
        else:
            start, end, ux = (source[0] - WIRE_GAP, y), (target[0] + target[2] + WIRE_GAP, y), -1.0
        base, head = _head(end, ux, 0.0)
        path = f"M{_num(start[0])} {_num(y)} L{_num(base[0])} {_num(y)}"
        wires[arrow["id"]] = _Wire([start, end], path, head, ((start[0] + end[0]) / 2, y), forward)
    return rects, wires


def _dot_keyframes(points: List[Point]) -> List[Dict[str, Any]]:
    """Ponto que percorre a seta: aparece, segue os pontos do caminho e some no fim."""
    x0, y0 = points[0]
    frames: Dict[float, Dict[str, Any]] = {}
    last = len(points) - 1
    for index, (x, y) in enumerate(points):
        frames.setdefault(round(index / last, 3), {})["translate"] = f"{_px(x - x0)} {_px(y - y0)}"
    for offset, opacity in ((0.0, "0"), (0.15, "1"), (0.85, "1"), (1.0, "0")):
        frames.setdefault(offset, {})["opacity"] = opacity
    return [{"offset": offset, **frames[offset]} for offset in sorted(frames)]


def _points_attr(points: List[Point]) -> str:
    return " ".join(f"{_num(x)},{_num(y)}" for x, y in points)


Animation = List[Any]


class _SceneStage:
    """Uma cena: os alvos de data com o nó de cada um, o estado deles ao longo das ações e o HTML do quadro.

    Os alvos são os que a validação declara. O HTML sai com o estado atual: o inicial, antes de `play`, ou o final, depois.
    """

    def __init__(self, scene: Dict[str, Any], spec: Dict[str, Any], mode: str) -> None:
        self.scene, self.kind, self.data, self.spec, self.mode = scene, scene["kind"], scene["data"], spec, mode
        check = _SceneCheck(self.kind, [])
        DATA_CHECKS[self.kind](self.data, check, spec, "data")
        self.roles = dict(check.targets)
        self.els = {target: f"e{n}" for n, target in enumerate(self.roles)}
        self.looks = {target: _Look() for target in self.roles}
        self.focus: Optional[str] = None
        self.panel = 0
        self.labels: Dict[str, List[Tuple[str, str]]] = {}
        self.dots: Dict[str, List[str]] = {}
        self.marked: Set[str] = set()
        for index, beat in enumerate(scene["beats"]):
            action = beat["action"]
            if action["do"] == "label":
                self.labels.setdefault(action["target"], []).append((f"l{index}", action["text"]))
            elif action["do"] == "send":
                self.dots.setdefault(action["target"], []).append(f"d{index}")
            elif action["do"] == "tone" and action["tone"] == "changed" and self.node_kind(action["target"]) != "wire":
                self.marked.add(action["target"])
        self.rects, self.wires = _boxes_geometry(self.data) if self.kind == "boxes" else ({}, {})
        self.wire_labels: Set[str] = set()
        for arrow in self.data.get("arrows", []) if self.kind == "boxes" else []:
            if arrow.get("label", "").strip():
                label_id = "w" + self.els[arrow["id"]]
                self.wire_labels.add(label_id)
                self.labels[arrow["id"]] = [(label_id, arrow["label"])] + self.labels.get(arrow["id"], [])
                self.looks[arrow["id"]].label = label_id
        self.panels = self._steps_panels() if self.kind == "steps" else []

    def node_kind(self, target: str) -> str:
        if self.kind == "steps" and self.roles[target] == "row":
            return "line"
        return NODE_KINDS.get(self.roles[target], "box")

    def _steps_panels(self) -> List[Tuple[str, int, Dict[str, Any], Set[Tuple[int, int, int]]]]:
        """Contagem, índice, estado e marcas de cada etapa escolhida; a marca compara com a etapa escolhida anterior."""
        figure = _walkthrough_at(self.spec, self.data["figure"])
        states = list(explain_render._walkthrough_states(figure))
        chosen = self.data["steps"]
        panels = []
        for position, index in enumerate(chosen):
            count, step, _, _ = states[index]
            previous = figure["steps"][chosen[position - 1]] if position else None
            marks, _ = explain_render._walkthrough_changes(previous, step)
            panels.append((count, index, step, marks))
        self.figure_steps = len(figure["steps"])
        return panels

    def play(self, beat_times: Optional[Dict[str, Dict[str, Any]]], end_s: Optional[float]) -> List[Animation]:
        """Aplica as ações das frases em ordem e devolve as animações; sem tempos, só leva o estado ao final.

        Cada animação é [seletor, quadros-chave, início em ms no tempo da composição, duração em ms, curva].
        """
        plan: List[Animation] = []

        def add(selector: str, keyframes: List[Dict[str, Any]], at: float, seconds: float, easing: str = "ease-in-out") -> None:
            plan.append([selector, keyframes, round(at * 1000, 3), round(seconds * 1000, 3), easing])

        for index, beat in enumerate(self.scene["beats"]):
            times = beat_times[beat["id"]] if beat_times is not None else None
            if times is not None and self.mode == "video_only" and beat.get("inference"):
                add(".inference", [{"opacity": "0"}, {"opacity": "1"}], times["start_s"], INFERENCE_FADE_S)
                add(".inference", [{"opacity": "1"}, {"opacity": "0"}], times["end_s"], INFERENCE_FADE_S)
            self._act(beat["action"], index, times["action_s"] if times is not None else 0.0, add)
        if end_s is not None:
            add(".stage", [{"opacity": "1"}, {"opacity": "0"}], end_s - SCENE_FADE_S, SCENE_FADE_S, "ease-in")
        return plan

    def _act(self, action: Dict[str, Any], index: int, at: float, add: Callable[..., None]) -> None:
        do, target = action["do"], action["target"]
        seconds = ACTION_SECONDS[do]
        if target == ALL_TARGET:
            for each in ["bar"] if self.kind == "steps" else list(self.roles):
                self._act({"do": "show", "target": each}, index, at, add)
            return
        if do == "step":
            add(f"[data-panel=p{self.panel}]", [{"opacity": "1"}, {"opacity": "0"}], at, seconds)
            self.panel += 1
            add(f"[data-panel=p{self.panel}]", [{"opacity": "0"}, {"opacity": "1"}], at, seconds)
            return
        if do == "send":
            add(f"[data-dot=d{index}]", _dot_keyframes(self.wires[target].points), at, seconds)
            return
        look, element = self.looks[target], self.els[target]
        if do in ("show", "add", "fade"):
            before = _presence(look)
            if do == "fade":
                look.faded = True
            else:
                look.shown, look.faded = True, False
                if self.kind == "steps":
                    for other in self.looks.values():
                        other.shown = True
            after = _presence(look)
            if after != before:
                add(f"[data-el={element}],[data-fl={element}]", [before, after], at, seconds, "ease-in-out" if do == "fade" else "ease-out")
        elif do == "tone":
            was = look.tone
            self._restyle(target, at, seconds, add, tone=action["tone"])
            if target in self.marked and (was == "changed") != (look.tone == "changed"):
                shown = look.tone == "changed"
                add(f"[data-mk={element}]", [{"opacity": "0" if shown else "1"}, {"opacity": "1" if shown else "0"}], at, seconds)
        elif do == "highlight":
            if self.focus not in (None, target):
                self._restyle(self.focus, at, seconds, add, focus=False)
            self._restyle(target, at, seconds, add, focus=True)
            self.focus = target
            add(f"[data-el={element}]", [{"scale": "1"}, {"scale": HIGHLIGHT_SCALE, "offset": 0.35}, {"scale": "1"}], at, seconds)
        elif do == "label":
            if look.label is not None:
                add(f"[data-lb={look.label}]", [{"opacity": "1"}, {"opacity": "0"}], at, seconds)
            look.label = f"l{index}"
            add(f"[data-lb={look.label}]", [dict(HIDDEN_LABEL), {"opacity": "1", "translate": RESTING_SHIFT}], at, seconds, "ease-out")

    def _restyle(self, target: str, at: float, seconds: float, add: Callable[..., None], **changes: Any) -> None:
        look, kind = self.looks[target], self.node_kind(target)
        before = _face(look, kind)
        for name, value in changes.items():
            setattr(look, name, value)
        after = _face(look, kind)
        names = [name for name in after if after[name] != before[name]]
        if names:
            add(f"[data-el={self.els[target]}]", [{name: before[name] for name in names}, {name: after[name] for name in names}], at, seconds)

    def attrs(self, target: str, classes: str, style: str = "") -> str:
        """Atributos do nó principal do alvo, com o posicionamento e o estado atual em estilo."""
        look, kind = self.looks[target], self.node_kind(target)
        props: Dict[str, str] = {}
        if not (self.kind == "steps" and self.roles[target] == "row"):
            props.update(_changed(_presence(look), VISIBLE))
        props.update(_changed(_face(look, kind), _face(_Look(), kind)))
        css = ";".join(part for part in (style, _css_props(props)) if part)
        return f'class="{classes}" data-el="{self.els[target]}" style="{css}"'

    def follower(self, target: str, classes: str, style: str = "") -> str:
        """Atributos de um nó que só acompanha a presença do alvo, como o ponto do evento e a seta da saída."""
        css = ";".join(part for part in (style, _css_props(_changed(_presence(self.looks[target]), VISIBLE))) if part)
        return f'class="{classes}" data-fl="{self.els[target]}" style="{css}"'

    def label_html(self, target: str, where: str, style: str = "") -> str:
        items = self.labels.get(target)
        if not items:
            return ""
        current = self.looks[target].label
        spans = "".join(
            f'<span class="{"wlabel" if label_id in self.wire_labels else "lbl"}" data-lb="{label_id}" '
            f'style="{"" if label_id == current else _css_props(HIDDEN_LABEL)}">{_text(text)}</span>'
            for label_id, text in items
        )
        return f'<span class="lbls {where}" style="{style}">{spans}</span>'

    def mark_html(self, target: str, classes: str = "mark", style: str = "") -> str:
        if target not in self.marked:
            return ""
        hidden = "" if self.looks[target].tone == "changed" else "opacity:0"
        css = ";".join(part for part in (style, hidden) if part)
        return f'<span class="{classes}" data-mk="{self.els[target]}" style="{css}">{_text(t("walkthrough.changed"))}</span>'

    def box(self, target: str, text: str, classes: str, where: str, style: str = "", label_style: str = "") -> str:
        labels = self.label_html(target, where, label_style)
        return f"<div {self.attrs(target, classes, style)}>{_text(text)}{self.mark_html(target)}{labels}</div>"

    def stage_html(self, with_inference: bool) -> str:
        title = f'<div class="title">{_text(self.scene["title"])}</div>'
        inference = ""
        if with_inference and self.mode == "video_only" and any(beat.get("inference") for beat in self.scene["beats"]):
            inference = f'<div class="inference" style="opacity:0">{_text(t("label.inference"))}</div>'
        return f'<div class="stage">{title}{inference}<div class="content">{LAYOUTS[self.kind](self)}</div></div>'


def _question_layout(stage: _SceneStage) -> str:
    return f'<div class="center"><div {stage.attrs("question", "q")}>{_text(stage.data["text"])}</div></div>'


def _boxes_layout(stage: _SceneStage) -> str:
    """Caixas numa fileira; rótulos em faixas fixas: os das setas de ida acima, os das caixas embaixo e, mais abaixo, os das setas de volta.

    A seta não tem a marca de mudança, que cobriria a linha e a ponta no vão entre as caixas: o tom changed muda só a cor da seta.
    """
    slot = f"max-width:{_px(CONTENT_WIDTH / len(stage.data['boxes']) - 32)}"
    groups: List[str] = []
    overlays: List[str] = []
    for arrow in stage.data.get("arrows", []):
        target, wire = arrow["id"], stage.wires[arrow["id"]]
        groups.append(f'<g {stage.attrs(target, "wire")}><path d="{wire.path}"/><polygon points="{_points_attr(wire.head)}"/></g>')
        mx = wire.middle[0]
        side, y = ("up", BOX_TOP - MARK_CLEARANCE) if wire.forward else ("down", BOX_TOP + BOX_HEIGHT + LABEL_TIER + 16)
        labels = stage.label_html(target, "at " + side, slot)
        if labels:
            overlays.append(f'<div {stage.follower(target, "anchor", f"left:{_px(mx)};top:{_px(y)}")}>{labels}</div>')
        x0, y0 = wire.points[0]
        overlays += [
            f'<div class="dot" data-dot="{dot}" style="left:{_px(x0 - 14)};top:{_px(y0 - 14)};opacity:0"></div>' for dot in stage.dots.get(target, [])
        ]
    boxes = [
        stage.box(box["id"], box["label"], "box tile abs", "below", "left:{};top:{};width:{};height:{}".format(*map(_px, stage.rects[box["id"]])), slot)
        for box in stage.data["boxes"]
    ]
    svg = f'<svg class="wires" width="{CONTENT_WIDTH}" height="{CONTENT_HEIGHT}" viewBox="0 0 {CONTENT_WIDTH} {CONTENT_HEIGHT}">{"".join(groups)}</svg>'
    return svg + "".join(boxes) + "".join(overlays)


def _cells_layout(stage: _SceneStage) -> str:
    cells = stage.data["cells"]
    per_row = len(cells) if len(cells) <= 4 else math.ceil(len(cells) / 2)
    width = min(420, (CONTENT_WIDTH - (per_row - 1) * 32) / per_row)
    slot = f"max-width:{_px(width)}"
    items = "".join(stage.box(cell["id"], cell["label"], "box tile cell-box", "below", f"width:{_px(width)}", slot) for cell in cells)
    return f'<div class="center"><div class="cells" style="width:{_px(per_row * width + (per_row - 1) * 32)}">{items}</div></div>'


def _queue_layout(stage: _SceneStage) -> str:
    items = stage.data["items"]
    width = min(360, (CONTENT_WIDTH - 48 - (len(items) - 1) * 24) / len(items))
    ends = f'<div class="qends"><span class="qend">{_text(stage.data["entry"])}</span><span class="qflow"></span><span class="qend">{_text(stage.data["exit"])}</span></div>'
    slot = f"max-width:{_px(width + 16)}"
    pipe = "".join(stage.box(item["id"], item["label"], "box tile qitem", "below", f"width:{_px(width)}", slot) for item in items)
    return f'<div class="center"><div class="queue">{ends}<div class="pipe">{pipe}</div></div></div>'


def _timeline_layout(stage: _SceneStage) -> str:
    """Eventos alternados acima e abaixo do eixo; a largura deixa os das pontas dentro da área e os do mesmo lado sem encostar."""
    events = stage.data["events"]
    count = len(events)
    width = min(560, (2 * CONTENT_WIDTH - 40 * (count - 1)) / (count + 1))
    spacing = (CONTENT_WIDTH - width) / (count - 1)
    parts = ['<div class="axis"></div>']
    for index, event in enumerate(events):
        x = width / 2 + index * spacing
        left = x - width / 2
        up = index % 2 == 0
        place = f"bottom:{_px(CONTENT_HEIGHT - 304)}" if up else "top:416px"
        parts.append(f'<div {stage.follower(event["id"], "tdot", f"left:{_px(x - 14)}")}></div>')
        parts.append(f'<div {stage.follower(event["id"], "stem " + ("up" if up else "down"), f"left:{_px(x - 2)}")}></div>')
        parts.append(stage.box(event["id"], event["label"], "box tile abs", "above" if up else "below",
                               f"left:{_px(left)};width:{_px(width)};{place}", f"max-width:{_px(width)}"))
    return "".join(parts)


def _split_layout(stage: _SceneStage) -> str:
    decision, outcomes = stage.data["decision"], stage.data["outcomes"]
    gap = 240 if len(outcomes) == 2 else 140
    left = (CONTENT_WIDTH - len(outcomes) * 440 - (len(outcomes) - 1) * gap) / 2
    origin = (CONTENT_WIDTH / 2, 270 + WIRE_GAP)
    wires = []
    boxes = [stage.box(decision["id"], decision["label"], "box tile abs", "above", "left:440px;top:100px;width:720px;height:170px", "max-width:720px")]
    for index, outcome in enumerate(outcomes):
        x = left + index * (440 + gap)
        tip = (x + 220, 430 - WIRE_GAP)
        length = math.hypot(tip[0] - origin[0], tip[1] - origin[1])
        base, head = _head(tip, (tip[0] - origin[0]) / length, (tip[1] - origin[1]) / length)
        path = f"M{_num(origin[0])} {_num(origin[1])} L{_num(base[0])} {_num(base[1])}"
        wires.append(f'<g {stage.follower(outcome["id"], "wire")}><path d="{path}"/><polygon points="{_points_attr(head)}"/></g>')
        boxes.append(stage.box(outcome["id"], outcome["label"], "box tile abs", "below", f"left:{_px(x)};top:430px;width:440px;height:200px", "max-width:440px"))
    svg = f'<svg class="wires" width="{CONTENT_WIDTH}" height="{CONTENT_HEIGHT}" viewBox="0 0 {CONTENT_WIDTH} {CONTENT_HEIGHT}">{"".join(wires)}</svg>'
    return svg + "".join(boxes)


def _lanes_layout(stage: _SceneStage) -> str:
    lanes, events = stage.data["lanes"], stage.data["events"]
    tops = {lane["id"]: 24 + index * 360 for index, lane in enumerate(lanes)}
    parts = [
        f'<div {stage.attrs(lane["id"], "box band abs", "left:0;top:{}px;width:100%;height:330px".format(tops[lane["id"]]))}>'
        f'<span class="lhead"><span class="lname">{_text(lane["label"])}</span>{stage.label_html(lane["id"], "under", "max-width:300px")}</span>'
        f'{stage.mark_html(lane["id"])}</div>'
        for lane in lanes
    ]
    slot = (CONTENT_WIDTH - 360) / len(events)
    for index, event in enumerate(events):
        style = f"left:{_px(340 + index * slot + 10)};top:{tops[event['lane']] + 28}px;width:{_px(slot - 20)}"
        parts.append(stage.box(event["id"], event["label"], "box tile abs", "below", style, f"max-width:{_px(slot - 8)}"))
    return "".join(parts)


def _side_column(stage: _SceneStage, side: Dict[str, Any]) -> str:
    items = "".join(stage.box(item["id"], item["label"], "box rowbox", "side") for item in side["items"])
    return f'<div class="bcol">{stage.box(side["id"], side["title"], "box rowbox side", "side")}{items}</div>'


def _before_after_layout(stage: _SceneStage) -> str:
    return f'<div class="ba">{_side_column(stage, stage.data["before"])}<div class="divider"></div>{_side_column(stage, stage.data["after"])}</div>'


def _table_layout(stage: _SceneStage) -> str:
    columns, rows = stage.data["columns"], stage.data["rows"]
    labeled = any(row["id"] in stage.labels for row in rows)
    spare = "<span></span>" if labeled else ""
    head = '<div class="trow">' + "".join(stage.box(column["id"], column["label"], "box th", "above") for column in columns) + spare + "</div>"
    body = "".join(
        f'<div {stage.attrs(row["id"], "box trow")}>' + "".join(f'<span class="td">{_text(cell)}</span>' for cell in row["cells"])
        + f'{stage.mark_html(row["id"])}{stage.label_html(row["id"], "col") or spare}</div>'
        for row in rows
    )
    template = f"repeat({len(columns)},auto)" + (" max-content" if labeled else "")
    return f'<div class="center"><div class="tbl" style="grid-template-columns:{template}">{head}{body}</div></div>'


def _code_layout(stage: _SceneStage) -> str:
    lines = stage.data["lines"]
    labeled = any(line["id"] in stage.labels for line in lines)
    spare = "<span></span>" if labeled else ""
    body = "".join(
        f'<div {stage.attrs(line["id"], "ln cline")}><span class="src">{_text(line["text"]) or "&#160;"}</span>'
        f'{stage.label_html(line["id"], "col") or spare}</div>'
        for line in lines
    )
    template = "max-content minmax(0,1fr)" if labeled else "max-content"
    return (
        f'<div class="center"><div class="code"><div class="file">{_text(stage.data["file"])}</div>'
        f'<div class="lines" style="grid-template-columns:{template}">{body}</div></div></div>'
    )


def _walkthrough_cell(kind: str, value: str, changed: bool) -> str:
    return f'<span class="{kind}{" chg" if changed else ""}">{_text(value)}</span>'


def _step_tables_html(stage: _SceneStage, step: Dict[str, Any], marks: Set[Tuple[int, int, int]]) -> Tuple[str, bool]:
    """Tabelas de data.tables presentes na etapa, uma embaixo da outra, só com as linhas de data.rows, na ordem do estado.

    Devolve também se alguma célula mostrada está marcada como mudada.
    """
    key = explain_render._walkthrough_key
    header = explain_render.WALKTHROUGH_HEADER_ROW
    parts = []
    changed = False
    for name in stage.data["tables"]:
        found = [(index, table) for index, table in enumerate(step["tables"]) if key(table["name"]) == key(name)]
        if not found:
            continue
        table_index, table = found[0]
        wanted = {key(row_key): f"{name}/{row_key}" for row_key in stage.data["rows"].get(name, [])}
        labeled = any(target in stage.labels for target in wanted.values())
        spare = "<span></span>" if labeled else ""
        head = "".join(_walkthrough_cell("hcell", column, (table_index, header, n) in marks) for n, column in enumerate(table["columns"]))
        changed = changed or any((table_index, header, n) in marks for n in range(len(table["columns"])))
        rows = []
        for row_index, row in enumerate(table["rows"]):
            target = wanted.get(key(row[0]))
            if target is None:
                continue
            changed = changed or any((table_index, row_index, n) in marks for n in range(len(row)))
            cells = "".join(_walkthrough_cell("cell", value, (table_index, row_index, n) in marks) for n, value in enumerate(row))
            rows.append(f'<div {stage.attrs(target, "ln wrow")}>{cells}{stage.label_html(target, "col") or spare}</div>')
        width = len(table["columns"]) + (1 if labeled else 0)
        parts.append(
            f'<div class="wt"><div class="wname">{_text(table["name"])}</div><div class="wgrid" style="grid-template-columns:repeat({width},auto)">'
            f'<div class="wrow">{head}{spare}</div>{"".join(rows)}</div></div>'
        )
    return f'<div class="wtables">{"".join(parts)}</div>', changed


def _steps_layout(stage: _SceneStage) -> str:
    states, panels = [], []
    for position, (count, index, step, marks) in enumerate(stage.panels):
        hidden = "" if position == stage.panel else "opacity:0"
        segments = "".join(
            '<i class="seg' + (" now" if n == index else " done" if n < index else "") + '"></i>' for n in range(stage.figure_steps)
        )
        tables, changed = _step_tables_html(stage, step, marks)
        legend = f'<span class="legend">{_text(t("walkthrough.changed"))}</span>' if changed else ""
        states.append(
            f'<span class="bstate" data-panel="p{position}" style="{hidden}"><span class="count">{_text(count)}</span>'
            f'<span class="segs">{segments}</span>{legend}</span>'
        )
        panels.append(f'<div class="panel" data-panel="p{position}" style="{hidden}">{tables}</div>')
    bar = f'<div {stage.attrs("bar", "ln bar")}><span class="stack">{"".join(states)}</span>{stage.label_html("bar", "side")}</div>'
    return f'<div class="center"><div class="steps">{bar}<div {stage.follower("bar", "stack")}>{"".join(panels)}</div></div></div>'


def _points_layout(stage: _SceneStage) -> str:
    items = "".join(stage.box(point["id"], point["text"], "box rowbox", "side") for point in stage.data["points"])
    return f'<div class="center"><div class="points"><div class="phead">{_text(t("video.points"))}</div>{items}</div></div>'


LAYOUTS: Dict[str, Callable[[_SceneStage], str]] = {
    "question": _question_layout,
    "boxes": _boxes_layout,
    "cells": _cells_layout,
    "queue": _queue_layout,
    "timeline": _timeline_layout,
    "split": _split_layout,
    "lanes": _lanes_layout,
    "before_after": _before_after_layout,
    "table": _table_layout,
    "code": _code_layout,
    "steps": _steps_layout,
    "points": _points_layout,
}


def _composition_html(scene_id: str, stage_html: str, plan: List[Animation]) -> str:
    root = f"scene-{scene_id}"
    script = SCENE_SCRIPT.replace("__ROOT__", root).replace("__PLAN__", json.dumps(plan, ensure_ascii=False, separators=(",", ":")))
    return (
        f'<template id="{root}-template">\n'
        f'<div id="{root}" data-composition-id="{root}" data-width="{FRAME_WIDTH}" data-height="{FRAME_HEIGHT}" data-no-timeline>\n'
        f"<style>{_font_face_css()}\n{scene_css('#' + root)}</style>\n{stage_html}\n<script>\n{script}\n</script>\n</div>\n</template>\n"
    )


def _index_html(script: Dict[str, Any], spec: Dict[str, Any], scenes: Dict[str, Dict[str, Any]], beats: Dict[Tuple[str, str], Dict[str, Any]], timing: Dict[str, Any]) -> str:
    hosts, audios = [], []
    for scene in script["scenes"]:
        window = scenes[scene["id"]]
        hosts.append(
            f'<div id="host-{scene["id"]}" data-composition-id="scene-{scene["id"]}" data-composition-src="compositions/{scene["id"]}.html" '
            f'data-start="{_seconds(window["start_s"])}" data-duration="{_seconds(window["end_s"] - window["start_s"])}" data-track-index="1" '
            f'data-width="{FRAME_WIDTH}" data-height="{FRAME_HEIGHT}" data-no-timeline></div>'
        )
        for beat in scene["beats"]:
            item = beats[(scene["id"], beat["id"])]
            audios.append(
                f'<audio id="audio-{len(audios) + 1}" src="{item["audio"]}" data-start="{_seconds(item["start_s"])}" data-track-index="2"></audio>'
            )
    background = SCENE_TOKENS["bg"]
    return (
        f'<!doctype html>\n<html lang="{html.escape(spec_lang(spec))}">\n<head>\n<meta charset="UTF-8">\n'
        f'<meta name="viewport" content="width={FRAME_WIDTH}, height={FRAME_HEIGHT}">\n'
        f"<style>{_font_face_css()}html,body{{margin:0;background:{background};}}"
        f"#root{{position:relative;width:{FRAME_WIDTH}px;height:{FRAME_HEIGHT}px;overflow:hidden;background:{background};}}</style>\n"
        f'</head>\n<body>\n<div id="root" data-composition-id="main" data-start="0" data-duration="{_seconds(timing["duration_s"])}" '
        f'data-fps="{int(timing["fps"])}" data-width="{FRAME_WIDTH}" data-height="{FRAME_HEIGHT}" data-no-timeline>\n'
        + "\n".join(hosts + audios) + "\n</div>\n</body>\n</html>\n"
    )


Timetable = Tuple[Dict[str, Dict[str, Any]], Dict[Tuple[str, str], Dict[str, Any]]]


def _timing_tables(script: Dict[str, Any], timing: Dict[str, Any]) -> Timetable:
    """Janela de cada cena e tempos de cada frase do timeline.json, conferidos contra os ids do roteiro.

    Levanta ValueError quando falta uma cena ou frase, ou quando o áudio não é audio/<scene>/<sentence>.wav.
    """
    windows = {item["id"]: item for item in timing["scenes"]}
    found = {(item["scene"], item["id"]): item for item in timing["beats"]}
    scenes: Dict[str, Dict[str, Any]] = {}
    beats: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for scene in script["scenes"]:
        window = windows.get(scene["id"])
        if window is None:
            raise ValueError(f"falta a cena {scene['id']} nos tempos")
        scenes[scene["id"]] = {"start_s": float(window["start_s"]), "end_s": float(window["end_s"])}
        for beat in scene["beats"]:
            item = found.get((scene["id"], beat["id"]))
            if item is None:
                raise ValueError(f"falta a frase {scene['id']}/{beat['id']} nos tempos")
            audio = f"audio/{scene['id']}/{beat['id']}.wav"
            if item.get("audio") != audio:
                raise ValueError(f"o áudio de {scene['id']}/{beat['id']} não é {audio}")
            beats[(scene["id"], beat["id"])] = {"audio": audio, **{field: float(item[field]) for field in ("start_s", "end_s", "action_s")}}
    return scenes, beats


def composition_files(script: Dict[str, Any], spec: Dict[str, Any], timing: Dict[str, Any]) -> Dict[str, str]:
    """Caminho relativo e conteúdo de index.html e de compositions/<scene>.html; o roteiro já passou pela validação."""
    scenes, beats = _timing_tables(script, timing)
    with document_context(spec):
        files = {"index.html": _index_html(script, spec, scenes, beats, timing)}
        for scene in script["scenes"]:
            stage = _SceneStage(scene, spec, script["mode"])
            first = stage.stage_html(with_inference=True)
            plan = stage.play({beat["id"]: beats[(scene["id"], beat["id"])] for beat in scene["beats"]}, float(scenes[scene["id"]]["end_s"]))
            files[f"compositions/{scene['id']}.html"] = _composition_html(scene["id"], first, plan)
    return files


def final_frame(script: Dict[str, Any], spec: Dict[str, Any], scene_id: str, root: str) -> str:
    """HTML da cena no estado final, com todas as ações aplicadas em ordem, sem script e com o CSS sob `root`."""
    scene = next((item for item in script["scenes"] if item["id"] == scene_id), None)
    if scene is None:
        raise KeyError(f"cena inexistente no roteiro: {scene_id}")
    with document_context(spec):
        stage = _SceneStage(scene, spec, script["mode"])
        stage.play(None, None)
        return f"<style>{scene_css(root)}</style>\n{stage.stage_html(with_inference=False)}"


def write_composition(script: Dict[str, Any], spec: Dict[str, Any], timing: Dict[str, Any], out_dir: Path) -> Path:
    """Grava a composição em out_dir, tira as cenas que não são mais do roteiro, copia video/fonts/ e devolve o index.html."""
    files = composition_files(script, spec, timing)
    out_dir = Path(out_dir)
    stale = out_dir / "compositions"
    if stale.is_dir():
        for path in stale.glob("*.html"):
            if f"compositions/{path.name}" not in files:
                path.unlink()
    for name, content in files.items():
        path = out_dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    fonts = out_dir / "fonts"
    fonts.mkdir(parents=True, exist_ok=True)
    for source in sorted(FONTS_DIR.iterdir()):
        if source.is_file():
            shutil.copyfile(source, fonts / source.name)
    return out_dir / "index.html"


SCRIPT_PAGE_CSP = "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src 'self'"
FONT_FORMATS = {".otf": ("font/otf", "opentype"), ".ttf": ("font/ttf", "truetype")}
DECIMAL_MARKS = {"pt-BR": ",", "en": ".", "es": ","}
FRAME_SCALE = 0.4

# A página do roteiro não estiliza div, span nem svg e só põe propriedade herdável nos próprios textos, para que o quadro
# final, feito só dessas tags, saia como na composição.
SCRIPT_PAGE_CSS = """
body { margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
.sp-page { max-width: 52rem; margin: 0 auto; padding: 16px; }
.sp-page h1 { font-size: 1.75rem; line-height: 1.25; margin: 0.5rem 0; overflow-wrap: anywhere; }
.sp-page h2 { font-size: 1.35rem; line-height: 1.3; margin: 2rem 0 0.25rem; overflow-wrap: anywhere; }
.sp-summary { font-size: 1.1rem; margin: 0.5rem 0; overflow-wrap: anywhere; }
.sp-total { margin: 0.25rem 0; }
.sp-meta { margin: 0.25rem 0 0.75rem; color: var(--muted); overflow-wrap: anywhere; }
code { background: var(--surface); color: var(--fg); border-radius: 3px; padding: 0.1em 0.3em; font-size: 0.9em; }
.sp-frame { margin: 0.75rem 0; }
.sp-scroll { width: fit-content; max-width: 100%; overflow-x: auto; border: 1px solid var(--border); border-radius: 6px; }
.sp-box { position: relative; __BOX_SIZE__; overflow: hidden; }
.sp-stage { __FRAME_SIZE__; transform: scale(__SCALE__); transform-origin: 0 0; }
.sp-frame figcaption { margin-top: 0.25rem; color: var(--muted); font-size: 0.9rem; }
.sp-beats { margin: 0.5rem 0 0; padding-left: 1.5rem; }
.sp-beats li { margin: 0.75rem 0; }
.sp-text { margin: 0 0 0.25rem; overflow-wrap: anywhere; }
.sp-audio { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin: 0; color: var(--muted); font-size: 0.9rem; }
.sp-audio audio { max-width: 100%; }
.sp-time { font-variant-numeric: tabular-nums; }
.sp-warning { margin: 0.5rem 0; padding: 0.5rem 0.75rem 0.5rem 2rem; border-radius: 6px; background: var(--warn-bg); color: var(--warn-fg); overflow-wrap: anywhere; }
""".replace("__BOX_SIZE__", f"width: {_num(FRAME_WIDTH * FRAME_SCALE)}px; height: {_num(FRAME_HEIGHT * FRAME_SCALE)}px").replace(
    "__FRAME_SIZE__", f"width: {FRAME_WIDTH}px; height: {FRAME_HEIGHT}px"
).replace("__SCALE__", _num(FRAME_SCALE))


def _embedded_font_faces(fonts_dir: Path) -> str:
    """@font-face das famílias das cenas com cada arquivo em data:, para que a página abra de qualquer pasta."""
    faces = []
    for family, name, weight in FONT_FACES:
        path = fonts_dir / name
        kind, form = FONT_FORMATS[path.suffix]
        data = base64.b64encode(path.read_bytes()).decode("ascii")
        faces.append(f'@font-face{{font-family:"{family}";src:url("data:{kind};base64,{data}") format("{form}");font-weight:{weight};font-style:normal;}}')
    return "".join(faces)


def _beat_seconds(seconds: float) -> str:
    """Duração da frase em segundos, com uma casa e o separador decimal do idioma do documento ativo."""
    return f"{seconds:.1f}".replace(".", DECIMAL_MARKS[explain_render.active_lang()]) + " s"


def _script_beat(scene_id: str, beat: Dict[str, Any], window: Dict[str, Any], audio_dir: Optional[str]) -> str:
    seconds = f'<span class="sp-time">{_beat_seconds(window["end_s"] - window["start_s"])}</span>'
    if audio_dir:
        source = f"{audio_dir}/{scene_id}/{beat['id']}.wav"
        player = f'<audio controls preload="none" src="{html.escape(source)}"></audio>{seconds}'
    else:
        player = f"{seconds} · <span>{html.escape(t('script.no_audio'))}</span>"
    return f'<li><p class="sp-text">{html.escape(beat["text"])}</p><p class="sp-audio">{player}</p></li>'


def _script_scene(script: Dict[str, Any], spec: Dict[str, Any], scene: Dict[str, Any], number: int, timetable: Timetable, audio_dir: Optional[str]) -> str:
    scenes, beats = timetable
    window = scenes[scene["id"]]
    meta = [f"<code>{html.escape(scene['kind'])}</code>"]
    chapter = _chapters_by_id(spec).get(scene["chapter"])
    if chapter is not None:
        meta.append(explain_render._title_inline(chapter["title"]))
    meta.append(html.escape(t("script.duration", duration=format_clock(window["end_s"] - window["start_s"]))))
    heading = t("script.scene", number=number, total=len(script["scenes"])) + ": " + scene["title"]
    frame = final_frame(script, spec, scene["id"], f"#frame-{scene['id']}")
    items = "".join(_script_beat(scene["id"], beat, beats[(scene["id"], beat["id"])], audio_dir) for beat in scene["beats"])
    return (
        f'<section class="sp-scene" id="scene-{scene["id"]}"><h2>{html.escape(heading)}</h2><p class="sp-meta">{" · ".join(meta)}</p>'
        f'<figure class="sp-frame"><div class="sp-scroll"><div class="sp-box"><div id="frame-{scene["id"]}" class="sp-stage">{frame}</div></div></div>'
        f"<figcaption>{html.escape(t('script.final_frame'))}</figcaption></figure>"
        f'<ol class="sp-beats">{items}</ol></section>'
    )


def script_page(
    script: Dict[str, Any],
    spec: Dict[str, Any],
    timing: Dict[str, Any],
    estimate_s: Optional[float],
    audio_dir: Optional[str],
    fonts_dir: Optional[str],
) -> str:
    """Página de aprovação do roteiro, no idioma do documento: por cena, o quadro final e as frases com a duração medida.

    No topo vêm a duração do vídeo e, com estimate_s, o tempo estimado de renderização; no fim, as verificações em aberto
    do roteiro. Com audio_dir, cada frase toca <audio_dir>/<scene>/<sentence>.wav. As fontes vão em data:, lidas de fonts_dir
    ou de video/fonts. O roteiro já passou pela validação e os tempos são dele; levanta ValueError quando falta cena ou
    frase nos tempos e OSError quando falta uma fonte.
    """
    faces = _embedded_font_faces(Path(fonts_dir).expanduser() if fonts_dir else FONTS_DIR)
    timetable = _timing_tables(script, timing)
    with document_context(spec):
        sections = "".join(_script_scene(script, spec, scene, number, timetable, audio_dir) for number, scene in enumerate(script["scenes"], 1))
        totals = [t("script.duration", duration=format_clock(float(timing["duration_s"])))]
        if estimate_s is not None:
            totals.append(t("script.estimate", duration=format_clock(estimate_s)))
        checks = script["open_checks"]
        closing = (
            '<ul class="sp-warning">' + "".join(f"<li>{explain_render._inline(item)}</li>" for item in checks) + "</ul>"
            if checks
            else f"<p>{html.escape(t('page.none_recorded'))}</p>"
        )
        title = t("script.title")
        return (
            f'<!doctype html>\n<html lang="{html.escape(explain_render.active_lang())}"><head><meta charset="utf-8">'
            f'<meta http-equiv="Content-Security-Policy" content="{SCRIPT_PAGE_CSP}">'
            '<meta name="referrer" content="no-referrer"><meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{html.escape(title + ': ' + (spec.get('short_title') or spec['title']))}</title>"
            f"<style>{faces}{explain_render.COLOR_TOKENS_CSS}{SCRIPT_PAGE_CSS}</style></head>"
            f'<body><div class="sp-page"><header><h1>{html.escape(title)}</h1><p class="sp-summary">{html.escape(spec["title"])}</p>'
            + "".join(f'<p class="sp-total">{html.escape(text)}</p>' for text in totals)
            + "</header>" + sections
            + f'<section id="open-checks"><h2>{html.escape(t("script.open_checks"))}</h2>{closing}</section>'
            + "</div></body></html>\n"
        )


def _load_json(path: str, what: str) -> Tuple[Any, Optional[str]]:
    try:
        return json.loads(Path(path).expanduser().read_text(encoding="utf-8")), None
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return None, f"Erro ao ler {what}: {error}"


def _load_checked(args: argparse.Namespace) -> Tuple[Any, Any, List[str]]:
    """Lê o roteiro e o JSON do documento e confere um contra o outro; devolve o roteiro, o JSON e as mensagens de erro."""
    script, error = _load_json(args.script, "o roteiro")
    if error:
        return None, None, [error]
    spec, error = _load_json(args.spec, "o JSON do documento")
    if error:
        return None, None, [error]
    return script, spec, validate_script(script, spec, Path(args.spec).name)


def _run_validate(args: argparse.Namespace) -> int:
    if not args.script or not args.spec:
        return _fail("Erro: validate exige --script com o roteiro e --spec com o JSON do documento.")
    script, _, errors = _load_checked(args)
    if errors:
        return _fail(*errors)
    budget = script_budget(script)
    counts = {"scenes": len(script["scenes"]), "beats": sum(len(scene["beats"]) for scene in script["scenes"])}
    if args.json:
        print(json.dumps({**budget, **counts}, ensure_ascii=False))
    else:
        print(f"Roteiro válido: {counts['scenes']} cenas, {counts['beats']} frases e {budget['words']} palavras, para um orçamento de {budget['limit']}.")
    return 0


def _run_hash(args: argparse.Namespace) -> int:
    if not args.spec:
        return _fail("Erro: hash exige --spec com o JSON do documento.")
    spec, error = _load_json(args.spec, "o JSON do documento")
    if error:
        return _fail(error)
    print(canonical_sha256(spec))
    return 0


def _run_narration(args: argparse.Namespace) -> int:
    if not args.script or not args.spec or not args.out:
        return _fail("Erro: narration exige --script com o roteiro, --spec com o JSON do documento e --out com o caminho do texto.")
    script, _, errors = _load_checked(args)
    if errors:
        return _fail(*errors)
    out_file = Path(args.out).expanduser()
    try:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(narration_text(script), encoding="utf-8")
    except OSError as error:
        return _fail(f"Erro ao gravar o texto da narração: {error}")
    print(out_file)
    return 0


def _load_with_timing(args: argparse.Namespace) -> Tuple[Any, Any, Any, List[str]]:
    """Roteiro validado contra o JSON do documento e tempos calculados dele; devolve roteiro, JSON, tempos e as mensagens de erro."""
    script, spec, errors = _load_checked(args)
    if errors:
        if script is None:
            return None, None, None, errors
        return None, None, None, ["Erro: o roteiro não passa na validação contra o JSON do documento:", *errors]
    timing, error = _load_json(args.timing, "os tempos")
    if error:
        return None, None, None, [error]
    if not isinstance(timing, dict) or timing.get("script_sha256") != canonical_sha256(script):
        return None, None, None, ["Erro: os tempos são de outro roteiro; o script_sha256 deles não é o hash deste roteiro. Calcule os tempos de novo."]
    return script, spec, timing, []


def _run_scenes(args: argparse.Namespace) -> int:
    if not args.script or not args.spec or not args.timing or not args.out:
        return _fail("Erro: scenes exige --script com o roteiro, --spec com o JSON do documento, --timing com os tempos e --out com a pasta da composição.")
    script, spec, timing, errors = _load_with_timing(args)
    if errors:
        return _fail(*errors)
    try:
        index = write_composition(script, spec, timing, Path(args.out).expanduser())
    except ValueError as error:
        return _fail(f"Erro: {error}.")
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        return _fail(f"Erro: os tempos não têm a forma esperada ({error!r}).")
    except OSError as error:
        return _fail(f"Erro ao gravar a composição: {error}")
    print(index)
    return 0


def _estimate_seconds(value: str) -> Optional[float]:
    try:
        seconds = float(value)
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def _run_page(args: argparse.Namespace) -> int:
    if not args.script or not args.spec or not args.timing or not args.out:
        return _fail("Erro: page exige --script com o roteiro, --spec com o JSON do documento, --timing com os tempos e --out com o caminho da página.")
    estimate = None
    if args.estimate is not None:
        estimate = _estimate_seconds(args.estimate)
        if estimate is None:
            return _fail("Erro: --estimate deve ser o tempo estimado de renderização em segundos, um número maior ou igual a zero.")
    script, spec, timing, errors = _load_with_timing(args)
    if errors:
        return _fail(*errors)
    try:
        page = script_page(script, spec, timing, estimate, args.audio_dir, args.fonts_dir)
    except ValueError as error:
        return _fail(f"Erro: {error}.")
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        return _fail(f"Erro: os tempos não têm a forma esperada ({error!r}).")
    except OSError as error:
        return _fail(f"Erro ao ler as fontes da página: {error}")
    out_file = Path(args.out).expanduser()
    try:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(page, encoding="utf-8")
    except OSError as error:
        return _fail(f"Erro ao gravar a página do roteiro: {error}")
    print(out_file)
    return 0


def _run_delta(args: argparse.Namespace) -> int:
    if not args.before or not args.after:
        return _fail("Erro: delta exige --before e --after com os dois roteiros.")
    before, error = _load_json(args.before, "o roteiro de antes")
    if error:
        return _fail(error)
    after, error = _load_json(args.after, "o roteiro de depois")
    if error:
        return _fail(error)
    try:
        delta = script_delta(before, after)
    except (KeyError, TypeError, AttributeError) as error:
        return _fail(f"Erro ao comparar os roteiros: campo ausente ou de tipo inesperado ({error!r}).")
    print(json.dumps(delta, ensure_ascii=False))
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="explain_scenes.py",
        description="Valida o roteiro do vídeo de um documento contra o JSON dele e gera os textos tirados do roteiro.",
    )
    commands = parser.add_subparsers(dest="command", metavar="COMANDO")
    validate = commands.add_parser("validate", help="Valida o roteiro contra o JSON do documento")
    validate.add_argument("--script", help="Arquivo do roteiro")
    validate.add_argument("--spec", help="Arquivo JSON do documento")
    validate.add_argument("--json", action="store_true", help="Imprime em JSON o orçamento de palavras e as contagens de cenas e frases")
    validate.set_defaults(run=_run_validate)
    digest = commands.add_parser("hash", help="Imprime o sha256 canônico do JSON do documento")
    digest.add_argument("--spec", help="Arquivo JSON do documento")
    digest.set_defaults(run=_run_hash)
    narration = commands.add_parser("narration", help="Valida o roteiro e grava o texto do leitor novo da narração")
    narration.add_argument("--script", help="Arquivo do roteiro")
    narration.add_argument("--spec", help="Arquivo JSON do documento")
    narration.add_argument("--out", help="Arquivo do texto da narração")
    narration.set_defaults(run=_run_narration)
    delta = commands.add_parser("delta", help="Imprime em JSON as cenas e as frases que mudaram entre dois roteiros")
    delta.add_argument("--before", help="Roteiro de antes")
    delta.add_argument("--after", help="Roteiro de depois")
    delta.set_defaults(run=_run_delta)
    scenes = commands.add_parser("scenes", help="Valida o roteiro e grava a composição do HyperFrames, com as cenas em HTML e as fontes")
    scenes.add_argument("--script", help="Arquivo do roteiro")
    scenes.add_argument("--spec", help="Arquivo JSON do documento")
    scenes.add_argument("--timing", help="Arquivo dos tempos (timeline.json) calculados deste roteiro")
    scenes.add_argument("--out", help="Pasta da composição")
    scenes.set_defaults(run=_run_scenes)
    page = commands.add_parser("page", help="Valida o roteiro e grava a página de aprovação, com o quadro final, as frases e o áudio de cada cena")
    page.add_argument("--script", help="Arquivo do roteiro")
    page.add_argument("--spec", help="Arquivo JSON do documento")
    page.add_argument("--timing", help="Arquivo dos tempos (timeline.json) calculados deste roteiro")
    page.add_argument("--out", help="Arquivo da página do roteiro")
    page.add_argument("--estimate", metavar="SEGUNDOS", help="Tempo estimado de renderização, em segundos")
    page.add_argument("--audio-dir", metavar="PASTA", help="Pasta do áudio, com <scene>/<sentence>.wav, como o navegador a vê a partir da página")
    page.add_argument("--fonts-dir", metavar="PASTA", help="Pasta das fontes das cenas (padrão: video/fonts do plugin)")
    page.set_defaults(run=_run_page)
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_usage(sys.stderr)
        return _fail("Erro: informe o comando: validate, hash, narration, delta, scenes ou page.")
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
