"""Explicit discovery of Grok scopes and Claude organizations. Never selects a choice."""

from __future__ import annotations

import asyncio
import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Any
from uuid import uuid4

from cli_usage_api.core.policy import supports_prepaid_credits
from cli_usage_api.credentials import CredentialResolutionError
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    ResolvedCredential,
    sanitize_text,
)
from cli_usage_api.login import FILE_KINDS, LEGACY_SCOPE
from cli_usage_api.management import validation as validate
from cli_usage_api.management.prepared import Prepared, PrepareStore
from cli_usage_api.management.probes import FileProbes
from cli_usage_api.management.validation import OperationError
from cli_usage_api.provider_contract import OrganizationChoice, OrganizationDiscovery


@dataclass(slots=True)
class Discovery:
    records: PrepareStore
    files: FileProbes
    monotonic: Callable[[], float]
    budget: tuple[int, float]
    cooldown: float
    starts: deque[float] = field(default_factory=deque, init=False)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

    async def prepare(
        self,
        body: dict,
        record: Prepared,
        existing: Account | None,
        *,
        discovery: OrganizationDiscovery | None,
        timeout: float,
    ) -> dict[str, Any]:
        kind = record.kind
        if kind == CredentialKind.GROK_AUTH_FILE:
            if "secret" in body:
                raise validate.invalid()
            return await self._grok(body, record, existing)
        if kind == CredentialKind.CONSOLE_SESSION:
            if "reference" in body:
                raise validate.invalid()
            base, secret = self._console(body, record, existing)
        elif supports_prepaid_credits(record.provider, kind):
            base, secret = self._credits(body, record, existing)
        else:
            raise OperationError(422, "invalid_kind")
        return await self._discover(record, base, existing, secret, discovery, timeout)

    async def _grok(
        self,
        body: dict,
        record: Prepared,
        existing: Account | None,
    ) -> dict[str, Any]:
        kind = record.kind
        if "reference" in body:
            reference = validate.reference(kind, body["reference"])
        elif existing is not None and existing.credential_kind == kind:
            reference = existing.credential_ref
        else:
            raise OperationError(422, "invalid_reference")
        record.reference = reference
        draft = Account(
            id=record.account_id,
            provider=record.provider,
            label="prepare",
            credential_kind=kind,
            credential_ref=reference,
        )
        scopes = await self.files.grok_scopes(draft)
        if not scopes:
            raise OperationError(422, "credential_unavailable")
        current = (
            existing.credential_selector
            if existing is not None
            and existing.credential_kind == kind
            and existing.credential_ref == reference
            else None
        )
        choices = []
        for index, scope in enumerate(scopes, 1):
            choice_id = f"c{index}"
            record.choices[choice_id] = scope
            choices.append(
                {
                    "id": choice_id,
                    "label": None,
                    "legacy": scope == LEGACY_SCOPE,
                    "current": current is not None and scope == current,
                }
            )
        return {**self.records.store(record), "kind": "grok_scope", "choices": choices}

    def _discovery_retry(self, timeout: float) -> int | None:
        now = self.monotonic()
        limit, window = self.budget
        starts = self.starts
        while starts and starts[0] <= now - window:
            starts.popleft()
        retry = 0.0
        if self._lock.locked() and starts:
            retry = max(retry, starts[-1] + timeout - now)
        if starts and now - starts[-1] < self.cooldown:
            retry = max(retry, starts[-1] + self.cooldown - now)
        if len(starts) >= limit:
            retry = max(retry, starts[0] + window - now)
        if self._lock.locked() or retry > 0:
            return max(1, math.ceil(retry))
        return None

    @staticmethod
    def _console(
        body: dict, record: Prepared, existing: Account | None
    ) -> tuple[Account, str | None]:
        kind = record.kind
        if "secret" not in body:
            if existing is None or existing.credential_kind != kind or not existing.credential_ref:
                raise OperationError(422, "secret_required")
            return existing, None
        secret = validate.secret(kind, body["secret"])
        base = Account(
            id=record.account_id,
            provider=record.provider,
            label="prepare",
            credential_kind=kind,
            credential_ref=f"session:{uuid4()}",
        )
        return base, secret

    def _credits(
        self,
        body: dict,
        record: Prepared,
        existing: Account | None,
    ) -> tuple[Account, str | None]:
        """Discover the Claude profile's organization for the optional credits read.

        A typed bearer is resolved through a temporary session entry deleted right
        after resolution; the record keeps only a keyed digest, so the save must
        resend the same bearer. The draft carries no organization: the profile read
        is unscoped.
        """
        kind = record.kind
        secret = None
        same_kind = existing is not None and existing.credential_kind == kind
        if kind in FILE_KINDS:
            if "secret" in body:
                raise validate.invalid()
            if "reference" in body:
                reference = validate.reference(kind, body["reference"])
            elif same_kind:
                reference = existing.credential_ref
            else:
                raise OperationError(422, "invalid_reference")
        else:
            if "reference" in body:
                raise validate.invalid()
            if "secret" in body:
                secret = validate.secret(kind, body["secret"])
                record.secret_digest = self.records.digest(secret)
                reference = None
            elif same_kind and existing.credential_ref:
                reference = existing.credential_ref
            else:
                raise OperationError(422, "secret_required")
        record.reference = reference
        if same_kind and reference is not None and reference == existing.credential_ref:
            base = replace(existing, organization_id=None)
        else:
            base = Account(
                id=record.account_id,
                provider=record.provider,
                label="prepare",
                credential_kind=kind,
                credential_ref=reference if reference is not None else f"session:{uuid4()}",
            )
        return base, secret

    async def _resolve(
        self,
        record: Prepared,
        base: Account,
        secret: str | None,
    ) -> ResolvedCredential:
        try:
            if secret is not None:
                base = replace(base, credential_ref=self.records.hold_secret(record, secret))
            return await self.files.resolve(base)
        except CredentialResolutionError:
            raise OperationError(422, "credential_unavailable") from None
        finally:
            # A Console save sends only the prepare ID and choice. A typed Claude
            # bearer is resubmitted and only its digest survives resolution.
            if record.kind != CredentialKind.CONSOLE_SESSION:
                self.records.release_secret(record)

    async def _discover(
        self,
        record: Prepared,
        base: Account,
        existing: Account | None,
        secret: str | None,
        discovery: OrganizationDiscovery | None,
        timeout: float,
    ) -> dict[str, Any]:
        """Reserve the throttle before any I/O. Only a published choice keeps a temp ref."""
        if discovery is None:
            raise OperationError(502, "discovery_failed")
        retry = self._discovery_retry(timeout)
        if retry is not None:
            raise OperationError(409, "discovery_busy", retry_after=retry)
        async with self._lock:
            self.starts.append(self.monotonic())
            try:
                credential = await self._resolve(record, base, secret)
                try:
                    async with asyncio.timeout(timeout):
                        organizations = tuple(await discovery(credential))
                except Exception:  # noqa: BLE001 - Redact network/auth/schema errors and timeouts.
                    raise OperationError(502, "discovery_failed") from None
                finally:
                    del credential
                if not organizations:
                    raise OperationError(422, "no_choices")
                choices = _organization_choices(record, existing, organizations)
                kind = (
                    "console_organization"
                    if record.kind == CredentialKind.CONSOLE_SESSION
                    else "claude_organization"
                )
                return {**self.records.store(record), "kind": kind, "choices": choices}
            except BaseException:
                self.records.discard(record)
                raise


def _organization_choices(
    record: Prepared,
    existing: Account | None,
    organizations: tuple[OrganizationChoice, ...],
) -> list[dict[str, Any]]:
    choices = []
    for index, choice in enumerate(organizations, 1):
        choice_id = f"c{index}"
        record.choices[choice_id] = choice.id
        label = sanitize_text(choice.label, max_length=120)
        choices.append(
            {
                "id": choice_id,
                # Discovery falls back to the org UUID for a nameless org;
                # never send that ID, even as a label.
                "label": None if not label or choice.label == choice.id else label,
                "legacy": False,
                "current": existing is not None and existing.organization_id == choice.id,
            }
        )
    return choices
