"""Private POSIX account configuration and explicitly secure secret storage.

No backend is consulted for session-only credentials. Persistent secrets use the
Linux Secret Service backend exclusively; backend errors never fall back to disk
or memory. Python strings cannot provide memory-zeroization guarantees.
"""

from __future__ import annotations

import sys
import threading
from typing import cast
from uuid import uuid4

import keyring
from keyring.backends.SecretService import Keyring as SecretServiceKeyring

from cli_usage_api.core.identity import MAX_SECRET_LENGTH
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    format_timestamp,
    parse_timestamp,
    sanitize_text,
)
from cli_usage_api.persistence.accounts import AccountStore, ConfigCommittedError
from cli_usage_api.persistence.files import MAX_FILE_BYTES, ConfigError
from cli_usage_api.persistence.references import (
    CredentialError,
    canonical_uuid,
    credential_error,
    reference_parts,
)
from cli_usage_api.persistence.settings import SettingsStore, UiPreferences
from cli_usage_api.persistence.tokens import (
    API_TOKEN_PREFIX,
    MAX_API_TOKENS,
    ApiToken,
    ApiTokenLimitError,
    ApiTokenStore,
    api_token_digest,
)

__all__ = [
    "API_TOKEN_PREFIX",
    "MAX_API_TOKENS",
    "MAX_FILE_BYTES",
    "Account",
    "AccountStore",
    "ApiToken",
    "ApiTokenLimitError",
    "ApiTokenStore",
    "ConfigCommittedError",
    "ConfigError",
    "CredentialError",
    "CredentialKind",
    "CredentialStore",
    "DomainError",
    "ProviderId",
    "SettingsStore",
    "UiPreferences",
    "api_token_digest",
    "format_timestamp",
    "parse_timestamp",
    "sanitize_text",
]

_SERVICE = "cli-usage-api"
_SECURE_BACKEND_TYPES = (SecretServiceKeyring,)


class CredentialStore:
    """Opaque secret references; injected backends face the same exact-type policy.

    Session references are scoped to this instance and never contact a keyring.
    Persistent references survive instances, but carry neither secrets nor suffixes.
    Every put mints a fresh reference and never reuses one, so a secret never
    changes behind an unchanged reference; callers remove the old one after saving.
    ``_lock`` guards only the session dict: keyring backends serialize themselves,
    and a slow or blocked backend call must not delay session reads.
    """

    def __init__(self, backend: object | None = None) -> None:
        self._backend = backend
        self._session: dict[str, str] = {}
        self._lock = threading.RLock()

    def _secure_backend(self) -> SecretServiceKeyring:
        try:
            backend = self._backend if self._backend is not None else keyring.get_keyring()
            if sys.platform != "linux" or type(backend) not in _SECURE_BACKEND_TYPES:
                raise credential_error()
            return cast(SecretServiceKeyring, backend)
        except Exception:  # noqa: BLE001 - Redact arbitrary backend errors.
            raise credential_error() from None

    def secure_available(self) -> bool:
        """Whether the exact secure backend type is selected; stores nothing, never falls back.

        This reflects only the backend type, so a later persistent put can still fail.
        """
        try:
            self._secure_backend()
        except Exception:  # noqa: BLE001 - Any backend failure means unavailable.
            return False
        return True

    def session_present(self, ref: object) -> bool:
        if not isinstance(ref, str) or not ref.startswith("session:"):
            return False
        with self._lock:
            return ref in self._session

    def put(self, account_id: str, secret: str, *, persist: bool) -> str:
        if (
            not canonical_uuid(account_id)
            or not isinstance(secret, str)
            or not secret
            or len(secret) > MAX_SECRET_LENGTH
            or type(persist) is not bool
        ):
            raise credential_error()
        if not persist:
            ref = f"session:{uuid4()}"
            with self._lock:
                self._session[ref] = secret
            return ref
        ref = f"keyring:{account_id}:{uuid4()}"
        try:
            self._secure_backend().set_password(_SERVICE, ref, secret)
        except Exception:  # noqa: BLE001 - Redact arbitrary backend errors.
            raise credential_error() from None
        return ref

    def get(self, ref: str) -> str:
        parts = reference_parts(ref)
        if parts[0] == "session":
            with self._lock:
                secret = self._session.get(ref)
        else:
            try:
                secret = self._secure_backend().get_password(_SERVICE, ref)
            except Exception:  # noqa: BLE001 - Redact arbitrary backend errors.
                raise credential_error() from None
        if not isinstance(secret, str) or not secret or len(secret) > MAX_SECRET_LENGTH:
            raise credential_error()
        return secret

    def delete(self, ref: str) -> None:
        parts = reference_parts(ref)
        if parts[0] == "session":
            with self._lock:
                self._session.pop(ref, None)
            return
        try:
            backend = self._secure_backend()
            if backend.get_password(_SERVICE, ref) is not None:
                backend.delete_password(_SERVICE, ref)
        except Exception:  # noqa: BLE001 - Redact arbitrary backend errors.
            raise credential_error() from None
