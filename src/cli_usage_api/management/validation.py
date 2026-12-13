"""Strict write input and fixed errors. Never construct accounts from arbitrary mappings."""

from __future__ import annotations

from collections.abc import Collection

from cli_usage_api.account_input import (
    MAX_HTTP_SECRET,
    AccountFlowError,
    validate_reference,
    validate_secret,
)
from cli_usage_api.core.identity import CANONICAL_UUID
from cli_usage_api.core.policy import (
    MAX_ACCOUNT_LABEL,
    MAX_POLL_INTERVAL_SECONDS,
    MIN_POLL_INTERVAL_SECONDS,
    allowed_kinds,
)
from cli_usage_api.domain import (
    CredentialKind,
    DomainError,
    ProviderId,
    openai_organization_id,
    sanitize_text,
)

MAX_LABEL_LENGTH = 1024
# Canonical lowercase UUID text, as ``str(uuid.UUID(...))`` renders account IDs.
UUID_PATTERN = CANONICAL_UUID
_HEX32 = frozenset("0123456789abcdef")


class OperationError(Exception):
    """Curated: only (status, code, retry_after); never a message or input."""

    def __init__(self, status: int, code: str, *, retry_after: int | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.retry_after = retry_after


def invalid() -> OperationError:
    return OperationError(400, "invalid_request")


def _has_surrogate(value: str) -> bool:
    return any("\ud800" <= char <= "\udfff" for char in value)


def string(value: object) -> str:
    if type(value) is not str or _has_surrogate(value):
        raise invalid()
    return value


def keys(body: object, allowed: Collection[str], required: Collection[str] = ()) -> dict:
    if type(body) is not dict or not set(body) <= set(allowed) or not set(required) <= set(body):
        raise invalid()
    return body


def uuid(value: object) -> str:
    text = string(value)
    if not UUID_PATTERN.fullmatch(text):
        raise invalid()
    return text


def revision(value: object) -> str:
    text = string(value)
    if len(text) != 32 or not set(text) <= _HEX32:
        raise invalid()
    return text


def provider(value: object) -> ProviderId:
    try:
        return ProviderId(string(value))
    except ValueError:
        raise invalid() from None


def label(value: object) -> str:
    text = string(value)
    if len(text) > MAX_LABEL_LENGTH or not sanitize_text(text, max_length=MAX_ACCOUNT_LABEL):
        raise OperationError(422, "invalid_label")
    return text


def interval(value: object) -> int:
    if type(value) is not int:
        raise invalid()
    if not MIN_POLL_INTERVAL_SECONDS <= value <= MAX_POLL_INTERVAL_SECONDS:
        raise OperationError(422, "invalid_poll_interval")
    return value


def boolean(value: object) -> bool:
    if type(value) is not bool:
        raise invalid()
    return value


def kind(value: object, provider: ProviderId) -> CredentialKind:
    try:
        kind = CredentialKind(string(value))
    except ValueError:
        raise OperationError(422, "invalid_kind") from None
    if kind not in allowed_kinds(provider):
        raise OperationError(422, "invalid_kind")
    return kind


def secret(kind: CredentialKind, value: object) -> str:
    text = string(value)
    try:
        return validate_secret(kind, text, maximum=MAX_HTTP_SECRET)
    except AccountFlowError:
        raise OperationError(422, "invalid_secret") from None


def reference(kind: CredentialKind, value: object) -> str:
    text = string(value)
    try:
        return validate_reference(kind, text)
    except AccountFlowError:
        raise OperationError(422, "invalid_reference") from None


def openai_organization(provider: ProviderId, body: dict, current: str | None) -> str | None:
    """The user-entered OpenAI organization (required for that provider only).

    No discovery endpoint is evidenced, so it is typed by the user; it is nonsecret
    but, like every organization ID, never echoed by the API.
    """
    if provider != ProviderId.OPENAI_PLATFORM:
        if "organization_id" in body:
            raise invalid()
        return None
    if "organization_id" not in body:
        if current is None:
            raise OperationError(422, "organization_required")
        return current
    try:
        return openai_organization_id(string(body["organization_id"]))
    except DomainError:
        raise OperationError(422, "invalid_organization") from None
