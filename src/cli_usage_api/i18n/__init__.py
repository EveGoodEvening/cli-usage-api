"""Shared zh/en text: the message catalog and its renderer."""

from cli_usage_api.i18n.catalog import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    Joiner,
    Lang,
    normalize_language,
)
from cli_usage_api.i18n.render import label_text, render, segments, t, without_key

__all__ = [
    "DEFAULT_LANGUAGE",
    "LANGUAGES",
    "Joiner",
    "Lang",
    "label_text",
    "normalize_language",
    "render",
    "segments",
    "t",
    "without_key",
]
