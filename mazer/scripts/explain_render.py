#!/usr/bin/env python3
"""
explain_render.py — Valida e renderiza a especificação JSON de um documento (mazer-explain).

Contém a validação da especificação, o conversor de Markdown restrito, os
renderizadores da página HTML e do fragmento do Confluence e a linha de comando.
"""

import argparse
import base64
import contextlib
import contextvars
import datetime
import html
import itertools
import json
import math
import ntpath
import os
import random
import re
import shutil
import subprocess
import sys
import textwrap
import unicodedata
import urllib.parse
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Set, Tuple
from xml.sax.saxutils import quoteattr

TARGET_TYPES = ("pr", "branch", "spec", "plan", "ticket")
NARRATIVES = ("problem_solution", "single_example", "before_after", "predict_check")
FORMATS = ("text", "quiz", "diagram", "interactive", "video")
LEVELS = ("low", "medium", "high", "not_estimated")
CHAPTER_KINDS = ("concept", "content")
LANGS = ("pt-BR", "en", "es")
DEFAULT_LANG = "pt-BR"
AUDIENCES = ("technical", "mixed", "non_technical", "other", "expert")
DEFAULT_AUDIENCE = "technical"
VERIFICATION_STATES = ("concluded", "not_concluded", "in_session")
AXES = ("purpose", "implementation", "change")
AXES_BY_AUDIENCE = {"non_technical": ("purpose", "effect")}
REQUIRED_AXES_BY_AUDIENCE = {"expert": ("implementation", "change")}
REFERENCE_URL_RE = re.compile(r"https?://\S+")
CHAPTER_ID_RE = re.compile(r"^[a-z0-9-]+$")
STRUCTURAL_KEYS = ("type", "objective", "narrative", "level", "kind", "axis", "id", "tone", "chapter")
FIGURE_TYPES = ("sequence", "flow", "bpmn", "state", "er", "class", "graph", "timeline", "walkthrough")
MERMAID_TYPES = frozenset({"sequence", "flow", "state", "er", "class", "graph", "timeline"})
TONES = ("normal", "ok", "warn", "fail")
PARTICIPANT_RANGE = (2, 6)
STEP_RANGE = (2, 14)
DECISION_MAX_LENGTH = 90
EXIT_LABEL_MAX_LENGTH = 20
LANE_RANGE = (1, 6)
BPMN_KINDS = ("start", "end", "task", "exclusive", "parallel")
BPMN_NODE_LIMIT = 20
BPMN_WIDTH_LIMIT = 1222  # janela de 1280px menos as margens de 16px e os 26px de moldura da figura
BPMN_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
FIGURE_NODE_RANGE = (2, BPMN_NODE_LIMIT)
ER_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]*")
ER_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_(),]*")
ER_KEYS = ("PK", "FK", "UK")
ER_ATTRIBUTE_LIMIT = 20
ER_CARDINALITIES = {
    "one": ("||", "||"),
    "zero_one": ("|o", "o|"),
    "many": ("}o", "o{"),
    "one_many": ("}|", "|{"),
}
CLASS_KINDS = {
    "association": "-->",
    "dependency": "..>",
    "inheritance": "--|>",
    "realization": "..|>",
    "composition": "*--",
    "aggregation": "o--",
}
CLASS_MEMBER_LIMIT = 12
CLASS_MEMBER_MAX_LENGTH = 60
CLASS_MEMBER_FORBIDDEN_RE = re.compile('[{};"`\r\n\v\f\x85\u2028\u2029]')
CLASS_STEREOTYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9]{0,19}")
CLASS_STEREOTYPE_RESERVED = frozenset({"class", "note", "click", "link", "callback", "style", "classDef", "cssClass", "namespace", "href"})
GRAPH_NOTATIONS = ("c4", "dependency", "dfd", "deployment", "lineage", "concept")
GRAPH_SHAPES = {
    "box": ("[", "]"),
    "database": ("[(", ")]"),
    "queue": ("[[", "]]"),
    "person": ("(", ")"),
    "external": (">", "]"),
}
GRAPH_STYLES = ("solid", "dashed")
TIMELINE_PERIOD_RANGE = (2, 20)
TIMELINE_PERIOD_MAX_LENGTH = 40
TIMELINE_EVENT_LIMIT = 8
TIMELINE_EVENT_MAX_LENGTH = 60
TIMELINE_DELIMITER_RE = re.compile("[:#]")
WALKTHROUGH_STEP_RANGE = (3, 10)
WALKTHROUGH_TABLE_RANGE = (1, 3)
WALKTHROUGH_COLUMN_RANGE = (1, 6)
WALKTHROUGH_ROW_LIMIT = 8
WALKTHROUGH_TEXT_MAX_LENGTH = 60
WALKTHROUGH_HEADER_ROW = -1
INTERACTIVE_MAX_BYTES = 30 * 1024

CLOSING_BY_TARGET = {
    ("pr", "review"): "reading_guide",
    ("branch", "evaluate"): "local_checklist",
    ("spec", "approve"): "agent_corrections",
    ("plan", "approve"): "agent_corrections",
    ("ticket", "refinement"): "team_suggestions",
    ("ticket", "implementation"): "agent_decisions",
}
CLOSING_BY_AUDIENCE = {
    "non_technical": {
        ("pr", "review"): "user_impact",
        ("branch", "evaluate"): "user_impact",
    },
}


def expected_closing(target_type: str, objective: str, audience: str) -> Optional[str]:
    """Tipo de fechamento esperado para o alvo, o objetivo e o público."""
    by_audience = CLOSING_BY_AUDIENCE.get(audience, {})
    return by_audience.get((target_type, objective), CLOSING_BY_TARGET.get((target_type, objective)))


def axes_for(audience: str) -> Tuple[str, ...]:
    """Eixos que as perguntas do público aceitam."""
    return AXES_BY_AUDIENCE.get(audience, AXES)


def required_axes_for(audience: str) -> Tuple[str, ...]:
    """Eixos que um bloco de 3 ou mais perguntas do público precisa cobrir."""
    return REQUIRED_AXES_BY_AUDIENCE.get(audience, axes_for(audience))


def _require_text(obj: Dict[str, Any], key: str, path: str, errors: List[str], allow_empty: bool = False) -> None:
    if key not in obj:
        errors.append(f"{path}: campo obrigatório ausente")
    elif not isinstance(obj[key], str):
        errors.append(f"{path}: deve ser texto")
    elif not allow_empty and not obj[key].strip():
        errors.append(f"{path}: não pode ser vazio")


def _require_choice(obj: Dict[str, Any], key: str, path: str, choices: Any, errors: List[str]) -> None:
    if key not in obj:
        errors.append(f"{path}: campo obrigatório ausente")
    elif obj[key] not in choices or not isinstance(obj[key], str):
        errors.append(f"{path}: deve ser um de {', '.join(choices)}")


def _get_object(obj: Dict[str, Any], key: str, errors: List[str]) -> Dict[str, Any]:
    value = obj.get(key)
    if key not in obj:
        errors.append(f"{key}: campo obrigatório ausente")
    elif not isinstance(value, dict):
        errors.append(f"{key}: deve ser um objeto")
    else:
        return value
    return {}


def _text_list(
    obj: Dict[str, Any],
    key: str,
    path: str,
    errors: List[str],
    non_empty: bool = False,
    non_empty_items: bool = False,
) -> None:
    if key not in obj:
        errors.append(f"{path}: campo obrigatório ausente")
        return
    value = obj[key]
    if not isinstance(value, list):
        errors.append(f"{path}: deve ser uma lista")
        return
    if non_empty and not value:
        errors.append(f"{path}: não pode ser vazia")
    for i, item in enumerate(value):
        if not isinstance(item, str):
            errors.append(f"{path}[{i}]: deve ser texto")
        elif non_empty_items and not item.strip():
            errors.append(f"{path}[{i}]: não pode ser vazio")


def _validate_complexity_list(obj: Dict[str, Any], key: str, errors: List[str], non_empty: bool) -> None:
    path = f"complexity.{key}"
    if key not in obj:
        errors.append(f"{path}: campo obrigatório ausente")
        return
    items = obj[key]
    if not isinstance(items, list):
        errors.append(f"{path}: deve ser uma lista")
        return
    if non_empty and not items:
        errors.append(f"{path}: não pode ser vazia")
    for i, item in enumerate(items):
        item_path = f"{path}[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{item_path}: deve ser um objeto")
            continue
        _require_text(item, "indicator", f"{item_path}.indicator", errors)
        _require_choice(item, "level", f"{item_path}.level", LEVELS, errors)
        _require_text(item, "reason", f"{item_path}.reason", errors)


def _spec_choice(spec: Dict[str, Any], key: str, allowed: Tuple[str, ...], default: str) -> str:
    value = spec.get(key) if isinstance(spec, dict) else None
    return value if isinstance(value, str) and value in allowed else default


def spec_lang(spec: Dict[str, Any]) -> str:
    """Idioma do documento: o campo lang quando válido; senão pt-BR."""
    return _spec_choice(spec, "lang", LANGS, DEFAULT_LANG)


def spec_audience(spec: Dict[str, Any]) -> str:
    """Público do documento: o campo audience quando válido; senão technical."""
    return _spec_choice(spec, "audience", AUDIENCES, DEFAULT_AUDIENCE)


_ACTIVE_LANG: contextvars.ContextVar[str] = contextvars.ContextVar("explain_active_lang", default=DEFAULT_LANG)
_ACTIVE_AUDIENCE: contextvars.ContextVar[str] = contextvars.ContextVar("explain_active_audience", default=DEFAULT_AUDIENCE)


def active_lang() -> str:
    return _ACTIVE_LANG.get()


def active_audience() -> str:
    return _ACTIVE_AUDIENCE.get()


@contextlib.contextmanager
def document_context(spec: Dict[str, Any]) -> Iterator[None]:
    """Ativa o idioma e o público do documento e restaura os anteriores ao sair."""
    lang_token = _ACTIVE_LANG.set(spec_lang(spec))
    audience_token = _ACTIVE_AUDIENCE.set(spec_audience(spec))
    try:
        yield
    finally:
        _ACTIVE_AUDIENCE.reset(audience_token)
        _ACTIVE_LANG.reset(lang_token)


def _check_displayed_text(value: Any, path: str, errors: List[str]) -> None:
    """Rejeita as expressões que chamam o documento de aula em qualquer texto exibido."""
    if isinstance(value, str):
        if LANGUAGE_PATTERNS[active_lang()]["lesson_phrase"].search(value):
            errors.append(f"{path}: não chame o documento de aula; escreva \"{t('label.document_name')}\"")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _check_displayed_text(item, f"{path}[{i}]", errors)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in STRUCTURAL_KEYS:
                _check_displayed_text(item, f"{path}.{key}" if path else key, errors)


def _displayed_strings(value: Any, key: Optional[str] = None) -> Iterable[str]:
    if isinstance(value, str):
        if key not in STRUCTURAL_KEYS:
            yield value
    elif isinstance(value, list):
        for item in value:
            yield from _displayed_strings(item, key)
    elif isinstance(value, dict):
        for name, item in value.items():
            yield from _displayed_strings(item, name)


def _linkable_strings(spec: Dict[str, Any]) -> Iterable[str]:
    """Textos em que o renderizador liga referências: fora perguntas, títulos e índice."""
    for key in ("closing", "provenance", "points"):
        yield from _displayed_strings(spec.get(key), key)
    target = spec.get("target")
    if isinstance(target, dict) and isinstance(target.get("source"), str):
        yield target["source"]
    chapters = spec.get("chapters")
    for chapter in chapters if isinstance(chapters, list) else []:
        if not isinstance(chapter, dict):
            continue
        for key in ("plain", "body", "evidence"):
            yield from _displayed_strings(chapter.get(key), key)
        figures = chapter.get("figures")
        for figure in figures if isinstance(figures, list) else []:
            if isinstance(figure, dict):
                shown = {k: v for k, v in figure.items() if k != "title"}
                if figure.get("type") == "walkthrough" and isinstance(figure.get("steps"), list):
                    shown["steps"] = [
                        {k: v for k, v in step.items() if k != "title"} if isinstance(step, dict) else step for step in figure["steps"]
                    ]
                yield from _displayed_strings(shown)
        interactions = chapter.get("interactive")
        for item in interactions if isinstance(interactions, list) else []:
            if isinstance(item, dict):
                yield from _displayed_strings({k: v for k, v in item.items() if k in ("caption", "description")})


def _validate_references(spec: Dict[str, Any], errors: List[str]) -> List[str]:
    """Valida spec["references"] e devolve os rótulos válidos."""
    if "references" not in spec:
        errors.append("references: campo obrigatório ausente")
        return []
    references = spec["references"]
    if not isinstance(references, list):
        errors.append("references: deve ser uma lista")
        return []
    labels: List[str] = []
    for i, item in enumerate(references):
        path = f"references[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{path}: deve ser um objeto")
            continue
        _require_text(item, "label", f"{path}.label", errors)
        _require_text(item, "url", f"{path}.url", errors)
        if isinstance(item.get("url"), str) and item["url"].strip() and not REFERENCE_URL_RE.fullmatch(item["url"]):
            errors.append(f"{path}.url: deve começar com http:// ou https:// e não ter espaço")
        label = item.get("label")
        if isinstance(label, str) and label.strip() and label != label.strip():
            errors.append(f"{path}.label: não pode ter espaço no início nem no fim")
        elif isinstance(label, str) and label.strip():
            if label in labels:
                errors.append(f"{path}.label: repetido ({label})")
            else:
                labels.append(label)
    if labels:
        shown = list(_linkable_strings(spec))
        for i, item in enumerate(references):
            label = item.get("label") if isinstance(item, dict) else None
            if label in labels and not any(label in text for text in shown):
                errors.append(f"references[{i}].label: não aparece em nenhum texto do documento ({label})")
        _validate_evidence_labels(spec, labels, errors)
    return labels


def _evidence_prefix(item: str) -> Optional[str]:
    if ": " not in item:
        return None
    return item.split(": ", 1)[0].replace("`", "").strip()


def _validate_evidence_labels(spec: Dict[str, Any], labels: List[str], errors: List[str]) -> None:
    chapters = spec.get("chapters")
    if not isinstance(chapters, list):
        return
    for i, chapter in enumerate(chapters):
        evidence = chapter.get("evidence") if isinstance(chapter, dict) else None
        if not isinstance(evidence, list):
            continue
        for j, item in enumerate(evidence):
            prefix = _evidence_prefix(item) if isinstance(item, str) else None
            if prefix and " " not in prefix and ("." in prefix or "/" in prefix) and prefix not in labels:
                errors.append(f"chapters[{i}].evidence[{j}]: o trecho {prefix} precisa existir em references como label")


def _inference_prompt_re() -> "re.Pattern[str]":
    return re.compile(r"^\s*(?:\*\*)?\s*" + re.escape(t("label.inference")) + r"\b", re.IGNORECASE)


def _validate_inference(question: Dict[str, Any], path: str, errors: List[str]) -> None:
    """Valida o campo opcional inference e rejeita o rótulo escrito no enunciado."""
    if "inference" in question:
        value = question["inference"]
        if not isinstance(value, str):
            errors.append(f"{path}.inference: deve ser texto")
        elif not value.strip():
            errors.append(f"{path}.inference: não pode ser vazio")
        elif value != value.strip():
            errors.append(f"{path}.inference: não pode ter espaços nas pontas")
    prompt = question.get("question")
    if isinstance(prompt, str) and _inference_prompt_re().match(prompt):
        errors.append(f"{path}.question: não comece o enunciado com \"{t('label.inference')}\"; use o campo inference")


def _validate_question(question: Any, path: str, errors: List[str]) -> None:
    if not isinstance(question, dict):
        errors.append(f"{path}: deve ser um objeto")
        return
    _require_text(question, "question", f"{path}.question", errors)
    _require_choice(question, "axis", f"{path}.axis", axes_for(active_audience()), errors)
    _validate_inference(question, path, errors)
    options = question.get("options")
    if "options" not in question:
        errors.append(f"{path}.options: campo obrigatório ausente")
        return
    if not isinstance(options, list):
        errors.append(f"{path}.options: deve ser uma lista")
        return
    if not 3 <= len(options) <= 4:
        errors.append(f"{path}.options: deve ter 3 ou 4 itens")
    correct = 0
    for i, option in enumerate(options):
        option_path = f"{path}.options[{i}]"
        if not isinstance(option, dict):
            errors.append(f"{option_path}: deve ser um objeto")
            continue
        _require_text(option, "text", f"{option_path}.text", errors)
        _require_text(option, "explanation", f"{option_path}.explanation", errors)
        if not isinstance(option.get("correct"), bool):
            errors.append(f"{option_path}.correct: deve ser booleano")
        elif option["correct"]:
            correct += 1
    if correct != 1:
        errors.append(f"{path}.options: deve ter exatamente uma opção correta")


def _step_objects(figure: Dict[str, Any], path: str, errors: List[str]) -> List[Any]:
    steps = figure.get("steps")
    if "steps" not in figure:
        errors.append(f"{path}.steps: campo obrigatório ausente")
        return []
    if not isinstance(steps, list):
        errors.append(f"{path}.steps: deve ser uma lista")
        return []
    if not STEP_RANGE[0] <= len(steps) <= STEP_RANGE[1]:
        errors.append(f"{path}.steps: deve ter de {STEP_RANGE[0]} a {STEP_RANGE[1]} passos")
    return steps


def _require_figure_text(obj: Dict[str, Any], key: str, path: str, errors: List[str]) -> None:
    """Texto só de crases passaria por `_require_text`, mas o desenho o deixaria vazio."""
    _require_text(obj, key, path, errors)
    value = obj.get(key)
    if isinstance(value, str) and value.strip() and not value.replace("`", "").strip():
        errors.append(f"{path}: não pode ser só de crases")


def _validate_name_list(
    figure: Dict[str, Any], key: str, value_range: Tuple[int, int], noun: str, path: str, errors: List[str]
) -> List[str]:
    """Valida uma lista de nomes da figura e devolve os válidos."""
    values = figure.get(key)
    if key not in figure:
        errors.append(f"{path}.{key}: campo obrigatório ausente")
        return []
    if not isinstance(values, list):
        errors.append(f"{path}.{key}: deve ser uma lista")
        return []
    if not value_range[0] <= len(values) <= value_range[1]:
        errors.append(f"{path}.{key}: deve ter de {value_range[0]} a {value_range[1]} {noun}")
    names: List[str] = []
    for i, name in enumerate(values):
        if not isinstance(name, str):
            errors.append(f"{path}.{key}[{i}]: deve ser texto")
        elif not name.strip():
            errors.append(f"{path}.{key}[{i}]: não pode ser vazio")
        elif not name.replace("`", "").strip():
            errors.append(f"{path}.{key}[{i}]: não pode ser só de crases")
        elif name in names:
            errors.append(f"{path}.{key}[{i}]: duplicado ({name})")
        else:
            names.append(name)
    return names


