"""First-party login file conventions and pure access-token parsers.

The resolver and opt-in keepalive share paths, scope selection and expiry rules.
Only the resolver binds a parsed credential to an account and a file generation.
"""

from __future__ import annotations

import base64
import binascii
import json
import math
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType

from cli_usage_api.core.identity import MAX_SECRET_LENGTH, is_header_token
from cli_usage_api.core.json_input import DuplicateKey, unique_object
from cli_usage_api.domain import (
    CredentialKind,
    Diagnostic,
    DomainError,
    FetchState,
    parse_timestamp,
)


@dataclass(frozen=True, slots=True)
class LoginFile:
    home_variable: str
    home_directory: str
    basename: str

    def default_path(self) -> Path:
        root = os.environ.get(self.home_variable)
        return (Path(root) if root else Path.home() / self.home_directory) / self.basename


LOGIN_FILES = MappingProxyType(
    {
        CredentialKind.CLAUDE_CODE_FILE: LoginFile(
            "CLAUDE_CONFIG_DIR", ".claude", ".credentials.json"
        ),
        CredentialKind.CODEX_AUTH_FILE: LoginFile("CODEX_HOME", ".codex", "auth.json"),
        CredentialKind.GROK_AUTH_FILE: LoginFile("GROK_HOME", ".grok", "auth.json"),
    }
)
FILE_KINDS = frozenset(LOGIN_FILES)
MAX_FILE_BYTES = 1_048_576
MODERN_SCOPE = "https://auth.x.ai::"
LEGACY_SCOPE = "https://accounts.x.ai/sign-in"
_GROK_FRACTION = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}\.)"
    r"([0-9]{1,9})([Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class CredentialResolutionError(Exception):
    """Curated failure boundary; never includes paths, identities, or secrets."""

    def __init__(self, fetch_state: FetchState, code: str) -> None:
        self.fetch_state = fetch_state
        self.diagnostic = Diagnostic(code)
        self.code = self.diagnostic.code
        super().__init__(self.diagnostic.message)


def resolution_error(
    code: str, state: FetchState = FetchState.AUTH_REQUIRED
) -> CredentialResolutionError:
    return CredentialResolutionError(state, code)


def schema_error() -> CredentialResolutionError:
    return resolution_error("schema_error", FetchState.SCHEMA_ERROR)


def credential_text(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_SECRET_LENGTH
        or not is_header_token(value)
    ):
        raise schema_error()
    return value


def _positive_number(value: object) -> int | float:
    if type(value) is not int and type(value) is not float:
        raise ValueError
    if not math.isfinite(value) or value <= 0:
        raise ValueError
    return value


def expiry(value: object, *, milliseconds: bool = False) -> datetime | None:
    if value is None:
        return None
    try:
        if isinstance(value, str) and not milliseconds:
            return parse_timestamp(value)
        value = _positive_number(value)
        divisor = 1000 if milliseconds or value >= 100_000_000_000 else 1
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=value / divisor)
    except (DomainError, OverflowError, ValueError, TypeError):
        raise schema_error() from None


def grok_expiry(value: object) -> datetime | None:
    # GrokAuth persists chrono DateTime<Utc>, including nanosecond fractions.
    # Floor to Python's microseconds: never extend a credential's lifetime.
    if isinstance(value, str) and (match := _GROK_FRACTION.fullmatch(value)):
        value = match[1] + match[2][:6] + match[3]
    return expiry(value)


def jwt_payload(token: object) -> dict:
    """Decode local hints only; this does not verify or authenticate a JWT."""
    text = credential_text(token)
    parts = text.split(".")
    if len(parts) != 3 or any(
        not part
        or any(
            char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
            for char in part
        )
        for part in parts
    ):
        raise resolution_error("schema_error")
    try:
        payload = base64.b64decode(
            parts[1] + "=" * (-len(parts[1]) % 4), altchars=b"-_", validate=True
        )
        claims = json.loads(payload, object_pairs_hook=unique_object)
    except DuplicateKey:
        # Keep a duplicate claim classified as a schema failure.
        raise schema_error() from None
    except (ValueError, UnicodeError, RecursionError, binascii.Error):
        raise resolution_error("schema_error") from None
    if not isinstance(claims, dict):
        raise resolution_error("schema_error")
    return claims


