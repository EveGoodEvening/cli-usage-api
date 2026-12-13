"""Account and organization identifiers and the private credential binding."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from cli_usage_api.core.policy import CredentialKind, ProviderId, validate_credential_kind
from cli_usage_api.core.validation import (
    DomainError,
    enum_value,
    fail,
    identifier,
    optional_time,
    text,
)


def account_id(value: Any) -> str:
    text(value, maximum=36)
    try:
        parsed = UUID(value)
    except (ValueError, AttributeError):
        raise DomainError("Invalid account ID.") from None
    if str(parsed) != value:
        fail()
    return value


def new_account_id() -> str:
    return str(uuid4())


MAX_SECRET_LENGTH = 1_048_576
CONSOLE_ORGANIZATION_PATTERN = re.compile(r"[A-Za-z0-9-]{1,64}")
CANONICAL_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# Local format assumption (no sourced regex): ``org-`` plus an alphanumeric ID.
OPENAI_ORGANIZATION_PATTERN = re.compile(r"org-[A-Za-z0-9]{8,64}")


def organization(value: str | None) -> str | None:
    if value is not None and (
        not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9-]{1,68}", value)
    ):
        fail()
    return value


def provider_organization(provider: ProviderId, value: str | None) -> None:
    """Organization rules per provider: optional, required or forbidden."""
    if provider == ProviderId.OPENAI_PLATFORM:
        if not isinstance(value, str) or not OPENAI_ORGANIZATION_PATTERN.fullmatch(value):
            fail()
    elif value is None:
        return
    elif provider == ProviderId.CLAUDE_PLATFORM:
        if not CONSOLE_ORGANIZATION_PATTERN.fullmatch(value):
            fail()
    elif provider == ProviderId.CLAUDE_SUBSCRIPTION:
        if not CANONICAL_UUID.fullmatch(value):
            fail()
    else:
        fail()


def claude_organization_id(value: object) -> str:
    """A Claude subscription organization: a lowercase canonical UUID."""
    if not isinstance(value, str) or not CANONICAL_UUID.fullmatch(value):
        raise DomainError("Invalid organization ID.")
    return value


def openai_organization_id(value: object) -> str:
    """An OpenAI Platform organization ID, ``org-`` plus 8..64 ASCII letters/digits.

    Surrounding whitespace is removed; nothing else is altered.
    """
    if isinstance(value, str):
        value = value.strip()
    if not isinstance(value, str) or not OPENAI_ORGANIZATION_PATTERN.fullmatch(value):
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
        object.__setattr__(self, "provider", enum_value(ProviderId, self.provider))
        object.__setattr__(
            self, "credential_kind", enum_value(CredentialKind, self.credential_kind)
        )
        validate_credential_kind(self.provider, self.credential_kind)
        text(self.secret, maximum=MAX_SECRET_LENGTH)
        identifier(self.generation_fingerprint)
        if self.user_id is not None:
            if self.provider != ProviderId.GROK_SUBSCRIPTION:
                fail()
            text(self.user_id)
        if self.provider == ProviderId.CODEX_SUBSCRIPTION:
            selected = text(self.codex_account_id)
            if any(not 33 <= ord(char) <= 126 for char in selected):
                fail()
        elif self.codex_account_id is not None:
            fail()
        object.__setattr__(self, "expires_at", optional_time(self.expires_at))
        provider_organization(self.provider, self.organization_id)


def validate_credential_binding(provider: ProviderId, credential: ResolvedCredential) -> None:
    provider = enum_value(ProviderId, provider)
    if not isinstance(credential, ResolvedCredential) or credential.provider != provider:
        raise DomainError("Credential provider does not match the account.")
    validate_credential_kind(provider, credential.credential_kind, for_read=True)


def is_header_token(value: str) -> bool:
    return bool(value) and all(0x21 <= ord(character) <= 0x7E for character in value)


def is_cookie_value(value: str) -> bool:
    # RFC 6265 cookie-octet: no whitespace, quote, comma, semicolon or backslash.
    return bool(value) and all(
        ord(character) == 0x21
        or 0x23 <= ord(character) <= 0x2B
        or 0x2D <= ord(character) <= 0x3A
        or 0x3C <= ord(character) <= 0x5B
        or 0x5D <= ord(character) <= 0x7E
        for character in value
    )
