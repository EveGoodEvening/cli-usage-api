"""Observe expiry hints and select the Grok scopes protected by saved accounts."""

from __future__ import annotations

import json
import os
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cli_usage_api.domain import Account, CredentialKind, ProviderId
from cli_usage_api.login import (
    LEGACY_SCOPE,
    LOGIN_FILES,
    CredentialResolutionError,
    codex_expiry,
    expiry,
    grok_expiry,
    grok_selectable,
    jwt_payload,
    preferred_grok_scope,
)
from cli_usage_api.renewal.files import read_limited

_UNREADABLE = (
    OSError,
    ValueError,
    AttributeError,
    TypeError,
    RecursionError,
    CredentialResolutionError,
)

Scopes = tuple[tuple[str, datetime | None], ...]


@dataclass(frozen=True, slots=True)
class Observation:
    """Nonsecret file state: whether usable, and its access-token expiry.

    ``scopes`` holds per-scope expiries (Grok only); ``preferred`` is the scope the
    usage reader would select without an explicit selector, when unambiguous.
    """

    usable: bool
    expires_at: datetime | None
    scopes: Scopes = ()
    preferred: str | None = None


def claude_path() -> Path:
    return LOGIN_FILES[CredentialKind.CLAUDE_CODE_FILE].default_path()


def codex_path() -> Path:
    return LOGIN_FILES[CredentialKind.CODEX_AUTH_FILE].default_path()


def grok_path() -> Path:
    return LOGIN_FILES[CredentialKind.GROK_AUTH_FILE].default_path()


def _load(path: Path, field: str | None = None) -> dict:
    data = json.loads(read_limited(path))
    if field is not None and isinstance(data, dict):
        data = data.get(field)
    if not isinstance(data, dict):
        raise TypeError("Invalid login document.")
    return data


def observe_claude(path: Path) -> Observation:
    try:
        entry = _load(path, "claudeAiOauth")
        token = entry.get("accessToken")
        expires_at = expiry(entry.get("expiresAt"), milliseconds=True)
    except _UNREADABLE:
        return Observation(False, None)
    return Observation(isinstance(token, str) and bool(token), expires_at)


def observe_codex(path: Path) -> Observation:
    try:
        token = _load(path, "tokens").get("access_token")
        expires_at = codex_expiry(jwt_payload(token))
    except _UNREADABLE:
        return Observation(False, None)
    return Observation(True, expires_at)


def scope_label(key: str) -> str:
    return "legacy" if key == LEGACY_SCOPE else "modern"


def observe_grok(path: Path) -> Observation:
    """Per-scope expiries of the keyed scopes the usage reader can select."""
    try:
        data = _load(path)
        scopes: list[tuple[str, datetime | None]] = []
        for key, entry in data.items():
            if not (grok_selectable(key) and isinstance(entry, dict)):
                continue
            if not (isinstance(entry.get("key"), str) and entry["key"]):
                continue
            try:
                expires_at = grok_expiry(entry.get("expires_at"))
            except CredentialResolutionError:
                expires_at = None  # One malformed scope must not hide the others.
            scopes.append((key, expires_at))
        preferred = preferred_grok_scope(data)
    except _UNREADABLE:
        return Observation(False, None)
    scopes.sort(key=lambda scope: scope[0])
    keyed = dict(scopes)
    known = [value for value in keyed.values() if value is not None]
    return Observation(
        bool(scopes),
        min(known) if known else None,
        tuple(scopes),
        preferred if preferred in keyed else None,
    )


def grok_default_forms() -> frozenset[str]:
    """The default Grok login path as written and as resolved; computed once by callers.

    Custom references are compared lexically against these forms, so an account
    reference (possibly token-supplied over HTTP) never triggers filesystem lookups.
    """
    default = grok_path()
    return frozenset({str(default), os.path.normpath(default), os.path.realpath(default)})


def _selected_grok_files(accounts: Collection[Account]) -> Iterator[tuple[str, str]]:
    for account in accounts:
        if (
            account.enabled
            and account.provider == ProviderId.GROK_SUBSCRIPTION
            and account.credential_kind == CredentialKind.GROK_AUTH_FILE
            and account.credential_ref is not None
            and account.credential_selector
        ):
            yield account.credential_ref, account.credential_selector


def resolve_grok_references(accounts: Collection[Account]) -> dict[str, str]:
    """Resolve saved custom Grok references once, off the event loop, at startup.

    Saved references may predate normalization or reach the default login file
    through a symlinked directory, which a lexical comparison cannot see. Only
    references already saved when a process starts are resolved here; references
    supplied later (over HTTP) stay lexical so they never cause filesystem lookups.
    """
    resolved = {}
    for ref, _ in _selected_grok_files(accounts):
        if ref == "default" or ref in resolved:
            continue
        try:
            resolved[ref] = os.path.realpath(ref)
        except (OSError, ValueError):
            continue
    return resolved


def grok_protected_scopes(
    accounts: Collection[Account],
    *,
    default_forms: Collection[str] | None = None,
    resolved: Mapping[str, str] | None = None,
) -> frozenset[str]:
    """Explicit selectors that enabled saved Grok accounts read from ``grok_path()``.

    A no-selector account adds nothing: the reader then uses the only modern scope,
    else legacy, which ``Observation.preferred`` already mirrors and never marks
    stale. Accounts reading another file cannot be affected by this loop. A custom
    reference matches lexically (as written or ``normpath``-normalized, never a
    filesystem lookup) or through ``resolved``, the startup realpaths from
    :func:`resolve_grok_references`; ``default_forms`` defaults to
    :func:`grok_default_forms`.
    """
    forms = grok_default_forms() if default_forms is None else frozenset(default_forms)
    known = resolved or {}
    scopes = set()
    for ref, selector in _selected_grok_files(accounts):
        if (
            ref == "default"
            or ref in forms
            or os.path.normpath(ref) in forms
            or known.get(ref) in forms
        ):
            scopes.add(selector)
    return frozenset(scopes)
