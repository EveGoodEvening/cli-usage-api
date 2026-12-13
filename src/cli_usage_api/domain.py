"""Immutable, secret-safe values shared by storage, providers and presentation.

JSON codecs are explicit: secrets are never serializable, Decimal percentages are
strings, money remains integer minor units, and timestamps are UTC RFC3339.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime
from decimal import (
    ROUND_HALF_EVEN,  # noqa: F401 - existing module attribute
    Decimal,
    InvalidOperation,
    localcontext,  # noqa: F401 - existing module attribute
)
from enum import StrEnum
from typing import Any

from cli_usage_api.core.amounts import (
    ExactMoney,
    Money,
    QuotaValue,
    credit_amount,
    format_two_decimals,
    group_thousands,
    percent,
    remaining_percent,
    round_to_cents,
)
from cli_usage_api.core.catalog import CATALOG, Joiner, template
from cli_usage_api.core.identity import (
    OPENAI_SESSION_MAX_LENGTH,
    OPENAI_SESSION_MIN_LENGTH,
    ResolvedCredential,
    account_id,
    claude_organization_id,
    new_account_id,
    openai_organization_id,
    openai_session_key,
    organization,
    provider_organization,
    validate_credential_binding,
)
from cli_usage_api.core.json_input import strict_json
from cli_usage_api.core.messages import (
    DIAGNOSTIC_CODES,
    DIAGNOSTIC_MESSAGES,
    MAX_JOIN_DEPTH,
    MAX_JOIN_PARTS,
    MAX_SAFE_INTEGER,
    Diagnostic,
    Msg,
    MsgJoin,
    MsgText,
    ParamValue,
    join,
    metric_label_msg,
    msg,
    raw,
    safe_money,
    text_depth,
)
from cli_usage_api.core.metrics import Grant, Metric, SourceRef, TransportError
from cli_usage_api.core.policy import (
    DEFAULT_POLL_INTERVAL_SECONDS,
    MAX_ACCOUNT_LABEL,
    MAX_POLL_INTERVAL_SECONDS,
    MAX_REFERENCE_LENGTH,
    MIN_POLL_INTERVAL_SECONDS,
    POLL_FLOOR_SECONDS,
    READ_CREDENTIAL_KINDS,
    REQUIRED_METRIC_IDS,
    CredentialKind,
    FetchState,
    GrantCategory,
    MetricId,
    MetricState,
    ProviderId,
    SourceKind,
    default_poll_interval_seconds,
    validate_credential_kind,
)
from cli_usage_api.core.validation import (
    DomainError,
    enum_value,
    fail,
    format_timestamp,
    integer,
    optional_time,
    parse_timestamp,
    sanitize_text,
    text,
    utc_datetime,
)

__all__ = [
    "CATALOG",
    "DEFAULT_POLL_INTERVAL_SECONDS",
    "DIAGNOSTIC_CODES",
    "DIAGNOSTIC_MESSAGES",
    "MAX_JOIN_DEPTH",
    "MAX_JOIN_PARTS",
    "MAX_SAFE_INTEGER",
    "OPENAI_SESSION_MAX_LENGTH",
    "OPENAI_SESSION_MIN_LENGTH",
    "POLL_FLOOR_SECONDS",
    "READ_CREDENTIAL_KINDS",
    "REQUIRED_METRIC_IDS",
    "SCHEMA_VERSION",
    "Account",
    "CredentialKind",
    "Diagnostic",
    "DomainError",
    "ExactMoney",
    "FetchState",
    "Grant",
    "GrantCategory",
    "Joiner",
    "Metric",
    "MetricId",
    "MetricState",
    "Money",
    "Msg",
    "MsgJoin",
    "MsgText",
    "ParamValue",
    "ProviderId",
    "QuotaValue",
    "ResolvedCredential",
    "Snapshot",
    "SourceKind",
    "SourceRef",
    "TransportError",
    "claude_organization_id",
    "credit_amount",
    "default_poll_interval_seconds",
    "dumps",
    "format_timestamp",
    "format_two_decimals",
    "group_thousands",
    "join",
    "loads",
    "message_from_dict",
    "message_to_dict",
    "metric_label_msg",
    "msg",
    "new_account_id",
    "openai_organization_id",
    "openai_session_key",
    "parse_timestamp",
    "percent",
    "raw",
    "remaining_percent",
    "round_to_cents",
    "safe_money",
    "sanitize_text",
    "template",
    "text_depth",
    "utc_datetime",
    "validate_credential_binding",
    "validate_credential_kind",
]


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    provider: ProviderId
    label: str
    credential_ref: str | None = None
    credential_kind: CredentialKind | None = None
    credential_selector: str | None = None
    organization_id: str | None = None
    poll_interval_seconds: int = DEFAULT_POLL_INTERVAL_SECONDS
    enabled: bool = True

    def __post_init__(self) -> None:
        account_id(self.id)
        object.__setattr__(self, "provider", enum_value(ProviderId, self.provider))
        object.__setattr__(self, "label", sanitize_text(self.label, max_length=MAX_ACCOUNT_LABEL))
        if not self.label:
            fail()
        integer(
            self.poll_interval_seconds,
            minimum=MIN_POLL_INTERVAL_SECONDS,
            maximum=MAX_POLL_INTERVAL_SECONDS,
        )
        if type(self.enabled) is not bool:
            fail()
        if (self.credential_ref is None) != (self.credential_kind is None):
            fail()
        if self.credential_kind is not None:
            object.__setattr__(
                self, "credential_kind", enum_value(CredentialKind, self.credential_kind)
            )
            validate_credential_kind(self.provider, self.credential_kind)
            text(self.credential_ref, maximum=MAX_REFERENCE_LENGTH)
        if self.credential_selector is not None:
            text(self.credential_selector, maximum=1024)
            if self.provider != ProviderId.GROK_SUBSCRIPTION:
                fail()
        provider_organization(self.provider, self.organization_id)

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
        account_id(self.account_id)
        if type(self.metrics) is not tuple or not all(isinstance(m, Metric) for m in self.metrics):
            fail()
        if type(self.grants) is not tuple or not all(isinstance(g, Grant) for g in self.grants):
            fail()
        if len({metric.id for metric in self.metrics}) != len(self.metrics):
            fail()
        object.__setattr__(self, "fetch_state", enum_value(FetchState, self.fetch_state))
        object.__setattr__(self, "attempted_at", utc_datetime(self.attempted_at))
        for name in ("fetched_at", "retry_at"):
            object.__setattr__(self, name, optional_time(getattr(self, name)))
        if self.diagnostic is not None and not isinstance(self.diagnostic, Diagnostic):
            fail()
        organization(self.organization_id)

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
                    fail()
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


def message_to_dict(message: MsgText | None) -> dict[str, Any] | None:
    """Encode only structured message text, including an optional absent detail."""
    if message is not None and not isinstance(message, (Msg, MsgJoin)):
        raise DomainError("Expected a message.")
    return _encode(message)


def message_from_dict(value: object) -> MsgText:
    """Validate a message with the same depth and type limits as snapshot input."""
    return _text_from_dict(value)


def _mapping(value: Any) -> dict[str, Any]:
    if type(value) is not dict or not all(isinstance(key, str) for key in value):
        fail()
    return value.copy()


def _array(value: Any) -> list[Any]:
    if type(value) is not list:
        fail()
    return value


def _keys(cls: type, data: dict[str, Any]) -> None:
    if not is_dataclass(cls) or set(data) - {item.name for item in fields(cls) if item.init}:
        fail()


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
            fail()
        return Msg(
            data["key"],
            tuple((name, _param_from_dict(schema[name], item)) for name, item in params.items()),
        )
    if set(data) == {"join", "parts"} and depth < MAX_JOIN_DEPTH:
        parts = _array(data["parts"])
        if len(parts) > MAX_JOIN_PARTS:
            fail()
        return MsgJoin(
            enum_value(Joiner, data["join"]),
            tuple(_text_from_dict(part, depth + 1) for part in parts),
        )
    raise DomainError("Invalid serialized text.")


def _metric_from_dict(value: Any) -> Metric:
    data = _mapping(value)
    try:
        data["source"] = _construct(SourceRef, data["source"])
        label = message_from_dict(data["label"])
        if not isinstance(label, Msg):
            fail()
        data["label"] = label
        if data.get("detail") is not None:
            data["detail"] = message_from_dict(data["detail"])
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


def loads(value: str) -> Account | Snapshot:
    text(value, maximum=1_048_576)
    try:
        data = strict_json(value, exact=True)
    except (ValueError, RecursionError, InvalidOperation):
        raise DomainError("Invalid serialized JSON.") from None
    data = _mapping(data)
    if set(data) != {"schema_version", "type", "value"}:
        fail()
    version = integer(data["schema_version"], minimum=1, maximum=SCHEMA_VERSION)
    if data["type"] == "Account":
        # Version 2 changed only snapshot text; an Account's shape is unchanged.
        return Account.from_dict(data["value"])
    if data["type"] == "Snapshot":
        if version != SCHEMA_VERSION:
            raise DomainError("Unsupported snapshot schema version.")
        return Snapshot.from_dict(data["value"])
    raise DomainError("Unknown serialized value type.")