def _validate_sequence(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    names = _validate_name_list(figure, "participants", PARTICIPANT_RANGE, "participantes", path, errors)
    for i, step in enumerate(_step_objects(figure, path, errors)):
        step_path = f"{path}.steps[{i}]"
        if not isinstance(step, dict):
            errors.append(f"{step_path}: deve ser um objeto")
            continue
        for key in ("from", "to"):
            if step.get(key) not in names or not isinstance(step.get(key), str):
                errors.append(f"{step_path}.{key}: deve ser um dos participantes")
        _require_figure_text(step, "label", f"{step_path}.label", errors)
        _require_choice(step, "tone", f"{step_path}.tone", TONES, errors)


def _validate_exit_label(owner: Dict[str, Any], key: str, path: str, errors: List[str]) -> None:
    if key not in owner:
        return
    _require_figure_text(owner, key, path, errors)
    if isinstance(owner[key], str) and len(owner[key]) > EXIT_LABEL_MAX_LENGTH:
        errors.append(f"{path}: deve ter no máximo {EXIT_LABEL_MAX_LENGTH} caracteres")


def _validate_decision_text(step: Dict[str, Any], path: str, errors: List[str]) -> None:
    text = step.get("text")
    if not isinstance(text, str) or not text.strip():
        return
    if not text.rstrip().endswith("?"):
        errors.append(f"{path}: passo com branch é uma decisão e deve terminar em \"?\"")
    if len(text.strip()) > DECISION_MAX_LENGTH:
        errors.append(f"{path}: passo com branch deve ter no máximo {DECISION_MAX_LENGTH} caracteres")


def _validate_flow(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    for i, step in enumerate(_step_objects(figure, path, errors)):
        step_path = f"{path}.steps[{i}]"
        if not isinstance(step, dict):
            errors.append(f"{step_path}: deve ser um objeto")
            continue
        _require_figure_text(step, "text", f"{step_path}.text", errors)
        _require_choice(step, "tone", f"{step_path}.tone", TONES, errors)
        _validate_exit_label(step, "next_label", f"{step_path}.next_label", errors)
        branch = step.get("branch")
        if branch is None:
            continue
        if not isinstance(branch, dict):
            errors.append(f"{step_path}.branch: deve ser null ou um objeto")
            continue
        _require_text(branch, "when", f"{step_path}.branch.when", errors)
        _require_figure_text(branch, "text", f"{step_path}.branch.text", errors)
        _require_choice(branch, "tone", f"{step_path}.branch.tone", TONES, errors)
        _validate_exit_label(branch, "label", f"{step_path}.branch.label", errors)
        _validate_decision_text(step, f"{step_path}.text", errors)


def _objects_of(figure: Dict[str, Any], key: str, path: str, errors: List[str]) -> List[Tuple[int, Dict[str, Any]]]:
    """Devolve os objetos da lista figure[key] com o índice; o que não é objeto vira erro."""
    if key not in figure:
        errors.append(f"{path}.{key}: campo obrigatório ausente")
        return []
    if not isinstance(figure[key], list):
        errors.append(f"{path}.{key}: deve ser uma lista")
        return []
    found: List[Tuple[int, Dict[str, Any]]] = []
    for i, item in enumerate(figure[key]):
        if isinstance(item, dict):
            found.append((i, item))
        else:
            errors.append(f"{path}.{key}[{i}]: deve ser um objeto")
    return found


def _validate_bpmn_nodes(figure: Dict[str, Any], lanes: List[str], path: str, errors: List[str]) -> List[Tuple[int, Dict[str, Any]]]:
    """Valida os campos de cada nó e devolve os nós com `id` válido."""
    nodes = _objects_of(figure, "nodes", path, errors)
    if isinstance(figure.get("nodes"), list) and len(figure["nodes"]) > BPMN_NODE_LIMIT:
        errors.append(f"{path}.nodes: deve ter no máximo {BPMN_NODE_LIMIT} nós")
    seen = set()
    valid: List[Tuple[int, Dict[str, Any]]] = []
    for i, node in nodes:
        node_path = f"{path}.nodes[{i}]"
        node_id = node.get("id")
        if not isinstance(node_id, str) or not BPMN_ID_RE.fullmatch(node_id):
            errors.append(f"{node_path}.id: deve começar com letra e ter só letras sem acento, dígitos, _ e -")
        elif node_id in seen:
            errors.append(f"{node_path}.id: duplicado ({node_id})")
        else:
            seen.add(node_id)
            valid.append((i, node))
        _require_choice(node, "kind", f"{node_path}.kind", BPMN_KINDS, errors)
        _require_choice(node, "tone", f"{node_path}.tone", TONES, errors)
        if not isinstance(node.get("lane"), str) or node["lane"] not in lanes:
            errors.append(f"{node_path}.lane: deve ser uma das raias")
    return valid


def _validate_bpmn_flows(figure: Dict[str, Any], ids: Set[str], path: str, errors: List[str]) -> List[Tuple[str, str]]:
    """Valida as ligações e devolve os pares (origem, destino) com os dois nós existentes."""
    pairs: List[Tuple[str, str]] = []
    for i, flow in _objects_of(figure, "flows", path, errors):
        flow_path = f"{path}.flows[{i}]"
        for key in ("from", "to"):
            if not isinstance(flow.get(key), str) or flow[key] not in ids:
                errors.append(f"{flow_path}.{key}: deve ser o id de um nó")
        _require_text(flow, "label", f"{flow_path}.label", errors, allow_empty=True)
        label = flow.get("label")
        if isinstance(label, str) and label.strip():
            _validate_exit_label(flow, "label", f"{flow_path}.label", errors)
        if isinstance(flow.get("from"), str) and flow["from"] in ids and isinstance(flow.get("to"), str) and flow["to"] in ids:
            pair = (flow["from"], flow["to"])
            if pair in pairs:
                errors.append(f"{flow_path}: repete a ligação de {pair[0]} para {pair[1]}")
            pairs.append(pair)
    return pairs


def _validate_bpmn_text(node: Dict[str, Any], exits: int, entries: int, path: str, errors: List[str]) -> None:
    """Valida o texto conforme o papel do nó: decisão é pergunta curta e junção exclusiva pode ficar sem texto."""
    kind = node.get("kind")
    if kind == "exclusive" and exits <= 1 and entries >= 2 and node.get("text") == "":
        return
    _require_figure_text(node, "text", path, errors)
    text = node.get("text")
    if kind == "exclusive" and exits > 1 and isinstance(text, str) and text.strip():
        if not text.rstrip().endswith("?"):
            errors.append(f"{path}: decisão com mais de uma saída deve terminar em \"?\"")
        if len(text.strip()) > DECISION_MAX_LENGTH:
            errors.append(f"{path}: decisão com mais de uma saída deve ter no máximo {DECISION_MAX_LENGTH} caracteres")


def _bpmn_reachable(starts: List[str], pairs: List[Tuple[str, str]]) -> Set[str]:
    reached = set(starts)
    pending = list(starts)
    while pending:
        current = pending.pop()
        for source, target in pairs:
            if source == current and target not in reached:
                reached.add(target)
                pending.append(target)
    return reached


def _bpmn_has_return(starts: List[str], pairs: List[Tuple[str, str]]) -> bool:
    """Diz se alguma ligação volta a um nó que ainda está no caminho em curso."""
    state: Dict[str, str] = {}

    def visit(current: str) -> bool:
        state[current] = "open"
        for source, target in pairs:
            if source != current:
                continue
            if state.get(target) == "open" or (target not in state and visit(target)):
                return True
        state[current] = "done"
        return False

    return any(start not in state and visit(start) for start in starts)


def _validate_bpmn_shape(figure: Dict[str, Any], nodes: List[Tuple[int, Dict[str, Any]]], pairs: List[Tuple[str, str]], starts: List[str], path: str, errors: List[str]) -> None:
    """Recusa a figura linear e a mais larga que a janela comporta. Roda só quando a figura não tem outros erros, porque usa o layout."""
    branching = any(
        node.get("kind") in ("exclusive", "parallel") and sum(1 for source, _ in pairs if source == node["id"]) > 1
        for _, node in nodes
    )
    if not branching and not _bpmn_has_return(starts, pairs):
        errors.append(f"{path}: figura sem decisão, paralelismo ou retorno; use tabela para uma lista linear de etapas")
        return
    width = _bpmn_layout(figure)["width"]
    if width > BPMN_WIDTH_LIMIT:
        errors.append(f"{path}: a figura tem {width}px de largura, acima do limite de {BPMN_WIDTH_LIMIT}px; reduza as etapas ou use outra notação")


def _validate_bpmn(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    error_count = len(errors)
    lanes = _validate_name_list(figure, "lanes", LANE_RANGE, "raias", path, errors)
    nodes = _validate_bpmn_nodes(figure, lanes, path, errors)
    pairs = _validate_bpmn_flows(figure, {node["id"] for _, node in nodes}, path, errors)
    starts = [node["id"] for _, node in nodes if node.get("kind") == "start"]
    for kind in ("start", "end"):
        if not any(node.get("kind") == kind for _, node in nodes):
            errors.append(f"{path}.nodes: deve ter ao menos um nó do tipo {kind}")
    reached = _bpmn_reachable(starts, pairs)
    for i, node in nodes:
        node_path = f"{path}.nodes[{i}]"
        kind = node.get("kind")
        entries = sum(1 for _, target in pairs if target == node["id"])
        exits = sum(1 for source, _ in pairs if source == node["id"])
        if kind == "start" and entries:
            errors.append(f"{node_path}: início não pode ter entrada")
        if kind == "end" and exits:
            errors.append(f"{node_path}: fim não pode ter saída")
        if kind in ("exclusive", "parallel") and exits < 2 and entries < 2:
            errors.append(f"{node_path}: {kind} precisa de duas saídas ou duas entradas")
        if starts and node["id"] not in reached:
            errors.append(f"{node_path}: não é alcançável a partir de um início")
        _validate_bpmn_text(node, exits, entries, f"{node_path}.text", errors)
    if len(errors) == error_count:
        _validate_bpmn_shape(figure, nodes, pairs, starts, path, errors)


def _figure_items(
    figure: Dict[str, Any], key: str, noun: str, path: str, errors: List[str], id_re: "re.Pattern[str]" = BPMN_ID_RE
) -> Tuple[List[Tuple[int, Dict[str, Any]]], List[str]]:
    """Valida a lista de itens com `id` de uma figura de grafo e devolve os objetos e os ids válidos e únicos."""
    items = _objects_of(figure, key, path, errors)
    if isinstance(figure.get(key), list) and not FIGURE_NODE_RANGE[0] <= len(figure[key]) <= FIGURE_NODE_RANGE[1]:
        errors.append(f"{path}.{key}: deve ter de {FIGURE_NODE_RANGE[0]} a {FIGURE_NODE_RANGE[1]} {noun}")
    ids: List[str] = []
    for i, item in items:
        value = item.get("id")
        if "id" not in item:
            errors.append(f"{path}.{key}[{i}].id: campo obrigatório ausente")
        elif not isinstance(value, str) or not id_re.fullmatch(value):
            errors.append(f"{path}.{key}[{i}].id: deve começar com letra e ter só letras sem acento, dígitos e _" + ("" if id_re is ER_NAME_RE else " ou -"))
        elif value in ids:
            errors.append(f"{path}.{key}[{i}].id: repetido ({value})")
        else:
            ids.append(value)
    return items, ids


def _figure_links(figure: Dict[str, Any], key: str, ids: List[str], noun: str, path: str, errors: List[str]) -> List[Tuple[int, Dict[str, Any]]]:
    """Valida `from` e `to` de cada ligação e devolve as ligações cujas pontas existem."""
    valid = []
    for i, link in _objects_of(figure, key, path, errors):
        known = True
        for end in ("from", "to"):
            if not isinstance(link.get(end), str) or link[end] not in ids:
                errors.append(f"{path}.{key}[{i}].{end}: deve ser o id de um dos {noun}")
                known = False
        if known:
            valid.append((i, link))
    return valid


def _optional_figure_text(obj: Dict[str, Any], key: str, path: str, errors: List[str]) -> None:
    if key in obj:
        _require_figure_text(obj, key, path, errors)


def _optional_choice(obj: Dict[str, Any], key: str, path: str, choices: Any, errors: List[str]) -> None:
    if key in obj:
        _require_choice(obj, key, path, choices, errors)


def _validate_state(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    states, ids = _figure_items(figure, "states", "estados", path, errors)
    for i, state in states:
        _require_figure_text(state, "text", f"{path}.states[{i}].text", errors)
        _optional_choice(state, "tone", f"{path}.states[{i}].tone", TONES, errors)
    initial = figure.get("initial")
    if "initial" not in figure:
        errors.append(f"{path}.initial: campo obrigatório ausente")
    elif not isinstance(initial, str) or initial not in ids:
        errors.append(f"{path}.initial: deve ser o id de um dos estados")
    finals = figure.get("final")
    if "final" not in figure:
        errors.append(f"{path}.final: campo obrigatório ausente")
    elif not isinstance(finals, list):
        errors.append(f"{path}.final: deve ser uma lista")
    else:
        for i, final in enumerate(finals):
            if not isinstance(final, str) or final not in ids:
                errors.append(f"{path}.final[{i}]: deve ser o id de um dos estados")
            elif finals.index(final) != i:
                errors.append(f"{path}.final[{i}]: repetido ({final})")
    links = _figure_links(figure, "transitions", ids, "estados", path, errors)
    for i, link in links:
        _require_figure_text(link, "label", f"{path}.transitions[{i}].label", errors)
    if isinstance(initial, str) and initial in ids:
        reached = _bpmn_reachable([initial], [(link["from"], link["to"]) for _, link in links])
        for i, state in states:
            if state.get("id") in ids and state["id"] not in reached:
                errors.append(f"{path}.states[{i}].id: estado inalcançável a partir de initial ({state['id']})")


def _validate_er_attributes(entity: Dict[str, Any], path: str, errors: List[str]) -> None:
    attributes = entity.get("attributes")
    if "attributes" not in entity:
        errors.append(f"{path}.attributes: campo obrigatório ausente")
        return
    if not isinstance(attributes, list):
        errors.append(f"{path}.attributes: deve ser uma lista")
        return
    if len(attributes) > ER_ATTRIBUTE_LIMIT:
        errors.append(f"{path}.attributes: deve ter no máximo {ER_ATTRIBUTE_LIMIT} atributos")
    for i, attribute in enumerate(attributes):
        attribute_path = f"{path}.attributes[{i}]"
        if not isinstance(attribute, dict):
            errors.append(f"{attribute_path}: deve ser um objeto")
            continue
        for key, pattern in (("type", ER_TYPE_RE), ("name", ER_NAME_RE)):
            if key not in attribute:
                errors.append(f"{attribute_path}.{key}: campo obrigatório ausente")
            elif not isinstance(attribute[key], str) or not pattern.fullmatch(attribute[key]):
                errors.append(f"{attribute_path}.{key}: deve começar com letra e ter só letras sem acento, dígitos e _" + (", ( ) e ," if key == "type" else ""))
        _optional_choice(attribute, "key", f"{attribute_path}.key", ER_KEYS, errors)
        _optional_figure_text(attribute, "comment", f"{attribute_path}.comment", errors)


def _validate_er(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    entities, ids = _figure_items(figure, "entities", "entidades", path, errors, ER_NAME_RE)
    for i, entity in entities:
        _validate_er_attributes(entity, f"{path}.entities[{i}]", errors)
    for i, relation in _figure_links(figure, "relations", ids, "entidades", path, errors):
        relation_path = f"{path}.relations[{i}]"
        _require_choice(relation, "from_card", f"{relation_path}.from_card", tuple(ER_CARDINALITIES), errors)
        _require_choice(relation, "to_card", f"{relation_path}.to_card", tuple(ER_CARDINALITIES), errors)
        _require_figure_text(relation, "label", f"{relation_path}.label", errors)


def _validate_class_members(owner: Dict[str, Any], key: str, path: str, errors: List[str]) -> None:
    members = owner.get(key)
    if key not in owner:
        errors.append(f"{path}.{key}: campo obrigatório ausente")
        return
    if not isinstance(members, list):
        errors.append(f"{path}.{key}: deve ser uma lista")
        return
    if len(members) > CLASS_MEMBER_LIMIT:
        errors.append(f"{path}.{key}: deve ter no máximo {CLASS_MEMBER_LIMIT} itens")
    for i, member in enumerate(members):
        if not isinstance(member, str) or not member.strip():
            errors.append(f"{path}.{key}[{i}]: deve ser um texto não vazio")
        elif CLASS_MEMBER_FORBIDDEN_RE.search(member):
            errors.append(f"{path}.{key}[{i}]: não pode ter {{, }}, ;, aspas, crase nem quebra de linha")
        elif len(member.strip()) > CLASS_MEMBER_MAX_LENGTH:
            errors.append(f"{path}.{key}[{i}]: deve ter no máximo {CLASS_MEMBER_MAX_LENGTH} caracteres")


def _validate_class(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    classes, ids = _figure_items(figure, "classes", "classes", path, errors)
    for i, item in classes:
        item_path = f"{path}.classes[{i}]"
        _optional_figure_text(item, "text", f"{item_path}.text", errors)
        if "stereotype" in item and (not isinstance(item["stereotype"], str) or not CLASS_STEREOTYPE_RE.fullmatch(item["stereotype"])):
            errors.append(f"{item_path}.stereotype: deve ter de 1 a 20 letras sem acento e dígitos, começando com letra")
        elif item.get("stereotype") in CLASS_STEREOTYPE_RESERVED:
            errors.append(f"{item_path}.stereotype: palavra reservada do Mermaid ({item['stereotype']})")
        _validate_class_members(item, "attributes", item_path, errors)
        _validate_class_members(item, "methods", item_path, errors)
    for i, relation in _figure_links(figure, "relations", ids, "classes", path, errors):
        _require_choice(relation, "kind", f"{path}.relations[{i}].kind", tuple(CLASS_KINDS), errors)
        _optional_figure_text(relation, "label", f"{path}.relations[{i}].label", errors)


def _validate_graph_groups(figure: Dict[str, Any], path: str, errors: List[str]) -> List[str]:
    if "groups" not in figure:
        return []
    ids: List[str] = []
    for i, group in _objects_of(figure, "groups", path, errors):
        group_path = f"{path}.groups[{i}]"
        if not isinstance(group.get("id"), str) or not BPMN_ID_RE.fullmatch(group["id"]):
            errors.append(f"{group_path}.id: deve começar com letra e ter só letras sem acento, dígitos, _ e -")
        elif group["id"] in ids:
            errors.append(f"{group_path}.id: repetido ({group['id']})")
        else:
            ids.append(group["id"])
        _require_figure_text(group, "text", f"{group_path}.text", errors)
        if "group" in group:
            errors.append(f"{group_path}.group: grupo não aninha")
    return ids


def _validate_graph(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    _require_choice(figure, "notation", f"{path}.notation", tuple(GRAPH_NOTATIONS), errors)
    group_ids = _validate_graph_groups(figure, path, errors)
    nodes, ids = _figure_items(figure, "nodes", "nós", path, errors)
    for i, node in nodes:
        node_path = f"{path}.nodes[{i}]"
        _require_figure_text(node, "text", f"{node_path}.text", errors)
        _require_choice(node, "shape", f"{node_path}.shape", tuple(GRAPH_SHAPES), errors)
        _optional_choice(node, "tone", f"{node_path}.tone", TONES, errors)
        if "group" in node and (not isinstance(node["group"], str) or node["group"] not in group_ids):
            errors.append(f"{node_path}.group: deve ser o id de um dos grupos")
    for i, edge in _figure_links(figure, "edges", ids, "nós", path, errors):
        _optional_figure_text(edge, "label", f"{path}.edges[{i}].label", errors)
        _optional_choice(edge, "style", f"{path}.edges[{i}].style", GRAPH_STYLES, errors)


def _timeline_clean(text: str) -> str:
    """`:` separa os eventos e `#` abre comentário na sintaxe da linha do tempo: os dois saem do texto."""
    return TIMELINE_DELIMITER_RE.sub("", text).strip()


def _validate_timeline_text(value: Any, max_length: int, path: str, errors: List[str]) -> None:
    holder = {"text": value}
    _require_figure_text(holder, "text", path, errors)
    if isinstance(value, str) and value.strip():
        if not value.replace("`", "").strip() or not _timeline_clean(value).replace("`", "").strip():
            errors.append(f"{path}: precisa ter texto além de `:` e `#`")
        elif len(value.strip()) > max_length:
            errors.append(f"{path}: deve ter no máximo {max_length} caracteres")


def _validate_timeline(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    periods = _objects_of(figure, "periods", path, errors)
    if isinstance(figure.get("periods"), list) and not TIMELINE_PERIOD_RANGE[0] <= len(figure["periods"]) <= TIMELINE_PERIOD_RANGE[1]:
        errors.append(f"{path}.periods: deve ter de {TIMELINE_PERIOD_RANGE[0]} a {TIMELINE_PERIOD_RANGE[1]} períodos")
    for i, period in periods:
        period_path = f"{path}.periods[{i}]"
        if "text" not in period:
            errors.append(f"{period_path}.text: campo obrigatório ausente")
        else:
            _validate_timeline_text(period["text"], TIMELINE_PERIOD_MAX_LENGTH, f"{period_path}.text", errors)
        events = period.get("events")
        if "events" not in period:
            errors.append(f"{period_path}.events: campo obrigatório ausente")
        elif not isinstance(events, list) or not events:
            errors.append(f"{period_path}.events: deve ser uma lista não vazia")
        else:
            if len(events) > TIMELINE_EVENT_LIMIT:
                errors.append(f"{period_path}.events: deve ter no máximo {TIMELINE_EVENT_LIMIT} eventos")
            for k, event in enumerate(events):
                _validate_timeline_text(event, TIMELINE_EVENT_MAX_LENGTH, f"{period_path}.events[{k}]", errors)


def _walkthrough_key(text: str) -> str:
    """Forma comparada de um texto do percurso: a página não mostra a diferença de espaços, então ela não conta como mudança."""
    return " ".join(text.split())


def _walkthrough_changes(previous: Optional[Dict[str, Any]], current: Dict[str, Any]) -> Tuple[Set[Tuple[int, int, int]], List[str]]:
    """Compara duas etapas; a primeira etapa recebe `previous` igual a None e fica sem marcas.

    Devolve as posições marcadas, como (tabela, linha, coluna), com a linha WALKTHROUGH_HEADER_ROW no cabeçalho, e as frases do que saiu.
    A tabela é identificada pelo nome, a coluna pelo nome e a linha pela primeira coluna, então mudança só de ordem não é detectada.
    """
    if previous is None:
        return set(), []
    marks: Set[Tuple[int, int, int]] = set()
    earlier = {_walkthrough_key(table["name"]): table for table in previous["tables"]}
    for table_index, table in enumerate(current["tables"]):
        old = earlier.get(_walkthrough_key(table["name"]))
        old_columns = [_walkthrough_key(column) for column in old["columns"]] if old else []
        old_rows = {_walkthrough_key(row[0]): row for row in old["rows"]} if old else {}
        columns = [_walkthrough_key(column) for column in table["columns"]]
        for column_index, column in enumerate(columns):
            if column not in old_columns:
                marks.add((table_index, WALKTHROUGH_HEADER_ROW, column_index))
        for row_index, row in enumerate(table["rows"]):
            old_row = old_rows.get(_walkthrough_key(row[0]))
            for column_index, value in enumerate(row):
                column = columns[column_index]
                if old_row is None or column not in old_columns or _walkthrough_key(old_row[old_columns.index(column)]) != _walkthrough_key(value):
                    marks.add((table_index, row_index, column_index))
    later = {_walkthrough_key(table["name"]): table for table in current["tables"]}
    gone: List[str] = []
    for table in previous["tables"]:
        now = later.get(_walkthrough_key(table["name"]))
        if now is None:
            gone.append(t("walkthrough.table_gone", table=table["name"]))
            continue
        now_rows = {_walkthrough_key(row[0]) for row in now["rows"]}
        now_columns = {_walkthrough_key(column) for column in now["columns"]}
        gone += [t("walkthrough.row_gone", row=row[0], table=table["name"]) for row in table["rows"] if _walkthrough_key(row[0]) not in now_rows]
        gone += [t("walkthrough.column_gone", column=column, table=table["name"]) for column in table["columns"] if _walkthrough_key(column) not in now_columns]
    return marks, gone


def _validate_walkthrough_length(value: Any, path: str, errors: List[str]) -> None:
    if isinstance(value, str) and len(value.strip()) > WALKTHROUGH_TEXT_MAX_LENGTH:
        errors.append(f"{path}: deve ter no máximo {WALKTHROUGH_TEXT_MAX_LENGTH} caracteres")


def _validate_walkthrough_columns(table: Dict[str, Any], path: str, errors: List[str]) -> None:
    columns = table.get("columns")
    if not isinstance(columns, list):
        _validate_name_list(table, "columns", WALKTHROUGH_COLUMN_RANGE, "colunas", path, errors)
        return
    compared = [_walkthrough_key(column) if isinstance(column, str) else column for column in columns]
    _validate_name_list({"columns": compared}, "columns", WALKTHROUGH_COLUMN_RANGE, "colunas", path, errors)
    for k, column in enumerate(columns):
        _validate_walkthrough_length(column, f"{path}.columns[{k}]", errors)


def _validate_walkthrough_rows(table: Dict[str, Any], path: str, errors: List[str]) -> None:
    if "rows" not in table:
        errors.append(f"{path}.rows: campo obrigatório ausente")
        return
    rows = table["rows"]
    if not isinstance(rows, list):
        errors.append(f"{path}.rows: deve ser uma lista")
        return
    if len(rows) > WALKTHROUGH_ROW_LIMIT:
        errors.append(f"{path}.rows: deve ter no máximo {WALKTHROUGH_ROW_LIMIT} linhas")
    columns = table.get("columns")
    seen: Set[str] = set()
    for i, row in enumerate(rows):
        row_path = f"{path}.rows[{i}]"
        if not isinstance(row, list):
            errors.append(f"{row_path}: deve ser uma lista")
            continue
        if isinstance(columns, list) and len(row) != len(columns):
            errors.append(f"{row_path}: deve ter {len(columns)} células, uma por coluna")
        for k, cell in enumerate(row):
            if isinstance(cell, str):
                _validate_walkthrough_length(cell, f"{row_path}[{k}]", errors)
            else:
                errors.append(f"{row_path}[{k}]: deve ser texto")
        if row and isinstance(row[0], str):
            key = _walkthrough_key(row[0])
            if not key:
                errors.append(f"{row_path}[0]: não pode ser vazia, porque a primeira coluna identifica a linha")
            elif key in seen:
                errors.append(f"{row_path}[0]: repetida ({key}); a primeira coluna identifica a linha")
            seen.add(key)


def _validate_walkthrough_tables(step: Dict[str, Any], path: str, errors: List[str]) -> None:
    tables = _objects_of(step, "tables", path, errors)
    if isinstance(step.get("tables"), list) and not WALKTHROUGH_TABLE_RANGE[0] <= len(step["tables"]) <= WALKTHROUGH_TABLE_RANGE[1]:
        errors.append(f"{path}.tables: deve ter de {WALKTHROUGH_TABLE_RANGE[0]} a {WALKTHROUGH_TABLE_RANGE[1]} tabelas")
    names: Set[str] = set()
    for i, table in tables:
        table_path = f"{path}.tables[{i}]"
        _require_figure_text(table, "name", f"{table_path}.name", errors)
        name = table.get("name")
        if isinstance(name, str):
            _validate_walkthrough_length(name, f"{table_path}.name", errors)
            if _walkthrough_key(name) in names:
                errors.append(f"{table_path}.name: repetido na etapa ({_walkthrough_key(name)})")
            names.add(_walkthrough_key(name))
        _validate_walkthrough_columns(table, table_path, errors)
        _validate_walkthrough_rows(table, table_path, errors)


def _validate_walkthrough(figure: Dict[str, Any], path: str, errors: List[str]) -> None:
    before = len(errors)
    steps = _objects_of(figure, "steps", path, errors)
    if isinstance(figure.get("steps"), list) and not WALKTHROUGH_STEP_RANGE[0] <= len(figure["steps"]) <= WALKTHROUGH_STEP_RANGE[1]:
        errors.append(f"{path}.steps: deve ter de {WALKTHROUGH_STEP_RANGE[0]} a {WALKTHROUGH_STEP_RANGE[1]} etapas")
    for i, step in steps:
        step_path = f"{path}.steps[{i}]"
        _require_figure_text(step, "title", f"{step_path}.title", errors)
        _require_figure_text(step, "note", f"{step_path}.note", errors)
        _validate_walkthrough_tables(step, step_path, errors)
    if len(errors) == before:
        states = figure["steps"]
        if not any(any(_walkthrough_changes(states[i - 1], states[i])) for i in range(1, len(states))):
            errors.append(f"{path}.steps: nenhuma etapa muda o estado; lista de etapas é `flow` ou tabela")


FIGURE_VALIDATORS = {
    "state": _validate_state,
    "er": _validate_er,
    "class": _validate_class,
    "graph": _validate_graph,
    "timeline": _validate_timeline,
    "walkthrough": _validate_walkthrough,
}


def _validate_figure(figure: Any, path: str, errors: List[str]) -> None:
    if not isinstance(figure, dict):
        errors.append(f"{path}: deve ser um objeto")
        return
    _require_choice(figure, "type", f"{path}.type", FIGURE_TYPES, errors)
    _require_text(figure, "title", f"{path}.title", errors)
    _require_text(figure, "caption", f"{path}.caption", errors, allow_empty=True)
    if figure.get("type") == "sequence":
        _validate_sequence(figure, path, errors)
    elif figure.get("type") == "flow":
        _validate_flow(figure, path, errors)
    elif figure.get("type") == "bpmn":
        _validate_bpmn(figure, path, errors)
    elif isinstance(figure.get("type"), str) and figure["type"] in FIGURE_VALIDATORS:
        FIGURE_VALIDATORS[figure["type"]](figure, path, errors)


INTERACTIVE_FORBIDDEN_TERMS = (
    "<iframe",
    "<frame",
    "<object",
    "<embed",
    "<link",
    "<meta",
    "<base",
    "RTCPeerConnection",
    "RTCDataChannel",
    "preconnect",
    "dns-prefetch",
    "prefetch",
)


def _validate_interaction(item: Any, path: str, errors: List[str]) -> None:
    if not isinstance(item, dict):
        errors.append(f"{path}: deve ser um objeto")
        return
    for key in ("title", "description", "js"):
        _require_text(item, key, f"{path}.{key}", errors)
    for key in ("caption", "html", "css"):
        _require_text(item, key, f"{path}.{key}", errors, allow_empty=True)
    for key in ("html", "css", "js"):
        if isinstance(item.get(key), str):
            for term in INTERACTIVE_FORBIDDEN_TERMS:
                pattern = re.escape(term) + (r"(?![\w-])" if term.startswith("<") else "")
                if re.search(pattern, item[key], re.IGNORECASE):
                    errors.append(f"{path}.{key}: não pode conter {term}")
                    break
    code = [item[key] for key in ("html", "css", "js") if isinstance(item.get(key), str)]
    if sum(len(part.encode("utf-8", "surrogatepass")) for part in code) > INTERACTIVE_MAX_BYTES:
        errors.append(f"{path}: html, css e js somam mais de {INTERACTIVE_MAX_BYTES // 1024} KB")


def _validate_interactions(chapter: Dict[str, Any], has_interactive: bool, path: str, errors: List[str]) -> int:
    """Valida chapter["interactive"] e devolve a quantidade de interações."""
    items = chapter.get("interactive", [])
    if not isinstance(items, list):
        errors.append(f"{path}.interactive: deve ser uma lista")
        return 0
    if items and not has_interactive:
        errors.append(f"{path}.interactive: sem interactive em view.formats, deve ser vazia ou ausente")
        return 0
    for k, item in enumerate(items):
        _validate_interaction(item, f"{path}.interactive[{k}]", errors)
    return len(items)


def _normalized_statement(value: Any) -> str:
    return " ".join(value.split()).casefold() if isinstance(value, str) else ""


def _validate_question_list(
    chapter: Dict[str, Any], key: str, path: str, errors: List[str]
) -> List[Tuple[str, Dict[str, Any]]]:
    """Valida chapter[key] e devolve cada pergunta com o caminho do campo."""
    if key not in chapter:
        errors.append(f"{path}.{key}: campo obrigatório ausente")
        return []
    items = chapter[key]
    if not isinstance(items, list):
        errors.append(f"{path}.{key}: deve ser uma lista")
        return []
    found: List[Tuple[str, Dict[str, Any]]] = []
    for j, question in enumerate(items):
        _validate_question(question, f"{path}.{key}[{j}]", errors)
        if isinstance(question, dict):
            found.append((f"{path}.{key}[{j}]", question))
    return found


def _validate_reference_flag(chapter: Dict[str, Any], path: str, errors: List[str]) -> None:
    """Valida chapter["reference"]: booleano opcional; capítulo de consulta não tem pergunta nem é conceito."""
    if "reference" not in chapter:
        return
    if not isinstance(chapter["reference"], bool):
        errors.append(f"{path}.reference: deve ser booleano")
        return
    if not chapter["reference"]:
        return
    if chapter.get("kind") == "concept":
        errors.append(f"{path}.reference: capítulo de consulta não pode ter kind concept; conceito marcado é capítulo próprio")
    for key in ("quiz", "final_quiz"):
        if chapter.get(key):
            errors.append(f"{path}.{key}: capítulo de consulta não pode ter pergunta")


def _is_reference(chapter: Dict[str, Any]) -> bool:
    return chapter.get("reference") is True


def _validate_chapters(
    spec: Dict[str, Any], has_diagram: bool, has_interactive: bool, errors: List[str]
) -> Tuple[List[Tuple[str, Dict[str, Any]]], List[Tuple[str, Dict[str, Any]]], int, int]:
    """Devolve as perguntas iniciais, as finais e os totais de figuras e de interações de todos os capítulos."""
    chapters = spec.get("chapters")
    if "chapters" not in spec:
        errors.append("chapters: campo obrigatório ausente")
        return [], [], 0, 0
    if not isinstance(chapters, list):
        errors.append("chapters: deve ser uma lista")
        return [], [], 0, 0
    if not chapters:
        errors.append("chapters: não pode ser vazia")
    seen_ids = set()
    questions: List[Tuple[str, Dict[str, Any]]] = []
    final_questions: List[Tuple[str, Dict[str, Any]]] = []
    figure_count = 0
    interaction_count = 0
    for i, chapter in enumerate(chapters):
        path = f"chapters[{i}]"
        if not isinstance(chapter, dict):
            errors.append(f"{path}: deve ser um objeto")
            continue
        chapter_id = chapter.get("id")
        if not isinstance(chapter_id, str) or not CHAPTER_ID_RE.match(chapter_id):
            errors.append(f"{path}.id: deve ser texto no formato ^[a-z0-9-]+$")
        elif chapter_id in seen_ids:
            errors.append(f"{path}.id: duplicado ({chapter_id})")
        else:
            seen_ids.add(chapter_id)
        _require_text(chapter, "title", f"{path}.title", errors)
        _require_text(chapter, "body", f"{path}.body", errors)
        if isinstance(chapter.get("body"), str) and _prefixed_attention_blocks(chapter["body"]):
            errors.append(f"{path}.body: não escreva \"{t('label.attention_prefix')}\" no corpo; use points")
        if isinstance(chapter.get("body"), str) and chapter["body"].lstrip().startswith("`"):
            errors.append(f"{path}.body: não pode começar com crase; abra com uma frase em texto comum")
        _require_choice(chapter, "kind", f"{path}.kind", CHAPTER_KINDS, errors)
        _require_text(chapter, "plain", f"{path}.plain", errors, allow_empty=chapter.get("kind") != "concept")
        _validate_reference_flag(chapter, path, errors)
        if isinstance(chapter.get("plain"), str) and "`" in chapter["plain"]:
            errors.append(f"{path}.plain: não pode ter crase nem bloco de código")
        _text_list(chapter, "evidence", f"{path}.evidence", errors)
        figures = chapter.get("figures", [])
        if not isinstance(figures, list):
            errors.append(f"{path}.figures: deve ser uma lista")
        elif figures and not has_diagram:
            errors.append(f"{path}.figures: sem diagram em view.formats, deve ser vazia ou ausente")
        else:
            figure_count += len(figures)
            for k, figure in enumerate(figures):
                _validate_figure(figure, f"{path}.figures[{k}]", errors)
        interaction_count += _validate_interactions(chapter, has_interactive, path, errors)
        questions += _validate_question_list(chapter, "quiz", path, errors)
        final_questions += _validate_question_list(chapter, "final_quiz", path, errors)
    first_reference = next((i for i, chapter in enumerate(chapters) if isinstance(chapter, dict) and _is_reference(chapter)), None)
    if first_reference is not None:
        for i in range(first_reference + 1, len(chapters)):
            if isinstance(chapters[i], dict) and not _is_reference(chapters[i]):
                errors.append(f"chapters[{i}]: capítulo que não é de consulta não pode vir depois de um capítulo de consulta; mova o de consulta para o fim")
    if chapters and all(isinstance(chapter, dict) and _is_reference(chapter) for chapter in chapters):
        errors.append("chapters: ao menos um capítulo não pode ser de consulta")
    return questions, final_questions, figure_count, interaction_count


def _prefixed_attention_blocks(body: str) -> bool:
    """Diz se algum parágrafo ou item de lista do corpo começa com o prefixo de ponto para verificar."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    starts_paragraph = True
    in_fence = False
    in_table = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if in_fence:
            if line.strip() == "```":
                in_fence = False
                starts_paragraph = True
            index += 1
            continue
        if not line.strip():
            starts_paragraph = True
            in_table = False
            index += 1
            continue
        if FENCE_RE.match(line):
            in_fence = True
            index += 1
            continue
        if in_table and "|" in line:
            index += 1
            continue
        in_table = False
        if _is_table_start(lines, index):
            in_table = True
            index += 2
            continue
        item = UL_RE.match(line) or OL_RE.match(line)
        if item:
            candidate, starts_paragraph = item.group(1), True
        else:
            candidate = line if starts_paragraph else ""
            starts_paragraph = False
        if LANGUAGE_PATTERNS[active_lang()]["attention_prefix"].match(candidate.strip()):
            return True
        index += 1
    return False


def _validate_points(spec: Dict[str, Any], errors: List[str]) -> None:
    if "points" not in spec:
        return
    points = spec["points"]
    if not isinstance(points, list):
        errors.append("points: deve ser uma lista")
        return
    chapters = spec.get("chapters")
    ids = {c["id"] for c in chapters if isinstance(c, dict) and isinstance(c.get("id"), str)} if isinstance(chapters, list) else set()
    for i, item in enumerate(points):
        path = f"points[{i}]"
        if not isinstance(item, dict):
            errors.append(f"{path}: deve ser um objeto")
            continue
        chapter = item.get("chapter")
        if not isinstance(chapter, str) or chapter not in ids:
            errors.append(f"{path}.chapter: deve ser o id de um capítulo do documento")
        _require_text(item, "text", f"{path}.text", errors)
        if isinstance(item.get("text"), str) and LANGUAGE_PATTERNS[active_lang()]["attention_prefix"].match(item["text"].strip()):
            errors.append(f"{path}.text: não inclua o prefixo \"{t('label.attention_prefix')}\"; a seção já o indica")


def validate_spec(spec: Any) -> List[str]:
    """Devolve mensagens "caminho.do.campo: problema"; lista vazia quando válido."""
    if not isinstance(spec, dict):
        return ["spec: deve ser um objeto JSON"]
    with document_context(spec):
        return _validate_spec(spec)


def _validate_language_and_audience(spec: Dict[str, Any], errors: List[str]) -> None:
    if "lang" in spec and spec_lang(spec) != spec["lang"]:
        errors.append(f"lang: deve ser um de {', '.join(LANGS)}")
    if "audience" in spec and spec_audience(spec) != spec["audience"]:
        errors.append(f"audience: deve ser um de {', '.join(AUDIENCES)}")
    if spec.get("audience") == "other" or "audience_note" in spec:
        _require_text(spec, "audience_note", "audience_note", errors)


def _validate_spec(spec: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    _validate_language_and_audience(spec, errors)

    if type(spec.get("schema_version")) is not int or spec["schema_version"] != 1:
        errors.append("schema_version: deve ser o inteiro 1")
    _require_text(spec, "title", "title", errors)
    if "short_title" in spec:
        _require_text(spec, "short_title", "short_title", errors)
        if isinstance(spec["short_title"], str) and len(spec["short_title"].split()) > 4:
            errors.append("short_title: deve ter de 1 a 4 palavras")
    _require_text(spec, "one_line", "one_line", errors)
    if isinstance(spec.get("one_line"), str) and "`" in spec["one_line"]:
        errors.append("one_line: não pode ter crase")

    target = _get_object(spec, "target", errors)
    if isinstance(spec.get("target"), dict):
        _require_choice(target, "type", "target.type", TARGET_TYPES, errors)
        _require_text(target, "source", "target.source", errors)
        if target.get("type") in TARGET_TYPES:
            objectives = [objective for (kind, objective) in CLOSING_BY_TARGET if kind == target["type"]]
            _require_choice(target, "objective", "target.objective", objectives, errors)

    _require_choice(spec, "narrative", "narrative", NARRATIVES, errors)

    view = _get_object(spec, "view", errors)
    formats = view.get("formats")
    if isinstance(spec.get("view"), dict):
        if not isinstance(formats, list) or not formats:
            errors.append("view.formats: deve ser uma lista não vazia")
            formats = []
        else:
            for i, item in enumerate(formats):
                if item not in FORMATS or not isinstance(item, str):
                    errors.append(f"view.formats[{i}]: deve ser um de {', '.join(FORMATS)}")

    analysis = _get_object(spec, "analysis", errors)
    if isinstance(spec.get("analysis"), dict):
        _require_text(analysis, "insight", "analysis.insight", errors)
        if isinstance(analysis.get("insight"), str) and "`" in analysis["insight"]:
            errors.append("analysis.insight: não pode ter crase")
        for key in ("problem", "key_decision", "example", "misconception", "objection"):
            _require_text(analysis, key, f"analysis.{key}", errors, allow_empty=True)
        for key in ("mechanism", "limits"):
            _text_list(analysis, key, f"analysis.{key}", errors)

    complexity = _get_object(spec, "complexity", errors)
    if isinstance(spec.get("complexity"), dict):
        _validate_complexity_list(complexity, "preview", errors, non_empty=True)
        _validate_complexity_list(complexity, "final", errors, non_empty=False)

    questions, final_questions, figure_count, interaction_count = _validate_chapters(
        spec,
        isinstance(formats, list) and "diagram" in formats,
        isinstance(formats, list) and "interactive" in formats,
        errors,
    )

    if isinstance(formats, list) and "quiz" in formats and not questions and not final_questions:
        errors.append("chapters: com quiz em view.formats é preciso ao menos uma pergunta em quiz ou em final_quiz")
    if isinstance(formats, list) and "diagram" in formats and not figure_count:
        errors.append("chapters: com diagram em view.formats é preciso ao menos uma figura")
    if isinstance(formats, list) and "interactive" in formats and not interaction_count:
        errors.append("chapters: com interactive em view.formats é preciso ao menos uma interação")
    for label, block in (("quiz", questions), ("final_quiz", final_questions)):
        if len(block) >= 3:
            found = {q.get("axis") for _, q in block if isinstance(q.get("axis"), str)}
            required_axes = required_axes_for(active_audience())
            missing = [a for a in required_axes if a not in found]
            if missing:
                errors.append(
                    f"chapters: as perguntas de {label} devem cobrir todos os eixos, faltam {', '.join(missing)}"
                )
    initial_statements = {_normalized_statement(q.get("question")) for _, q in questions}
    for path, question in final_questions:
        statement = _normalized_statement(question.get("question"))
        if statement and statement in initial_statements:
            errors.append(f"{path}.question: repete o enunciado de uma pergunta de quiz")

    if "pretest" in spec:
        errors.append("pretest: removido; mova as perguntas para chapters[].quiz")

    if spec.get("risk") is not None:
        errors.append("risk: removido; o impacto fora do diff vai no capítulo de consequências")

    closing = _get_object(spec, "closing", errors)
    if isinstance(spec.get("closing"), dict):
        pair = (target.get("type"), target.get("objective"))
        expected = expected_closing(*pair, active_audience()) if all(isinstance(p, str) for p in pair) else None
        if expected is not None and closing.get("kind") != expected:
            errors.append(f"closing.kind: deve ser {expected} para este alvo, objetivo e público")
        elif expected is None and not isinstance(closing.get("kind"), str):
            errors.append("closing.kind: campo obrigatório ausente ou inválido")
        _text_list(closing, "items", "closing.items", errors, non_empty=True)

    provenance = _get_object(spec, "provenance", errors)
    if isinstance(spec.get("provenance"), dict):
        if not isinstance(provenance.get("independent"), bool):
            errors.append("provenance.independent: deve ser booleano")
        _text_list(provenance, "sources_read", "provenance.sources_read", errors, non_empty=True)
        _text_list(provenance, "sources_missing", "provenance.sources_missing", errors)
        if "open_checks" in provenance:
            _text_list(provenance, "open_checks", "provenance.open_checks", errors, non_empty_items=True)
        if "verification" in provenance:
            _require_choice(provenance, "verification", "provenance.verification", VERIFICATION_STATES, errors)

    _validate_points(spec, errors)
    _validate_references(spec, errors)

    for key in ("title", "short_title", "one_line", "target", "chapters", "complexity", "closing", "provenance", "references", "points"):
        if key in spec:
            _check_displayed_text(spec[key], key, errors)
    if isinstance(spec.get("analysis"), dict) and "insight" in spec["analysis"]:
        _check_displayed_text(spec["analysis"]["insight"], "analysis.insight", errors)

    return errors


CODE_SPAN_RE = re.compile(r"`([^`\n]+)`")
SENTINEL_OPEN = "\ue000"
SENTINEL_CLOSE = "\ue001"
PLACEHOLDER_RE = re.compile(SENTINEL_OPEN + r"(\d+)" + SENTINEL_CLOSE)
LINK_RE = re.compile(r"\[([^\[\]\n]+)\]\((https?://[^\s\"'<>()`\ue000\ue001]+)\)")
BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
ITALIC_RE = re.compile(r"(?<![*\w])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![*\w])")
FENCE_RE = re.compile(r"^\s*```([^`]*)$")
LANGUAGE_RE = re.compile(r"^[A-Za-z0-9_+-]+$")
UL_RE = re.compile(r"^\s*-\s+(.*)$")
OL_RE = re.compile(r"^\s*\d+\.\s+(.*)$")
TABLE_SEPARATOR_RE = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def _escape(text: str) -> str:
    return html.escape(text, quote=True)


def _emphasis(text: str) -> str:
    out: List[str] = []
    for index, part in enumerate(BOLD_RE.split(text)):
        if index % 2:
            out.append("<strong>" + _italic(part) + "</strong>")
        else:
            out.append(_italic(part))
    return "".join(out)


def _italic(text: str) -> str:
    escaped = _escape(text)
    return ITALIC_RE.sub(lambda m: "<em>" + m.group(1) + "</em>", escaped)


def _inline(text: str) -> str:
    text = text.replace(SENTINEL_OPEN, "").replace(SENTINEL_CLOSE, "")
    tokens: List[str] = []

    def keep(rendered: str) -> str:
        tokens.append(rendered)
        return SENTINEL_OPEN + str(len(tokens) - 1) + SENTINEL_CLOSE

    text = CODE_SPAN_RE.sub(lambda m: keep("<code>" + _escape(m.group(1)) + "</code>"), text)
    text = LINK_RE.sub(
        lambda m: keep('<a href="' + _escape(m.group(2)) + '"' + LINK_TARGET_ATTRS + ">" + _emphasis(m.group(1)) + "</a>"),
        text,
    )
    rendered = _emphasis(text)
    for _ in range(len(tokens) + 1):
        restored = PLACEHOLDER_RE.sub(lambda m: tokens[int(m.group(1))], rendered)
        if restored == rendered:
            break
        rendered = restored
    return rendered


TAG_RE = re.compile(r"<[^>]*>")
LINK_TARGET_ATTRS = ' target="_blank" rel="noopener noreferrer"'


def _reference_anchor(reference: Dict[str, Any], inner: str) -> str:
    return '<a href="' + _escape(reference["url"]) + '"' + LINK_TARGET_ATTRS + ">" + inner + "</a>"


def _link_references(rendered: str, references: List[Dict[str, Any]]) -> str:
    """Liga as referências declaradas num HTML já gerado, sem tocar em atributos, `a` nem `pre`."""
    if not references:
        return rendered
    by_label = {ref["label"]: ref for ref in references}
    by_short: Dict[str, List[Dict[str, Any]]] = {}
    for label, ref in by_label.items():
        if "/" in label:
            by_short.setdefault(label.rsplit("/", 1)[1], []).append(ref)
    running = sorted((label for label in by_label if "/" not in label), key=len, reverse=True)
    running_re = (
        re.compile(r"(?<!\w)(?:" + "|".join(re.escape(_escape(label)) for label in running) + r")(?!\w)") if running else None
    )
    by_escaped = {_escape(label): ref for label, ref in by_label.items()}

    def link_text(text: str) -> str:
        if running_re is None:
            return text
        return running_re.sub(lambda m: _reference_anchor(by_escaped[m.group(0)], m.group(0)), text)

    def code_reference(name: str) -> Optional[Dict[str, Any]]:
        if name in by_label:
            return by_label[name]
        shorts = by_short.get(name, [])
        return shorts[0] if len(shorts) == 1 else None

    pieces = re.split(r"(<[^>]*>)", rendered)
    out: List[str] = []
    skip = 0
    index = 0
    while index < len(pieces):
        piece = pieces[index]
        if piece.startswith("<") and piece.endswith(">"):
            name = re.match(r"</?\s*([A-Za-z][\w-]*)", piece)
            tag = name.group(1).lower() if name else ""
            closing = piece.startswith("</")
            if tag in ("a", "pre"):
                skip = max(0, skip + (-1 if closing else 1))
            elif tag == "code" and not closing and not skip and index + 2 < len(pieces) and pieces[index + 2].lower() == "</code>":
                reference = code_reference(html.unescape(pieces[index + 1]))
                if reference is not None:
                    out.append(_reference_anchor(reference, piece + pieces[index + 1] + pieces[index + 2]))
                    index += 3
                    continue
            out.append(piece)
        elif skip or (index and pieces[index - 1].lower().startswith("<code") and not pieces[index - 1].endswith("/>")):
            out.append(piece)
        else:
            out.append(link_text(piece))
        index += 1
    return "".join(out)


def _evidence_html(item: str, references: List[Dict[str, Any]]) -> str:
    prefix = _evidence_prefix(item)
    reference = next((ref for ref in references if ref["label"] == prefix), None) if prefix else None
    if reference is None:
        return _inline(item)
    rest = item.split(": ", 1)[1]
    return _reference_anchor(reference, _escape(prefix)) + ": " + _inline(rest)


def _title_inline(text: str) -> str:
    """Formata título de capítulo: negrito, itálico e código; link mostra só o texto."""
    text = text.replace(SENTINEL_OPEN, "").replace(SENTINEL_CLOSE, "")
    tokens: List[str] = []

    def keep(rendered: str) -> str:
        tokens.append(rendered)
        return SENTINEL_OPEN + str(len(tokens) - 1) + SENTINEL_CLOSE

    text = CODE_SPAN_RE.sub(lambda m: keep("<code>" + _escape(m.group(1)) + "</code>"), text)
    text = LINK_RE.sub(lambda m: m.group(1), text)
    rendered = _emphasis(text)
    for _ in range(len(tokens) + 1):
        restored = PLACEHOLDER_RE.sub(lambda m: tokens[int(m.group(1))], rendered)
        if restored == rendered:
            break
        rendered = restored
    return rendered


def _split_row(line: str) -> List[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_table_start(lines: List[str], index: int) -> bool:
    if index + 1 >= len(lines) or "|" not in lines[index]:
        return False
    return bool(TABLE_SEPARATOR_RE.match(lines[index + 1])) and "-" in lines[index + 1] and "|" in lines[index + 1]


def _starts_block(lines: List[str], index: int) -> bool:
    line = lines[index]
    return bool(
        FENCE_RE.match(line) or UL_RE.match(line) or OL_RE.match(line) or _is_table_start(lines, index)
    )


def markdown_to_html(text: Any) -> str:
    """Converte um subconjunto restrito de Markdown em HTML simples, escapando todo o texto."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: List[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        fence = FENCE_RE.match(line)
        if fence:
            language = fence.group(1).strip()
            index += 1
            code: List[str] = []
            while index < len(lines) and lines[index].strip() != "```":
                code.append(lines[index])
                index += 1
            index += 1
            css = ' class="language-' + language + '"' if LANGUAGE_RE.match(language) else ""
            blocks.append("<pre><code" + css + ">" + _escape("\n".join(code)) + "</code></pre>")
            continue
        if _is_table_start(lines, index):
            header = _split_row(lines[index])
            index += 2
            rows: List[List[str]] = []
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                rows.append(_split_row(lines[index]))
                index += 1
            html_out = "<table><thead><tr>" + "".join("<th>" + _inline(c) + "</th>" for c in header) + "</tr></thead>"
            html_out += "<tbody>" + "".join(
                "<tr>" + "".join("<td>" + _inline(c) + "</td>" for c in row) + "</tr>" for row in rows
            ) + "</tbody></table>"
            blocks.append(html_out)
            continue
        for pattern, tag in ((UL_RE, "ul"), (OL_RE, "ol")):
            if pattern.match(line):
                items: List[str] = []
                while index < len(lines) and pattern.match(lines[index]):
                    items.append("<li>" + _inline(pattern.match(lines[index]).group(1).strip()) + "</li>")
                    index += 1
                blocks.append("<" + tag + ">" + "".join(items) + "</" + tag + ">")
                break
        else:
            paragraph = [line.strip()]
            index += 1
            while index < len(lines) and lines[index].strip() and not _starts_block(lines, index):
                paragraph.append(lines[index].strip())
                index += 1
            blocks.append("<p>" + _inline(" ".join(paragraph)) + "</p>")
    return "".join(blocks)


MERMAID_BASE = "https://cdn.jsdelivr.net/npm/mermaid@12.2.0/"
MERMAID_ELK_BASE = "https://cdn.jsdelivr.net/npm/@mermaid-js/layout-elk@1.0.1/"
MERMAID_URL = MERMAID_BASE + "dist/mermaid.esm.min.mjs"
MERMAID_ELK_URL = MERMAID_ELK_BASE + "dist/mermaid-layout-elk.esm.min.mjs"
BPMN_URL = "https://cdn.jsdelivr.net/npm/bpmn-js@18.31.0/dist/bpmn-viewer.production.min.js"
BPMN_INTEGRITY = "sha384-MBiz5xqted8UcsuPCO0bBA9r06e054WJppe0Iyxdu6LNdPmN6roFCPPG2dqe6KTY"
CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"
VIDEO_MEDIA_SRC = "media-src 'self' data:"


def _page_csp(has_mermaid: bool, has_bpmn: bool, has_player: bool = False) -> str:
    """A página só autoriza as bibliotecas das figuras que tem. O `bpmn-js` é um arquivo só, então a CSP nomeia o arquivo.

    Com o player, autoriza o MP4 da pasta da página e a legenda embutida em data:, porque um VTT ao lado não carrega em file://.
    """
    sources = ([MERMAID_BASE, MERMAID_ELK_BASE] if has_mermaid else []) + ([BPMN_URL] if has_bpmn else [])
    policy = CSP
    if sources:
        policy = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline' " + " ".join(sources) + "; img-src data:"
    return (policy + "; " + VIDEO_MEDIA_SRC) if has_player else policy


def format_clock(seconds: float) -> str:
    """Tempo em m:ss, ou h:mm:ss a partir de uma hora, arredondado para o segundo mais próximo."""
    total = int(math.floor(seconds + 0.5))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


TEXTS: Dict[str, Dict[str, str]] = {
    "pt-BR": {
        "label.inference": "Inferência",
        "label.attention_prefix": "Ponto para verificar:",
        "label.document_name": "este documento",
        "label.concept": "Conceito",
        "label.reference": "Consulta",
        "label.plain": "Em termos de negócio",
        "page.toc": "Índice",
        "page.source": "Fonte: {source}",
        "page.open_checks_notice": "Este documento tem verificações em aberto: pontos que a verificação do conteúdo não resolveu.",
        "page.see_list": "Ver a lista.",
        "page.evidence": "Evidências",
        "page.evidence_count": "Evidências ({count})",
        "page.none_recorded": "Nenhuma registrada.",
        "quiz.title": "Perguntas",
        "quiz.final_title": "Perguntas finais",
        "quiz.hint": "Tente responder antes de ler os capítulos. Depois da leitura, você pode refazer as perguntas.",
        "quiz.hint_with_final": "Tente responder antes de ler os capítulos. As perguntas finais avaliam o que você leu.",
        "quiz.final_hint": "Responda depois de ler os capítulos.",
        "quiz.result": "Resultado",
        "quiz.score_one": "{correct} de {total} correta",
        "quiz.score_many": "{correct} de {total} corretas",
        "quiz.answered_one": "Respondida: {answered} de {total}",
        "quiz.answered_many": "Respondidas: {answered} de {total}",
        "quiz.approved": "Todas as respostas certas na última tentativa.",
        "quiz.review_list": "Capítulos a rever",
        "quiz.review_chapter": "Revisar o capítulo: {title}",
        "quiz.retry": "Tentar novamente",
        "quiz.verdict_correct": "Resposta correta.",
        "quiz.verdict_wrong": "Resposta incorreta.",
        "complexity.title": "Complexidade",
        "complexity.summary": "Complexidade: {level}",
        "complexity.preview": "Estimativa prévia",
        "complexity.final": "Avaliação final",
        "complexity.indicator": "Indicador",
        "complexity.level": "Nível",
        "complexity.reason": "Motivo",
        "complexity.previous_level": "Nível prévio",
        "complexity.final_level": "Nível final",
        "complexity.change_reason": "Motivo da mudança",
        "complexity.no_preview": "Sem prévia",
        "level.low": "Baixo",
        "level.medium": "Médio",
        "level.high": "Alto",
        "level.not_estimated": "Não estimado",
        "tone.ok": "Ok",
        "tone.warn": "Atenção",
        "tone.fail": "Falha",
        "figure.from": "De",
        "figure.to": "Para",
        "figure.what_happens": "O que acontece",
        "figure.condition": "Condição",
        "figure.type": "Tipo",
        "figure.label": "Rótulo",
        "figure.relation": "Relação",
        "figure.attribute": "Atributo",
        "figure.flow_when": "Se {when}:",
        "figure.flow_yes": "sim",
        "figure.flow_no": "não",
        "figure.lane": "Raia",
        "figure.bpmn_start": "Início",
        "figure.bpmn_end": "Fim",
        "figure.bpmn_task": "Etapa",
        "figure.bpmn_exclusive": "Decisão",
        "figure.bpmn_parallel": "Paralelo",
        "figure.bpmn_join": "Junção",
        "figure.state": "Estado",
        "figure.role": "Papel",
        "figure.initial": "Inicial",
        "figure.final": "Final",
        "figure.entity": "Entidade",
        "figure.key": "Chave",
        "figure.comment": "Comentário",
        "figure.source_cardinality": "Cardinalidade de origem",
        "figure.target_cardinality": "Cardinalidade de destino",
        "figure.card_one": "um",
        "figure.card_zero_one": "zero ou um",
        "figure.card_many": "muitos",
        "figure.card_one_many": "um ou muitos",
        "figure.class": "Classe",
        "figure.stereotype": "Estereótipo",
        "figure.member": "Membro",
        "figure.method": "Método",
        "figure.class_association": "associação",
        "figure.class_dependency": "dependência",
        "figure.class_inheritance": "herança",
        "figure.class_realization": "realização",
        "figure.class_composition": "composição",
        "figure.class_aggregation": "agregação",
        "figure.group": "Grupo",
        "figure.node": "Nó",
        "figure.shape": "Forma",
        "figure.style": "Estilo",
        "figure.dashed": "Tracejada",
        "figure.solid": "Contínua",
        "figure.notation": "Notação: {notation}.",
        "figure.notation_c4": "C4",
        "figure.notation_dependency": "Dependências",
        "figure.notation_dfd": "Fluxo de dados",
        "figure.notation_deployment": "Implantação",
        "figure.notation_lineage": "Linhagem",
        "figure.notation_concept": "Mapa de conceitos",
        "figure.shape_box": "Caixa",
        "figure.shape_database": "Banco de dados",
        "figure.shape_queue": "Fila",
        "figure.shape_person": "Pessoa",
        "figure.shape_external": "Externo",
        "figure.period": "Período",
        "figure.event": "Evento",
        "walkthrough.count": "Etapa {number} de {total}",
        "walkthrough.go_to": "Ir para a etapa {number}",
        "walkthrough.steps": "Etapas",
        "walkthrough.previous": "Anterior",
        "walkthrough.next": "Próxima",
        "walkthrough.changed": "mudou",
        "walkthrough.table_gone": "Saiu a tabela {table}.",
        "walkthrough.row_gone": "Saiu a linha {row} da tabela {table}.",
        "walkthrough.column_gone": "Saiu a coluna {column} da tabela {table}.",
        "points.title": "Pontos para verificar",
        "points.one": "1 ponto para verificar",
        "points.many": "{count} pontos para verificar",
        "closing.title": "Fechamento",
        "closing.no_items": "Nenhum item registrado.",
        "closing.reading_guide": "Roteiro de leitura do diff",
        "closing.local_checklist": "Checklist de avaliação local",
        "closing.agent_corrections": "Dúvidas e correções para o agente",
        "closing.team_suggestions": "Rascunho de sugestões ao time",
        "closing.agent_decisions": "Decisões para levar ao agente",
        "closing.user_impact": "O que muda para quem usa o sistema",
        "provenance.sources": "Fontes lidas e ausentes",
        "provenance.title": "Proveniência",
        "provenance.not_independent": "A independência não foi garantida neste documento.",
        "provenance.open_checks": "Verificações em aberto",
        "provenance.sources_read": "Fontes lidas",
        "provenance.sources_missing": "Fontes ausentes",
        "confluence.notice": "Esta é uma versão simplificada do documento, sem pontuação nem interatividade.",
        "confluence.open_checks_where": "A lista está na seção Proveniência.",
        "confluence.answer": "Resposta",
        "confluence.correct_answer": "Resposta correta: {text}",
        "confluence.option": "Alternativa: {text}",
        "reader.reference": "(consulta)",
        "reader.figure": "Figura",
        "reader.lanes": "Raias",
        "reader.group": "grupo",
        "reader.notation": "Notação",
        "reader.dashed": "tracejada",
        "reader.interaction": "Interação",
        "video.title": "Vídeo",
        "video.scenes": "Cenas do vídeo",
        "video.missing": "O vídeo {file} não está ao lado desta página.",
        "video.not_generated": "O vídeo deste documento ainda não foi gerado.",
        "video.track": "Português",
        "video.points": "Pontos que mudam a decisão",
        "script.title": "Roteiro do vídeo",
        "script.scene": "Cena {number} de {total}",
        "script.duration": "Duração medida: {duration}",
        "script.estimate": "Tempo estimado de renderização: {duration}",
        "script.final_frame": "Quadro final da cena",
        "script.open_checks": "Verificações em aberto",
        "script.no_audio": "Áudio fora desta pasta",
    },
    "en": {
        "label.inference": "Inference",
        "label.attention_prefix": "Point to check:",
        "label.document_name": "this document",
        "label.concept": "Concept",
        "label.reference": "Reference",
        "label.plain": "In business terms",
        "page.toc": "Contents",
        "page.source": "Source: {source}",
        "page.open_checks_notice": "This document has open checks: points the content check did not resolve.",
        "page.see_list": "See the list.",
        "page.evidence": "Evidence",
        "page.evidence_count": "Evidence ({count})",
        "page.none_recorded": "None recorded.",
        "quiz.title": "Questions",
        "quiz.final_title": "Final questions",
        "quiz.hint": "Try answering before you read the chapters. After reading, you can retake the questions.",
        "quiz.hint_with_final": "Try answering before you read the chapters. The final questions check what you read.",
        "quiz.final_hint": "Answer after reading the chapters.",
        "quiz.result": "Results",
        "quiz.score_one": "{correct} of {total} correct",
        "quiz.score_many": "{correct} of {total} correct",
        "quiz.answered_one": "Answered: {answered} of {total}",
        "quiz.answered_many": "Answered: {answered} of {total}",
        "quiz.approved": "All answers correct on the last attempt.",
        "quiz.review_list": "Chapters to review",
        "quiz.review_chapter": "Review the chapter: {title}",
        "quiz.retry": "Try again",
        "quiz.verdict_correct": "Correct answer.",
        "quiz.verdict_wrong": "Incorrect answer.",
        "complexity.title": "Complexity",
        "complexity.summary": "Complexity: {level}",
        "complexity.preview": "Initial estimate",
        "complexity.final": "Final assessment",
        "complexity.indicator": "Indicator",
        "complexity.level": "Level",
        "complexity.reason": "Reason",
        "complexity.previous_level": "Initial level",
        "complexity.final_level": "Final level",
        "complexity.change_reason": "Reason for the change",
        "complexity.no_preview": "No initial estimate",
        "level.low": "Low",
        "level.medium": "Medium",
        "level.high": "High",
        "level.not_estimated": "Not estimated",
        "tone.ok": "OK",
        "tone.warn": "Warning",
        "tone.fail": "Failure",
        "figure.from": "From",
        "figure.to": "To",
        "figure.what_happens": "What happens",
        "figure.condition": "Condition",
        "figure.type": "Type",
        "figure.label": "Label",
        "figure.relation": "Relationship",
        "figure.attribute": "Attribute",
        "figure.flow_when": "If {when}:",
        "figure.flow_yes": "yes",
        "figure.flow_no": "no",
        "figure.lane": "Lane",
        "figure.bpmn_start": "Start",
        "figure.bpmn_end": "End",
        "figure.bpmn_task": "Task",
        "figure.bpmn_exclusive": "Decision",
        "figure.bpmn_parallel": "Parallel",
        "figure.bpmn_join": "Join",
        "figure.state": "State",
        "figure.role": "Role",
        "figure.initial": "Initial",
        "figure.final": "Final",
        "figure.entity": "Entity",
        "figure.key": "Key",
        "figure.comment": "Comment",
        "figure.source_cardinality": "Source cardinality",
        "figure.target_cardinality": "Target cardinality",
        "figure.card_one": "one",
        "figure.card_zero_one": "zero or one",
        "figure.card_many": "many",
        "figure.card_one_many": "one or many",
        "figure.class": "Class",
        "figure.stereotype": "Stereotype",
        "figure.member": "Member",
        "figure.method": "Method",
        "figure.class_association": "association",
        "figure.class_dependency": "dependency",
        "figure.class_inheritance": "inheritance",
        "figure.class_realization": "realization",
        "figure.class_composition": "composition",
        "figure.class_aggregation": "aggregation",
        "figure.group": "Group",
        "figure.node": "Node",
        "figure.shape": "Shape",
        "figure.style": "Style",
        "figure.dashed": "Dashed",
        "figure.solid": "Solid",
        "figure.notation": "Notation: {notation}.",
        "figure.notation_c4": "C4",
        "figure.notation_dependency": "Dependencies",
        "figure.notation_dfd": "Data flow",
        "figure.notation_deployment": "Deployment",
        "figure.notation_lineage": "Lineage",
        "figure.notation_concept": "Concept map",
        "figure.shape_box": "Box",
        "figure.shape_database": "Database",
        "figure.shape_queue": "Queue",
        "figure.shape_person": "Person",
        "figure.shape_external": "External",
        "figure.period": "Period",
        "figure.event": "Event",
        "walkthrough.count": "Step {number} of {total}",
        "walkthrough.go_to": "Go to step {number}",
        "walkthrough.steps": "Steps",
        "walkthrough.previous": "Previous",
        "walkthrough.next": "Next",
        "walkthrough.changed": "changed",
        "walkthrough.table_gone": "Table {table} was removed.",
        "walkthrough.row_gone": "Row {row} was removed from table {table}.",
        "walkthrough.column_gone": "Column {column} was removed from table {table}.",
        "points.title": "Points to check",
        "points.one": "1 point to check",
        "points.many": "{count} points to check",
        "closing.title": "Wrap-up",
        "closing.no_items": "No items recorded.",
        "closing.reading_guide": "Diff reading guide",
        "closing.local_checklist": "Local evaluation checklist",
        "closing.agent_corrections": "Questions and corrections for the agent",
        "closing.team_suggestions": "Draft suggestions for the team",
        "closing.agent_decisions": "Decisions to bring to the agent",
        "closing.user_impact": "What changes for the people who use the system",
        "provenance.sources": "Sources read and missing",
        "provenance.title": "Provenance",
        "provenance.not_independent": "Independence was not ensured in this document.",
        "provenance.open_checks": "Open checks",
        "provenance.sources_read": "Sources read",
        "provenance.sources_missing": "Missing sources",
        "confluence.notice": "This is a simplified version of the document, without scoring or interactivity.",
        "confluence.open_checks_where": "The list is in the Provenance section.",
        "confluence.answer": "Answer",
        "confluence.correct_answer": "Correct answer: {text}",
        "confluence.option": "Option: {text}",
        "reader.reference": "(reference)",
        "reader.figure": "Figure",
        "reader.lanes": "Lanes",
        "reader.group": "group",
        "reader.notation": "Notation",
        "reader.dashed": "dashed",
        "reader.interaction": "Interaction",
        "video.title": "Video",
        "video.scenes": "Video scenes",
        "video.missing": "The video {file} is not next to this page.",
        "video.not_generated": "The video for this document has not been generated yet.",
        "video.track": "English",
        "video.points": "Points that change the decision",
        "script.title": "Video script",
        "script.scene": "Scene {number} of {total}",
        "script.duration": "Measured duration: {duration}",
        "script.estimate": "Estimated rendering time: {duration}",
        "script.final_frame": "Final frame of the scene",
        "script.open_checks": "Open checks",
        "script.no_audio": "Audio not in this folder",
    },
    "es": {
        "label.inference": "Inferencia",
        "label.attention_prefix": "Punto para verificar:",
        "label.document_name": "este documento",
        "label.concept": "Concepto",
        "label.reference": "Consulta",
        "label.plain": "En términos de negocio",
        "page.toc": "Índice",
        "page.source": "Fuente: {source}",
        "page.open_checks_notice": "Este documento tiene verificaciones pendientes: puntos que la verificación del contenido no resolvió.",
        "page.see_list": "Ver la lista.",
        "page.evidence": "Evidencias",
        "page.evidence_count": "Evidencias ({count})",
        "page.none_recorded": "Ninguna registrada.",
        "quiz.title": "Preguntas",
        "quiz.final_title": "Preguntas finales",
        "quiz.hint": "Intenta responder antes de leer los capítulos. Después de leerlos, puedes volver a responder las preguntas.",
        "quiz.hint_with_final": "Intenta responder antes de leer los capítulos. Las preguntas finales evalúan lo que leíste.",
        "quiz.final_hint": "Responde después de leer los capítulos.",
        "quiz.result": "Resultado",
        "quiz.score_one": "{correct} de {total} correcta",
        "quiz.score_many": "{correct} de {total} correctas",
        "quiz.answered_one": "Respondida: {answered} de {total}",
        "quiz.answered_many": "Respondidas: {answered} de {total}",
        "quiz.approved": "Todas las respuestas correctas en el último intento.",
        "quiz.review_list": "Capítulos para repasar",
        "quiz.review_chapter": "Repasar el capítulo: {title}",
        "quiz.retry": "Intentar de nuevo",
        "quiz.verdict_correct": "Respuesta correcta.",
        "quiz.verdict_wrong": "Respuesta incorrecta.",
        "complexity.title": "Complejidad",
        "complexity.summary": "Complejidad: {level}",
        "complexity.preview": "Estimación previa",
        "complexity.final": "Evaluación final",
        "complexity.indicator": "Indicador",
        "complexity.level": "Nivel",
        "complexity.reason": "Motivo",
        "complexity.previous_level": "Nivel previo",
        "complexity.final_level": "Nivel final",
        "complexity.change_reason": "Motivo del cambio",
        "complexity.no_preview": "Sin estimación previa",
        "level.low": "Bajo",
        "level.medium": "Medio",
        "level.high": "Alto",
        "level.not_estimated": "No estimado",
        "tone.ok": "OK",
        "tone.warn": "Atención",
        "tone.fail": "Fallo",
        "figure.from": "Origen",
        "figure.to": "Destino",
        "figure.what_happens": "Qué sucede",
        "figure.condition": "Condición",
        "figure.type": "Tipo",
        "figure.label": "Etiqueta",
        "figure.relation": "Relación",
        "figure.attribute": "Atributo",
        "figure.flow_when": "Si {when}:",
        "figure.flow_yes": "sí",
        "figure.flow_no": "no",
        "figure.lane": "Carril",
        "figure.bpmn_start": "Inicio",
        "figure.bpmn_end": "Fin",
        "figure.bpmn_task": "Tarea",
        "figure.bpmn_exclusive": "Decisión",
        "figure.bpmn_parallel": "Paralelo",
        "figure.bpmn_join": "Unión",
        "figure.state": "Estado",
        "figure.role": "Rol",
        "figure.initial": "Inicial",
        "figure.final": "Final",
        "figure.entity": "Entidad",
        "figure.key": "Clave",
        "figure.comment": "Comentario",
        "figure.source_cardinality": "Cardinalidad de origen",
        "figure.target_cardinality": "Cardinalidad de destino",
        "figure.card_one": "uno",
        "figure.card_zero_one": "cero o uno",
        "figure.card_many": "muchos",
        "figure.card_one_many": "uno o muchos",
        "figure.class": "Clase",
        "figure.stereotype": "Estereotipo",
        "figure.member": "Miembro",
        "figure.method": "Método",
        "figure.class_association": "asociación",
        "figure.class_dependency": "dependencia",
        "figure.class_inheritance": "herencia",
        "figure.class_realization": "realización",
        "figure.class_composition": "composición",
        "figure.class_aggregation": "agregación",
        "figure.group": "Grupo",
        "figure.node": "Nodo",
        "figure.shape": "Forma",
        "figure.style": "Estilo",
        "figure.dashed": "Discontinua",
        "figure.solid": "Continua",
        "figure.notation": "Notación: {notation}.",
        "figure.notation_c4": "C4",
        "figure.notation_dependency": "Dependencias",
        "figure.notation_dfd": "Flujo de datos",
        "figure.notation_deployment": "Despliegue",
        "figure.notation_lineage": "Linaje",
        "figure.notation_concept": "Mapa de conceptos",
        "figure.shape_box": "Caja",
        "figure.shape_database": "Base de datos",
        "figure.shape_queue": "Cola",
        "figure.shape_person": "Persona",
        "figure.shape_external": "Externo",
        "figure.period": "Período",
        "figure.event": "Evento",
        "walkthrough.count": "Paso {number} de {total}",
        "walkthrough.go_to": "Ir al paso {number}",
        "walkthrough.steps": "Pasos",
        "walkthrough.previous": "Anterior",
        "walkthrough.next": "Siguiente",
        "walkthrough.changed": "cambió",
        "walkthrough.table_gone": "Se quitó la tabla {table}.",
        "walkthrough.row_gone": "Se quitó la fila {row} de la tabla {table}.",
        "walkthrough.column_gone": "Se quitó la columna {column} de la tabla {table}.",
        "points.title": "Puntos para verificar",
        "points.one": "1 punto para verificar",
        "points.many": "{count} puntos para verificar",
        "closing.title": "Cierre",
        "closing.no_items": "Ningún elemento registrado.",
        "closing.reading_guide": "Guía de lectura del diff",
        "closing.local_checklist": "Checklist de evaluación local",
        "closing.agent_corrections": "Dudas y correcciones para el agente",
        "closing.team_suggestions": "Borrador de sugerencias para el equipo",
        "closing.agent_decisions": "Decisiones para llevar al agente",
        "closing.user_impact": "Qué cambia para quienes usan el sistema",
        "provenance.sources": "Fuentes leídas y ausentes",
        "provenance.title": "Procedencia",
        "provenance.not_independent": "La independencia no se garantizó en este documento.",
        "provenance.open_checks": "Verificaciones pendientes",
        "provenance.sources_read": "Fuentes leídas",
        "provenance.sources_missing": "Fuentes ausentes",
        "confluence.notice": "Esta es una versión simplificada del documento, sin puntuación ni interactividad.",
        "confluence.open_checks_where": "La lista está en la sección Procedencia.",
        "confluence.answer": "Respuesta",
        "confluence.correct_answer": "Respuesta correcta: {text}",
        "confluence.option": "Opción: {text}",
        "reader.reference": "(consulta)",
        "reader.figure": "Figura",
        "reader.lanes": "Carriles",
        "reader.group": "grupo",
        "reader.notation": "Notación",
        "reader.dashed": "discontinua",
        "reader.interaction": "Interacción",
        "video.title": "Vídeo",
        "video.scenes": "Escenas del vídeo",
        "video.missing": "El vídeo {file} no está junto a esta página.",
        "video.not_generated": "El vídeo de este documento aún no se ha generado.",
        "video.track": "Español",
        "video.points": "Puntos que cambian la decisión",
        "script.title": "Guion del vídeo",
        "script.scene": "Escena {number} de {total}",
        "script.duration": "Duración medida: {duration}",
        "script.estimate": "Tiempo estimado de renderizado: {duration}",
        "script.final_frame": "Fotograma final de la escena",
        "script.open_checks": "Verificaciones pendientes",
        "script.no_audio": "Audio fuera de esta carpeta",
    },
}


def t(key: str, **values: Any) -> str:
    """Texto fixo no idioma do documento ativo. Só formata quando recebe valores, que entram como dados: chave no texto do usuário sai literal."""
    text = TEXTS[active_lang()][key]
    return text.format(**values) if values else text


LANGUAGE_PATTERNS: Dict[str, Dict[str, "re.Pattern[str]"]] = {
    "pt-BR": {
        "attention_prefix": re.compile(r"^(?:[*_]{1,3}\s*)?pontos?\s+para\s+verificar\s*[*_]{0,3}\s*:", re.IGNORECASE),
        "lesson_phrase": re.compile(r"\b(?:esta|essa|nesta|nessa|desta|dessa)\s+aula\b", re.IGNORECASE),
    },
    "en": {
        "attention_prefix": re.compile(r"^(?:[*_]{1,3}\s*)?points?\s+to\s+check\s*[*_]{0,3}\s*:", re.IGNORECASE),
        "lesson_phrase": re.compile(r"\b(?:this|that)\s+lesson\b", re.IGNORECASE),
    },
    "es": {
        "attention_prefix": re.compile(r"^(?:[*_]{1,3}\s*)?puntos?\s+(?:para|a)\s+verificar\s*[*_]{0,3}\s*:", re.IGNORECASE),
        "lesson_phrase": re.compile(r"\b(?:esta|esa)\s+lecci[oó]n\b", re.IGNORECASE),
    },
}
LEVEL_KEYS = {"low": "level.low", "medium": "level.medium", "high": "level.high", "not_estimated": "level.not_estimated"}
LEVEL_CLASSES = {"low": "low", "medium": "medium", "high": "high", "not_estimated": "not-estimated"}
LEVEL_RANK = {"low": 0, "medium": 1, "high": 2}
INTERACTIVE_CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"
INTERACTIVE_MAX_HEIGHT_PX = 1200

ICON_STROKE = ' fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"'
ICON_PATHS = {
    "insight": '<path d="M8 1.8a4.2 4.2 0 0 0-2.4 7.6c.5.4.8.9.8 1.5v.4h3.2v-.4c0-.6.3-1.1.8-1.5A4.2 4.2 0 0 0 8 1.8z"/><path d="M6.4 13.5h3.2"/>',
    "attention": '<path d="M8 2.2l6.2 11H1.8z"/><path d="M8 6.6v3"/><path d="M8 11.7v.1"/>',
    "correct": '<path d="M3 8.5l3.2 3.2L13 4.8"/>',
    "wrong": '<path d="M4 4l8 8"/><path d="M12 4l-8 8"/>',
}


def _icon(name: str) -> str:
    return (
        '<svg class="icon icon-' + name + '" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false"'
        + ICON_STROKE + ">" + ICON_PATHS[name] + "</svg>"
    )


COLOR_TOKENS_CSS = """
:root {
  color-scheme: light;
  --bg: #ffffff; --fg: #1f2328; --muted: #57606a; --border: #d0d7de; --surface: #f6f8fa;
  --accent: #0a5bb5; --ok: #116329; --bad: #a40e26; --warn-bg: #fff8c5; --warn-fg: #4d3800;
  --low-bg: #dafbe1; --low-fg: #0f5323; --mid-bg: #fff1b8; --mid-fg: #5a3d00; --high-bg: #ffe0dd; --high-fg: #8f0b20;
  --info-bg: #ddf4ff; --attn-bg: #fff8c5; --attn-border: #9a6700;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    color-scheme: dark;
    --bg: #0d1117; --fg: #e6edf3; --muted: #9da7b3; --border: #30363d; --surface: #161b22;
    --accent: #6cb0ff; --ok: #56d364; --bad: #ff7b72; --warn-bg: #3a2d00; --warn-fg: #f2d675;
    --low-bg: #0f2d16; --low-fg: #7ee787; --mid-bg: #3a2d00; --mid-fg: #f2d675; --high-bg: #3d1318; --high-fg: #ffa198;
    --info-bg: #0c2d4a; --attn-bg: #3a2d00; --attn-border: #d29922;
  }
}
:root[data-theme="dark"] {
  color-scheme: dark;
  --bg: #0d1117; --fg: #e6edf3; --muted: #9da7b3; --border: #30363d; --surface: #161b22;
  --accent: #6cb0ff; --ok: #56d364; --bad: #ff7b72; --warn-bg: #3a2d00; --warn-fg: #f2d675;
  --low-bg: #0f2d16; --low-fg: #7ee787; --mid-bg: #3a2d00; --mid-fg: #f2d675; --high-bg: #3d1318; --high-fg: #ffa198;
  --info-bg: #0c2d4a; --attn-bg: #3a2d00; --attn-border: #d29922;
}
"""

PAGE_CSS = COLOR_TOKENS_CSS + """* { box-sizing: border-box; }
[hidden] { display: none !important; }
body {
  margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  overflow-wrap: anywhere;
}
.page { max-width: 46rem; margin: 0 auto; padding: 16px; }
a { color: var(--accent); }
h1 { font-size: 1.75rem; line-height: 1.25; margin: 0.5rem 0; }
h2 { font-size: 1.35rem; line-height: 1.3; margin: 2rem 0 0.5rem; }
h3 { font-size: 1.05rem; margin: 1.25rem 0 0.25rem; }
.summary { font-size: 1.1rem; margin: 0.5rem 0; }
.icon { width: 1em; height: 1em; margin-right: 0.35em; vertical-align: -0.125em; }
.insight { background: var(--info-bg); border-left: 3px solid var(--accent); border-radius: 0 6px 6px 0; padding: 0.5rem 0.75rem; margin: 0.75rem 0; }
.insight .icon { color: var(--accent); }
.source { color: var(--muted); margin: 0.5rem 0; }
.toc { border: 1px solid var(--border); border-radius: 6px; padding: 0.5rem 1rem; margin: 1rem 0; background: var(--surface); }
.toc h2 { font-size: 1rem; margin: 0.25rem 0; }
.toc ol { margin: 0; padding-left: 1.25rem; }
details.chapter { border: 1px solid var(--border); border-radius: 6px; padding: 0.25rem 1rem; margin: 1.5rem 0 0; }
details.chapter summary { cursor: pointer; }
details.chapter summary h2, .chapter > h2 { display: inline; margin: 0; }
.kind { display: inline-block; margin-left: 0.5rem; padding: 0 0.5rem; border: 1px solid var(--accent); border-radius: 999px; color: var(--accent); font-size: 0.8rem; font-weight: 600; vertical-align: 0.15em; }
.plain { background: var(--info-bg); border-left: 3px solid var(--accent); border-radius: 0 6px 6px 0; padding: 0.25rem 0.75rem; margin: 0.75rem 0; }
.plain-label { margin: 0.25rem 0; color: var(--accent); font-size: 0.85rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.03em; }
.attention { background: var(--attn-bg); border-left: 3px solid var(--attn-border); border-radius: 0 6px 6px 0; padding: 0.5rem 0.75rem; }
.attention .icon { color: var(--attn-border); }
.points-mark { margin: 0.75rem 0; }
#pontos-para-verificar p.attention { margin: 0.5rem 0; }
.tag { display: inline-block; padding: 0 0.5rem; border: 1px solid var(--muted); border-radius: 999px; color: var(--muted); font-size: 0.8rem; font-weight: 600; }
details.evidence, details.sources { margin: 0.75rem 0; }
details.evidence summary, details.sources summary { cursor: pointer; font-weight: 600; }
#perguntas, #perguntas-finais, #complexidade { border: 1px solid var(--border); border-radius: 6px; padding: 0.25rem 1rem; margin: 1rem 0; }
#perguntas > summary, #complexidade > summary { cursor: pointer; }
#perguntas > summary h2, #complexidade > summary h2 { display: inline; margin: 0; }
.hint { color: var(--muted); margin: 0.5rem 0; }
.level { display: inline-block; padding: 0 0.5rem; border: 1px solid currentColor; border-radius: 999px; font-weight: 600; white-space: nowrap; }
.level-low { background: var(--low-bg); color: var(--low-fg); }
.level-medium { background: var(--mid-bg); color: var(--mid-fg); }
.level-high { background: var(--high-bg); color: var(--high-fg); }
.level-not-estimated { color: var(--muted); }
code { background: var(--surface); border-radius: 3px; padding: 0.1em 0.3em; font-size: 0.9em; }
pre { white-space: pre; overflow-x: auto; max-width: 100%; background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 0.75rem; }
pre code { background: none; padding: 0; overflow-wrap: normal; }
table { display: block; overflow-x: auto; max-width: 100%; border-collapse: collapse; margin: 0.5rem 0; }
th, td { border: 1px solid var(--border); padding: 0.35rem 0.6rem; text-align: left; vertical-align: top; overflow-wrap: normal; }
th { background: var(--surface); }
.quiz { margin-top: 1rem; }
.question { border: 1px solid var(--border); border-radius: 6px; padding: 0.75rem 1rem; margin: 0.75rem 0; }
.prompt { font-weight: 600; margin: 0 0 0.5rem; }
.question-note { font-size: 0.9rem; font-weight: 400; color: var(--muted); margin: 0 0 0.25rem; }
.options { list-style: none; margin: 0; padding: 0; }
.options li { margin: 0.35rem 0; }
.options label { display: flex; gap: 0.5rem; align-items: baseline; cursor: pointer; }
.explanation { margin: 0.25rem 0 0.5rem 1.5rem; color: var(--muted); }
.explanation p { margin: 0.25rem 0; }
.verdict { font-weight: 600; margin: 0.5rem 0 0.25rem; }
.verdict .icon { display: none; }
.question[data-state="correct"] .verdict .icon-correct, .question[data-state="wrong"] .verdict .icon-wrong { display: inline-block; }
.question[data-state="correct"] .verdict { color: var(--ok); }
.question[data-state="wrong"] .verdict { color: var(--bad); }
.review { margin: 0.25rem 0; }
button { font: inherit; color: var(--fg); background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 0.25rem 0.75rem; cursor: pointer; }
.warning { background: var(--warn-bg); color: var(--warn-fg); border-radius: 6px; padding: 0.5rem 0.75rem; }
figure.figure { margin: 1rem 0; padding: 0.75rem; border: 1px solid var(--border); border-radius: 6px; min-width: 0; }
figure.figure.is-wide { --fig-outer: min(var(--fig-width), calc(100vw - 32px)); width: var(--fig-outer); max-width: none; margin-left: calc((100% - var(--fig-outer)) / 2); }
.fig-title { font-weight: 600; margin: 0 0 0.75rem; }
figcaption { color: var(--muted); font-size: 0.9rem; margin-top: 0.5rem; }
.seq-arrow, .seq-note, .flow-step, .flow-branch { --tone: var(--muted); }
.seq-ok, .flow-ok { --tone: var(--ok); }
.seq-warn, .flow-warn { --tone: var(--attn-border); }
.seq-fail, .flow-fail { --tone: var(--bad); }
.tone-mark { color: var(--tone); font-weight: 700; font-size: 0.85em; white-space: nowrap; }
.tone-mark .icon { margin-right: 0.2em; }
.seq-head { display: grid; grid-template-columns: repeat(var(--cols), minmax(0, 1fr)); }
.seq-name { overflow-wrap: anywhere; margin: 0 0.25rem; padding: 0.25rem 0.4rem; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); text-align: center; font-weight: 600; font-size: 0.9rem; }
.seq { list-style: none; margin: 0; padding: 0; }
.seq-row { display: grid; grid-template-columns: repeat(var(--cols), minmax(0, 1fr)); }
.seq-row > * { grid-row: 1; }
.seq-life { position: relative; }
.seq-life::before { content: ""; position: absolute; left: 50%; top: 0; bottom: 0; border-left: 1px solid var(--muted); }
.seq-route { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
.seq-arrow { position: relative; z-index: 1; align-self: end; margin: 0 calc(50% / var(--span)); padding: 0.5rem 0 1rem; text-align: center; color: var(--tone); }
.seq-label { display: inline-block; padding: 0 0.3rem; background: var(--bg); color: var(--fg); font-size: 0.9rem; }
.seq-arrow::after { content: ""; position: absolute; left: 0; right: 0; bottom: 0.5rem; height: 2px; background: var(--tone); }
.seq-arrow::before { content: ""; position: absolute; bottom: calc(0.5rem - 4px); border: 5px solid transparent; }
.seq-ltr::before { right: 0; border-left: 8px solid var(--tone); border-right: 0; }
.seq-rtl::before { left: 0; border-right: 8px solid var(--tone); border-left: 0; }
.seq-note { position: relative; z-index: 1; align-self: center; margin: 0.5rem 0.25rem; padding: 0.3rem 0.5rem; border: 1px solid var(--tone); border-radius: 6px; background: var(--surface); font-size: 0.9rem; text-align: center; }
.seq-note-right { margin-left: 25%; border-left-width: 4px; text-align: left; }
.seq-note-left { margin-right: 25%; border-right-width: 4px; text-align: right; }
.flow { list-style: none; margin: 0; padding: 0; }
.flow-step { position: relative; }
.flow-col { align-self: stretch; display: flex; flex-direction: column; flex: 0 1 24rem; min-width: 0; }
.flow-link { position: relative; flex: 1 1 1.6rem; min-height: 1.6rem; margin-left: 1.5rem; border-left: 2px solid var(--muted); }
.flow-link::after { content: ""; position: absolute; left: -6px; bottom: 0; border: 5px solid transparent; border-top: 8px solid var(--muted); border-bottom: 0; }
.flow-row { display: flex; align-items: flex-start; }
.flow-box { overflow-wrap: anywhere; padding: 0.5rem 0.75rem; border: 2px solid var(--tone); border-radius: 8px; background: var(--surface); }
.flow-branch { overflow-wrap: anywhere; position: relative; flex: 1 1 12rem; margin-left: 2.5rem; padding: 0.4rem 0.6rem; border: 2px dashed var(--tone); border-radius: 8px; font-size: 0.9rem; }
.flow-branch::before { content: ""; position: absolute; right: 100%; top: 1rem; width: 2.5rem; border-top: 2px solid var(--tone); }
.flow-branch::after { content: ""; position: absolute; right: 100%; top: calc(1rem - 4px); border: 5px solid transparent; border-left: 8px solid var(--tone); border-right: 0; margin-right: -2px; }
.flow-when { font-weight: 600; }
.is-drawn .fig-fallback { display: none; }
.fig-drawn { overflow-x: auto; max-width: 100%; }
.fig-drawn > svg, .fig-drawn .djs-container > svg { display: block; height: auto; margin: 0 auto; }
.fig-drawn .bjs-container { margin: 0 auto; }
.fig-drawn .bjs-breadcrumbs, .fig-drawn .djs-outline { display: none; }
.fig-drawn .bjs-powered-by { right: auto !important; left: 15px; padding: 0 4px; border-radius: 3px; background: #ffffff; }
.fig-drawn .messageText { paint-order: stroke; stroke: var(--bg) !important; stroke-width: 4px; }
.wt-counter, .wt-count { color: var(--muted); font-size: 0.875rem; margin: 0; }
.wt-step-title { font-weight: 600; margin: 0.25rem 0; }
.wt-note { margin: 0 0 0.75rem; }
.is-stepping .wt-step:not(.is-current), .is-stepping .wt-count { display: none; }
figure.walkthrough:not(.is-stepping) .wt-step + .wt-step { margin-top: 1.25rem; padding-top: 1rem; border-top: 1px solid var(--border); }
.wt-table-name { color: var(--muted); font-size: 0.875rem; margin: 0.75rem 0 0.25rem; }
.wt-scroll { overflow-x: auto; max-width: 100%; }
.wt-scroll table { display: table; width: 100%; margin: 0; font-size: 0.9375rem; }
.wt-changed { background: var(--warn-bg); color: var(--warn-fg); font-weight: 600; }
.wt-mark { font-size: 0.75rem; font-weight: 400; white-space: nowrap; }
.wt-mark::before { content: "· "; }
.wt-removed { margin: 0.5rem 0 0; color: var(--muted); font-size: 0.875rem; }
.wt-nav { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem; margin-top: 1rem; }
.wt-numbers { display: flex; flex-wrap: wrap; gap: 0.25rem; margin-left: auto; }
.wt-number { min-width: 2rem; padding: 0.15rem 0.35rem; font-size: 0.8125rem; }
.wt-number[aria-current] { background: var(--accent); border-color: var(--accent); color: var(--bg); }
.wt-nav button:disabled { opacity: 0.45; cursor: default; }
.wt-nav button:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.interactive { margin: 1rem 0; padding: 0.75rem; border: 1px solid var(--border); border-radius: 6px; }
.interactive-frame { display: block; width: 100%; height: 320px; border: 0; }
.interactive-caption { color: var(--muted); font-size: 0.9rem; margin: 0.5rem 0 0; }
.interactive-description { margin: 0.5rem 0 0; }
@media (max-width: 600px) {
  .seq-head, .seq-life { display: none; }
  .seq-row { display: block; margin: 0.4rem 0; padding: 0.25rem 0.6rem; border-left: 3px solid var(--muted); }
  .seq-arrow, .seq-note { display: inline; margin: 0; padding: 0; border: 0; background: none; color: inherit; text-align: left; }
  .seq-arrow::before, .seq-arrow::after { display: none; }
  .seq-label { display: inline; padding: 0; }
  .seq-route { position: static; width: auto; height: auto; overflow: visible; clip-path: none; white-space: normal; font-weight: 600; }
  .flow-row { display: flex; flex-direction: column; }
  .flow-col { display: contents; }
  .flow-link { order: 2; flex: none; min-height: 1.4rem; align-self: flex-start; }
  .flow-box, .flow-branch { flex: none; align-self: stretch; }
  .flow-box { padding: 0.4rem 0.6rem; }
  .flow-branch { order: 1; margin: 0.6rem 0 0 1.5rem; }
  .flow-branch::before { right: auto; left: 1rem; top: -0.6rem; width: 0; height: 0.6rem; border-top: 0; border-left: 2px solid var(--tone); }
  .flow-branch::after { display: none; }
}
@media print {
  :root, :root:not([data-theme="light"]), :root[data-theme="dark"] {
    color-scheme: light;
    --bg: #ffffff; --fg: #000000; --muted: #333333; --border: #999999; --surface: #ffffff;
    --accent: #000000; --ok: #000000; --bad: #000000; --warn-bg: #ffffff; --warn-fg: #000000;
    --low-bg: #ffffff; --low-fg: #000000; --mid-bg: #ffffff; --mid-fg: #000000; --high-bg: #ffffff; --high-fg: #000000;
    --info-bg: #ffffff; --attn-bg: #ffffff; --attn-border: #000000;
  }
  button { display: none !important; }
  pre { white-space: pre-wrap; overflow: visible; }
  figure { break-inside: avoid; }
  figure.figure.is-wide { width: auto; margin-left: 0; }
  .seq-label { background: #ffffff; }
  .is-drawn .fig-fallback { display: block; }
  .fig-drawn { display: none; }
  figure.walkthrough { break-inside: auto; }
  .is-stepping .wt-step:not(.is-current), .is-stepping .wt-count { display: block; }
  .wt-counter, .wt-nav { display: none !important; }
  .wt-scroll { overflow: visible; }
}
"""

PAGE_JS = r"""
(function () {
  'use strict';

  var VERDICTS = __VERDICTS__;

  function openTarget(hash) {
    if (!hash || hash.length < 2) { return; }
    var target = document.getElementById(hash.slice(1));
    if (target && target.tagName === 'DETAILS') { target.open = true; }
  }

  document.addEventListener('click', function (event) {
    var link = event.target.closest ? event.target.closest('a[href^="#"]') : null;
    if (link) { openTarget(link.getAttribute('href')); }
  });
  window.addEventListener('hashchange', function () { openTarget(window.location.hash); });
  openTarget(window.location.hash);

  window.addEventListener('beforeprint', function () {
    document.querySelectorAll('details').forEach(function (details) { details.open = true; });
  });

  function stateOf(question) { return question.getAttribute('data-state'); }

  function setupBlock(block) {
    var questions = Array.prototype.slice.call(block.querySelectorAll('.question'));
    var reviewItems = Array.prototype.slice.call(block.querySelectorAll('[data-review-chapter]'));
    var score = block.querySelector('[data-role="score"]');
    var answeredText = block.querySelector('[data-role="answered"]');
    var approved = block.querySelector('[data-role="approved"]');
    var reviewList = block.querySelector('[data-role="review"]');

    function fill(element, values) {
      var template = element.getAttribute(questions.length === 1 ? 'data-one' : 'data-many');
      element.textContent = template.replace(/\{(correct|answered|total)\}/g, function (match, name) { return values[name]; });
    }

    function refreshResult() {
      var correct = questions.filter(function (q) { return stateOf(q) === 'correct'; }).length;
      var answered = questions.filter(function (q) { return stateOf(q); }).length;
      var values = { correct: correct, answered: answered, total: questions.length };
      fill(score, values);
      fill(answeredText, values);
      approved.hidden = correct !== questions.length;
      var anyWrong = false;
      reviewItems.forEach(function (item) {
        var chapter = item.getAttribute('data-review-chapter');
        var wrong = questions.some(function (q) {
          return q.getAttribute('data-chapter') === chapter && stateOf(q) === 'wrong';
        });
        item.hidden = !wrong;
        anyWrong = anyWrong || wrong;
      });
      reviewList.hidden = !anyWrong;
    }

    questions.forEach(function (question) {
      var inputs = Array.prototype.slice.call(question.querySelectorAll('input[type="radio"]'));
      var verdict = question.querySelector('.verdict');
      var review = question.querySelector('.review');
      var retry = question.querySelector('.retry');

      inputs.forEach(function (input) {
        input.checked = false;
        input.addEventListener('change', function () {
          var isCorrect = input.getAttribute('data-correct') === 'true';
          question.setAttribute('data-state', isCorrect ? 'correct' : 'wrong');
          verdict.querySelector('.verdict-text').textContent = isCorrect ? VERDICTS.correct : VERDICTS.wrong;
          verdict.hidden = false;
          review.hidden = isCorrect;
          retry.hidden = false;
          input.closest('li').querySelector('.explanation').hidden = false;
          inputs.forEach(function (other) { other.disabled = true; });
          retry.focus();
          refreshResult();
        });
      });

      retry.addEventListener('click', function () {
        question.removeAttribute('data-state');
        verdict.hidden = true;
        review.hidden = true;
        retry.hidden = true;
        question.querySelectorAll('.explanation').forEach(function (item) { item.hidden = true; });
        inputs.forEach(function (input) {
          input.checked = false;
          input.disabled = false;
        });
        inputs[0].focus();
        refreshResult();
      });
    });
  }

  document.querySelectorAll('[data-quiz-block]').forEach(setupBlock);
})();
"""


def _page_js() -> str:
    """O veredito sai no idioma da página; o placar vem dos modelos `data-one` e `data-many` de cada elemento."""
    return PAGE_JS.replace("__VERDICTS__", json.dumps({"correct": t("quiz.verdict_correct"), "wrong": t("quiz.verdict_wrong")}))


MERMAID_TONE_TOKENS = {"ok": "--ok", "warn": "--attn-border", "fail": "--bad"}


FIGURE_BASE_JS = r"""
  var MINIMUM_TEXT_PX = 12;

  function token(name) {
    return getComputedStyle(document.documentElement).getPropertyValue('--' + name).trim();
  }

  function figuresWith(selector) {
    return Array.prototype.filter.call(document.querySelectorAll('figure.figure'), function (figure) {
      return figure.querySelector(selector);
    });
  }

  function legibleWidth(svg) {
    var sizes = Array.prototype.map.call(svg.querySelectorAll('text, foreignObject *'), function (element) {
      return parseFloat(getComputedStyle(element).fontSize);
    });
    var smallest = Math.min.apply(null, sizes);
    var width = svg.viewBox.baseVal.width;
    return width && isFinite(smallest) ? Math.ceil(width * MINIMUM_TEXT_PX / smallest) : 0;
  }

  var naturalWidths = new Map();

  function fitFigureWidth(figure, naturalWidth) {
    naturalWidths.set(figure, naturalWidth);
    figure.classList.remove('is-wide');
    figure.style.removeProperty('--fig-width');
    var style = getComputedStyle(figure);
    var frame = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
      + parseFloat(style.borderLeftWidth) + parseFloat(style.borderRightWidth);
    var available = figure.getBoundingClientRect().width;
    var total = Math.ceil(naturalWidth + frame);
    if (available > 0 && total > available) {
      figure.style.setProperty('--fig-width', total + 'px');
      figure.classList.add('is-wide');
    }
  }

  window.addEventListener('resize', function () {
    naturalWidths.forEach(function (width, figure) { fitFigureWidth(figure, width); });
  });

  function holderOf(figure) {
    var holder = figure.querySelector('.fig-drawn');
    if (!holder) {
      holder = document.createElement('div');
      holder.className = 'fig-drawn';
      holder.tabIndex = 0;
      holder.setAttribute('role', 'group');
      holder.setAttribute('aria-label', figure.querySelector('.fig-title').textContent);
      figure.insertBefore(holder, figure.querySelector('.fig-fallback'));
    }
    return holder;
  }

  function redrawOnThemeChange(redraw) {
    window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', redraw);
    new MutationObserver(redraw).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }
"""


MERMAID_JS = r"""
  (function () {
    var figures = figuresWith('.fig-source');
    var drawCount = 0;

    function scaleColours() {
      var colours = {};
      for (var i = 0; i < 12; i += 1) {
        colours['cScale' + i] = token('surface');
        colours['cScaleLabel' + i] = token('fg');
        colours['cScaleInv' + i] = token('muted');
      }
      return colours;
    }

    function mermaidConfig() {
      var variables = {
        startOnLoad: false,
        securityLevel: 'strict',
        suppressErrorRendering: true,
        theme: 'base',
        fontFamily: getComputedStyle(document.body).fontFamily,
        themeVariables: {
          background: token('bg'),
          textColor: token('fg'),
          lineColor: token('muted'),
          primaryColor: token('surface'),
          primaryTextColor: token('fg'),
          primaryBorderColor: token('muted'),
          secondaryColor: token('surface'),
          tertiaryColor: token('bg'),
          edgeLabelBackground: token('bg'),
          actorBkg: token('surface'),
          actorBorder: token('border'),
          actorTextColor: token('fg'),
          actorLineColor: token('muted'),
          signalColor: token('muted'),
          signalTextColor: token('fg'),
          rowOdd: token('surface'),
          rowEven: token('bg'),
          attributeBackgroundColorOdd: token('surface'),
          attributeBackgroundColorEven: token('bg'),
          fontSize: '16px'
        },
        elk: { nodePlacementStrategy: 'NETWORK_SIMPLEX' },
        flowchart: { wrappingWidth: 200, nodeSpacing: 40, rankSpacing: 40 },
        sequence: { wrap: false, mirrorActors: false, width: 130, actorMargin: 50, diagramMarginX: 8, diagramMarginY: 8 }
      };
      Object.assign(variables.themeVariables, scaleColours());
      return variables;
    }

    function withPageColours(source) {
      return source.replace(/^ *classDef .*$/gm, function (line) {
        return line.replace(/--[a-z-]+/g, function (name) { return token(name.slice(2)); });
      });
    }

    var TONE_TOKENS = __TONE_TOKENS__;

    function paintTones(figure, svg) {
      var tones = figure.querySelector('.fig-source').getAttribute('data-tones');
      if (!tones) { return; }
      tones = tones.split(',');
      var parts = svg.querySelectorAll('[class^="messageLine"], .messageText');
      var lines = Array.prototype.filter.call(parts, function (part) { return part.matches('[class^="messageLine"]'); });
      if (lines.length !== tones.length) { return; }
      var texts = [];
      var step = 0;
      Array.prototype.forEach.call(parts, function (part) {
        var tone = TONE_TOKENS[tones[step]];
        if (part.matches('[class^="messageLine"]')) {
          if (tone) { part.style.stroke = token(tone.slice(2)); }
          texts.forEach(function (text) { if (tone) { text.style.fill = token(tone.slice(2)); } });
          texts = [];
          step += 1;
        } else {
          texts.push(part);
        }
      });
    }

    function draw(mermaid, figure) {
      drawCount += 1;
      return mermaid.render('fig-diagram-' + drawCount, withPageColours(figure.querySelector('.fig-source').textContent))
        .then(function (result) {
          var holder = holderOf(figure);
          holder.innerHTML = result.svg;
          var svg = holder.querySelector('svg');
          svg.style.minWidth = legibleWidth(svg) + 'px';
          fitFigureWidth(figure, svg.viewBox.baseVal.width);
          paintTones(figure, svg);
          figure.classList.add('is-drawn');
        })
        .catch(function (error) {
          var holder = figure.querySelector('.fig-drawn');
          if (holder) { holder.remove(); }
          figure.classList.remove('is-drawn');
          console.error('Figura mantida em HTML e CSS:', error);
        });
    }

    function usesElk(figure) {
      return /^---\nconfig:\n  layout: elk\n---\n/.test(figure.querySelector('.fig-source').textContent);
    }

    function drawAll(mermaid, drawable) {
      mermaid.initialize(mermaidConfig());
      drawable.forEach(function (figure) { draw(mermaid, figure); });
    }

    function loadElk(mermaid) {
      return import('__MERMAID_ELK_URL__').then(
        function (elk) {
          mermaid.registerLayoutLoaders(elk.default);
          return figures;
        },
        function (error) {
          console.error('ELK não carregou; as figuras de fluxo ficam em HTML e CSS:', error);
          return figures.filter(function (figure) { return !usesElk(figure); });
        }
      );
    }

    import('__MERMAID_URL__')
      .then(function (module) {
        var mermaid = module.default;
        return loadElk(mermaid).then(function (drawable) {
          drawAll(mermaid, drawable);
          redrawOnThemeChange(function () { drawAll(mermaid, drawable); });
        });
      })
      .catch(function (error) {
        console.error('Mermaid não carregou; as figuras ficam em HTML e CSS:', error);
      });
  })();
""".replace("__MERMAID_URL__", MERMAID_URL).replace("__MERMAID_ELK_URL__", MERMAID_ELK_URL).replace("__TONE_TOKENS__", json.dumps(MERMAID_TONE_TOKENS))


BPMN_JS = r"""
  (function () {
    var figures = figuresWith('.fig-bpmn');
    var viewers = new Map();

    function viewerOptions() {
      var text = { fontFamily: getComputedStyle(document.body).fontFamily, fontSize: 14, lineHeight: 1.2 };
      return {
        bpmnRenderer: {
          defaultFillColor: token('bg'),
          defaultStrokeColor: token('muted'),
          defaultLabelColor: token('fg')
        },
        textRenderer: { defaultStyle: text, externalStyle: text }
      };
    }

    function withPageColours(source) {
      return source.replace(/bioc:stroke="--([a-z-]+)"/g, function (match, name) {
        return 'bioc:stroke="' + token(name) + '"';
      });
    }

    function discardViewer(figure) {
      if (viewers.has(figure)) {
        viewers.get(figure).destroy();
        viewers.delete(figure);
      }
    }

    function show(figure, viewer) {
      var holder = holderOf(figure);
      discardViewer(figure);
      viewers.set(figure, viewer);
      viewer.attachTo(holder);
      var svg = holder.querySelector('.djs-container > svg');
      svg.removeAttribute('tabindex');
      svg.setAttribute('viewBox', figure.querySelector('.fig-bpmn').getAttribute('data-viewbox'));
      var container = holder.querySelector('.bjs-container');
      container.style.maxWidth = svg.viewBox.baseVal.width + 'px';
      container.style.minWidth = legibleWidth(svg) + 'px';
      figure.classList.add('is-drawn');
    }

    function draw(figure) {
      var viewer = new window.BpmnJS(viewerOptions());
      fitFigureWidth(figure, parseFloat(figure.querySelector('.fig-bpmn').getAttribute('data-viewbox').split(' ')[2]));
      return viewer.importXML(withPageColours(figure.querySelector('.fig-bpmn').textContent))
        .then(function (result) {
          if (result.warnings.length) { throw new Error(result.warnings[0].message); }
          show(figure, viewer);
        })
        .catch(function (error) {
          if (viewers.get(figure) !== viewer) { viewer.destroy(); }
          discardViewer(figure);
          var holder = figure.querySelector('.fig-drawn');
          if (holder) { holder.remove(); }
          figure.classList.remove('is-drawn');
          console.error('Figura mantida em HTML e CSS:', error);
        });
    }

    function drawAll() {
      figures.forEach(draw);
    }

    function loadViewer() {
      return new Promise(function (resolve, reject) {
        var script = document.createElement('script');
        script.src = '__BPMN_URL__';
        script.integrity = '__BPMN_INTEGRITY__';
        script.crossOrigin = 'anonymous';
        script.onload = resolve;
        script.onerror = function () { reject(new Error('__BPMN_URL__')); };
        document.head.appendChild(script);
      });
    }

    loadViewer()
      .then(function () {
        drawAll();
        redrawOnThemeChange(drawAll);
      })
      .catch(function (error) {
        console.error('bpmn-js não carregou; as figuras de processo ficam em HTML e CSS:', error);
      });
  })();
""".replace("__BPMN_URL__", BPMN_URL).replace("__BPMN_INTEGRITY__", BPMN_INTEGRITY)


def _figure_js(has_mermaid: bool, has_bpmn: bool) -> str:
    """Cada biblioteca carrega e falha por conta própria; a página só leva o código das figuras que tem."""
    if not (has_mermaid or has_bpmn):
        return ""
    return (
        "\n(function () {\n  'use strict';\n" + FIGURE_BASE_JS
        + (MERMAID_JS if has_mermaid else "") + (BPMN_JS if has_bpmn else "") + "})();\n"
    )


WALKTHROUGH_JS = r"""
(function () {
  'use strict';

  document.querySelectorAll('figure.walkthrough').forEach(function (figure) {
    var steps = Array.prototype.slice.call(figure.querySelectorAll('.wt-step'));
    var numbers = Array.prototype.slice.call(figure.querySelectorAll('.wt-number'));
    var counter = figure.querySelector('.wt-counter');
    var nav = figure.querySelector('.wt-nav');
    var previous = figure.querySelector('.wt-prev');
    var next = figure.querySelector('.wt-next');
    var current = 0;

    function show(index) {
      var focused = document.activeElement;
      current = index;
      steps.forEach(function (step, position) { step.classList.toggle('is-current', position === index); });
      numbers.forEach(function (number, position) {
        if (position === index) { number.setAttribute('aria-current', 'step'); } else { number.removeAttribute('aria-current'); }
      });
      counter.textContent = steps[index].querySelector('.wt-count').textContent;
      previous.disabled = index === 0;
      next.disabled = index === steps.length - 1;
      if (focused && focused.disabled) { (focused === next ? previous : next).focus(); }
    }

    previous.addEventListener('click', function () { show(current - 1); });
    next.addEventListener('click', function () { show(current + 1); });
    numbers.forEach(function (number, position) {
      number.addEventListener('click', function () { show(position); });
    });

    figure.classList.add('is-stepping');
    show(0);
    counter.hidden = false;
    nav.hidden = false;
  });
})();
"""


INTERACTIVE_JS = r"""
(function () {
  'use strict';

  var MAX_HEIGHT_PX = __MAX_HEIGHT__;
  var frames = Array.prototype.slice.call(document.querySelectorAll('iframe.interactive-frame'));

  window.addEventListener('message', function (event) {
    var frame = frames.filter(function (item) { return item.contentWindow === event.source; })[0];
    var height = event.data && event.data.interactiveHeight;
    if (!frame || typeof height !== 'number' || !(height > 0)) { return; }
    frame.style.height = Math.min(Math.ceil(height), MAX_HEIGHT_PX) + 'px';
  });
})();
""".replace("__MAX_HEIGHT__", str(INTERACTIVE_MAX_HEIGHT_PX))


VIDEO_CSS = """#video video { display: block; width: 100%; height: auto; aspect-ratio: 16 / 9; margin: 0.5rem 0; background: #000000; border-radius: 6px; }
.video-scenes { margin: 0; padding-left: 1.5rem; }
.video-scenes li { margin: 0.25rem 0; }
.video-time { display: inline-block; min-width: 3rem; color: var(--muted); font-variant-numeric: tabular-nums; }
"""

VIDEO_JS = r"""
(function () {
  'use strict';

  var video = document.getElementById('video-player');
  var missing = document.getElementById('video-missing');

  function showMissing() {
    video.hidden = true;
    missing.hidden = false;
  }

  video.addEventListener('error', showMissing);
  if (video.error) { showMissing(); }
})();
"""


INTERACTIVE_HEAD_JS = """
(function () {
  'use strict';

  ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel'].forEach(function (name) {
    delete window[name];
  });

  function report() {
    window.parent.postMessage({ interactiveHeight: document.body.scrollHeight }, '*');
  }

  document.addEventListener('DOMContentLoaded', function () {
    new ResizeObserver(report).observe(document.body);
    report();
  });
  window.addEventListener('load', report);
})();
"""


INTERACTIVE_BASE_CSS = """
* { box-sizing: border-box; }
body {
  display: flow-root; margin: 0; padding: 0.5rem; background: var(--bg); color: var(--fg);
  font: 16px/1.6 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  overflow-wrap: anywhere;
}
a { color: var(--accent); }
code { background: var(--surface); border-radius: 3px; padding: 0.1em 0.3em; font-size: 0.9em; }
button, input, select { font: inherit; color: var(--fg); background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 0.25rem 0.75rem; }
button { cursor: pointer; }
"""


def _shuffled_options(question: Dict[str, Any], rng: random.Random) -> List[Dict[str, Any]]:
    options = list(question["options"])
    rng.shuffle(options)
    return options


def _review_label(chapter_title: str) -> str:
    return t("quiz.review_chapter", title=_title_inline(chapter_title))


def _list_or_note(items: List[str], render: Callable[[str], str], empty_note: str) -> str:
    if not items:
        return "<p>" + _escape(empty_note) + "</p>"
    return "<ul>" + "".join("<li>" + render(item) + "</li>" for item in items) + "</ul>"


def _table(headers: Iterable[str], rows: Iterable[Iterable[str]], raw_columns: Iterable[int] = ()) -> str:
    """Colunas em raw_columns já chegam como HTML seguro; as demais são escapadas."""
    raw = set(raw_columns)
    head = "".join("<th>" + _escape(cell) + "</th>" for cell in headers)
    body = "".join(
        "<tr>" + "".join("<td>" + (cell if n in raw else _escape(cell)) + "</td>" for n, cell in enumerate(row)) + "</tr>" for row in rows
    )
    return "<table><thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table>"


def _level_label(level: str) -> str:
    return t(LEVEL_KEYS[level])


def _level_cell(level: str) -> str:
    return '<span class="level level-' + LEVEL_CLASSES[level] + '">' + _escape(_level_label(level)) + "</span>"


def _highest_level(spec: Dict[str, Any]) -> str:
    """Nível mais alto da complexidade: a avaliação final vale no lugar da prévia do mesmo indicador."""
    levels = {item["indicator"]: item["level"] for item in spec["complexity"]["preview"]}
    levels.update({item["indicator"]: item["level"] for item in spec["complexity"]["final"]})
    estimated = [level for level in levels.values() if level in LEVEL_RANK]
    return max(estimated, key=LEVEL_RANK.__getitem__) if estimated else "not_estimated"


def _complexity_summary(spec: Dict[str, Any]) -> str:
    return t("complexity.summary", level=_level_label(_highest_level(spec)))


def _complexity_tables(spec: Dict[str, Any], styled: bool = False) -> str:
    preview = spec["complexity"]["preview"]
    final = spec["complexity"]["final"]
    level = _level_cell if styled else _level_label
    out = "<h3>" + t("complexity.preview") + "</h3>" + _table(
        (t("complexity.indicator"), t("complexity.level"), t("complexity.reason")),
        ((item["indicator"], level(item["level"]), item["reason"]) for item in preview),
        raw_columns=(1,) if styled else (),
    )
    if final:
        previous = {item["indicator"]: item["level"] for item in preview}
        out += "<h3>" + t("complexity.final") + "</h3>" + _table(
            (t("complexity.indicator"), t("complexity.previous_level"), t("complexity.final_level"), t("complexity.change_reason")),
            (
                (
                    item["indicator"],
                    level(previous[item["indicator"]]) if item["indicator"] in previous else t("complexity.no_preview"),
                    level(item["level"]),
                    item["reason"],
                )
                for item in final
            ),
            raw_columns=(1, 2) if styled else (),
        )
    return out


def _decorate_inference(rendered: str) -> str:
    """Destaca as etiquetas de inferência de um corpo já convertido."""
    word = t("label.inference")
    pattern = re.escape(word)
    return re.sub(
        r"<p>(?:<strong>" + pattern + "</strong>|" + pattern + r")(?=\b|:)",
        lambda match: '<p><span class="tag">' + word + "</span>",
        rendered,
    )


TONE_MARKS = {"ok": "correct", "warn": "attention", "fail": "wrong"}


def _tone_mark(tone: str) -> str:
    """Marca visível do tom: ícone e palavra, para que a cor nunca seja a única informação."""
    if tone not in TONE_MARKS:
        return ""
    return '<span class="tone-mark">' + _icon(TONE_MARKS[tone]) + t("tone." + tone) + "</span> "


def _tone_prefix(tone: str) -> str:
    return t("tone." + tone) + ": " if tone in TONE_MARKS else ""


def _tone_class(prefix: str, tone: str) -> str:
    return "" if tone == "normal" else " " + prefix + "-" + tone


def _html_sequence(figure: Dict[str, Any]) -> str:
    names = figure["participants"]
    count = len(names)
    head = '<div class="seq-head">' + "".join('<span class="seq-name">' + _inline(name) + "</span>" for name in names) + "</div>"
    rows = []
    for step in figure["steps"]:
        start, end = sorted((names.index(step["from"]), names.index(step["to"])))
        route = step["from"] if start == end else step["from"] + " → " + step["to"]
        lifelines = "".join('<span class="seq-life" style="grid-column:' + str(k + 1) + '"></span>' for k in range(count))
        label = '<span class="seq-label">' + _tone_mark(step["tone"]) + _inline(step["label"]) + "</span>"
        if start == end:
            first = start if start + 1 < count else start - 1
            side = "right" if first == start else "left"
            shape = (
                '<div class="seq-note seq-note-' + side + _tone_class("seq", step["tone"]) + '" style="grid-column:'
                + str(first + 1) + " / " + str(first + 3) + '">' + label + "</div>"
            )
        else:
            direction = "seq-ltr" if names.index(step["from"]) < names.index(step["to"]) else "seq-rtl"
            shape = (
                '<div class="seq-arrow ' + direction + _tone_class("seq", step["tone"]) + '" style="grid-column:'
                + str(start + 1) + " / " + str(end + 2) + ";--span:" + str(end - start + 1) + '">' + label + "</div>"
            )
        rows.append(
            '<li class="seq-row"><span class="seq-route">' + _inline(route) + ": </span>" + lifelines + shape + "</li>"
        )
    return '<div style="--cols:' + str(count) + '">' + head + '<ol class="seq">' + "".join(rows) + "</ol></div>"


def _html_flow(figure: Dict[str, Any]) -> str:
    items = []
    last = len(figure["steps"]) - 1
    for number, step in enumerate(figure["steps"]):
        branch = step.get("branch")
        link = '<span class="flow-link"></span>' if number < last else ""
        branch_html = (
            '<div class="flow-branch' + _tone_class("flow", branch["tone"]) + '"><span class="flow-when">'
            + t("figure.flow_when", when=_inline(branch["when"])) + "</span> " + _tone_mark(branch["tone"]) + _inline(branch["text"]) + "</div>"
            if branch
            else ""
        )
        items.append(
            '<li class="flow-step' + _tone_class("flow", step["tone"]) + '"><div class="flow-row"><div class="flow-col"><div class="flow-box">'
            + _tone_mark(step["tone"]) + _inline(step["text"]) + "</div>" + link + "</div>" + branch_html + "</div></li>"
        )
    return '<ol class="flow">' + "".join(items) + "</ol>"


MERMAID_ENTITY_RE = re.compile(r'["%#;<>&]')
MERMAID_LINE_BREAK_RE = re.compile("[\r\n\v\f\x85\u2028\u2029]+")
MERMAID_KEYWORD_RE = re.compile(r"d(?=irection)", re.IGNORECASE)
MERMAID_ENTITY_CODE_RE = re.compile(r"#\d+;")
SEQUENCE_LINE_LENGTH = 30


def _mermaid_text(text: str) -> str:
    """Neutraliza um texto de figura para o código do Mermaid, sem perder a leitura: os códigos de entidade voltam ao caractere no desenho. A palavra `direction` também perde a primeira letra para um código, porque o lexer a lê dentro de qualquer linha."""
    single_line = MERMAID_LINE_BREAK_RE.sub(" ", text.replace("`", ""))
    encoded = MERMAID_ENTITY_RE.sub(lambda match: "#" + str(ord(match.group(0))) + ";", single_line)
    return MERMAID_KEYWORD_RE.sub(lambda match: "#" + str(ord(match.group(0))) + ";", encoded)


def _mermaid_lines(text: str) -> str:
    """Quebra o texto de `sequence` nos espaços, depois de neutralizado, para a quebra nunca cair dentro de um código de entidade. Palavra longa fica inteira."""
    lines: List[str] = []
    current = ""
    for word in _mermaid_text(text).split():
        candidate = current + " " + word if current else word
        if current and len(MERMAID_ENTITY_CODE_RE.sub("x", candidate)) > SEQUENCE_LINE_LENGTH:
            lines.append(current)
            current = word
        else:
            current = candidate
    return "<br/>".join(lines + [current])


def _mermaid_sequence(figure: Dict[str, Any]) -> str:
    ids = {name: "p" + str(number) for number, name in enumerate(figure["participants"])}
    lines = ["sequenceDiagram"]
    lines += ["  participant " + ids[name] + " as " + _mermaid_lines(name) for name in figure["participants"]]
    for step in figure["steps"]:
        arrow = "-x" if step["tone"] == "fail" else "->>"
        lines.append(
            "  " + ids[step["from"]] + arrow + ids[step["to"]] + ": " + _mermaid_lines(_tone_prefix(step["tone"]) + step["label"])
        )
    return "\n".join(lines)


MERMAID_ELK_HEADER = ["---", "config:", "  layout: elk", "---"]


def _mermaid_tone_lines(toned: List[Tuple[str, str]]) -> List[str]:
    """`classDef` e `class` dos nós com tom; o tom `normal` não gera linha."""
    toned = [(node_id, tone) for node_id, tone in toned if tone in MERMAID_TONE_TOKENS]
    class_defs = [
        "  classDef " + tone + " stroke:" + MERMAID_TONE_TOKENS[tone] + ",stroke-width:2px"
        for tone in dict.fromkeys(tone for _, tone in toned)
    ]
    return class_defs + ["  class " + node_id + " " + tone for node_id, tone in toned]


def _mermaid_node(node_id: str, shape: Tuple[str, str], text: str, tone: str) -> str:
    return "  " + node_id + shape[0] + '"' + _mermaid_text(_tone_prefix(tone) + text) + '"' + shape[1]


def _mermaid_link(source: str, target: str, label: Optional[str]) -> str:
    return "  " + source + (" --> " if label is None else ' -->|"' + _mermaid_text(label) + '"| ') + target


def _mermaid_flow(figure: Dict[str, Any]) -> str:
    """Declara o caminho principal antes dos desvios: com o ELK, essa ordem mantém a cadeia de decisões legível."""
    steps = figure["steps"]
    last = len(steps) - 1
    nodes, links, detours = [], [], []
    toned = [("n" + str(number), step["tone"]) for number, step in enumerate(steps)]
    for number, step in enumerate(steps):
        node_id = "n" + str(number)
        branch = step.get("branch")
        if branch:
            shape = ("{", "}")
        elif number in (0, last):
            shape = ("([", "])")
        else:
            shape = ("[", "]")
        nodes.append(_mermaid_node(node_id, shape, step["text"], step["tone"]))
        if number < last:
            label = step.get("next_label", t("figure.flow_yes")) if branch else None
            links.append(_mermaid_link(node_id, "n" + str(number + 1), label))
        if branch:
            detour_id = "b" + str(number)
            detours.append(_mermaid_node(detour_id, ("[", "]"), branch["text"], branch["tone"]))
            detours.append(_mermaid_link(node_id, detour_id, branch.get("label", t("figure.flow_no"))))
            toned.append((detour_id, branch["tone"]))
    return "\n".join(MERMAID_ELK_HEADER + ["flowchart TD"] + nodes + links + detours + _mermaid_tone_lines(toned))


def _mermaid_label(text: str) -> str:
    """Rótulo de ligação sem aspas, em `state` e `class`: o segundo `:` da linha a quebra, então ele também vira código de entidade."""
    return _mermaid_text(text).replace(":", "#58;")


def _numbered_ids(items: List[Dict[str, Any]], prefix: str) -> Dict[str, str]:
    """Os identificadores do Mermaid são gerados, para que nenhuma palavra reservada do texto vire sintaxe."""
    return {item["id"]: prefix + str(number) for number, item in enumerate(items)}


def _mermaid_state(figure: Dict[str, Any]) -> str:
    ids = _numbered_ids(figure["states"], "s")
    lines = MERMAID_ELK_HEADER + ["stateDiagram-v2", "  direction LR"]
    lines += ['  state "' + _mermaid_text(_tone_prefix(state.get("tone", "normal")) + state["text"]) + '" as ' + ids[state["id"]] for state in figure["states"]]
    lines.append("  [*] --> " + ids[figure["initial"]])
    lines += ["  " + ids[link["from"]] + " --> " + ids[link["to"]] + " : " + _mermaid_label(link["label"]) for link in figure["transitions"]]
    lines += ["  " + ids[final] + " --> [*]" for final in figure["final"]]
    return "\n".join(lines + _mermaid_tone_lines([(ids[state["id"]], state.get("tone", "normal")) for state in figure["states"]]))


def _mermaid_er(figure: Dict[str, Any]) -> str:
    ids = _numbered_ids(figure["entities"], "e")
    lines = MERMAID_ELK_HEADER + ["erDiagram"]
    for entity in figure["entities"]:
        head = "  " + ids[entity["id"]] + '["' + entity["id"] + '"]'
        if not entity["attributes"]:
            lines.append(head)
            continue
        lines.append(head + " {")
        for attribute in entity["attributes"]:
            line = "    " + attribute["type"] + " " + attribute["name"]
            if "key" in attribute:
                line += " " + attribute["key"]
            if "comment" in attribute:
                line += ' "' + _mermaid_text(attribute["comment"]) + '"'
            lines.append(line)
        lines.append("  }")
    for relation in figure["relations"]:
        lines.append(
            "  " + ids[relation["from"]] + " " + ER_CARDINALITIES[relation["from_card"]][0] + "--" + ER_CARDINALITIES[relation["to_card"]][1]
            + " " + ids[relation["to"]] + ' : "' + _mermaid_text(relation["label"]) + '"'
        )
    return "\n".join(lines)


def _mermaid_class(figure: Dict[str, Any]) -> str:
    ids = _numbered_ids(figure["classes"], "c")
    lines = MERMAID_ELK_HEADER + ["classDiagram", "  direction LR"]
    for item in figure["classes"]:
        head = "  class " + ids[item["id"]] + '["' + _mermaid_text(item.get("text", item["id"])) + '"]'
        members = item["attributes"] + item["methods"]
        lines.append(head + " {" if members else head)
        lines += ["    " + _mermaid_text(member.strip()) for member in members]
        if members:
            lines.append("  }")
        if "stereotype" in item:
            lines.append("  <<" + item["stereotype"] + ">> " + ids[item["id"]])
    for relation in figure["relations"]:
        label = " : " + _mermaid_label(relation["label"]) if "label" in relation else ""
        lines.append("  " + ids[relation["from"]] + " " + CLASS_KINDS[relation["kind"]] + " " + ids[relation["to"]] + label)
    return "\n".join(lines)


def _mermaid_graph(figure: Dict[str, Any]) -> str:
    ids = _numbered_ids(figure["nodes"], "n")
    group_ids = _numbered_ids(figure.get("groups", []), "g")
    lines = MERMAID_ELK_HEADER + ["flowchart LR"]

    def declare(node: Dict[str, Any], indent: str) -> str:
        opening, closing = GRAPH_SHAPES[node["shape"]]
        return indent + ids[node["id"]] + opening + '"' + _mermaid_text(_tone_prefix(node.get("tone", "normal")) + node["text"]) + '"' + closing

    lines += [declare(node, "  ") for node in figure["nodes"] if "group" not in node]
    for group in figure.get("groups", []):
        members = [node for node in figure["nodes"] if node.get("group") == group["id"]]
        if members:
            lines.append("  subgraph " + group_ids[group["id"]] + '["' + _mermaid_text(group["text"]) + '"]')
            lines += [declare(node, "    ") for node in members]
            lines.append("  end")
    for edge in figure["edges"]:
        arrow = "-.->" if edge.get("style") == "dashed" else "-->"
        label = '|"' + _mermaid_text(edge["label"]) + '"|' if "label" in edge else ""
        lines.append("  " + ids[edge["from"]] + " " + arrow + label + " " + ids[edge["to"]])
    return "\n".join(lines + _mermaid_tone_lines([(ids[node["id"]], node.get("tone", "normal")) for node in figure["nodes"]]))


def _mermaid_timeline_text(text: str) -> str:
    return _mermaid_text(_timeline_clean(text))


def _mermaid_timeline(figure: Dict[str, Any]) -> str:
    """O primeiro caractere do período vira código de entidade, para que nenhuma palavra do texto seja lida como `title`, `section` ou `accDescr`."""
    lines = ["timeline"]
    for period in figure["periods"]:
        first = _timeline_clean(period["text"]).replace("`", "").strip()
        text = "#" + str(ord(first[0])) + ";" + _mermaid_text(first[1:])
        lines.append("  " + text + "".join(" : " + _mermaid_timeline_text(event) for event in period["events"]))
    return "\n".join(lines)


MERMAID_BUILDERS = {
    "state": _mermaid_state,
    "er": _mermaid_er,
    "class": _mermaid_class,
    "graph": _mermaid_graph,
    "timeline": _mermaid_timeline,
}



BPMN_TEXT_INVALID_RE = re.compile("[^\t\x20-퟿-�\U00010000-\U0010ffff]")
BPMN_NAMESPACES = (
    ' xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL"'
    ' xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI"'
    ' xmlns:dc="http://www.omg.org/spec/DD/20100524/DC"'
    ' xmlns:di="http://www.omg.org/spec/DD/20100524/DI"'
    ' xmlns:bioc="http://bpmn.io/schema/bpmn/biocolor/1.0"'
)
BPMN_ELEMENTS = {
    "start": "bpmn:startEvent",
    "end": "bpmn:endEvent",
    "task": "bpmn:task",
    "exclusive": "bpmn:exclusiveGateway",
    "parallel": "bpmn:parallelGateway",
}
BPMN_SHAPE_SIZES = {"start": 36, "end": 36, "exclusive": 50, "parallel": 50}
BPMN_MARGIN = 4
BPMN_MARK_BAND = 48
BPMN_POOL_BAND = 30
BPMN_LANE_BAND = 30
BPMN_COLUMN_WIDTH = 120
BPMN_FIRST_COLUMN_GAP = 16
BPMN_TASK_MIN_HEIGHT = 64
BPMN_TASK_PADDING = 8
BPMN_TEXT_INSET = 5
BPMN_LANE_PADDING = 14
BPMN_LABEL_GAP = 4
BPMN_LINE_HEIGHT = 18
BPMN_CHAR_WIDTH = 7.6
BPMN_TRACK_GAP = 8
BPMN_CHANNEL_MIN = 34
BPMN_CHANNEL_LEAD = 12
BPMN_CHANNEL_TAIL = 14
BPMN_GUTTER_LEAD = 10


def _bpmn_text(text: str) -> str:
    """Texto de figura para um atributo do XML: sem marca de código, em uma linha e só com caracteres que o XML aceita."""
    return BPMN_TEXT_INVALID_RE.sub("", MERMAID_LINE_BREAK_RE.sub(" ", text.replace("`", "")))


def _bpmn_attr(value: str) -> str:
    """Sempre entre aspas duplas, com as aspas do texto em entidade: o texto nunca imita um atributo."""
    return quoteattr(value, {'"': "&quot;"})


def _bpmn_name(node: Dict[str, Any]) -> str:
    return _bpmn_text(_tone_prefix(node["tone"]) + node["text"]) if node["text"].strip() else ""


def _bpmn_line_count(text: str) -> int:
    return max(1, len(textwrap.wrap(text, int((BPMN_COLUMN_WIDTH - 2 * BPMN_TEXT_INSET) / BPMN_CHAR_WIDTH))))


def _bpmn_text_width(text: str) -> int:
    return int(len(_bpmn_text(text)) * BPMN_CHAR_WIDTH) + 6


def _bpmn_columns(figure: Dict[str, Any]) -> Dict[str, int]:
    """Coluna de cada nó: o maior caminho a partir dos inícios. Uma busca em profundidade separa os retornos, e o número fixo de passagens garante o fim."""
    ids = [node["id"] for node in figure["nodes"]]
    pairs = [(flow["from"], flow["to"]) for flow in figure["flows"]]
    state: Dict[str, str] = {}
    returns = set()

    def visit(current: str) -> None:
        state[current] = "open"
        for source, target in pairs:
            if source != current:
                continue
            if state.get(target) == "open":
                returns.add((source, target))
            elif target not in state:
                visit(target)
        state[current] = "done"

    for node in figure["nodes"]:
        if node["kind"] == "start" and node["id"] not in state:
            visit(node["id"])
    columns = dict.fromkeys(ids, 0)
    for _ in ids:
        for source, target in pairs:
            if (source, target) not in returns:
                columns[target] = max(columns[target], columns[source] + 1)
    return columns


def _bpmn_rows(figure: Dict[str, Any], columns: Dict[str, int]) -> Tuple[Dict[str, int], Dict[int, List[int]]]:
    """Linha de cada nó e as linhas de cada raia. Um nó tenta ficar na linha do antecessor da mesma raia, para a ligação sair reta."""
    lane_of = {node["id"]: figure["lanes"].index(node["lane"]) for node in figure["nodes"]}
    taken = set()
    slots: Dict[str, int] = {}
    for node in sorted(figure["nodes"], key=lambda item: columns[item["id"]]):
        node_id = node["id"]
        preferred = [
            slots[flow["from"]]
            for flow in figure["flows"]
            if flow["to"] == node_id and flow["from"] in slots and lane_of[flow["from"]] == lane_of[node_id]
        ]
        slot = next(item for item in itertools.chain(preferred, itertools.count()) if (lane_of[node_id], columns[node_id], item) not in taken)
        taken.add((lane_of[node_id], columns[node_id], slot))
        slots[node_id] = slot
    ordered = sorted({(lane_of[node_id], slot) for node_id, slot in slots.items()})
    lane_rows: Dict[int, List[int]] = {lane: [] for lane in range(len(figure["lanes"]))}
    for row, (lane, _) in enumerate(ordered):
        lane_rows[lane].append(row)
    return {node_id: ordered.index((lane_of[node_id], slot)) for node_id, slot in slots.items()}, lane_rows


def _bpmn_route_kind(source: str, target: str, columns: Dict[str, int], rows: Dict[str, int], occupied: Set[Tuple[int, int]]) -> str:
    """Escolhe o caminho sem atravessar nó, olhando as células entre as colunas da origem e do destino."""
    if columns[target] <= columns[source]:
        return "return"
    between = range(columns[source] + 1, columns[target])

    def free(row: int) -> bool:
        return all((row, column) not in occupied for column in between)

    if rows[source] == rows[target] and free(rows[source]):
        return "straight"
    if free(rows[target]):
        return "near"
    if free(rows[source]):
        return "far"
    return "gutter"


def _bpmn_shown_labels(figure: Dict[str, Any]) -> List[bool]:
    """Diz, por ligação, se o rótulo aparece no desenho: só a primeira de várias com o mesmo rótulo e o mesmo destino."""
    seen = set()
    shown = []
    for flow in figure["flows"]:
        label = flow["label"].strip()
        key = (label, flow["to"])
        shown.append(bool(label) and key not in seen)
        seen.add(key)
    return shown


def _bpmn_node_size(node: Dict[str, Any]) -> Tuple[int, int, int]:
    """Largura, altura e altura do rótulo externo de um nó."""
    name = _bpmn_name(node)
    if node["kind"] == "task":
        height = max(BPMN_TASK_MIN_HEIGHT, _bpmn_line_count(name) * BPMN_LINE_HEIGHT + 2 * BPMN_TASK_PADDING)
        return BPMN_COLUMN_WIDTH, height + height % 2, 0
    size = BPMN_SHAPE_SIZES[node["kind"]]
    return size, size, _bpmn_line_count(name) * BPMN_LINE_HEIGHT if name else 0


def _bpmn_layout(figure: Dict[str, Any]) -> Dict[str, Any]:
    """Calcula as posições do BPMN: colunas pelo maior caminho, linhas pela raia, e canais e corredores entre elas para as ligações ortogonais. Cada ligação tem trilho próprio, salvo as que saem do mesmo nó ou chegam ao mesmo nó."""
    columns = _bpmn_columns(figure)
    rows, lane_rows = _bpmn_rows(figure, columns)
    occupied = {(rows[node_id], column) for node_id, column in columns.items()}
    sizes = {node["id"]: _bpmn_node_size(node) for node in figure["nodes"]}
    column_count = max(columns.values()) + 1
    row_count = max(rows.values()) + 1

    routes = [_bpmn_route_kind(flow["from"], flow["to"], columns, rows, occupied) for flow in figure["flows"]]
    shown = _bpmn_shown_labels(figure)
    channel_tracks: Dict[int, Dict[str, int]] = {column: {} for column in range(column_count)}
    gutter_tracks: Dict[int, Dict[str, int]] = {row: {} for row in range(row_count)}
    channel_labels = dict.fromkeys(range(column_count), 0)
    gutter_labels = dict.fromkeys(range(row_count), 0)
    for flow, route, labeled in zip(figure["flows"], routes, shown):
        source, target = flow["from"], flow["to"]
        if route in ("near", "gutter", "return"):
            tracks = channel_tracks[columns[source]]
            tracks.setdefault("from:" + source, len(tracks))
        if route in ("far", "gutter"):
            tracks = channel_tracks[columns[target] - 1]
            tracks.setdefault("to:" + target, len(tracks))
        if route in ("gutter", "return"):
            tracks = gutter_tracks[rows[target]]
            tracks.setdefault("to:" + target, len(tracks))
        if labeled:
            if route == "return":
                gutter_labels[rows[target]] += 1
            else:
                channel_labels[columns[target] - 1] = max(channel_labels[columns[target] - 1], _bpmn_text_width(flow["label"]))

    column_left: Dict[int, int] = {}
    x = BPMN_MARGIN + BPMN_POOL_BAND + BPMN_LANE_BAND + BPMN_FIRST_COLUMN_GAP
    for column in range(column_count):
        column_left[column] = x
        tracks_width = max(0, len(channel_tracks[column]) - 1) * BPMN_TRACK_GAP
        x += BPMN_COLUMN_WIDTH + max(BPMN_CHANNEL_MIN, BPMN_CHANNEL_LEAD + tracks_width + BPMN_CHANNEL_TAIL + channel_labels[column])

    above = dict.fromkeys(range(row_count), 0)
    below = dict.fromkeys(range(row_count), 0)
    for node_id, (_, height, label_height) in sizes.items():
        above[rows[node_id]] = max(above[rows[node_id]], height // 2)
        below[rows[node_id]] = max(below[rows[node_id]], height // 2 + (label_height + BPMN_LABEL_GAP if label_height else 0))

    center_y: Dict[int, int] = {}
    gutter_top: Dict[int, int] = {}
    lane_boxes: Dict[str, Dict[str, int]] = {}
    pool_x, pool_width = BPMN_MARGIN, x - BPMN_MARGIN
    lane_x = pool_x + BPMN_POOL_BAND
    y = BPMN_MARGIN
    for lane_index, lane_name in enumerate(figure["lanes"]):
        lane_top = y
        for row in lane_rows[lane_index]:
            gutter_top[row] = y
            labels_height = gutter_labels[row] * BPMN_LINE_HEIGHT
            y += BPMN_LANE_PADDING + len(gutter_tracks[row]) * BPMN_TRACK_GAP + labels_height
            center_y[row] = y + above[row]
            y += above[row] + below[row]
        y += BPMN_LANE_PADDING
        y = max(y, lane_top + _bpmn_text_width(lane_name) + 2 * BPMN_LANE_PADDING)
        lane_boxes[lane_name] = {"x": lane_x, "y": lane_top, "width": pool_x + pool_width - lane_x, "height": y - lane_top}

    node_boxes: Dict[str, Dict[str, Any]] = {}
    for node_id, (width, height, label_height) in sizes.items():
        center_x = column_left[columns[node_id]] + BPMN_COLUMN_WIDTH // 2
        cy = center_y[rows[node_id]]
        box: Dict[str, Any] = {"x": center_x - width // 2, "y": cy - height // 2, "width": width, "height": height}
        if label_height:
            box["label"] = {
                "x": center_x - BPMN_COLUMN_WIDTH // 2,
                "y": cy + height // 2 + BPMN_LABEL_GAP,
                "width": BPMN_COLUMN_WIDTH,
                "height": label_height,
            }
        node_boxes[node_id] = box

    def channel_x(column: int, key: str) -> int:
        return column_left[column] + BPMN_COLUMN_WIDTH + BPMN_CHANNEL_LEAD + channel_tracks[column][key] * BPMN_TRACK_GAP

    def gutter_y(row: int, key: str) -> int:
        return gutter_top[row] + BPMN_GUTTER_LEAD + gutter_tracks[row][key] * BPMN_TRACK_GAP

    stacked_left: Dict[str, int] = {}
    stacked_top: Dict[str, int] = {}
    flow_boxes: List[Dict[str, Any]] = []
    for flow, route, labeled in zip(figure["flows"], routes, shown):
        source, target = flow["from"], flow["to"]
        source_box, target_box = node_boxes[source], node_boxes[target]
        out_y = source_box["y"] + source_box["height"] // 2
        in_y = target_box["y"] + target_box["height"] // 2
        start = (source_box["x"] + source_box["width"], out_y)
        end = (target_box["x"], in_y)
        from_key, to_key = "from:" + source, "to:" + target
        if route == "straight":
            points = [start, end]
        elif route == "near":
            track = channel_x(columns[source], from_key)
            points = [start, (track, out_y), (track, in_y), end]
        elif route == "far":
            track = channel_x(columns[target] - 1, to_key)
            points = [start, (track, out_y), (track, in_y), end]
        elif route == "gutter":
            first, second = channel_x(columns[source], from_key), channel_x(columns[target] - 1, to_key)
            lane_y = gutter_y(rows[target], to_key)
            points = [start, (first, out_y), (first, lane_y), (second, lane_y), (second, in_y), end]
        else:
            track = channel_x(columns[source], from_key)
            lane_y = gutter_y(rows[target], to_key)
            top = (target_box["x"] + target_box["width"] // 2, target_box["y"])
            points = [start, (track, out_y), (track, lane_y), (top[0], lane_y), top]
        routed: Dict[str, Any] = {"waypoints": points}
        if labeled:
            width = _bpmn_text_width(flow["label"])
            if route == "return":
                order = stacked_top.get(target, 0)
                stacked_top[target] = order + 1
                routed["label"] = {
                    "x": points[-1][0] + BPMN_LABEL_GAP,
                    "y": gutter_top[rows[target]] + BPMN_GUTTER_LEAD + len(gutter_tracks[rows[target]]) * BPMN_TRACK_GAP + order * BPMN_LINE_HEIGHT,
                    "width": width,
                    "height": BPMN_LINE_HEIGHT,
                }
            else:
                order = stacked_left.get(target, 0)
                stacked_left[target] = order + 1
                routed["label"] = {
                    "x": end[0] - BPMN_LABEL_GAP - width,
                    "y": in_y - BPMN_LABEL_GAP - (order + 1) * BPMN_LINE_HEIGHT,
                    "width": width,
                    "height": BPMN_LINE_HEIGHT,
                }
        flow_boxes.append(routed)

    pool = {"x": pool_x, "y": BPMN_MARGIN, "width": pool_width, "height": y - BPMN_MARGIN}
    return {
        "width": pool_x + pool_width + BPMN_MARGIN,
        "height": y + BPMN_MARGIN + BPMN_MARK_BAND,
        "pool": pool,
        "lanes": lane_boxes,
        "nodes": node_boxes,
        "flows": flow_boxes,
    }


def _bpmn_bounds(box: Dict[str, Any]) -> str:
    return '<dc:Bounds x="{x}" y="{y}" width="{width}" height="{height}"/>'.format(**box)


def _bpmn_shape(element_id: str, box: Dict[str, Any], extra: str = "") -> str:
    label = "<bpmndi:BPMNLabel>" + _bpmn_bounds(box["label"]) + "</bpmndi:BPMNLabel>" if "label" in box else ""
    return (
        "<bpmndi:BPMNShape id=" + _bpmn_attr("_di_" + element_id) + " bpmnElement=" + _bpmn_attr(element_id) + extra + ">"
        + _bpmn_bounds(box) + label + "</bpmndi:BPMNShape>"
    )


def _bpmn_xml(figure: Dict[str, Any]) -> str:
    """Gera o BPMN 2.0 da figura. Os ids gerados começam com `_`, que o validador recusa nos ids do JSON. O tom fica como nome de token, trocado pela cor no navegador."""
    layout = _bpmn_layout(figure)
    flows = [("_flow" + str(number), flow) for number, flow in enumerate(figure["flows"])]
    shown = _bpmn_shown_labels(figure)
    lanes = []
    for number, lane in enumerate(figure["lanes"]):
        refs = "".join(
            "<bpmn:flowNodeRef>" + node["id"] + "</bpmn:flowNodeRef>" for node in figure["nodes"] if node["lane"] == lane
        )
        lanes.append('<bpmn:lane id="_lane' + str(number) + '" name=' + _bpmn_attr(_bpmn_text(lane)) + ">" + refs + "</bpmn:lane>")
    elements = []
    shapes = [_bpmn_shape("_pool", layout["pool"], ' isHorizontal="true"')]
    for number, lane in enumerate(figure["lanes"]):
        shapes.append(_bpmn_shape("_lane" + str(number), layout["lanes"][lane], ' isHorizontal="true"'))
    for node in figure["nodes"]:
        name = _bpmn_name(node)
        links = "".join("<bpmn:incoming>" + flow_id + "</bpmn:incoming>" for flow_id, flow in flows if flow["to"] == node["id"])
        links += "".join("<bpmn:outgoing>" + flow_id + "</bpmn:outgoing>" for flow_id, flow in flows if flow["from"] == node["id"])
        tag = BPMN_ELEMENTS[node["kind"]]
        elements.append("<" + tag + " id=" + _bpmn_attr(node["id"]) + (" name=" + _bpmn_attr(name) if name else "") + ">" + links + "</" + tag + ">")
        extra = ' isMarkerVisible="true"' if node["kind"] == "exclusive" else ""
        if node["tone"] in MERMAID_TONE_TOKENS:
            extra += ' bioc:stroke="' + MERMAID_TONE_TOKENS[node["tone"]] + '"'
        shapes.append(_bpmn_shape(node["id"], layout["nodes"][node["id"]], extra))
    edges = []
    for (flow_id, flow), route, labeled in zip(flows, layout["flows"], shown):
        label = _bpmn_text(flow["label"]).strip() if labeled else ""
        elements.append(
            "<bpmn:sequenceFlow id=" + _bpmn_attr(flow_id) + (" name=" + _bpmn_attr(label) if label else "")
            + " sourceRef=" + _bpmn_attr(flow["from"]) + " targetRef=" + _bpmn_attr(flow["to"]) + "/>"
        )
        waypoints = "".join('<di:waypoint x="' + str(x) + '" y="' + str(y) + '"/>' for x, y in route["waypoints"])
        edge_label = "<bpmndi:BPMNLabel>" + _bpmn_bounds(route["label"]) + "</bpmndi:BPMNLabel>" if "label" in route else ""
        edges.append(
            "<bpmndi:BPMNEdge id=" + _bpmn_attr("_di_" + flow_id) + " bpmnElement=" + _bpmn_attr(flow_id) + ">" + waypoints + edge_label + "</bpmndi:BPMNEdge>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        + '<bpmn:definitions id="_definitions" targetNamespace="urn:mazer-explain"' + BPMN_NAMESPACES + ">"
        + '<bpmn:collaboration id="_collaboration"><bpmn:participant id="_pool" processRef="_process"/></bpmn:collaboration>'
        + '<bpmn:process id="_process"><bpmn:laneSet id="_laneSet">' + "".join(lanes) + "</bpmn:laneSet>" + "".join(elements) + "</bpmn:process>"
        + '<bpmndi:BPMNDiagram id="_diagram"><bpmndi:BPMNPlane id="_plane" bpmnElement="_collaboration">'
        + "".join(shapes) + "".join(edges) + "</bpmndi:BPMNPlane></bpmndi:BPMNDiagram></bpmn:definitions>"
    )


def _bpmn_tables(figure: Dict[str, Any], node_text: Callable[[Dict[str, Any]], str]) -> str:
    """Tabela dos nós por raia e tabela das ligações. Vale para a versão de reserva e para o Confluence."""

    def name(node: Dict[str, Any]) -> str:
        return node_text(node) if node["text"].strip() else t("figure.bpmn_join")

    by_id = {node["id"]: node for node in figure["nodes"]}
    nodes = _table(
        (t("figure.lane"), t("figure.type"), t("figure.what_happens")),
        (
            (_inline(lane), t("figure.bpmn_" + node["kind"]), name(node))
            for lane in figure["lanes"]
            for node in figure["nodes"]
            if node["lane"] == lane
        ),
        raw_columns=(0, 2),
    )
    links = _table(
        (t("figure.from"), t("figure.to"), t("figure.condition")),
        ((name(by_id[flow["from"]]), name(by_id[flow["to"]]), _inline(flow["label"])) for flow in figure["flows"]),
        raw_columns=(0, 1, 2),
    )
    return nodes + links


def _state_tables(figure: Dict[str, Any], mark: Callable[[str], str]) -> str:
    by_id = {state["id"]: state for state in figure["states"]}

    def name(state_id: str) -> str:
        return mark(by_id[state_id].get("tone", "normal")) + _inline(by_id[state_id]["text"])

    def role(state_id: str) -> str:
        roles = ((t("figure.initial"), state_id == figure["initial"]), (t("figure.final"), state_id in figure["final"]))
        return ", ".join(label for label, applies in roles if applies)

    states = _table((t("figure.state"), t("figure.role")), ((name(state["id"]), role(state["id"])) for state in figure["states"]), raw_columns=(0,))
    transitions = _table(
        (t("figure.from"), t("figure.to"), t("figure.condition")),
        ((name(link["from"]), name(link["to"]), _inline(link["label"])) for link in figure["transitions"]),
        raw_columns=(0, 1, 2),
    )
    return states + transitions


def _er_tables(figure: Dict[str, Any], mark: Callable[[str], str]) -> str:
    rows = []
    for entity in figure["entities"]:
        for attribute in entity["attributes"] or [None]:
            rows.append(
                (entity["id"],)
                + ((attribute["type"], attribute["name"], attribute.get("key", ""), _inline(attribute.get("comment", ""))) if attribute else ("", "", "", ""))
            )
    entities = _table(
        (t("figure.entity"), t("figure.type"), t("figure.attribute"), t("figure.key"), t("figure.comment")), rows, raw_columns=(4,)
    )
    relations = _table(
        (t("figure.from"), t("figure.source_cardinality"), t("figure.target_cardinality"), t("figure.to"), t("figure.relation")),
        (
            (r["from"], t("figure.card_" + r["from_card"]), t("figure.card_" + r["to_card"]), r["to"], _inline(r["label"]))
            for r in figure["relations"]
        ),
        raw_columns=(4,),
    )
    return entities + relations


def _class_tables(figure: Dict[str, Any], mark: Callable[[str], str]) -> str:
    by_id = {item["id"]: item for item in figure["classes"]}

    def name(class_id: str) -> str:
        return by_id[class_id].get("text", class_id)

    rows = []
    for item in figure["classes"]:
        members = [(t("figure.attribute"), member) for member in item["attributes"]] + [(t("figure.method"), member) for member in item["methods"]]
        for kind, member in members or [("", "")]:
            rows.append((name(item["id"]), item.get("stereotype", ""), kind, member.strip()))
    classes = _table((t("figure.class"), t("figure.stereotype"), t("figure.type"), t("figure.member")), rows)
    relations = _table(
        (t("figure.from"), t("figure.relation"), t("figure.to"), t("figure.label")),
        ((name(r["from"]), t("figure.class_" + r["kind"]), name(r["to"]), r.get("label", "")) for r in figure["relations"]),
    )
    return classes + relations


def _graph_tables(figure: Dict[str, Any], mark: Callable[[str], str]) -> str:
    groups = {group["id"]: group["text"] for group in figure.get("groups", [])}
    by_id = {node["id"]: node for node in figure["nodes"]}

    def name(node_id: str) -> str:
        return mark(by_id[node_id].get("tone", "normal")) + _inline(by_id[node_id]["text"])

    nodes = _table(
        (t("figure.group"), t("figure.node"), t("figure.shape")),
        ((groups.get(node.get("group"), ""), name(node["id"]), t("figure.shape_" + node["shape"])) for node in figure["nodes"]),
        raw_columns=(1,),
    )
    edges = _table(
        (t("figure.from"), t("figure.to"), t("figure.style"), t("figure.label")),
        (
            (name(e["from"]), name(e["to"]), t("figure.dashed" if e.get("style") == "dashed" else "figure.solid"), _inline(e.get("label", "")))
            for e in figure["edges"]
        ),
        raw_columns=(0, 1, 3),
    )
    return "<p>" + _escape(t("figure.notation", notation=t("figure.notation_" + figure["notation"]))) + "</p>" + nodes + edges


def _timeline_tables(figure: Dict[str, Any], mark: Callable[[str], str]) -> str:
    return _table(
        (t("figure.period"), t("figure.event")),
        ((_inline(period["text"]), _inline(event)) for period in figure["periods"] for event in period["events"]),
        raw_columns=(0, 1),
    )


FIGURE_TABLES = {
    "state": _state_tables,
    "er": _er_tables,
    "class": _class_tables,
    "graph": _graph_tables,
    "timeline": _timeline_tables,
}


def _html_walkthrough_cell(tag: str, inner: str, changed: bool) -> str:
    if not changed:
        return "<" + tag + ">" + inner + "</" + tag + ">"
    return "<" + tag + ' class="wt-changed">' + inner + ' <span class="wt-mark">' + t("walkthrough.changed") + "</span></" + tag + ">"


def _walkthrough_table(
    table: Dict[str, Any],
    table_index: int,
    marks: Set[Tuple[int, int, int]],
    references: List[Dict[str, Any]],
    cell: Callable[[str, str, bool], str],
) -> str:
    """Nome de coluna e célula são o próprio estado: saem como texto literal, sem negrito nem código."""

    def shown(text: str) -> str:
        return _link_references(_escape(text), references)

    head = "".join(
        cell("th", shown(column), (table_index, WALKTHROUGH_HEADER_ROW, n) in marks) for n, column in enumerate(table["columns"])
    )
    body = "".join(
        "<tr>" + "".join(cell("td", shown(value), (table_index, r, n) in marks) for n, value in enumerate(row)) + "</tr>"
        for r, row in enumerate(table["rows"])
    )
    return "<table><thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table>"


def _walkthrough_states(figure: Dict[str, Any]) -> Iterable[Tuple[str, Dict[str, Any], Set[Tuple[int, int, int]], List[str]]]:
    """Percorre as etapas com a contagem, as marcas e as frases do que saiu."""
    previous: Optional[Dict[str, Any]] = None
    for number, step in enumerate(figure["steps"], 1):
        marks, gone = _walkthrough_changes(previous, step)
        yield t("walkthrough.count", number=number, total=len(figure["steps"])), step, marks, gone
        previous = step


def _html_walkthrough(figure: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    """Todas as etapas saem em sequência; o JavaScript da página esconde as demais, de modo que sem ele tudo fica visível. O título da etapa não recebe link."""
    parts: List[str] = []
    for count, step, marks, gone in _walkthrough_states(figure):
        tables = "".join(
            '<p class="wt-table-name">' + _link_references(_escape(table["name"]), references) + "</p>"
            + '<div class="wt-scroll" tabindex="0" role="group" aria-label="' + _escape(table["name"]) + '">'
            + _walkthrough_table(table, index, marks, references, _html_walkthrough_cell) + "</div>"
            for index, table in enumerate(step["tables"])
        )
        parts.append(
            '<div class="wt-step"><p class="wt-count">' + count + "</p>"
            + '<p class="wt-step-title">' + _title_inline(step["title"]) + "</p>"
            + '<p class="wt-note">' + _link_references(_inline(step["note"]), references) + "</p>"
            + tables + "".join('<p class="wt-removed">' + _escape(sentence) + "</p>" for sentence in gone) + "</div>"
        )
    numbers = "".join(
        '<button type="button" class="wt-number" aria-label="' + _escape(t("walkthrough.go_to", number=number)) + '">' + str(number) + "</button>"
        for number in range(1, len(figure["steps"]) + 1)
    )
    caption = "<figcaption>" + _link_references(_inline(figure["caption"]), references) + "</figcaption>" if figure["caption"].strip() else ""
    return (
        '<figure class="figure walkthrough"><p class="fig-title">' + _inline(figure["title"]) + "</p>"
        + '<p class="wt-counter" aria-live="polite" hidden></p>' + "".join(parts)
        + '<div class="wt-nav" hidden><button type="button" class="wt-prev">' + t("walkthrough.previous") + "</button>"
        + '<button type="button" class="wt-next">' + t("walkthrough.next") + "</button>"
        + '<div class="wt-numbers" role="group" aria-label="' + t("walkthrough.steps") + '">' + numbers + "</div></div>"
        + caption + "</figure>"
    )


def _html_figure(figure: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    if figure["type"] == "walkthrough":
        return _html_walkthrough(figure, references)
    if figure["type"] == "sequence":
        tones = ",".join(step["tone"] for step in figure["steps"])
        fallback = _html_sequence(figure)
        source_tag = '<pre class="fig-source" data-tones="' + tones + '" hidden>' + _escape(_mermaid_sequence(figure))
    elif figure["type"] == "flow":
        fallback, source_tag = _html_flow(figure), '<pre class="fig-source" hidden>' + _escape(_mermaid_flow(figure))
    elif figure["type"] in FIGURE_TABLES:
        fallback = FIGURE_TABLES[figure["type"]](figure, _tone_mark)
        source_tag = '<pre class="fig-source" hidden>' + _escape(MERMAID_BUILDERS[figure["type"]](figure))
    else:
        layout = _bpmn_layout(figure)
        fallback = _bpmn_tables(figure, lambda node: _tone_mark(node["tone"]) + _inline(node["text"]))
        source_tag = (
            '<pre class="fig-bpmn" data-viewbox="0 0 ' + str(layout["width"]) + " " + str(layout["height"]) + '" hidden>'
            + _escape(_bpmn_xml(figure))
        )
    caption = "<figcaption>" + _inline(figure["caption"]) + "</figcaption>" if figure["caption"].strip() else ""
    return (
        '<figure class="figure"><p class="fig-title">' + _inline(figure["title"]) + "</p>"
        + source_tag + "</pre>"
        + _link_references('<div class="fig-fallback">' + fallback + "</div>" + caption, references) + "</figure>"
    )


def _interactive_document(item: Dict[str, Any]) -> str:
    """Documento do iframe: a CSP, a remoção do WebRTC, que a CSP não cobre, e o aviso de altura vêm antes do que o documento escreve."""
    return (
        '<!doctype html>\n<html lang="' + active_lang() + '"><head><meta charset="utf-8">'
        + '<meta http-equiv="Content-Security-Policy" content="' + INTERACTIVE_CSP + '">'
        + "<script>" + INTERACTIVE_HEAD_JS + "</script>"
        + "<style>" + COLOR_TOKENS_CSS + INTERACTIVE_BASE_CSS + "</style>"
        + "<style>" + item["css"] + "</style></head>"
        + "<body>" + item["html"]
        + "<script>" + item["js"] + "</script></body></html>"
    )


def _plain_title(text: str) -> str:
    """Título sem marcação inline, para atributos: o Markdown do texto vira só o conteúdo."""
    return html.unescape(TAG_RE.sub("", _title_inline(text)))


def _html_interaction(item: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    caption = '<p class="interactive-caption">' + _inline(item["caption"]) + "</p>" if item["caption"].strip() else ""
    text = caption + '<p class="interactive-description">' + _inline(item["description"]) + "</p>"
    return (
        '<div class="interactive"><p class="fig-title">' + _inline(item["title"]) + "</p>"
        + '<iframe class="interactive-frame" title="' + _escape(_plain_title(item["title"])) + '" sandbox="allow-scripts" srcdoc="'
        + _escape(_interactive_document(item)) + '"></iframe>'
        + _link_references(text, references) + "</div>"
    )


def _chapter_points(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Os pontos do documento, na ordem dos capítulos."""
    order = {chapter["id"]: index for index, chapter in enumerate(spec["chapters"])}
    return sorted(spec.get("points", []), key=lambda point: order[point["chapter"]])


def _points_mark(count: int, chapter_id: str) -> str:
    if not count:
        return ""
    label = t("points.one") if count == 1 else t("points.many", count=count)
    return '<p class="points-mark"><a href="#ponto-' + _escape(chapter_id) + '">' + label + "</a></p>"


def _html_points(spec: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    titles = {chapter["id"]: chapter["title"] for chapter in spec["chapters"]}
    seen: Set[str] = set()
    items = []
    for point in _chapter_points(spec):
        chapter_id = point["chapter"]
        anchor = "" if chapter_id in seen else ' id="ponto-' + _escape(chapter_id) + '"'
        seen.add(chapter_id)
        items.append(
            '<p class="attention"' + anchor + ">" + _icon("attention") + " "
            + _link_references(_inline(point["text"]), references)
            + ' <a href="#ch-' + _escape(chapter_id) + '">' + _title_inline(titles[chapter_id]) + "</a></p>"
        )
    return '<section id="pontos-para-verificar"><h2>' + t("points.title") + "</h2>" + "".join(items) + "</section>"


def _confluence_points(spec: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    titles = {chapter["id"]: chapter["title"] for chapter in spec["chapters"]}
    items = "".join(
        "<li>" + _link_references(_inline(point["text"]), references)
        + " (" + _title_inline(titles[point["chapter"]]) + ")</li>"
        for point in _chapter_points(spec)
    )
    return "<h2>" + t("points.title") + "</h2><ul>" + items + "</ul>"


def _html_chapter_content(chapter: Dict[str, Any], references: List[Dict[str, Any]], point_count: int = 0) -> str:
    plain = (
        '<div class="plain"><p class="plain-label">' + t("label.plain") + "</p>" + markdown_to_html(chapter["plain"]) + "</div>"
        if chapter["plain"].strip()
        else ""
    )
    evidence = (
        '<details class="evidence"><summary>' + t("page.evidence_count", count=len(chapter["evidence"])) + "</summary>"
        + _list_or_note(chapter["evidence"], lambda item: _evidence_html(item, references), t("page.none_recorded"))
        + "</details>"
    )
    figures = "".join(_html_figure(figure, references) for figure in chapter.get("figures", []))
    body = _decorate_inference(markdown_to_html(chapter["body"]))
    interactions = "".join(_html_interaction(item, references) for item in chapter.get("interactive", []))
    return (
        _link_references(plain, references) + figures + _link_references(body, references)
        + interactions + _points_mark(point_count, chapter["id"]) + _link_references(evidence, references)
    )


def _confluence_plain(chapter: Dict[str, Any]) -> str:
    if not chapter["plain"].strip():
        return ""
    rendered = markdown_to_html(chapter["plain"])
    label = "<strong>" + t("label.plain") + ":</strong>"
    if rendered.startswith("<p>"):
        return "<p>" + label + " " + rendered[3:]
    return "<p>" + label + "</p>" + rendered


def _confluence_tone_suffix(tone: str) -> str:
    return " (" + t("tone." + tone) + ")" if tone in TONE_MARKS else ""


def _confluence_walkthrough_cell(tag: str, inner: str, changed: bool) -> str:
    return "<" + tag + ">" + inner + (" (" + t("walkthrough.changed") + ")" if changed else "") + "</" + tag + ">"


def _confluence_walkthrough(figure: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    """As etapas em sequência, com a marca de mudança em palavra; o título da etapa não recebe link."""
    parts = ["<h3>" + _inline(figure["title"]) + "</h3>"]
    for count, step, marks, gone in _walkthrough_states(figure):
        parts.append("<h4>" + count + ": " + _title_inline(step["title"]) + "</h4>")
        parts.append("<p>" + _link_references(_inline(step["note"]), references) + "</p>")
        for index, table in enumerate(step["tables"]):
            parts.append("<p><strong>" + _link_references(_escape(table["name"]), references) + "</strong></p>")
            parts.append(_walkthrough_table(table, index, marks, references, _confluence_walkthrough_cell))
        parts += ["<p>" + _escape(sentence) + "</p>" for sentence in gone]
    if figure["caption"].strip():
        parts.append(_link_references("<p><em>" + _inline(figure["caption"]) + "</em></p>", references))
    return "".join(parts)


def _confluence_figure(figure: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    if figure["type"] == "walkthrough":
        return _confluence_walkthrough(figure, references)
    if figure["type"] == "sequence":
        diagram = _table(
            (t("figure.from"), t("figure.to"), t("figure.what_happens")),
            (
                (_inline(step["from"]), _inline(step["to"]), _tone_prefix(step["tone"]) + _inline(step["label"]))
                for step in figure["steps"]
            ),
            raw_columns=(0, 1, 2),
        )
    elif figure["type"] == "bpmn":
        diagram = _bpmn_tables(figure, lambda node: _tone_prefix(node["tone"]) + _inline(node["text"]))
    elif figure["type"] in FIGURE_TABLES:
        diagram = FIGURE_TABLES[figure["type"]](figure, _tone_prefix)
    else:
        items = []
        for step in figure["steps"]:
            branch = step.get("branch")
            detail = (
                "<p>" + t("figure.flow_when", when=_inline(branch["when"])) + " " + _inline(branch["text"]) + _confluence_tone_suffix(branch["tone"]) + "</p>"
                if branch
                else ""
            )
            items.append("<li><p>" + _tone_prefix(step["tone"]) + _inline(step["text"]) + "</p>" + detail + "</li>")
        diagram = "<ol>" + "".join(items) + "</ol>"
    caption = "<p><em>" + _inline(figure["caption"]) + "</em></p>" if figure["caption"].strip() else ""
    return "<h3>" + _inline(figure["title"]) + "</h3>" + _link_references(diagram + caption, references)


def _confluence_interaction(item: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    return "<h3>" + _inline(item["title"]) + "</h3>" + _link_references("<p>" + _inline(item["description"]) + "</p>", references)


def _chapter_content(chapter: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    figures = "".join(_confluence_figure(figure, references) for figure in chapter.get("figures", []))
    interactions = "".join(_confluence_interaction(item, references) for item in chapter.get("interactive", []))
    return (
        _link_references(_confluence_plain(chapter), references) + figures
        + _link_references(markdown_to_html(chapter["body"]), references)
        + interactions
        + _link_references(
            "<h3>" + t("page.evidence") + "</h3>"
            + _list_or_note(chapter["evidence"], lambda item: _evidence_html(item, references), t("page.none_recorded")),
            references,
        )
    )


def _source_lists(provenance: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    def linked(text: str) -> str:
        return _link_references(_escape(text), references)

    return (
        "<h3>" + t("provenance.sources_read") + "</h3>"
        + _list_or_note(provenance["sources_read"], linked, t("page.none_recorded"))
        + "<h3>" + t("provenance.sources_missing") + "</h3>"
        + _list_or_note(provenance["sources_missing"], linked, t("page.none_recorded"))
    )


def _open_checks_content(provenance: Dict[str, Any], references: List[Dict[str, Any]]) -> str:
    return (
        "<p>" + _escape(t("provenance.open_checks")) + "</p>"
        + _list_or_note(provenance["open_checks"], lambda item: _link_references(_inline(item), references), "")
    )


def _html_inference_note(question: Dict[str, Any]) -> str:
    if "inference" not in question:
        return ""
    return '<p class="question-note"><span class="tag">' + t("label.inference") + "</span> " + _inline(question["inference"]) + "</p>"


def _html_question(question: Dict[str, Any], chapter_id: str, chapter_title: str, name: str, rng: random.Random) -> str:
    options = "".join(
        '<li><label><input type="radio" name="' + _escape(name) + '" data-correct="'
        + ("true" if option["correct"] else "false") + '"> <span>' + _inline(option["text"]) + "</span></label>"
        + '<div class="explanation" hidden>' + markdown_to_html(option["explanation"]) + "</div></li>"
        for option in _shuffled_options(question, rng)
    )
    return (
        '<div class="question" data-chapter="' + _escape(chapter_id) + '">'
        + _html_inference_note(question)
        + '<p class="prompt">' + _inline(question["question"]) + "</p>"
        + '<ul class="options">' + options + "</ul>"
        + '<p class="verdict" aria-live="polite" hidden>' + _icon("correct") + _icon("wrong") + '<span class="verdict-text"></span></p>'
        + '<p class="review" hidden><a href="#ch-' + _escape(chapter_id) + '">' + _review_label(chapter_title) + "</a></p>"
        + '<button type="button" class="retry" hidden>' + t("quiz.retry") + "</button>"
        + "</div>"
    )


def _html_chapter(chapter: Dict[str, Any], collapsed: bool, references: List[Dict[str, Any]], point_count: int = 0) -> str:
    anchor = 'class="chapter" id="ch-' + _escape(chapter["id"]) + '"'
    marker = '<span class="kind">' + t("label.concept") + "</span>" if chapter["kind"] == "concept" else ""
    if _is_reference(chapter):
        marker = '<span class="kind">' + t("label.reference") + "</span>"
    heading = "<h2>" + _title_inline(chapter["title"]) + "</h2>" + marker
    content = _html_chapter_content(chapter, references, point_count)
    if collapsed or _is_reference(chapter):
        return "<details " + anchor + "><summary>" + heading + "</summary>" + content + "</details>"
    return "<section " + anchor + ">" + heading + content + "</section>"


BLOCK_SUFFIX = {"quiz": "", "final_quiz": "-finais"}


def _has_questions(spec: Dict[str, Any], key: str) -> bool:
    return any(chapter[key] for chapter in spec["chapters"])


def _html_toc(spec: Dict[str, Any], has_initial: bool, has_final: bool, has_video: bool = False) -> str:
    entries = []
    if has_initial:
        entries.append(("perguntas", t("quiz.title"), False))
    if has_video:
        entries.append(("video", t("video.title"), False))
    entries.append(("complexidade", t("complexity.title"), False))
    entries.extend(("ch-" + chapter["id"], chapter["title"], _is_reference(chapter)) for chapter in spec["chapters"])
    if spec.get("points"):
        entries.append(("pontos-para-verificar", t("points.title"), False))
    if has_final:
        entries.append(("perguntas-finais", t("quiz.final_title"), False))
    entries.extend((("fechamento", t("closing.title"), False), ("proveniencia", t("provenance.title"), False)))
    links = "".join(
        '<li><a href="#' + _escape(target) + '">' + _title_inline(label) + "</a>"
        + (' <span class="kind">' + t("label.reference") + "</span>" if reference else "") + "</li>"
        for target, label, reference in entries
    )
    return '<nav class="toc" aria-label="' + t("page.toc") + '"><h2>' + t("page.toc") + "</h2><ol>" + links + "</ol></nav>"


def _html_result(spec: Dict[str, Any], key: str) -> str:
    suffix = BLOCK_SUFFIX[key]
    total = sum(len(chapter[key]) for chapter in spec["chapters"])
    reviews = "".join(
        '<li data-review-chapter="' + _escape(chapter["id"]) + '" hidden><a href="#ch-' + _escape(chapter["id"]) + '">'
        + _review_label(chapter["title"]) + "</a></li>"
        for chapter in spec["chapters"]
        if chapter[key]
    )
    values = {"correct": 0, "answered": 0, "total": total}

    def counter(role: str, element_id: str) -> str:
        """O texto inicial sai dos mesmos modelos que o script usa para atualizar o placar."""
        one, many = t("quiz." + role + "_one"), t("quiz." + role + "_many")
        return (
            '<p id="' + element_id + suffix + '" data-role="' + role + '" data-one="' + _escape(one) + '" data-many="' + _escape(many) + '">'
            + _escape((one if total == 1 else many).format(**values)) + "</p>"
        )

    return (
        '<div id="resultado' + suffix + '"><h3>' + t("quiz.result") + "</h3>"
        + counter("score", "quiz-score") + counter("answered", "quiz-answered")
        + '<p id="quiz-approved' + suffix + '" data-role="approved" hidden>' + t("quiz.approved") + "</p>"
        + '<div id="quiz-review' + suffix + '" data-role="review" hidden><h4>' + t("quiz.review_list") + "</h4><ul>" + reviews + "</ul></div>"
        + "</div>"
    )


def _html_questions_block(spec: Dict[str, Any], rng: random.Random, names: Iterator[int], key: str, has_final: bool) -> str:
    questions = "".join(
        _html_question(question, chapter["id"], chapter["title"], "q-" + str(next(names)), rng)
        for chapter in spec["chapters"]
        for question in chapter[key]
    )
    if key == "quiz":
        hint = t("quiz.hint_with_final" if has_final else "quiz.hint")
        head = '<details open id="perguntas" data-quiz-block><summary><h2>' + t("quiz.title") + "</h2></summary>"
        tail = "</details>"
    else:
        hint = t("quiz.final_hint")
        head = '<section id="perguntas-finais" data-quiz-block><h2>' + t("quiz.final_title") + "</h2>"
        tail = "</section>"
    return (
        head + '<p class="hint">' + hint + "</p>"
        + '<div class="quiz">' + questions + "</div>" + _html_result(spec, key) + tail
    )


def _html_video(video: Optional[Dict[str, Any]]) -> str:
    """Seção do vídeo: o player com a legenda embutida e a lista de cenas, ou o aviso de que o vídeo não foi gerado."""
    heading = '<section id="video"><h2>' + t("video.title") + "</h2>"
    if video is None:
        return heading + "<p>" + _escape(t("video.not_generated")) + "</p></section>"
    subtitles = base64.b64encode(video["vtt_text"].encode("utf-8")).decode("ascii")
    scenes = "".join(
        '<li><span class="video-time">' + format_clock(scene["start_s"]) + "</span> "
        + ('<a href="#ch-' + _escape(scene["chapter"]) + '">' + _escape(scene["title"]) + "</a>" if scene["chapter"] else _escape(scene["title"]))
        + "</li>"
        for scene in video["scenes"]
    )
    return (
        heading
        + '<video id="video-player" controls preload="metadata" src="' + _escape(urllib.parse.quote(video["mp4"])) + '">'
        + '<track kind="subtitles" default src="data:text/vtt;base64,' + subtitles + '" srclang="' + active_lang()
        + '" label="' + _escape(t("video.track")) + '"></video>'
        + '<p id="video-missing" hidden>' + _escape(t("video.missing", file=video["mp4"])) + "</p>"
        + "<h3>" + t("video.scenes") + '</h3><ol class="video-scenes">' + scenes + "</ol></section>"
    )


def render_html(spec: Dict[str, Any], rng: Optional[random.Random] = None, video: Optional[Dict[str, Any]] = None) -> str:
    """Gera a página única do documento, no idioma dele. Assume uma especificação já validada.

    Com `video` em `view.formats`, a página ganha a seção do vídeo. `video` traz `mp4`, o nome do arquivo ao lado da
    página, `vtt_text`, o texto da legenda WebVTT, e `scenes`, a lista de cenas de timeline.json; sem ele, a seção diz
    que o vídeo não foi gerado. Sem `video` em `view.formats`, o parâmetro é ignorado.
    """
    with document_context(spec):
        return _render_html(spec, rng, video)


def _render_html(spec: Dict[str, Any], rng: Optional[random.Random], video: Optional[Dict[str, Any]] = None) -> str:
    rng = rng if rng is not None else random.Random()
    formats = spec["view"]["formats"]
    has_quiz = "quiz" in formats
    has_initial = has_quiz and _has_questions(spec, "quiz")
    has_final = has_quiz and _has_questions(spec, "final_quiz")
    has_video = "video" in formats
    has_player = has_video and video is not None
    collapsed = "text" not in formats
    names = itertools.count()

    references = spec["references"]
    provenance = spec["provenance"]
    open_checks = provenance.get("open_checks")
    open_checks_notice = (
        '<p class="warning">' + _escape(t("page.open_checks_notice")) + ' <a href="#proveniencia">' + t("page.see_list") + "</a></p>"
        if open_checks
        else ""
    )
    parts = [
        "<header><h1>" + _escape(spec["title"]) + "</h1>",
        '<p class="summary">' + _escape(spec["one_line"]) + "</p>",
        _html_questions_block(spec, rng, names, "quiz", has_final) if has_initial else "",
        '<p class="insight">' + _icon("insight") + _inline(spec["analysis"]["insight"]) + "</p>",
        '<p class="source">' + t("page.source", source=_link_references(_escape(spec["target"]["source"]), references)) + "</p>",
        open_checks_notice + "</header>",
        _html_video(video) if has_video else "",
        _html_toc(spec, has_initial, has_final, has_video),
        '<details id="complexidade"><summary><h2>' + _escape(_complexity_summary(spec)) + "</h2></summary>"
        + _complexity_tables(spec, styled=True) + "</details>",
    ]
    counts = Counter(point["chapter"] for point in spec.get("points", []))
    parts += [_html_chapter(chapter, collapsed, references, counts[chapter["id"]]) for chapter in spec["chapters"]]
    if spec.get("points"):
        parts.append(_html_points(spec, references))
    if has_final:
        parts.append(_html_questions_block(spec, rng, names, "final_quiz", has_final))

    closing = spec["closing"]
    parts.append(
        '<section id="fechamento"><h2>' + t("closing.title") + "</h2><h3>" + _escape(t("closing." + closing["kind"])) + "</h3>"
        + _list_or_note(closing["items"], lambda item: _link_references(_inline(item), references), t("closing.no_items"))
        + "</section>"
    )
    warning = "" if provenance["independent"] else '<p class="warning">' + _escape(t("provenance.not_independent")) + "</p>"
    if open_checks:
        warning += '<div class="warning">' + _open_checks_content(provenance, references) + "</div>"
    sources = _source_lists(provenance, references)
    if active_audience() == "non_technical":
        sources = '<details class="sources"><summary>' + t("provenance.sources") + "</summary>" + sources + "</details>"
    parts.append('<section id="proveniencia"><h2>' + t("provenance.title") + "</h2>" + warning + sources + "</section>")

    figure_types = {figure["type"] for chapter in spec["chapters"] for figure in chapter.get("figures", [])}
    has_mermaid = bool(figure_types & MERMAID_TYPES)
    has_bpmn = "bpmn" in figure_types
    has_interactions = any(chapter.get("interactive") for chapter in spec["chapters"])
    return (
        '<!doctype html>\n<html lang="' + active_lang() + '"><head><meta charset="utf-8">'
        + '<meta http-equiv="Content-Security-Policy" content="' + _page_csp(has_mermaid, has_bpmn, has_player) + '">'
        + '<meta name="referrer" content="no-referrer">'
        + '<meta name="viewport" content="width=device-width, initial-scale=1">'
        + "<title>" + _escape(spec.get("short_title") or spec["title"]) + "</title>"
        + "<style>" + PAGE_CSS + (VIDEO_CSS if has_player else "") + "</style></head>"
        + '<body><div class="page">' + "".join(parts) + "</div>"
        + "<script>" + _page_js() + _figure_js(has_mermaid, has_bpmn) + (WALKTHROUGH_JS if "walkthrough" in figure_types else "")
        + (INTERACTIVE_JS if has_interactions else "")
        + (VIDEO_JS if has_player else "")
        + "</script></body></html>\n"
    )


def _confluence_question(question: Dict[str, Any], number: int, review_title: str, rng: random.Random) -> str:
    options = _shuffled_options(question, rng)
    visible = "".join("<li>" + _inline(option["text"]) + "</li>" for option in options)
    answer = "".join(
        "<p>" + t("confluence.correct_answer", text=_inline(option["text"])) + "</p>" for option in options if option["correct"]
    )
    for option in options:
        answer += "<p>" + t("confluence.option", text=_inline(option["text"])) + "</p>" + markdown_to_html(option["explanation"])
    answer += "<p>" + _review_label(review_title) + "</p>"
    note = "<p>" + t("label.inference") + " " + _inline(question["inference"]) + "</p>" if "inference" in question else ""
    return (
        '<ol start="' + str(number) + '"><li>' + note + "<p>" + _inline(question["question"]) + "</p><ul>" + visible + "</ul></li></ol>"
        + "<details><summary>" + t("confluence.answer") + "</summary>" + answer + "</details>"
    )


def _confluence_questions(spec: Dict[str, Any], key: str, rng: random.Random) -> str:
    numbers = itertools.count(1)
    return "".join(
        _confluence_question(question, next(numbers), chapter["title"], rng)
        for chapter in spec["chapters"]
        for question in chapter[key]
    )


def render_confluence(spec: Dict[str, Any], rng: Optional[random.Random] = None) -> str:
    """Gera o fragmento estático do Confluence, no idioma do documento. Assume uma especificação já validada."""
    with document_context(spec):
        return _render_confluence(spec, rng)


def _render_confluence(spec: Dict[str, Any], rng: Optional[random.Random]) -> str:
    rng = rng if rng is not None else random.Random()
    formats = spec["view"]["formats"]
    has_quiz = "quiz" in formats
    collapsed = "text" not in formats

    references = spec["references"]
    provenance = spec["provenance"]
    open_checks = provenance.get("open_checks")
    parts = ['<div data-type="panel-note"><p>' + _escape(t("confluence.notice")) + "</p></div>"]
    if open_checks:
        parts.append(
            '<div data-type="panel-warning"><p>' + _escape(t("page.open_checks_notice")) + " " + t("confluence.open_checks_where") + "</p></div>"
        )
    parts.append("<p>" + _escape(spec["one_line"]) + "</p>")
    if has_quiz and _has_questions(spec, "quiz"):
        parts.append("<h2>" + t("quiz.title") + "</h2>")
        parts.append(_confluence_questions(spec, "quiz", rng))
    parts += [
        "<p>" + _inline(spec["analysis"]["insight"]) + "</p>",
        "<p>" + t("page.source", source=_link_references(_escape(spec["target"]["source"]), references)) + "</p>",
        "<details><summary>" + _escape(_complexity_summary(spec)) + "</summary>" + _complexity_tables(spec) + "</details>",
    ]
    for chapter in spec["chapters"]:
        title = _title_inline(chapter["title"]) + (" (" + t("label.reference") + ")" if _is_reference(chapter) else "")
        if collapsed:
            parts.append(
                "<details><summary>" + title + "</summary>" + _chapter_content(chapter, references) + "</details>"
            )
        else:
            parts.append("<h2>" + title + "</h2>" + _chapter_content(chapter, references))
    if spec.get("points"):
        parts.append(_confluence_points(spec, references))
    if has_quiz and _has_questions(spec, "final_quiz"):
        parts.append("<h2>" + t("quiz.final_title") + "</h2>")
        parts.append(_confluence_questions(spec, "final_quiz", rng))

    closing = spec["closing"]
    tasks = "".join(
        '<li data-type="task-item"><input type="checkbox"> ' + _link_references(_inline(item), references) + "</li>" for item in closing["items"]
    )
    parts.append(
        "<h2>" + t("closing.title") + "</h2><h3>" + _escape(t("closing." + closing["kind"])) + "</h3>"
        + '<ul data-type="task-list">' + tasks + "</ul>"
    )
    parts.append("<h2>" + t("provenance.title") + "</h2>")
    if not provenance["independent"]:
        parts.append('<div data-type="panel-warning"><p>' + _escape(t("provenance.not_independent")) + "</p></div>")
    if open_checks:
        parts.append('<div data-type="panel-warning">' + _open_checks_content(provenance, references) + "</div>")
    parts.append(_source_lists(provenance, references))
    return "".join(parts)


SLUG_MAX_LENGTH = 80
SLUG_FALLBACK = "explain"


def _slug_source(title: str) -> str:
    decomposed = unicodedata.normalize("NFKD", title)
    return "".join(char for char in decomposed if not unicodedata.combining(char)).lower()


def _slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", _slug_source(title)).strip("-")
    return slug[:SLUG_MAX_LENGTH].strip("-") or SLUG_FALLBACK


DATA_DIR_PARTS = ("mazer-ai-plugin", "mazer-explain")


def data_root() -> Path:
    """Base dos dados do usuário: $XDG_DATA_HOME (só se absoluto) ou ~/.local/share."""
    configured = os.environ.get("XDG_DATA_HOME", "")
    return Path(configured) if configured and Path(configured).is_absolute() else Path.home() / ".local" / "share"


def document_data_dir() -> Path:
    """Pasta base dos documentos: data_root() mais mazer-ai-plugin/mazer-explain."""
    return data_root().joinpath(*DATA_DIR_PARTS)


def _day_text(today: Optional[datetime.date]) -> str:
    return (today or datetime.date.today()).strftime("%Y-%m-%d")


def create_document_dir(
    target: str,
    base: Optional[str] = None,
    today: Optional[datetime.date] = None,
) -> Path:
    """Cria <base>/<YYYY-MM-DD>-<slug> com permissão 0700, com sufixo -2, -3 se a pasta já existir."""
    if not re.search(r"[a-z0-9]", _slug_source(target)):
        raise ValueError(f"alvo sem caractere válido para o nome da pasta: {target!r}")
    root = Path(base.strip()).expanduser() if base and base.strip() else document_data_dir()
    previous_umask = os.umask(0o077)
    try:
        root.mkdir(parents=True, exist_ok=True)
    finally:
        os.umask(previous_umask)
    name = f"{_day_text(today)}-{_slugify(target)}"
    for number in itertools.count(1):
        candidate = root / (name if number == 1 else f"{name}-{number}")
        try:
            candidate.mkdir(mode=0o700)
        except FileExistsError:
            continue
        return candidate
    raise AssertionError("unreachable")


def output_path(
    title: str,
    fmt: str,
    custom: Optional[str] = None,
    today: Optional[datetime.date] = None,
) -> Path:
    """Resolve o arquivo de saída; sem caminho explícito usa <pasta de dados>/<date>-<slug>/explain-<slug>."""
    if custom:
        return Path(custom).expanduser()
    slug = _slugify(title)
    suffix = ".confluence.html" if fmt == "confluence" else ".html"
    return document_data_dir() / f"{_day_text(today)}-{slug}" / f"explain-{slug}{suffix}"


def _fail(*messages: str) -> int:
    for message in messages:
        sys.stderr.write(message + "\n")
    return 1


PERSONAS_DIR = Path(__file__).resolve().parent.parent / "personas"
RULES_BY_MODE = {
    "writing": ("_language-register.md", "explain-analysis.md"),
    "verification": ("explain-verification.md",),
    "video": ("_language-register.md", "explain-format-video.md"),
    "video-verification": ("explain-verification-video.md",),
}
FORMAT_RULES = {
    "text": "explain-format-text.md",
    "quiz": "explain-format-quiz.md",
    "diagram": "explain-format-diagram.md",
    "interactive": "explain-format-interactive.md",
}
RULE_COMMENT_RE = re.compile(r"\A\s*<!--.*?-->\s*", re.DOTALL)
RULE_MARKER_RE = re.compile(r"^[ \t]*<!-- [A-Z][\w-]* (?:BEGIN|END)\b.*?-->[ \t]*\n?", re.MULTILINE)
REGISTER_RULES = "_language-register.md"
PT_BR_PATTERNS_RE = re.compile(r"(?ms)^### Portuguese \(pt-BR\) patterns\n.*?(?=^#{1,3} )")


def _rule_text(name: str, lang: Optional[str] = None) -> str:
    """Lê um arquivo de regras de personas/, sem o comentário inicial nem as linhas de marcador; no registro, tira os padrões do pt-BR quando o documento está em outro idioma."""
    text = RULE_MARKER_RE.sub("", RULE_COMMENT_RE.sub("", (PERSONAS_DIR / name).read_text(encoding="utf-8"), count=1)).strip()
    if name == REGISTER_RULES and lang not in (None, "pt-BR"):
        text = PT_BR_PATTERNS_RE.sub("", text)
    return text


def write_rules(mode: str, formats: List[str], out: Path, lang: Optional[str] = None) -> None:
    """Grava as regras do modo pedido; só o modo writing inclui os blocos dos formatos escolhidos que têm arquivo de regras."""
    names = list(RULES_BY_MODE[mode])
    if mode == "writing":
        names += [FORMAT_RULES[name] for name in FORMATS if name in formats and name in FORMAT_RULES]
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n\n".join(_rule_text(name, lang) for name in names) + "\n", encoding="utf-8")


def _run_write_rules(args: argparse.Namespace) -> int:
    if not args.out:
        return _fail("Erro: --write-rules exige --out com o caminho do arquivo de regras.")
    formats = [item.strip() for item in args.formats.split(",") if item.strip()]
    unknown = [item for item in formats if item not in FORMATS]
    if unknown or not formats:
        return _fail(f"Erro: --formats aceita {', '.join(FORMATS)}; recebido: {args.formats or 'vazio'}")
    out_file = Path(args.out).expanduser()
    try:
        write_rules(args.write_rules, formats, out_file, args.lang)
    except FileNotFoundError as error:
        if error.filename and Path(error.filename).is_relative_to(PERSONAS_DIR):
            return _fail(f"Erro: arquivo de regras não encontrado em personas/: {error.filename}")
        return _fail(f"Erro ao gravar as regras: {error}")
    except OSError as error:
        return _fail(f"Erro ao gravar as regras: {error}")
    print(out_file)
    return 0


def _delta_label(path: str, index: int, child: Any) -> str:
    """Rótulo de um item de lista no caminho: id, title ou chapter; no percurso, a tabela pelo nome e a linha pela primeira coluna; senão, a posição."""
    if isinstance(child, dict):
        fields = ("name",) if path.endswith(".tables") else ("id", "title", "chapter")
        for field in fields:
            if isinstance(child.get(field), str) and child[field]:
                return child[field]
    elif path.endswith(".rows") and isinstance(child, list) and child and isinstance(child[0], str) and child[0]:
        return child[0]
    return str(index)


def _delta_items(value: Any, path: str, items: Dict[str, Tuple[str, str]]) -> None:
    """Reúne em items cada valor simples (tipo e texto), com o caminho como chave; item de lista usa o rótulo de `_delta_label`."""
    if isinstance(value, str):
        items[path] = ("str", value)
    elif value is None or isinstance(value, (bool, int, float)):
        items[path] = (type(value).__name__, json.dumps(value))
    elif isinstance(value, dict):
        for key, child in value.items():
            if not path and (key == "provenance" or key == "analysis"):
                if key == "analysis" and isinstance(child, dict) and "insight" in child:
                    _delta_items(child["insight"], "analysis.insight", items)
                continue
            _delta_items(child, f"{path}.{key}" if path else str(key), items)
    elif isinstance(value, list):
        seen: Dict[str, int] = {}
        for index, child in enumerate(value):
            label = _delta_label(path, index, child)
            seen[label] = seen.get(label, 0) + 1
            if seen[label] > 1:
                label = f"{label}#{seen[label]}"
            _delta_items(child, f"{path}[{label}]", items)


SENTENCE_BREAK_RE = re.compile(r"(?<=[.!?])\s+")


def _delta_sentences(text: str) -> List[str]:
    """Divide o texto em frases, por quebra de linha e por ponto final, exclamação ou interrogação seguidos de espaço."""
    return [part.strip() for line in text.splitlines() for part in SENTENCE_BREAK_RE.split(line) if part.strip()]


HEADER_BREAK_RE = re.compile(r"[\s\x00-\x1f\x7f-\x9f\u2028\u2029]+")


def _delta_header_text(value: str) -> str:
    """Troca espaços e caracteres de controle por um espaço, para que o texto não crie outra linha no arquivo."""
    return HEADER_BREAK_RE.sub(" ", value).strip()


def _delta_location(path: str, titles: Dict[str, str]) -> Tuple[str, str]:
    """Devolve o local e o campo de um caminho: o título do capítulo quando o campo está em um."""
    for prefix, title in titles.items():
        if path.startswith(prefix + "."):
            return title, path[len(prefix) + 1 :]
    return path, path.rsplit(".", 1)[-1]


def document_delta(before: Any, after: Any) -> Tuple[str, int]:
    """Compara o texto dos dois documentos, por frase; devolve o conteúdo do arquivo e a quantidade de campos alterados."""
    old: Dict[str, Tuple[str, str]] = {}
    new: Dict[str, Tuple[str, str]] = {}
    _delta_items(before, "", old)
    _delta_items(after, "", new)
    titles: Dict[str, str] = {}
    for items in (old, new):
        for path, (kind, text) in items.items():
            if kind == "str" and path.startswith("chapters[") and path.endswith("].title"):
                titles[path[: -len(".title")]] = text
    paths = list(new) + [path for path in old if path not in new]
    blocks: List[str] = []
    for path in paths:
        old_kind, old_text = old.get(path, ("", ""))
        new_kind, new_text = new.get(path, ("", ""))
        before_sentences = _delta_sentences(old_text)
        after_sentences = _delta_sentences(new_text)
        if old_kind and new_kind and old_kind != new_kind:
            removed = before_sentences or [json.dumps(old_text)]
            added = after_sentences or [json.dumps(new_text)]
        else:
            removed = list(before_sentences)
            for sentence in after_sentences:
                if sentence in removed:
                    removed.remove(sentence)
            added = list(after_sentences)
            for sentence in before_sentences:
                if sentence in added:
                    added.remove(sentence)
        if not removed and not added:
            continue
        place, field = _delta_location(path, titles)
        lines = [f"## {_delta_header_text(place)} [{_delta_header_text(field)}]"]
        lines += [f"-{sentence}" for sentence in removed]
        lines += [f"+{sentence}" for sentence in added]
        blocks.append("\n".join(lines))
    return ("\n\n".join(blocks) + "\n" if blocks else ""), len(blocks)


def _run_delta(args: argparse.Namespace) -> int:
    if not args.out or not args.input:
        return _fail("Erro: --delta-from exige --input com o JSON depois da correção e --out com o caminho do arquivo de diferenças.")
    try:
        before = json.loads(Path(args.delta_from).expanduser().read_text(encoding="utf-8"))
        after = json.loads(Path(args.input).expanduser().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return _fail(f"Erro ao ler os JSON das diferenças: {error}")
    content, changed = document_delta(before, after)
    out_file = Path(args.out).expanduser()
    try:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(content, encoding="utf-8")
    except OSError as error:
        return _fail(f"Erro ao gravar as diferenças: {error}")
    print(json.dumps({"changed": changed}))
    return 0


def _reader_figure_lines(figure: Dict[str, Any]) -> List[str]:
    """Linhas de uma figura no texto do leitor novo: título, legenda e o conteúdo do tipo em texto."""
    kind = figure["type"]
    lines = [f"\n{t('reader.figure')}: {figure['title']}\n{figure['caption']}"]
    if kind == "bpmn":
        names = {node["id"]: node["text"] or t("figure.bpmn_join") for node in figure["nodes"]}
        lines.append(t("reader.lanes") + ": " + ", ".join(figure["lanes"]))
        lines += [f"- {node['lane']}: {names[node['id']]}" for node in figure["nodes"]]
        for flow in figure["flows"]:
            condition = f" ({flow['label']})" if flow["label"] else ""
            lines.append(f"- {names[flow['from']]} -> {names[flow['to']]}{condition}")
    elif kind == "state":
        names = {state["id"]: _tone_prefix(state.get("tone")) + state["text"] for state in figure["states"]}
        lines.append(f"- {t('figure.bpmn_start')}: {names[figure['initial']]}")
        lines += [f"- {t('figure.state')}: {names[state['id']]}" for state in figure["states"]]
        lines += [f"- {names[link['from']]} -> {names[link['to']]} ({link['label']})" for link in figure["transitions"]]
        lines += [f"- {t('figure.bpmn_end')}: {names[final]}" for final in figure["final"]]
    elif kind == "er":
        for entity in figure["entities"]:
            lines.append(f"- {t('figure.entity')} {entity['id']}")
            for attribute in entity["attributes"]:
                detail = " ".join(part for part in (attribute.get("key", ""), attribute.get("comment", "")) if part)
                lines.append(f"  - {attribute['type']} {attribute['name']}" + (f" ({detail})" if detail else ""))
        for relation in figure["relations"]:
            lines.append(f"- {relation['from']} ({relation['from_card']}) -> {relation['to']} ({relation['to_card']}): {relation['label']}")
    elif kind == "class":
        names = {item["id"]: item.get("text", item["id"]) for item in figure["classes"]}
        for item in figure["classes"]:
            lines.append(f"- {t('figure.class')} {names[item['id']]} {item.get('stereotype', '')}".rstrip())
            lines += [f"  - {member}" for member in item["attributes"] + item["methods"]]
        for relation in figure["relations"]:
            lines.append(f"- {names[relation['from']]} {relation['kind']} {names[relation['to']]} {relation.get('label', '')}".rstrip())
    elif kind == "graph":
        names = {node["id"]: _tone_prefix(node.get("tone")) + node["text"] for node in figure["nodes"]}
        groups = {group["id"]: group["text"] for group in figure.get("groups", [])}
        lines.append(f"{t('reader.notation')}: {figure['notation']}")
        for node in figure["nodes"]:
            place = f" [{t('reader.group')} {groups[node['group']]}]" if "group" in node else ""
            lines.append(f"- {node['shape']}: {names[node['id']]}{place}")
        for edge in figure["edges"]:
            notes = [edge["label"]] if "label" in edge else []
            notes += [t("reader.dashed")] if edge.get("style") == "dashed" else []
            label = f" ({', '.join(notes)})" if notes else ""
            lines.append(f"- {names[edge['from']]} -> {names[edge['to']]}{label}")
    elif kind == "timeline":
        lines += [f"- {period['text']}: " + "; ".join(period["events"]) for period in figure["periods"]]
    elif kind == "walkthrough":
        total = len(figure["steps"])
        for number, step in enumerate(figure["steps"], 1):
            lines.append(f"{t('walkthrough.count', number=number, total=total)}: {step['title']}\n{step['note']}")
            for table in step["tables"]:
                lines.append(f"- {table['name']}")
                lines += ["  " + " | ".join(row) for row in [table["columns"]] + table["rows"]]
    else:
        for step in figure["steps"]:
            if kind == "sequence":
                lines.append(f"- {step['from']} -> {step['to']}: {step['label']}")
                continue
            lines.append(f"- {step['text']}")
            if step.get("branch"):
                lines.append(f"  - {t('figure.flow_when', when=step['branch']['when'])} {step['branch']['text']}")
    return lines


def reader_text(spec: Dict[str, Any]) -> str:
    """Texto do arquivo do leitor novo, sem validar, com os rótulos no idioma do documento.

    Traz o título e, na ordem da página, cada capítulo com `plain`, figuras, `body` e interações; depois, os pontos na
    ordem dos capítulos. Fica fora o restante do JSON, porque `one_line` e `analysis.insight` revelariam a resposta da
    pergunta sobre a ideia principal.
    """
    with document_context(spec):
        lines = [f"{spec['title']}"]
        for chapter in spec["chapters"]:
            suffix = " " + t("reader.reference") if chapter.get("reference") else ""
            lines.append(f"\n## {chapter['title']}{suffix}")
            if chapter["plain"].strip():
                lines.append(f"\n{chapter['plain']}")
            for figure in chapter.get("figures", []):
                lines += _reader_figure_lines(figure)
            lines.append(f"\n{chapter['body']}")
            for interaction in chapter.get("interactive", []):
                lines.append(f"\n{t('reader.interaction')}: {interaction['title']}\n{interaction['caption']}\n{interaction['description']}")
        order = {chapter["id"]: index for index, chapter in enumerate(spec["chapters"])}
        points = sorted(spec.get("points", []), key=lambda point: order[point["chapter"]])
        if points:
            lines.append(f"\n## {t('points.title')}")
            lines += [f"\n{point['text']}" for point in points]
    return "\n".join(lines) + "\n"


def _run_reader_text(args: argparse.Namespace) -> int:
    if not args.input or not args.out:
        return _fail("Erro: --reader-text exige --input com o JSON do documento e --out com o caminho do arquivo do leitor.")
    try:
        spec = json.loads(Path(args.input).expanduser().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return _fail(f"Erro ao ler o JSON do documento: {error}")
    try:
        content = reader_text(spec)
    except (KeyError, TypeError, AttributeError, IndexError) as error:
        return _fail(f"Erro ao montar o texto do leitor: campo ausente ou de tipo inesperado ({error!r}).")
    out_file = Path(args.out).expanduser()
    try:
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(content, encoding="utf-8")
    except OSError as error:
        return _fail(f"Erro ao gravar o texto do leitor: {error}")
    print(out_file)
    return 0


def _video_scenes_problem(timing: Any, spec: Dict[str, Any]) -> Optional[str]:
    """Primeiro problema da lista de cenas de timeline.json para a página, ou None quando ela tem a forma esperada."""
    scenes = timing.get("scenes") if isinstance(timing, dict) else None
    if not isinstance(scenes, list) or not scenes:
        return "scenes: deve ser a lista de cenas do vídeo"
    chapters = {chapter["id"] for chapter in spec["chapters"]}
    for index, scene in enumerate(scenes):
        path = f"scenes[{index}]"
        if not isinstance(scene, dict):
            return f"{path}: deve ser um objeto"
        for field in ("title", "chapter"):
            if not isinstance(scene.get(field), str):
                return f"{path}.{field}: deve ser um texto"
        start = scene.get("start_s")
        if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or start < 0:
            return f"{path}.start_s: deve ser um número de segundos maior ou igual a zero"
        if scene["chapter"] and scene["chapter"] not in chapters:
            return f"{path}.chapter: o capítulo {scene['chapter']} não existe no JSON do documento"
    return None


def _read_video(args: argparse.Namespace, spec: Dict[str, Any], page: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Vídeo da página: o MP4 com o nome da página, ao lado dela, a legenda de --video-subtitles e as cenas de --video-timing."""
    if args.format != "html":
        return None, "Erro: --video-timing e --video-subtitles valem só com --format html; o fragmento do Confluence não tem vídeo."
    if "video" not in spec["view"]["formats"]:
        return None, "Erro: --video-timing exige video em view.formats do JSON do documento."
    try:
        timing = json.loads(Path(args.video_timing).expanduser().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return None, f"Erro ao ler os tempos do vídeo: {error}"
    try:
        subtitles = Path(args.video_subtitles).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return None, f"Erro ao ler a legenda do vídeo: {error}"
    if not subtitles.lstrip("\ufeff").startswith("WEBVTT"):
        return None, "Erro: a legenda do vídeo não é WebVTT; use o arquivo .vtt, que começa com WEBVTT."
    problem = _video_scenes_problem(timing, spec)
    if problem:
        return None, f"Erro: os tempos do vídeo não servem para a página: {problem}."
    name = page.name[: -len(".html")] if page.name.endswith(".html") else page.name
    return {"mp4": name + ".mp4", "vtt_text": subtitles, "scenes": timing["scenes"]}, None


READING_WORDS_PER_MINUTE = 200
MARKDOWN_LINK_RE = re.compile(r"\[([^\[\]\n]*)\]\(\s*[^)\s]*\s*\)")


def _reading_words(text: Any) -> int:
    """Conta as palavras do texto sem URLs, sem a sintaxe de link e sem a sintaxe de tabela."""
    if not isinstance(text, str):
        return 0
    lines = [line for line in text.splitlines() if not TABLE_SEPARATOR_RE.match(line) or "|" not in line]
    cleaned = MARKDOWN_LINK_RE.sub(r"\1", "\n".join(lines))
    cleaned = REFERENCE_URL_RE.sub(" ", cleaned).replace("|", " ")
    return sum(1 for word in cleaned.split() if any(char.isalnum() for char in word))


def _reading_minutes(spec: Dict[str, Any], reference: bool = False) -> int:
    """Minutos de leitura: palavras dos capítulos, das perguntas e das figuras a 200 por minuto, mais 1 por interação, arredondado para cima.

    Conta os capítulos fora de consulta; com reference=True, conta só os de consulta.
    """
    words = 0
    interactions = 0
    for chapter in spec.get("chapters", []):
        if _is_reference(chapter) != reference:
            continue
        for key in ("title", "plain", "body"):
            words += _reading_words(chapter.get(key))
        for key in ("quiz", "final_quiz"):
            for question in chapter.get(key, []):
                words += _reading_words(question.get("question"))
                words += sum(_reading_words(option.get("text")) for option in question.get("options", []))
        for figure in chapter.get("figures", []):
            words += _reading_words(figure.get("title")) + _reading_words(figure.get("caption"))
            if figure.get("type") == "walkthrough":
                words += sum(_reading_words(step.get("title")) + _reading_words(step.get("note")) for step in figure.get("steps", []))
        interactions += len(chapter.get("interactive", []))
    return math.ceil(words / READING_WORDS_PER_MINUTE) + interactions


def _points_minutes(spec: Dict[str, Any]) -> int:
    """Minutos para ler os textos de points, a 200 palavras por minuto, arredondado para cima."""
    points = spec.get("points", [])
    return math.ceil(sum(_reading_words(point.get("text")) for point in points) / READING_WORDS_PER_MINUTE)


CHROME_COMMANDS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome")
CHROME_MACOS_APPS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
)
CHROME_WINDOWS_VARIABLES = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")


def _is_outside_cwd(candidate: str, current: str) -> bool:
    """Verdadeiro para caminho absoluto que não está dentro da pasta atual."""
    if not os.path.isabs(candidate):
        return False
    try:
        real_candidate = os.path.realpath(candidate)
        real_current = os.path.realpath(current)
        return os.path.commonpath([real_candidate, real_current]) != real_current
    except ValueError:
        return True


def find_chrome(
    platform: str = sys.platform,
    environ: Mapping[str, str] = os.environ,
    which: Callable[[str], Optional[str]] = shutil.which,
    is_file: Callable[[str], bool] = os.path.isfile,
    cwd: Callable[[], str] = os.getcwd,
) -> Optional[str]:
    """Caminho do Chrome ou do Chromium: primeiro no PATH, depois nos locais de instalação do macOS e do Windows.

    A busca no PATH ignora entradas vazias e ".", e só aceita caminho absoluto fora da pasta atual, para não
    executar um binário plantado no repositório explicado.
    """
    entries = [
        entry.strip()
        for entry in (environ.get("PATH") or environ.get("Path") or "").split(os.pathsep)
        if entry.strip() not in ("", ".")
    ]
    if entries:
        safe_path = os.pathsep.join(entries)
        for command in CHROME_COMMANDS:
            found = which(command, path=safe_path)
            if found and _is_outside_cwd(found, cwd()):
                return found
    if platform == "darwin":
        for app in CHROME_MACOS_APPS:
            candidates = (app, os.path.join(os.path.expanduser("~"), app.lstrip("/")))
            for candidate in candidates:
                if is_file(candidate):
                    return candidate
    elif platform in ("win32", "cygwin", "msys"):
        for variable in CHROME_WINDOWS_VARIABLES:
            base = environ.get(variable)
            if not base:
                continue
            candidate = ntpath.join(base, "Google", "Chrome", "Application", "chrome.exe")
            if is_file(candidate):
                return candidate.replace("\\", "/")
    return None


def browser_dump(page: str, profile: str, log: str, timeout: float = 60) -> int:
    """Abre a página no Chrome sem janela e grava o stderr em log; devolve 1 sem Chrome e 124 no tempo limite."""
    chrome = find_chrome()
    if chrome is None:
        return 1
    command = [
        chrome,
        "--headless=new",
        "--disable-gpu",
        f"--user-data-dir={profile}",
        "--enable-logging=stderr",
        "--virtual-time-budget=5000",
        "--dump-dom",
        page,
    ]
    with open(log, "wb") as log_file:
        try:
            result = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=log_file, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return 124
        except OSError:
            return 1
    return result.returncode


def _run_browser_dump(args: argparse.Namespace) -> int:
    if not args.profile or not args.log:
        return _fail("Erro: --browser-dump exige --profile e --log.")
    if find_chrome() is None:
        return _fail("navegador não encontrado")
    return browser_dump(args.browser_dump, args.profile, args.log)


def _run_document_dir(args: argparse.Namespace) -> int:
    try:
        created = create_document_dir(args.document_dir, args.base)
    except ValueError as error:
        return _fail(f"Erro: {error}")
    except OSError as error:
        return _fail(f"Erro ao criar a pasta do documento: {error}")
    print(created)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="explain_render.py",
        description="Valida a especificação JSON de um documento e gera a página HTML ou o fragmento do Confluence.",
    )
    parser.add_argument("--input", "-i", help="Arquivo JSON de especificação (padrão: lê de stdin)")
    parser.add_argument("--out", "-o", help="Caminho de saída do arquivo")
    parser.add_argument("--format", choices=("html", "confluence"), default="html", help="Formato de saída")
    parser.add_argument("--open", action="store_true", help="Abre o arquivo gerado no navegador padrão")
    parser.add_argument("--json", action="store_true", help="Retorna resultado em formato JSON")
    parser.add_argument(
        "--write-rules",
        choices=tuple(RULES_BY_MODE),
        help="Grava em --out as regras de writing, verification, video ou video-verification, sem marcadores, e não lê a especificação",
    )
    parser.add_argument(
        "--formats",
        default=",".join(FORMATS),
        help=f"Formatos do documento para --write-rules writing, separados por vírgula ({', '.join(FORMATS)})",
    )
    parser.add_argument(
        "--lang",
        choices=LANGS,
        help="Idioma do documento para --write-rules; com en ou es, o registro sai sem os padrões do pt-BR (padrão: registro completo)",
    )
    parser.add_argument(
        "--document-dir",
        metavar="ALVO",
        help="Cria a pasta permanente do documento para o alvo, imprime o caminho e não lê a especificação",
    )
    parser.add_argument(
        "--browser-dump",
        metavar="PAGINA",
        help="Abre a página no Chrome sem janela, grava o stderr em --log e não lê a especificação",
    )
    parser.add_argument("--profile", help="Pasta de perfil do Chrome para --browser-dump")
    parser.add_argument("--log", help="Arquivo do stderr do Chrome para --browser-dump")
    parser.add_argument("--base", help="Pasta base para --document-dir (padrão: pasta de dados do usuário)")
    parser.add_argument(
        "--delta-from",
        metavar="ANTES",
        help="Grava em --out as frases que mudaram entre o JSON ANTES e --input, sem validar nem renderizar",
    )
    parser.add_argument(
        "--reader-text",
        action="store_true",
        help="Grava em --out o texto do leitor novo do JSON de --input, com os rótulos no idioma do documento, sem validar nem renderizar",
    )
    parser.add_argument(
        "--video-timing",
        metavar="TEMPOS",
        help="timeline.json do vídeo; com --video-subtitles, a página ganha o player do MP4 de mesmo nome, ao lado dela, e a lista de cenas",
    )
    parser.add_argument(
        "--video-subtitles",
        metavar="VTT",
        help="Legenda WebVTT do vídeo, embutida na página; vale só junto com --video-timing",
    )
    args = parser.parse_args(argv)

    if args.document_dir is not None:
        return _run_document_dir(args)
    if args.browser_dump is not None:
        return _run_browser_dump(args)
    if args.write_rules:
        return _run_write_rules(args)
    if args.delta_from is not None:
        return _run_delta(args)
    if args.reader_text:
        return _run_reader_text(args)
    if (args.video_timing is None) != (args.video_subtitles is None):
        return _fail("Erro: --video-timing e --video-subtitles vão juntos; informe os dois para pôr o player na página, ou nenhum.")

    try:
        if args.input:
            content = Path(args.input).expanduser().read_text(encoding="utf-8")
        else:
            content = sys.stdin.read()
        if not content.strip():
            return _fail("Erro: entrada vazia. Forneça o JSON via stdin ou com a flag --input.")
        spec = json.loads(content)
    except (OSError, UnicodeDecodeError, ValueError) as error:
        return _fail(f"Erro ao ler a especificação: {error}")

    errors = validate_spec(spec)
    if errors:
        return _fail(*errors)

    out_file = output_path(spec["title"], args.format, args.out)
    video = None
    if args.video_timing is not None:
        video, error = _read_video(args, spec, out_file)
        if error:
            return _fail(error)
    try:
        rendered = render_confluence(spec) if args.format == "confluence" else render_html(spec, video=video)
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(rendered, encoding="utf-8")
    except OSError as error:
        return _fail(f"Erro ao gravar o arquivo de saída: {error}")

    if args.open:
        try:
            subprocess.run(["xdg-open", str(out_file)], check=False)
        except Exception:
            pass

    if args.json:
        result: Dict[str, Any] = {"file": str(out_file), "title": spec["title"], "format": args.format}
        if args.format == "html":
            result["reading_minutes"] = _reading_minutes(spec)
            result["reference_minutes"] = _reading_minutes(spec, reference=True)
            result["points_minutes"] = _points_minutes(spec)
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("Documento gerado com sucesso:")
        print(out_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
