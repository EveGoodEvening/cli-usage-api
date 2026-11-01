"""The shared zh/en message catalog: loading, validation and template parsing.

Pure stdlib with no domain import, so ``domain`` can depend on it. The catalog
(``messages.json``) is the single source for provider/domain/service text and the
display vocabulary both dashboards share; the web keeps a byte-identical mirror.
Loading fails fast on any rule violation.

Template grammar: ``{name}`` substitutes a formatted parameter; ``{name|one|other}``
selects ``one`` when the ``int`` parameter equals 1, otherwise ``other`` (never in
zh). Any other ``{`` or ``}`` is an error.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from functools import cache
from importlib.resources import files
from types import MappingProxyType
from typing import Literal

Lang = Literal["zh", "en"]
LANGUAGES: tuple[Lang, ...] = ("zh", "en")
DEFAULT_LANGUAGE: Lang = "zh"
PARAM_TYPES = frozenset({"int", "pad2", "text", "raw", "money", "cents", "date"})
MAX_PARAMS = 8
MAX_KEY_LENGTH = 96

_KEY = re.compile(r"[a-z0-9_]+(?:\.[a-z0-9_]+)*")
_NAME = re.compile(r"[a-z][a-z0-9_]*")
_PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)(?:\|([^{}|]*)\|([^{}|]*))?\}")


class Joiner(StrEnum):
    SENTENCES = "sentences"
    SPACE = "space"
    SEMICOLON = "semicolon"
    MIDDOT = "middot"
    COMMA = "comma"


class CatalogError(ValueError):
    """The packaged message catalog violates its format rules."""


@dataclass(frozen=True, slots=True)
class Entry:
    params: Mapping[str, str]
    templates: Mapping[Lang, str]


# A parsed template token: literal text, or (param name, plural forms or None).
Token = str | tuple[str, tuple[str, str] | None]


def parse_template(template: str) -> tuple[Token, ...]:
    """Split a template into literal text and placeholders; stray braces are errors."""
    tokens: list[Token] = []
    position = 0
    for match in _PLACEHOLDER.finditer(template):
        literal = template[position : match.start()]
        if "{" in literal or "}" in literal:
            raise CatalogError("Stray brace in template.")
        if literal:
            tokens.append(literal)
        plural = None if match[2] is None else (match[2], match[3])
        tokens.append((match[1], plural))
        position = match.end()
    tail = template[position:]
    if "{" in tail or "}" in tail:
        raise CatalogError("Stray brace in template.")
    if tail:
        tokens.append(tail)
    return tuple(tokens)


def _entry(key: str, value: object) -> Entry:
    if not isinstance(key, str) or len(key) > MAX_KEY_LENGTH or not _KEY.fullmatch(key):
        raise CatalogError("Invalid message key.")
    if not isinstance(value, dict) or not set(value) <= {"params", *LANGUAGES}:
        raise CatalogError(f"Invalid entry: {key}")
    params = value.get("params", {})
    if (
        not isinstance(params, dict)
        or len(params) > MAX_PARAMS
        or any(not isinstance(name, str) or not _NAME.fullmatch(name) for name in params)
        or any(kind not in PARAM_TYPES for kind in params.values())
        or ("raw" in params.values() and key != "raw")
    ):
        raise CatalogError(f"Invalid params: {key}")
    templates = {}
    for lang in LANGUAGES:
        template = value.get(lang)
        if not isinstance(template, str) or not template:
            raise CatalogError(f"Missing {lang} template: {key}")
        names = set()
        for token in parse_template(template):
            if isinstance(token, str):
                continue
            name, plural = token
            if name not in params:
                raise CatalogError(f"Undeclared placeholder in {lang}: {key}")
            if plural is not None and (lang == "zh" or params[name] != "int"):
                raise CatalogError(f"Invalid plural in {lang}: {key}")
            names.add(name)
        if names != set(params):
            raise CatalogError(f"Unused parameter in {lang}: {key}")
        templates[lang] = template
    return Entry(MappingProxyType(dict(params)), MappingProxyType(templates))


def _load() -> tuple[Mapping[str, Entry], Mapping[Joiner, Mapping[Lang, str]]]:
    def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for name, item in pairs:
            if name in result:
                raise CatalogError("Duplicate catalog key.")
            result[name] = item
        return result

    text = files("cli_usage_api").joinpath("i18n/messages.json").read_text(encoding="utf-8")
    data = json.loads(text, object_pairs_hook=unique)
    if (
        not isinstance(data, dict)
        or set(data) != {"format", "languages", "joiners", "messages"}
        or data["format"] != 1
        or data["languages"] != list(LANGUAGES)
    ):
        raise CatalogError("Invalid catalog header.")
    joiners = data["joiners"]
    if not isinstance(joiners, dict) or set(joiners) != {item.value for item in Joiner}:
        raise CatalogError("Invalid joiners.")
    table = {}
    for joiner in Joiner:
        value = joiners[joiner.value]
        if (
            not isinstance(value, dict)
            or set(value) != set(LANGUAGES)
            or not all(isinstance(value[lang], str) for lang in LANGUAGES)
        ):
            raise CatalogError("Invalid joiner.")
        table[joiner] = MappingProxyType({lang: value[lang] for lang in LANGUAGES})
    messages = data["messages"]
    if not isinstance(messages, dict):
        raise CatalogError("Invalid messages.")
    catalog = {key: _entry(key, value) for key, value in messages.items()}
    return MappingProxyType(catalog), MappingProxyType(table)


CATALOG, JOINERS = _load()


def normalize_language(value: object) -> Lang:
    """``"zh"`` or ``"en"``; anything else is the default language."""
    return value if value in LANGUAGES else DEFAULT_LANGUAGE  # type: ignore[return-value]


def template(key: str, lang: Lang) -> str:
    """The raw template of ``key`` in ``lang``; KeyError for an unknown key."""
    return CATALOG[key].templates[lang]


@cache
def tokens(key: str, lang: Lang) -> tuple[Token, ...]:
    """The parsed template of ``key`` in ``lang`` (validated at load)."""
    return parse_template(template(key, lang))
