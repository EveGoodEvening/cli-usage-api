"""Language-independent message parameters and curated diagnostic codes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Any

from cli_usage_api.core.amounts import ExactMoney, Money
from cli_usage_api.core.catalog import CATALOG, Joiner, template
from cli_usage_api.core.validation import (
    DomainError,
    enum_value,
    fail,
    integer,
    sanitize_text,
    utc_datetime,
)

# Shared with consumer views that omit this one redundant placeholder.
GROK_MISSING_KEY = "grok.missing"

# Only these curated codes cross the diagnostic/exception boundary. Their text lives
# in the message catalog (``diagnostic.<code>``); extend it with reviewed messages,
# never with upstream text or exception reprs.
DIAGNOSTIC_CODES = (
    "invalid_config",
    "credential_unavailable",
    "credential_expired",
    "credential_mismatch",
    "unsafe_credential_file",
    "credential_selection_required",
    "secure_store_unavailable",
    "organization_selection_required",
    "forbidden_request",
    "auth_required",
    "permission_denied",
    "rate_limited",
    "network_error",
    "provider_error",
    "schema_error",
    "response_too_large",
    "partial_data",
    "balance_mismatch",
    "unconfigured",
    "upstream_contract_missing",
)
# The zh view (exceptions and the CLI); dashboards render ``Diagnostic.text``.
DIAGNOSTIC_MESSAGES = MappingProxyType(
    {code: template(f"diagnostic.{code}", "zh") for code in DIAGNOSTIC_CODES}
)


# Language-neutral text: a catalog key plus structured parameters. Each surface
# renders it in its own language; data/API JSON never carries localized prose.
ParamValue = int | str | Money | ExactMoney | datetime
MAX_SAFE_INTEGER = 2**53 - 1
MAX_JOIN_PARTS = 16
MAX_JOIN_DEPTH = 3
MAX_TEXT_LENGTH = 120
MAX_RAW_LENGTH = 1024


def _param(kind: str, value: Any) -> ParamValue:
    if kind == "int":
        return integer(value, minimum=0, maximum=MAX_SAFE_INTEGER)
    if kind == "pad2":
        return integer(value, minimum=0, maximum=99)
    if kind == "text":
        # Brackets stay (an IPv6 API address); every surface renders text without markup.
        return sanitize_text(value, max_length=MAX_TEXT_LENGTH, brackets=True)
    if kind == "raw":
        return sanitize_text(value, max_length=MAX_RAW_LENGTH)
    if kind == "money":
        # The web decodes JSON numbers as doubles: bound minor units like ``int``.
        if not isinstance(value, Money) or abs(value.minor) > MAX_SAFE_INTEGER:
            fail()
        return value
    if kind == "cents":
        if not isinstance(value, ExactMoney):
            fail()
        return value
    return utc_datetime(value)


@dataclass(frozen=True, slots=True)
class Msg:
    """A catalog message: ``key`` plus its declared parameters, sorted by name."""

    key: str
    params: tuple[tuple[str, ParamValue], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.key, str) or self.key not in CATALOG:
            raise DomainError("Unknown message key.")
        schema = CATALOG[self.key].params
        if type(self.params) is not tuple or not all(
            type(item) is tuple and len(item) == 2 for item in self.params
        ):
            fail()
        names = [name for name, _ in self.params]
        if len(set(names)) != len(names) or set(names) != set(schema):
            raise DomainError("Message parameters do not match the catalog.")
        object.__setattr__(
            self,
            "params",
            tuple(sorted((name, _param(schema[name], value)) for name, value in self.params)),
        )

    def get(self, name: str) -> ParamValue:
        for key, value in self.params:
            if key == name:
                return value
        raise KeyError(name)


@dataclass(frozen=True, slots=True)
class MsgJoin:
    """Messages joined by a per-language separator; canonical, bounded nesting."""

    joiner: Joiner
    parts: tuple[Msg | MsgJoin, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "joiner", enum_value(Joiner, self.joiner))
        if (
            type(self.parts) is not tuple
            or not 2 <= len(self.parts) <= MAX_JOIN_PARTS
            or not all(isinstance(part, (Msg, MsgJoin)) for part in self.parts)
            or any(isinstance(part, MsgJoin) and part.joiner == self.joiner for part in self.parts)
            or text_depth(self) > MAX_JOIN_DEPTH
        ):
            raise DomainError("Invalid joined message.")


MsgText = Msg | MsgJoin


def text_depth(text: MsgText) -> int:
    """Join nesting depth: a message is 0, a join is one more than its deepest part."""
    if isinstance(text, Msg):
        return 0
    return 1 + max(text_depth(part) for part in text.parts)


def msg(key: str, /, **params: ParamValue) -> Msg:
    return Msg(key, tuple(params.items()))


def join(joiner: Joiner, *parts: MsgText | None) -> MsgText | None:
    """Join the present parts; same-joiner children are spliced, 0 -> None, 1 -> itself."""
    joiner = enum_value(Joiner, joiner)
    flat: list[MsgText] = []
    for part in parts:
        if part is None:
            continue
        if isinstance(part, MsgJoin) and part.joiner == joiner:
            flat.extend(part.parts)
        else:
            flat.append(part)
    if not flat:
        return None
    if len(flat) == 1:
        return flat[0]
    return MsgJoin(joiner, tuple(flat))


def safe_money(value: Money) -> bool:
    """Whether ``value`` fits a message ``money`` parameter (web-safe minor units)."""
    return abs(value.minor) <= MAX_SAFE_INTEGER


def raw(text: str) -> Msg:
    """Verbatim text (sanitized, at most 1024 characters) in every language."""
    return msg("raw", text=text)


def metric_label_msg(metric_id: str) -> Msg:
    """The catalog label of a known metric ID, else the ID itself verbatim."""
    key = f"metric.{metric_id}"
    return msg(key) if key in CATALOG else raw(metric_id)


@dataclass(frozen=True, slots=True)
class Diagnostic:
    code: str

    def __post_init__(self) -> None:
        if not isinstance(self.code, str) or self.code not in DIAGNOSTIC_MESSAGES:
            raise DomainError("Unknown safe diagnostic code.")

    @property
    def message(self) -> str:
        """The zh text, for exceptions and the CLI; dashboards render ``text``."""
        return DIAGNOSTIC_MESSAGES[self.code]

    @property
    def text(self) -> Msg:
        return msg(f"diagnostic.{self.code}")
