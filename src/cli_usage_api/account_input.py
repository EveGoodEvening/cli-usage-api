"""Account input rules, independent of stores, presentation and HTTP status codes."""

from __future__ import annotations

import os
from dataclasses import replace

from cli_usage_api.core.identity import MAX_SECRET_LENGTH, is_cookie_value, is_header_token
from cli_usage_api.core.json_input import strict_json
from cli_usage_api.core.policy import MAX_REFERENCE_LENGTH
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    openai_session_key,
)
from cli_usage_api.login import FILE_KINDS, LOGIN_FILES, grok_selectable

_PSEUDO_FILESYSTEMS = frozenset({"proc", "sys", "dev"})
MAX_HTTP_SECRET = 16_384
NO_ORGANIZATION = "none"


class AccountFlowError(ValueError):
    """Curated UI failure; never includes backend exception text.

    ``code`` classifies the failure for hosts (HTTP status, CLI exit code);
    ``updated`` is set only when the config change was already committed.
    """

    def __init__(
        self, message: str, *, updated: tuple[Account, ...] | None = None, code: str = "failed"
    ) -> None:
        super().__init__(message)
        self.updated = updated
        self.code = code


def detach_credential(account: Account) -> Account:
    """Remove login references. OpenAI's required organization is account metadata."""
    return replace(
        account,
        credential_ref=None,
        credential_kind=None,
        credential_selector=None,
        organization_id=(
            account.organization_id if account.provider == ProviderId.OPENAI_PLATFORM else None
        ),
    )


def same_login(
    original: Account | None,
    provider: ProviderId,
    kind: CredentialKind | None,
    reference: str | None,
    *,
    new_secret: bool,
) -> bool:
    """Can a saved selection be kept when preparing a draft for this account?

    A scope or organization is the selection, not part of this comparison.
    Observation retention additionally checks that selection and explicit edits.
    """
    return (
        original is not None
        and original.provider == provider
        and original.credential_kind == kind
        and original.credential_ref == reference
        and not new_secret
    )


def validate_reference(kind: CredentialKind, reference: object) -> str:
    """Return ``default`` or a normalized absolute path ending in the kind's login file.

    The basename and pseudo-filesystem rules bound which server files a reference can
    probe. Saved references are not revalidated; this applies to new entries only.
    """
    basename = LOGIN_FILES[kind].basename if kind in FILE_KINDS else "auth.json"
    if reference == "default" and kind in FILE_KINDS:
        return "default"
    if (
        kind not in FILE_KINDS
        or not isinstance(reference, str)
        or not 1 <= len(reference) <= MAX_REFERENCE_LENGTH
        or any(
            ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF
            for char in reference
        )
        or not reference.startswith("/")
        or reference.startswith("//")
        or os.path.normpath(reference) != reference
        or reference.split("/")[1] in _PSEUDO_FILESYSTEMS
        or reference.rsplit("/", 1)[-1] != basename
    ):
        raise AccountFlowError(
            f"Choose default or an absolute path to {basename}.", code="invalid_reference"
        )
    return reference


def validate_secret(
    kind: CredentialKind, value: object, *, maximum: int = MAX_SECRET_LENGTH
) -> str:
    """Accept only a bare header token; a Console session must also be a cookie value.

    An OpenAI Platform session key follows the stricter dashboard-session rule and is
    returned without surrounding whitespace.
    """
    if kind == CredentialKind.OPENAI_PLATFORM_SESSION:
        if isinstance(value, str) and value.strip().lower().startswith("sk-"):
            raise AccountFlowError(
                "API keys (sk-...) do not work here; paste the dashboard session key.",
                code="invalid_secret",
            )
        try:
            if not isinstance(value, str) or len(value) > maximum:
                raise DomainError("Invalid session key.")
            return openai_session_key(value)
        except DomainError:
            raise AccountFlowError(
                "Invalid session key; paste only the dashboard session token value, not an API "
                "key, header, cookie text or HAR.",
                code="invalid_secret",
            ) from None
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= maximum
        or not is_header_token(value)
        or (kind == CredentialKind.CONSOLE_SESSION and not is_cookie_value(value))
    ):
        raise AccountFlowError(
            "Invalid credential value; enter only the value, not headers or a HAR.",
            code="invalid_secret",
        )
    return value


def grok_scopes(raw: bytes) -> tuple[str, ...]:
    """Selectable Grok auth-file scope keys, in file order; values are never returned."""
    try:
        payload = strict_json(raw)
    except (ValueError, UnicodeError, RecursionError):
        payload = None
    if not isinstance(payload, dict):
        raise AccountFlowError(
            "Invalid Grok auth file; sign in with Grok again.", code="invalid_credential_file"
        ) from None
    return tuple(key for key in payload if grok_selectable(key))


def storage_class(account: Account) -> str:
    """Where the credential lives: ``external_file``, ``session``, ``keyring`` or ``none``."""
    ref = account.credential_ref
    if account.credential_kind is None or ref is None:
        return "none"
    if account.credential_kind in FILE_KINDS:
        return "external_file"
    if ref.startswith("session:"):
        return "session"
    if ref.startswith("keyring:"):
        return "keyring"
    return "none"
