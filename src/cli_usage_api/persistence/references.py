"""Only opaque, locally owned session/keyring references are accepted here."""

from __future__ import annotations

from uuid import UUID


class CredentialError(ValueError):
    """A safe credential failure, without secrets or backend exception text."""


def credential_error() -> CredentialError:
    return CredentialError(
        "Credential unavailable. Unlock and select the Linux Secret Service keyring, "
        "or explicitly use session-only storage and reconnect."
    )


def canonical_uuid(value: str) -> bool:
    try:
        return isinstance(value, str) and str(UUID(value)) == value
    except (ValueError, AttributeError, TypeError):
        return False


def reference_parts(ref: str) -> tuple[str, ...]:
    if not isinstance(ref, str):
        raise credential_error()
    parts = tuple(ref.split(":"))
    if len(parts) == 2 and parts[0] == "session" and canonical_uuid(parts[1]):
        return parts
    if len(parts) == 3 and parts[0] == "keyring" and all(canonical_uuid(p) for p in parts[1:]):
        return parts
    raise credential_error()