def codex_expiry(claims: dict) -> datetime | None:
    if "exp" not in claims:
        return None
    # A bad exp claim requires sign-in again. Keep the specific diagnostic
    # while distinguishing this auth failure from a malformed login file.
    try:
        seconds = _positive_number(claims["exp"])
        return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
    except (OverflowError, ValueError, TypeError):
        raise resolution_error("schema_error") from None


def grok_selectable(key: str) -> bool:
    return key == LEGACY_SCOPE or (key.startswith(MODERN_SCOPE) and key != MODERN_SCOPE)


def preferred_grok_scope(keys: Iterable[str]) -> str | None:
    """No implicit selection among multiple modern scopes, even if one looks usable."""
    modern = [key for key in keys if key != LEGACY_SCOPE and grok_selectable(key)]
    if not modern:
        return LEGACY_SCOPE
    return modern[0] if len(modern) == 1 else None


@dataclass(frozen=True, slots=True, repr=False)
class Login:
    """Unbound evidence from one stable read. Never log the fields."""

    secret: str
    expires_at: datetime | None = None
    user_id: str | None = None
    codex_account_id: str | None = None


def _claude(data: dict) -> Login:
    entry = data.get("claudeAiOauth")
    if not isinstance(entry, dict):
        raise schema_error()
    secret = credential_text(entry.get("accessToken"))
    expires_at = expiry(entry.get("expiresAt"), milliseconds=True)
    if "scopes" in entry:
        scopes = entry["scopes"]
        if not isinstance(scopes, list) or any(not isinstance(scope, str) for scope in scopes):
            raise schema_error()
        if "user:profile" not in scopes:
            raise resolution_error("permission_denied", FetchState.PERMISSION_DENIED)
    return Login(secret, expires_at)


def _codex(data: dict) -> Login:
    mode = data.get("auth_mode")
    api_key = data.get("OPENAI_API_KEY")
    if mode is not None and not isinstance(mode, str):
        raise schema_error()
    if api_key is not None and not isinstance(api_key, str):
        raise schema_error()
    if mode == "api_key" or api_key:
        raise resolution_error("credential_mismatch")
    entry = data.get("tokens")
    if not isinstance(entry, dict):
        raise schema_error()
    secret = credential_text(entry.get("access_token"))
    expires_at = codex_expiry(jwt_payload(secret))
    if "account_id" in entry:
        codex_account_id = credential_text(entry["account_id"])
    else:
        claims = jwt_payload(entry.get("id_token"))
        auth = claims.get("https://api.openai.com/auth")
        if not isinstance(auth, dict):
            raise schema_error()
        codex_account_id = credential_text(auth.get("chatgpt_account_id"))
    if len(codex_account_id) > 256:
        raise schema_error()
    return Login(secret, expires_at, codex_account_id=codex_account_id)


def _grok(data: dict, selector: str | None) -> Login:
    if selector is None:
        selector = preferred_grok_scope(data)
    if selector is None or not grok_selectable(selector) or selector not in data:
        raise resolution_error("credential_selection_required")
    user_id = None
    entry = data[selector]
    if not isinstance(entry, dict):
        raise schema_error()
    secret = credential_text(entry.get("key"))
    expires_at = grok_expiry(entry.get("expires_at"))
    if entry.get("user_id") is not None:
        user_id = credential_text(entry["user_id"])
    return Login(secret, expires_at, user_id=user_id)


def parse_login(raw: bytes, kind: CredentialKind, selector: str | None) -> Login:
    try:
        data = json.loads(raw, object_pairs_hook=unique_object)
    except (ValueError, UnicodeError, RecursionError):
        raise schema_error() from None
    if not isinstance(data, dict):
        raise schema_error()
    if kind == CredentialKind.CLAUDE_CODE_FILE:
        return _claude(data)
    if kind == CredentialKind.CODEX_AUTH_FILE:
        return _codex(data)
    if kind == CredentialKind.GROK_AUTH_FILE:
        return _grok(data, selector)
    raise resolution_error("credential_mismatch")
