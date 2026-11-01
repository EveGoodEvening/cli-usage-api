"""Render language-neutral messages in zh or en.

The web's ``render.ts`` mirrors this module exactly; the generated render vectors
(``web/src/i18n/vectors.json``) prove both produce identical text per language.
No locale-dependent number formatting is used anywhere.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

# ``domain`` imports the catalog, which imports this package: refer to the domain
# module lazily (attributes are read at call time) so either import order works.
from cli_usage_api import domain as _domain
from cli_usage_api.i18n.catalog import CATALOG, JOINERS, Lang, tokens

if TYPE_CHECKING:
    from cli_usage_api.domain import Msg, MsgText, ParamValue


def _format(kind: str, value: ParamValue) -> str:
    if kind == "pad2":
        return f"{value:02}"
    if kind == "money":
        return value.format()  # type: ignore[union-attr]
    if kind == "cents":
        return value.format_cents()  # type: ignore[union-attr]
    if kind == "date":
        return _domain.format_timestamp(value)[:10]  # type: ignore[arg-type]
    return str(value)


def segments(m: Msg, lang: Lang) -> tuple[tuple[str, str | None], ...]:
    """The rendered pieces of one message: (text, param name or None for literal text)."""
    schema = CATALOG[m.key].params
    values = dict(m.params)
    pieces: list[tuple[str, str | None]] = []
    for token in tokens(m.key, lang):
        if isinstance(token, str):
            piece: tuple[str, str | None] = (token, None)
        else:
            name, plural = token
            if plural is None:
                piece = (_format(schema[name], values[name]), name)
            else:
                piece = (plural[0] if values[name] == 1 else plural[1], None)
        if piece[1] is None and pieces and pieces[-1][1] is None:
            pieces[-1] = (pieces[-1][0] + piece[0], None)
        elif piece[0] or piece[1] is not None:
            pieces.append(piece)
    return tuple(pieces)


def render(text: MsgText | None, lang: Lang) -> str | None:
    if text is None:
        return None
    if isinstance(text, _domain.MsgJoin):
        return JOINERS[text.joiner][lang].join(render(part, lang) for part in text.parts)
    return "".join(piece for piece, _ in segments(text, lang))


def t(key: str, lang: Lang, /, **params: ParamValue) -> str:
    return render(_domain.msg(key, **params), lang)


def without_key(text: MsgText | None, key: str) -> MsgText | None:
    """Drop top-level messages with ``key``; the remaining parts are re-joined canonically."""
    if text is None:
        return None
    if isinstance(text, _domain.Msg):
        return None if text.key == key else text
    return _domain.join(
        text.joiner,
        *(part for part in text.parts if not (isinstance(part, _domain.Msg) and part.key == key)),
    )


def label_text(metric_id: str, lang: Lang) -> str | None:
    """The catalog label of a known metric ID, else None."""
    key = f"metric.{metric_id}"
    return t(key, lang) if key in CATALOG else None
