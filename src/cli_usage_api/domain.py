"""Immutable, secret-safe values shared by storage, providers and presentation.

JSON codecs are explicit: secrets are never serializable, Decimal percentages are
strings, money remains integer minor units, and timestamps are UTC RFC3339.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext
from enum import StrEnum
from types import MappingProxyType
from typing import Any
from uuid import UUID, uuid4

from cli_usage_api.i18n.catalog import CATALOG, Joiner, template


class DomainError(ValueError):
    """Invalid local value, with no offending input in its message."""


class ProviderId(StrEnum):
    CLAUDE_SUBSCRIPTION = "claude_subscription"
    CLAUDE_PLATFORM = "claude_platform"
    CODEX_SUBSCRIPTION = "codex_subscription"
    GROK_SUBSCRIPTION = "grok_subscription"
    OPENAI_PLATFORM = "openai_platform"


class CredentialKind(StrEnum):
    CLAUDE_CODE_FILE = "claude_code_file"
    GROK_AUTH_FILE = "grok_auth_file"
    CODEX_AUTH_FILE = "codex_auth_file"
    CONSOLE_SESSION = "console_session"
    # platform.openai.com dashboard session key (``session.sensitive_id``).
    OPENAI_PLATFORM_SESSION = "openai_platform_session"
    MANUAL_BEARER = "manual_bearer"
    API_KEY = "api_key"


class MetricId(StrEnum):
    CLAUDE_FIVE_HOUR = "claude.subscription.five_hour"
    CLAUDE_WEEKLY = "claude.subscription.weekly"
    CLAUDE_FABLE_WEEKLY = "claude.subscription.fable_weekly"
    CLAUDE_PURCHASED_BALANCE = "claude.platform.purchased_balance"
    CLAUDE_PROMOTIONAL_BALANCE = "claude.platform.promotional_balance"
    CLAUDE_TOTAL_BALANCE = "claude.platform.total_balance"
    CODEX_WEEKLY = "codex.subscription.weekly"
    CODEX_FIVE_HOUR = "codex.subscription.five_hour"
    OPENAI_AVAILABLE_BALANCE = "openai.platform.available_balance"
    # Optional extras, never required rows.
    CLAUDE_EXTRA_USAGE = "claude.subscription.extra_usage"
    # Emitted only when the subscription account has an explicitly selected org.
    CLAUDE_CREDIT_BALANCE = "claude.subscription.credit_balance"
    OPENAI_PAID_AVAILABLE_BALANCE = "openai.platform.paid_available_balance"
    CODEX_CREDITS = "codex.subscription.credits"
    GROK_SHARED_POOL = "grok.subscription.shared_pool"
    GROK_BUILD = "grok.product.build"
    GROK_CHAT = "grok.product.chat"


REQUIRED_METRIC_IDS = MappingProxyType(
    {
        ProviderId.CLAUDE_SUBSCRIPTION: (
            MetricId.CLAUDE_FIVE_HOUR,
            MetricId.CLAUDE_WEEKLY,
            MetricId.CLAUDE_FABLE_WEEKLY,
        ),
        ProviderId.CLAUDE_PLATFORM: (
            MetricId.CLAUDE_PURCHASED_BALANCE,
            MetricId.CLAUDE_PROMOTIONAL_BALANCE,
            MetricId.CLAUDE_TOTAL_BALANCE,
        ),
        ProviderId.CODEX_SUBSCRIPTION: (MetricId.CODEX_WEEKLY,),
        ProviderId.GROK_SUBSCRIPTION: (
            MetricId.GROK_SHARED_POOL,
            MetricId.GROK_BUILD,
            MetricId.GROK_CHAT,
        ),
        ProviderId.OPENAI_PLATFORM: (MetricId.OPENAI_AVAILABLE_BALANCE,),
    }
)

READ_CREDENTIAL_KINDS = MappingProxyType(
    {
        ProviderId.CLAUDE_SUBSCRIPTION: frozenset(
            {
                CredentialKind.CLAUDE_CODE_FILE,
                CredentialKind.MANUAL_BEARER,
            }
        ),
        ProviderId.CLAUDE_PLATFORM: frozenset({CredentialKind.CONSOLE_SESSION}),
        ProviderId.CODEX_SUBSCRIPTION: frozenset({CredentialKind.CODEX_AUTH_FILE}),
        ProviderId.GROK_SUBSCRIPTION: frozenset(
            {
                CredentialKind.GROK_AUTH_FILE,
                CredentialKind.MANUAL_BEARER,
            }
        ),
        ProviderId.OPENAI_PLATFORM: frozenset({CredentialKind.OPENAI_PLATFORM_SESSION}),
    }
)

# Providers whose only management kinds are their read kinds (no API-key records).
_NO_API_KEY_PROVIDERS = frozenset({ProviderId.CODEX_SUBSCRIPTION, ProviderId.OPENAI_PLATFORM})

# Provider polling floors apply to saved accounts at runtime; the default is the
# initial interval for a newly added account.
POLL_FLOOR_SECONDS = MappingProxyType(
    {ProviderId.CLAUDE_SUBSCRIPTION: 180, ProviderId.OPENAI_PLATFORM: 300}
)
DEFAULT_POLL_INTERVAL_SECONDS = 60


def default_poll_interval_seconds(provider: ProviderId) -> int:
    """The initial interval for a new account: the provider floor, else 60 seconds."""
    return max(DEFAULT_POLL_INTERVAL_SECONDS, POLL_FLOOR_SECONDS.get(provider, 0))


class MetricState(StrEnum):
    READY = "ready"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    BLOCKED = "blocked"


class FetchState(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    UNCONFIGURED = "unconfigured"
    AUTH_REQUIRED = "auth_required"
    PERMISSION_DENIED = "permission_denied"
    RATE_LIMITED = "rate_limited"
    NETWORK_ERROR = "network_error"
    PROVIDER_ERROR = "provider_error"
    SCHEMA_ERROR = "schema_error"
    UPSTREAM_CONTRACT_MISSING = "upstream_contract_missing"


class SourceKind(StrEnum):
    PRIVATE_HTTP = "private_http"
    OFFLINE_DEMO = "offline_demo"
    UNRESOLVED = "unresolved"


class GrantCategory(StrEnum):
    PURCHASED = "purchased"
    PROMOTIONAL = "promotional"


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


def _fail() -> None:
    raise DomainError("Invalid domain value.")


def _integer(value: Any, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if type(value) is not int:
        _fail()
    if minimum is not None and value < minimum:
        _fail()
    if maximum is not None and value > maximum:
        _fail()
    return value


def _enum(cls: type[StrEnum], value: Any) -> StrEnum:
    try:
        return cls(value)
    except (ValueError, TypeError):
        raise DomainError("Invalid domain value.") from None


def _text(value: Any, *, maximum: int = 256, empty: bool = False) -> str:
    if not isinstance(value, str) or len(value) > maximum or (not empty and not value):
        _fail()
    return value


def sanitize_text(value: str, *, max_length: int = 256, brackets: bool = False) -> str:
    """Remove terminal escapes, controls and (unless ``brackets``) Rich markup delimiters."""
    _text(value, maximum=1_048_576, empty=True)
    _integer(max_length, minimum=1, maximum=4096)
    value = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", value)
    value = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", value)
    return "".join(
        char
        for char in value
        if not unicodedata.category(char).startswith("C") and (brackets or char not in "[]")
    ).strip()[:max_length]


def _display(value: str | None, maximum: int = 256) -> str | None:
    return None if value is None else sanitize_text(value, max_length=maximum)


def _identifier(value: Any) -> str:
    _text(value, maximum=128)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]*", value):
        _fail()
    return value


def _account_id(value: Any) -> str:
    _text(value, maximum=36)
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError):
        raise DomainError("Invalid account ID.") from None
    if str(parsed) != value:
        _fail()
    return value


def new_account_id() -> str:
    return str(uuid4())


_CANONICAL_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Local format assumption (no sourced regex): ``org-`` plus an alphanumeric ID.
_OPENAI_ORGANIZATION = re.compile(r"org-[A-Za-z0-9]{8,64}")


def _organization(value: str | None) -> str | None:
    if value is not None and (
        not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,68}", value)
    ):
        _fail()
    return value


def _provider_organization(provider: ProviderId, value: str | None) -> None:
    """Organization rules per provider: optional, required or forbidden."""
    if provider == ProviderId.OPENAI_PLATFORM:
        if not isinstance(value, str) or not _OPENAI_ORGANIZATION.fullmatch(value):
            _fail()
    elif value is None:
        return
    elif provider == ProviderId.CLAUDE_PLATFORM:
        if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", value):
            _fail()
    elif provider == ProviderId.CLAUDE_SUBSCRIPTION:
        if not _CANONICAL_UUID.fullmatch(value):
            _fail()
    else:
        _fail()


def claude_organization_id(value: object) -> str:
    """A Claude subscription organization: a lowercase canonical UUID."""
    if not isinstance(value, str) or not _CANONICAL_UUID.fullmatch(value):
        raise DomainError("Invalid organization ID.")
    return value


def openai_organization_id(value: object) -> str:
    """An OpenAI Platform organization ID, ``org-`` plus 8..64 ASCII letters/digits.

    Surrounding whitespace is removed; nothing else is altered.
    """
    if isinstance(value, str):
        value = value.strip()
    if not isinstance(value, str) or not _OPENAI_ORGANIZATION.fullmatch(value):
        raise DomainError("Invalid organization ID.")
    return value


OPENAI_SESSION_MIN_LENGTH = 20
OPENAI_SESSION_MAX_LENGTH = 4096


def openai_session_key(value: object) -> str:
    """Accept only a bare dashboard session token value.

    Surrounding whitespace is removed; internal whitespace/controls, a ``Bearer``
    prefix, header text (``Cookie:``/``Authorization:``), a cookie ``name=value``
    pair, JSON/HAR-looking input and out-of-range lengths are rejected. No ``sess-`` prefix is required.
    """
    if not isinstance(value, str) or len(value) > 2 * OPENAI_SESSION_MAX_LENGTH:
        raise DomainError("Invalid session key.")
    value = value.strip()
    lowered = value.lower()
    if (
        not OPENAI_SESSION_MIN_LENGTH <= len(value) <= OPENAI_SESSION_MAX_LENGTH
        or any(not 0x21 <= ord(char) <= 0x7E for char in value)
        or lowered.startswith(("bearer", "cookie:", "authorization:"))
        or any(char in '{}[]"\\,;:<>=' for char in value)
    ):
        raise DomainError("Invalid session key.")
    return value


def utc_datetime(value: datetime) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        _fail()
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
        _fail()
    try:
        parsed = datetime.fromisoformat(value.upper())
    except ValueError:
        raise DomainError("Invalid timestamp.") from None
    return utc_datetime(parsed)


def format_timestamp(value: datetime) -> str:
    return utc_datetime(value).isoformat().replace("+00:00", "Z")


def _optional_time(value: datetime | None) -> datetime | None:
    return None if value is None else utc_datetime(value)


# Bound coefficient precision and stored scale before any exact arithmetic.
# These generous limits preserve provider decimals without letting a compact
# exponent force gigabytes of zero padding during subtraction or presentation.
_MAX_PERCENT_DIGITS = 1024
_MAX_PERCENT_EXPONENT = 1000
_MAX_PERCENT_TEXT_LENGTH = 4096


def percent(value: Decimal | int | str) -> Decimal:
    """Read exact nonnegative percentages within bounded precision and scale."""
    if type(value) not in (Decimal, int, str):
        _fail()
    if type(value) is str and len(value) > _MAX_PERCENT_TEXT_LENGTH:
        _fail()
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise DomainError("Invalid percentage.") from None
    if not result.is_finite() or result < 0:
        _fail()
    parts = result.as_tuple()
    if len(parts.digits) > _MAX_PERCENT_DIGITS or abs(parts.exponent) > _MAX_PERCENT_EXPONENT:
        _fail()
    return result


# Credit balances are non-currency counts; bound them tightly before any use.
_MAX_CREDIT_DIGITS = 40
_MAX_CREDIT_EXPONENT = 40
_MAX_CREDIT_TEXT_LENGTH = 64


def credit_amount(value: Decimal | int | str) -> Decimal:
    """Read an exact credit balance (zero/negative allowed) within bounded representation."""
    if type(value) not in (Decimal, int, str):
        _fail()
    if type(value) is str and len(value) > _MAX_CREDIT_TEXT_LENGTH:
        _fail()
    if type(value) is int and abs(value) >= 10**_MAX_CREDIT_DIGITS:
        _fail()
    try:
        result = Decimal(value)
    except (InvalidOperation, ValueError):
        raise DomainError("Invalid credit amount.") from None
    if not result.is_finite():
        _fail()
    parts = result.as_tuple()
    if len(parts.digits) > _MAX_CREDIT_DIGITS or abs(parts.exponent) > _MAX_CREDIT_EXPONENT:
        _fail()
    return result


def remaining_percent(used: Decimal | int | str) -> Decimal:
    used = percent(used)
    if used >= 100:
        return Decimal(0)
    with localcontext() as context:
        context.prec = max(28, len(used.as_tuple().digits) + abs(used.as_tuple().exponent) + 3)
        return Decimal(100) - used


def validate_credential_kind(
    provider: ProviderId, kind: CredentialKind, *, for_read: bool = False
) -> None:
    provider = _enum(ProviderId, provider)
    kind = _enum(CredentialKind, kind)
    allowed = READ_CREDENTIAL_KINDS[provider]
    if not for_read and provider not in _NO_API_KEY_PROVIDERS:
        allowed = allowed | {CredentialKind.API_KEY}
    if kind not in allowed:
        raise DomainError("Credential kind is not supported by this provider.")


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    provider: ProviderId
    label: str
    credential_ref: str | None = None
    credential_kind: CredentialKind | None = None
    credential_selector: str | None = None
    organization_id: str | None = None
    poll_interval_seconds: int = 60
    enabled: bool = True

    def __post_init__(self) -> None:
        _account_id(self.id)
        object.__setattr__(self, "provider", _enum(ProviderId, self.provider))
        object.__setattr__(self, "label", sanitize_text(self.label, max_length=80))
        if not self.label:
            _fail()
        _integer(self.poll_interval_seconds, minimum=30, maximum=3600)
        if type(self.enabled) is not bool:
            _fail()
        if (self.credential_ref is None) != (self.credential_kind is None):
            _fail()
        if self.credential_kind is not None:
            object.__setattr__(self, "credential_kind", _enum(CredentialKind, self.credential_kind))
            validate_credential_kind(self.provider, self.credential_kind)
            _text(self.credential_ref, maximum=4096)
        if self.credential_selector is not None:
            _text(self.credential_selector, maximum=1024)
            if self.provider != ProviderId.GROK_SUBSCRIPTION:
                _fail()
        _provider_organization(self.provider, self.organization_id)

    @property
    def effective_poll_interval_seconds(self) -> int:
        """Runtime cadence; preserve saved preferences without rewriting config."""
        return max(POLL_FLOOR_SECONDS.get(self.provider, 0), self.poll_interval_seconds)

    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Account:
        return _construct(cls, value)


@dataclass(frozen=True, slots=True)
class Money:
    minor: int
    currency: str
    exponent: int

    def __post_init__(self) -> None:
        _integer(self.minor)
        _integer(self.exponent, minimum=0, maximum=4)
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            _fail()

    def __add__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        if (self.currency, self.exponent) != (other.currency, other.exponent):
            raise DomainError("Money units must match.")
        return Money(self.minor + other.minor, self.currency, self.exponent)

    def format(self) -> str:
        digits = str(abs(self.minor)).zfill(self.exponent + 1)
        if self.exponent:
            digits = digits[: -self.exponent] + "." + digits[-self.exponent :]
        return f"{group_thousands(('-' if self.minor < 0 else '') + digits)} {self.currency}"


def group_thousands(text: str) -> str:
    """Comma-group the integer digits of plain fixed-point text (display only).

    ``"-1234567.891"`` -> ``"-1,234,567.891"``; the sign and decimals are kept as
    written. API JSON, snapshots and the debug log keep ungrouped exact values.
    """
    sign = "-" if text.startswith("-") else ""
    whole, dot, fraction = text[len(sign) :].partition(".")
    head = len(whole) % 3 or 3
    groups = [whole[:head], *(whole[i : i + 3] for i in range(head, len(whole), 3))]
    return sign + ",".join(groups) + dot + fraction


_CENT = Decimal("0.01")


def round_to_cents(value: Decimal) -> Decimal:
    """Round an exact bounded amount half-even to two decimal places (display only)."""
    value = credit_amount(value)
    with localcontext() as context:
        # credit_amount bounds digits and exponent, so this precision is exact.
        context.prec = 2 * (_MAX_CREDIT_DIGITS + _MAX_CREDIT_EXPONENT) + 4
        return value.quantize(_CENT, rounding=ROUND_HALF_EVEN)


def format_two_decimals(value: Decimal) -> str:
    """Half-even rounded, always two decimals, grouped plain notation (``1,137.50``)."""
    return group_thousands(f"{round_to_cents(value):f}")


@dataclass(frozen=True, slots=True)
class ExactMoney:
    """An exact provider money amount whose minor-unit scale is not reported.

    ``amount`` keeps the wire value (bounded like ``credit_amount``; zero and
    negative allowed). Presentation rounds to cents; data never does.
    """

    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if type(self.amount) not in (Decimal, int, str):
            _fail()
        object.__setattr__(self, "amount", credit_amount(self.amount))
        if not isinstance(self.currency, str) or not re.fullmatch(r"[A-Z]{3}", self.currency):
            _fail()

    def rounded_to_cents(self) -> tuple[Decimal, bool]:
        """The half-even cents value and whether rounding changed the amount."""
        rounded = round_to_cents(self.amount)
        return rounded, rounded != self.amount

    def format_cents(self) -> str:
        return f"{format_two_decimals(self.amount)} {self.currency}"


# Language-neutral text: a catalog key plus structured parameters. Each surface
# renders it in its own language; data/API JSON never carries localized prose.
ParamValue = int | str | Money | ExactMoney | datetime
MAX_SAFE_INTEGER = 2**53 - 1
MAX_JOIN_PARTS = 16
MAX_JOIN_DEPTH = 3


def _param(kind: str, value: Any) -> ParamValue:
    if kind == "int":
        return _integer(value, minimum=0, maximum=MAX_SAFE_INTEGER)
    if kind == "pad2":
        return _integer(value, minimum=0, maximum=99)
    if kind == "text":
        # Brackets stay (an IPv6 API address); every surface renders text without markup.
        return sanitize_text(value, max_length=120, brackets=True)
    if kind == "raw":
        return sanitize_text(value, max_length=1024)
    if kind == "money":
        # The web decodes JSON numbers as doubles: bound minor units like ``int``.
        if not isinstance(value, Money) or abs(value.minor) > MAX_SAFE_INTEGER:
            _fail()
        return value
    if kind == "cents":
        if not isinstance(value, ExactMoney):
            _fail()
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
            _fail()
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
        object.__setattr__(self, "joiner", _enum(Joiner, self.joiner))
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
    joiner = _enum(Joiner, joiner)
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
class QuotaValue:
    used_percent: Decimal | None = None
    remaining_percent: Decimal | None = None
    used_count: int | None = None
    limit_count: int | None = None
    remaining_count: int | None = None

    def __post_init__(self) -> None:
        for name in ("used_percent", "remaining_percent"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, percent(value))
        if self.used_percent is not None:
            expected = remaining_percent(self.used_percent)
            if self.remaining_percent is not None and self.remaining_percent != expected:
                _fail()
            object.__setattr__(self, "remaining_percent", expected)
        if self.remaining_percent is not None and self.remaining_percent > 100:
            _fail()
        for name in ("used_count", "limit_count", "remaining_count"):
            value = getattr(self, name)
            if value is not None:
                _integer(value, minimum=0)


@dataclass(frozen=True, slots=True)
class SourceRef:
    kind: SourceKind
    contract: str
    version_sensitive: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", _enum(SourceKind, self.kind))
        _identifier(self.contract)
        if type(self.version_sensitive) is not bool:
            _fail()


@dataclass(frozen=True, slots=True)
class Grant:
    category: GrantCategory
    granted: Money
    remaining: Money
    id: str | None = None
    program_id: str | None = None
    name: str | None = None
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "category", _enum(GrantCategory, self.category))
        if not isinstance(self.granted, Money) or not isinstance(self.remaining, Money):
            _fail()
        if (self.granted.currency, self.granted.exponent) != (
            self.remaining.currency,
            self.remaining.exponent,
        ):
            _fail()
        for name in ("id", "program_id", "name"):
            object.__setattr__(self, name, _display(getattr(self, name)))
        object.__setattr__(self, "expires_at", _optional_time(self.expires_at))


@dataclass(frozen=True, slots=True)
class Metric:
    id: str
    label: Msg
    state: MetricState
    source: SourceRef
    quota: QuotaValue | None = None
    balance: Money | None = None
    reset_at: datetime | None = None
    expires_at: datetime | None = None
    shared_pool_id: str | None = None
    detail: MsgText | None = None
    # Reported consumption (a product's pool share, or an aggregate without proven
    # pool semantics); never an allowance or a source for a derived remaining.
    share_percent: Decimal | None = None
    # Reported consumption against a spending cap; never a balance or allowance.
    spent: Money | None = None
    # The spending cap; same currency/exponent as ``spent`` when both are present.
    spend_limit: Money | None = None
    # Non-currency credit balance (unit "credits"); never converted to money.
    credits: Decimal | None = None
    # The source positively reported "no cap / unlimited".
    unlimited: bool = False
    # Exact money without a reported minor-unit scale; exclusive with every other value.
    exact_balance: ExactMoney | None = None

    def __post_init__(self) -> None:
        _identifier(self.id)
        if isinstance(self.label, str):
            # Convenience for tests and the scheduler; providers pass messages.
            object.__setattr__(self, "label", raw(sanitize_text(self.label, max_length=120)))
        if not isinstance(self.label, Msg):
            _fail()
        object.__setattr__(self, "state", _enum(MetricState, self.state))
        if not isinstance(self.source, SourceRef):
            _fail()
        if self.quota is not None and not isinstance(self.quota, QuotaValue):
            _fail()
        if self.balance is not None and not isinstance(self.balance, Money):
            _fail()
        if self.balance is not None and self.quota is not None:
            _fail()
        if self.share_percent is not None:
            if self.quota is not None or self.balance is not None:
                _fail()
            object.__setattr__(self, "share_percent", percent(self.share_percent))
        for name in ("spent", "spend_limit"):
            value = getattr(self, name)
            if value is None:
                continue
            if not isinstance(value, Money):
                _fail()
            if (
                self.balance is not None
                or self.share_percent is not None
                or self.credits is not None
            ):
                _fail()
        if (
            self.spent is not None
            and self.spend_limit is not None
            and (self.spent.currency, self.spent.exponent)
            != (self.spend_limit.currency, self.spend_limit.exponent)
        ):
            _fail()
        if self.credits is not None:
            if any(
                item is not None
                for item in (
                    self.quota,
                    self.balance,
                    self.share_percent,
                    self.spent,
                    self.spend_limit,
                )
            ):
                _fail()
            object.__setattr__(self, "credits", credit_amount(self.credits))
        if type(self.unlimited) is not bool:
            _fail()
        if self.unlimited and (self.spend_limit is not None or self.credits is not None):
            _fail()
        if self.exact_balance is not None and (
            not isinstance(self.exact_balance, ExactMoney)
            or self.unlimited
            or any(
                item is not None
                for item in (
                    self.quota,
                    self.balance,
                    self.share_percent,
                    self.spent,
                    self.spend_limit,
                    self.credits,
                )
            )
        ):
            _fail()
        object.__setattr__(self, "reset_at", _optional_time(self.reset_at))
        object.__setattr__(self, "expires_at", _optional_time(self.expires_at))
        if self.shared_pool_id is not None:
            _identifier(self.shared_pool_id)
        if self.detail is not None and not isinstance(self.detail, (Msg, MsgJoin)):
            raise DomainError("Metric detail must be a message.")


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


class TransportError(Exception):
    """Safe structured transport failure; no arbitrary message/body is accepted."""

    def __init__(
        self,
        fetch_state: FetchState,
        code: str,
        *,
        status: int | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        self.fetch_state = _enum(FetchState, fetch_state)
        self.code = Diagnostic(code).code
        if self.fetch_state in (FetchState.OK, FetchState.PARTIAL):
            _fail()
        self.status = None if status is None else _integer(status, minimum=100, maximum=599)
        self.retry_at = _optional_time(retry_at)
        super().__init__(DIAGNOSTIC_MESSAGES[self.code])


@dataclass(frozen=True, slots=True)
class ResolvedCredential:
    provider: ProviderId
    credential_kind: CredentialKind
    secret: str = field(repr=False)
    generation_fingerprint: str = field(repr=False)
    user_id: str | None = field(default=None, repr=False)
    expires_at: datetime | None = None
    organization_id: str | None = None
    codex_account_id: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "provider", _enum(ProviderId, self.provider))
        object.__setattr__(self, "credential_kind", _enum(CredentialKind, self.credential_kind))
        validate_credential_kind(self.provider, self.credential_kind)
        _text(self.secret, maximum=1_048_576)
        _identifier(self.generation_fingerprint)
        if self.user_id is not None:
            if self.provider != ProviderId.GROK_SUBSCRIPTION:
                _fail()
            _text(self.user_id)
        if self.provider == ProviderId.CODEX_SUBSCRIPTION:
            _text(self.codex_account_id)
            if any(not 33 <= ord(char) <= 126 for char in self.codex_account_id):
                _fail()
        elif self.codex_account_id is not None:
            _fail()
        object.__setattr__(self, "expires_at", _optional_time(self.expires_at))
        _provider_organization(self.provider, self.organization_id)


def validate_credential_binding(provider: ProviderId, credential: ResolvedCredential) -> None:
    provider = _enum(ProviderId, provider)
    if not isinstance(credential, ResolvedCredential) or credential.provider != provider:
        raise DomainError("Credential provider does not match the account.")
    validate_credential_kind(provider, credential.credential_kind, for_read=True)


@dataclass(frozen=True, slots=True)
class Snapshot:
    account_id: str
    metrics: tuple[Metric, ...]
    grants: tuple[Grant, ...]
    fetch_state: FetchState
    attempted_at: datetime
    fetched_at: datetime | None = None
    retry_at: datetime | None = None
    diagnostic: Diagnostic | None = None
    organization_id: str | None = None

    def __post_init__(self) -> None:
        _account_id(self.account_id)
        if type(self.metrics) is not tuple or not all(isinstance(m, Metric) for m in self.metrics):
            _fail()
        if type(self.grants) is not tuple or not all(isinstance(g, Grant) for g in self.grants):
            _fail()
        if len({metric.id for metric in self.metrics}) != len(self.metrics):
            _fail()
        object.__setattr__(self, "fetch_state", _enum(FetchState, self.fetch_state))
        object.__setattr__(self, "attempted_at", utc_datetime(self.attempted_at))
        for name in ("fetched_at", "retry_at"):
            object.__setattr__(self, name, _optional_time(getattr(self, name)))
        if self.diagnostic is not None and not isinstance(self.diagnostic, Diagnostic):
            _fail()
        _organization(self.organization_id)

    def to_dict(self) -> dict[str, Any]:
        return _encode(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Snapshot:
        data = _mapping(value)
        _keys(cls, data)
        try:
            data["metrics"] = tuple(_metric_from_dict(item) for item in _array(data["metrics"]))
            data["grants"] = tuple(_grant_from_dict(item) for item in _array(data["grants"]))
            for name in ("attempted_at", "fetched_at", "retry_at"):
                if data.get(name) is not None:
                    data[name] = parse_timestamp(data[name])
            if data.get("diagnostic") is not None:
                diagnostic = _mapping(data["diagnostic"])
                if set(diagnostic) != {"code"}:
                    _fail()
                data["diagnostic"] = Diagnostic(diagnostic["code"])
            return cls(**data)
        except (KeyError, TypeError):
            raise DomainError("Invalid serialized snapshot.") from None


_SERIALIZABLE = (
    Account,
    Money,
    ExactMoney,
    QuotaValue,
    SourceRef,
    Grant,
    Metric,
    Diagnostic,
    Snapshot,
)


def _encode(value: Any) -> Any:
    if isinstance(value, Msg):
        return {"key": value.key, "params": {name: _encode(item) for name, item in value.params}}
    if isinstance(value, MsgJoin):
        return {"join": value.joiner.value, "parts": [_encode(part) for part in value.parts]}
    if isinstance(value, _SERIALIZABLE):
        return {item.name: _encode(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return format_timestamp(value)
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, tuple):
        return [_encode(item) for item in value]
    if value is None or type(value) in (str, int, bool):
        return value
    raise DomainError("Value cannot be serialized.")


def _mapping(value: Any) -> dict[str, Any]:
    if type(value) is not dict or not all(isinstance(key, str) for key in value):
        _fail()
    return value.copy()


def _array(value: Any) -> list[Any]:
    if type(value) is not list:
        _fail()
    return value


def _keys(cls: type, data: dict[str, Any]) -> None:
    if set(data) - {item.name for item in fields(cls) if item.init}:
        _fail()


def _construct(cls: type, value: Any) -> Any:
    data = _mapping(value)
    _keys(cls, data)
    try:
        return cls(**data)
    except TypeError:
        raise DomainError("Invalid serialized value.") from None


def _grant_from_dict(value: Any) -> Grant:
    data = _mapping(value)
    try:
        data["granted"] = _construct(Money, data["granted"])
        data["remaining"] = _construct(Money, data["remaining"])
        if data.get("expires_at") is not None:
            data["expires_at"] = parse_timestamp(data["expires_at"])
    except KeyError:
        raise DomainError("Invalid serialized grant.") from None
    return _construct(Grant, data)


def _param_from_dict(kind: str, value: Any) -> ParamValue:
    if kind == "money":
        return _construct(Money, value)
    if kind == "cents":
        return _construct(ExactMoney, value)
    if kind == "date":
        return parse_timestamp(value)
    return value


def _text_from_dict(value: Any, depth: int = 0) -> MsgText:
    """Decode exactly ``{key, params}`` or ``{join, parts}`` against the catalog."""
    data = _mapping(value)
    if set(data) == {"key", "params"}:
        if not isinstance(data["key"], str) or data["key"] not in CATALOG:
            raise DomainError("Unknown message key.")
        schema = CATALOG[data["key"]].params
        params = _mapping(data["params"])
        if set(params) != set(schema):
            _fail()
        return Msg(
            data["key"],
            tuple((name, _param_from_dict(schema[name], item)) for name, item in params.items()),
        )
    if set(data) == {"join", "parts"} and depth < MAX_JOIN_DEPTH:
        parts = _array(data["parts"])
        if len(parts) > MAX_JOIN_PARTS:
            _fail()
        return MsgJoin(
            _enum(Joiner, data["join"]),
            tuple(_text_from_dict(part, depth + 1) for part in parts),
        )
    raise DomainError("Invalid serialized text.")


def _metric_from_dict(value: Any) -> Metric:
    data = _mapping(value)
    try:
        data["source"] = _construct(SourceRef, data["source"])
        label = _text_from_dict(data["label"])
        if not isinstance(label, Msg):
            _fail()
        data["label"] = label
        if data.get("detail") is not None:
            data["detail"] = _text_from_dict(data["detail"])
        for name, cls in (
            ("quota", QuotaValue),
            ("balance", Money),
            ("spent", Money),
            ("spend_limit", Money),
            ("exact_balance", ExactMoney),
        ):
            if data.get(name) is not None:
                data[name] = _construct(cls, data[name])
        for name in ("reset_at", "expires_at"):
            if data.get(name) is not None:
                data[name] = parse_timestamp(data[name])
    except KeyError:
        raise DomainError("Invalid serialized metric.") from None
    return _construct(Metric, data)


# 2: snapshot text became language-neutral messages. ``loads`` still accepts
# version-1 accounts, whose shape is unchanged; version-1 snapshots carried prose.
SCHEMA_VERSION = 2


def dumps(value: Account | Snapshot) -> str:
    if not isinstance(value, (Account, Snapshot)):
        raise DomainError("Only accounts and snapshots have a public JSON schema.")
    return json.dumps(
        {"schema_version": SCHEMA_VERSION, "type": type(value).__name__, "value": value.to_dict()},
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            _fail()
        result[key] = value
    return result


def loads(value: str) -> Account | Snapshot:
    _text(value, maximum=1_048_576)
    try:
        data = json.loads(
            value,
            object_pairs_hook=_unique_object,
            parse_constant=lambda _: _fail(),
            parse_float=Decimal,
        )
    except (ValueError, RecursionError):
        raise DomainError("Invalid serialized JSON.") from None
    data = _mapping(data)
    if set(data) != {"schema_version", "type", "value"}:
        _fail()
    version = _integer(data["schema_version"], minimum=1, maximum=SCHEMA_VERSION)
    if data["type"] == "Account":
        # Version 2 changed only snapshot text; an Account's shape is unchanged.
        return Account.from_dict(data["value"])
    if data["type"] == "Snapshot":
        if version != SCHEMA_VERSION:
            raise DomainError("Unsupported snapshot schema version.")
        return Snapshot.from_dict(data["value"])
    raise DomainError("Unknown serialized value type.")
