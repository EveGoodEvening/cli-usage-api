"""Read-only first-party imports and explicit local secret references.

An imported reference is a local path, or ``default`` for the documented provider
location. Defaults are looked up only by resolve(), never during construction.
No login commands, refreshes, credential writes, or permission repairs occur.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from cli_usage_api.account_input import grok_scopes
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    Diagnostic,
    DomainError,
    FetchState,
    ResolvedCredential,
    parse_timestamp,
    utc_datetime,
    validate_credential_kind,
)
from cli_usage_api.login import (
    FILE_KINDS,
    LOGIN_FILES,
    MAX_FILE_BYTES,
    CredentialResolutionError,
    Login,
    credential_text,
    parse_login,
    resolution_error,
    schema_error,
)
from cli_usage_api.storage import CredentialError, CredentialStore

__all__ = [
    "MAX_FILE_BYTES",
    "Account",
    "CredentialError",
    "CredentialKind",
    "CredentialResolutionError",
    "CredentialResolver",
    "CredentialStore",
    "Diagnostic",
    "DomainError",
    "FetchState",
    "ResolvedCredential",
    "parse_timestamp",
    "utc_datetime",
    "validate_credential_kind",
]


def _read_file(path: Path) -> bytes:
    if os.name != "posix":
        raise resolution_error("unsafe_credential_file")
    # Devices, FIFOs and sockets are never opened, even non-blocking: opening a
    # device can have side effects. The post-open fstat still closes the race.
    try:
        if not stat.S_ISREG(os.lstat(path).st_mode):
            raise resolution_error("unsafe_credential_file")
    except FileNotFoundError:
        raise resolution_error("credential_unavailable") from None
    except (OSError, ValueError):
        raise resolution_error("unsafe_credential_file") from None
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        raise resolution_error("credential_unavailable") from None
    except (OSError, ValueError):
        raise resolution_error("unsafe_credential_file") from None
    try:
        before = os.fstat(fd)
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_uid != os.geteuid()
            or stat.S_IMODE(before.st_mode) != 0o600
            or before.st_size > MAX_FILE_BYTES
        ):
            raise resolution_error("unsafe_credential_file")
        chunks = []
        size = 0
        while size <= MAX_FILE_BYTES:
            chunk = os.read(fd, min(65_536, MAX_FILE_BYTES + 1 - size))
            if not chunk:
                break
            size += len(chunk)
            chunks.append(chunk)
        after = os.fstat(fd)
        if size > MAX_FILE_BYTES or (
            before.st_size,
            before.st_mtime_ns,
            before.st_ctime_ns,
            before.st_mode,
            before.st_uid,
        ) != (
            after.st_size,
            after.st_mtime_ns,
            after.st_ctime_ns,
            after.st_mode,
            after.st_uid,
        ):
            raise resolution_error("unsafe_credential_file")
        return b"".join(chunks)
    except OSError:
        raise resolution_error("unsafe_credential_file") from None
    finally:
        os.close(fd)


class CredentialResolver:
    """Capture one immutable credential generation per fetch attempt.

    A fingerprint is a per-resolver keyed opaque identifier, not a public token
    digest. It changes with source contents or account binding, and is not logged.
    An API key can be resolved for local management but never authorizes reads;
    provider and transport read-kind validation enforce that separate boundary.
    """

    def __init__(
        self,
        credential_store: CredentialStore | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = credential_store if credential_store is not None else CredentialStore()
        self._clock = clock if clock is not None else lambda: datetime.now(UTC)
        self._generation_key = secrets.token_bytes(32)

    def _path(self, account: Account) -> Path:
        ref = account.credential_ref
        if ref is None or account.credential_kind is None:
            raise resolution_error("credential_mismatch")
        if ref != "default":
            return Path(ref)
        location = LOGIN_FILES.get(account.credential_kind)
        if location is None:
            raise resolution_error("credential_mismatch")
        return location.default_path()

    def grok_scopes(self, account: Account) -> tuple[str, ...]:
        """Discover selectable scope keys without exposing file contents to the caller."""
        if (
            account.credential_kind != CredentialKind.GROK_AUTH_FILE
            or account.credential_ref is None
        ):
            raise resolution_error("credential_mismatch")
        return grok_scopes(_read_file(self._path(account)))

    def resolve(self, account: Account) -> ResolvedCredential:
        if not isinstance(account, Account):
            raise resolution_error("credential_mismatch")
        if account.credential_kind is None or account.credential_ref is None:
            raise resolution_error("credential_unavailable", FetchState.UNCONFIGURED)
        try:
            validate_credential_kind(account.provider, account.credential_kind)
        except DomainError:
            raise resolution_error("credential_mismatch") from None
        if account.credential_kind in FILE_KINDS:
            raw = _read_file(self._path(account))
            login = parse_login(raw, account.credential_kind, account.credential_selector)
        else:
            try:
                secret = self._store.get(account.credential_ref)
            except CredentialError:
                raise resolution_error("credential_unavailable") from None
            login = Login(credential_text(secret))
            raw = login.secret.encode("utf-8")
        if login.expires_at is not None and login.expires_at <= utc_datetime(self._clock()):
            raise resolution_error("credential_expired")
        binding = json.dumps(
            [
                account.id,
                account.provider,
                account.credential_kind,
                account.credential_ref,
                account.credential_selector,
                account.organization_id,
                login.codex_account_id,
            ],
            separators=(",", ":"),
        ).encode("utf-8")
        fingerprint = hmac.new(self._generation_key, digestmod=hashlib.sha256)
        fingerprint.update(binding)
        fingerprint.update(b"\0")
        fingerprint.update(raw)
        try:
            return ResolvedCredential(
                provider=account.provider,
                credential_kind=account.credential_kind,
                secret=login.secret,
                generation_fingerprint=fingerprint.hexdigest(),
                user_id=login.user_id,
                expires_at=login.expires_at,
                organization_id=account.organization_id,
                codex_account_id=login.codex_account_id,
            )
        except DomainError:
            raise schema_error() from None
