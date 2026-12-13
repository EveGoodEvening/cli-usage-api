"""Bounded, deterministic checks shared by value objects and their JSON codecs."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, NoReturn, TypeVar


class DomainError(ValueError):
    """Invalid local value, with no offending input in its message."""


def fail() -> NoReturn:
    raise DomainError("Invalid domain value.")


def integer(value: Any, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if type(value) is not int:
        fail()
    if minimum is not None and value < minimum:
        fail()
    if maximum is not None and value > maximum:
        fail()
    return value


E = TypeVar("E", bound=StrEnum)


def enum_value(cls: type[E], value: Any) -> E:
    try:
        return cls(value)
    except (ValueError, TypeError):
        raise DomainError("Invalid domain value.") from None


def text(value: Any, *, maximum: int = 256, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value):
        fail()
    return value


def sanitize_text(value: str, *, max_length: int = 256, brackets: bool = False) -> str:
    """Remove terminal escapes, controls and (unless ``brackets``) Rich markup delimiters."""
    text(value, maximum=1_048_576, empty=True)
    integer(max_length, minimum=1, maximum=4096)
    value = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", value)
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    return "".join(
        char
        for char in value
        if not unicodedata.category(char).startswith("C") and (brackets or char not in "[]")
    ).strip()[:max_length]


def display(value: str | None, maximum: int = 256) -> str | None:
    return None if value is None else sanitize_text(value, max_length=maximum)


def identifier(value: Any) -> str:
    text(value, maximum=128)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", value):
        fail()
    return value


def utc_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        fail()
    try:
        return value.astimezone(UTC)
    except (ValueError, OverflowError):
        raise DomainError("Invalid timestamp.") from None


def parse_timestamp(value: str) -> datetime:
    """Parse timezone-required RFC3339, never guess a numeric epoch unit."""
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value,
    ):
        fail()
    try:
        parsed = datetime.fromisoformat(value.upper())
    except ValueError:
        raise DomainError("Invalid timestamp.") from None
    return utc_datetime(parsed)


def format_timestamp(value: datetime) -> str:
    return utc_datetime(value).isoformat().replace("+00:00", "Z")


def optional_time(value: datetime | None) -> datetime | None:
    return None if value is None else utc_datetime(value)
