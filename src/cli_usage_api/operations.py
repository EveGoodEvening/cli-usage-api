"""Account mutation for the HTTP API: one curated path into ``AccountService``.

``AccountOperations`` validates whitelisted JSON bodies (never ``Account.from_dict``
on client input), resolves file references, Grok scopes and discovered organizations (Console,
and the optional Claude subscription prepaid-credits organization) through
short-lived prepare records, and commits through the same ``AccountService`` the
TUI and CLI use. Every writer in the process holds the host's ``account_lock``
across the commit and the host notification, and the lock is taken inside a
shielded task, so a cancelled request still publishes in commit order.

Failures are ``OperationError(status, code)`` only: no message, no input and no
exception context. Secrets never reach a record, a log or a response; Console
secrets live between prepare and save only as an unreferenced ``session:`` entry.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import secrets
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import Any
from uuid import uuid4

from cli_usage_api.account_input import (
    MAX_HTTP_SECRET,
    AccountFlowError,
    grok_scopes,
    storage_class,
    validate_reference,
    validate_secret,
)
from cli_usage_api.accounts import (
    MAX_ACCOUNTS,
    AccountService,
)
from cli_usage_api.core.policy import allowed_kinds
from cli_usage_api.credentials import CredentialResolutionError, CredentialResolver
from cli_usage_api.domain import (
    READ_CREDENTIAL_KINDS,
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    ResolvedCredential,
    default_poll_interval_seconds,
    openai_organization_id,
    sanitize_text,
)
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.management import validation as validate
from cli_usage_api.management.commits import AccountCommits, AccountHost, PendingSave
from cli_usage_api.management.discovery import Discovery
from cli_usage_api.management.prepared import PrepareStore
from cli_usage_api.management.probes import FileProbes
from cli_usage_api.management.sources import Source, SourceParser
from cli_usage_api.management.validation import MAX_LABEL_LENGTH, UUID_PATTERN, OperationError
from cli_usage_api.provider_contract import OrganizationChoice, OrganizationDiscovery, discovery_for
from cli_usage_api.storage import AccountStore, ConfigError, CredentialStore

__all__ = [
    "FILE_KINDS",
    "MAX_ACCOUNTS",
    "MAX_HTTP_SECRET",
    "MAX_LABEL_LENGTH",
    "READ_CREDENTIAL_KINDS",
    "UUID_PATTERN",
    "Account",
    "AccountFlowError",
    "AccountHost",
    "AccountOperations",
    "AccountService",
    "AccountStore",
    "ConfigError",
    "CredentialKind",
    "CredentialResolutionError",
    "CredentialResolver",
    "CredentialStore",
    "DomainError",
    "MutationResult",
    "OperationError",
    "OrganizationChoice",
    "OrganizationDiscovery",
    "ProviderId",
    "ResolvedCredential",
    "allowed_kinds",
    "config_view",
    "default_poll_interval_seconds",
    "grok_scopes",
    "openai_organization_id",
    "sanitize_text",
    "storage_class",
    "validate_reference",
    "validate_secret",
]


@dataclass(frozen=True, slots=True)
class MutationResult:
    account: Account | None
    accounts: tuple[Account, ...]
    warning: str | None


def config_view(
    account: Account, *, revision: str | None = None, session_present: bool | None = None
) -> dict[str, Any]:
    """Nonsecret account configuration; never a path, selector, org ID or credential ref."""
    kind = account.credential_kind
    storage = storage_class(account)
    reference = None
    if kind in FILE_KINDS:
        reference = "default" if account.credential_ref == "default" else "custom"
    return {
        "id": account.id,
        "provider": account.provider.value,
        "label": account.label,
        "enabled": account.enabled,
        "poll_interval_seconds": account.poll_interval_seconds,
        "effective_poll_interval_seconds": account.effective_poll_interval_seconds,
        "credential_kind": None if kind is None else kind.value,
        "storage": storage,
        "reference": reference,
        "session_available": session_present if storage == "session" else None,
        "scope_selected": account.credential_selector is not None,
        "organization_selected": account.organization_id is not None,
        "revision": revision,
    }


class AccountOperations:
    """HTTP account writes through ``AccountService`` under the host's ``account_lock``."""

    PREPARE_TTL = 300.0
    MAX_PREPARES = 4
    DISCOVERY_SECONDS = 30.0
    DISCOVERY_COOLDOWN = 10.0
    DISCOVERY_BUDGET = (6, 600.0)
    RECONNECT_SPACING = 30.0
    FILE_READ_CONCURRENCY = 2
    CLOSE_SECONDS = 5.0

    def __init__(
        self,
        *,
        host: AccountHost,
        account_store: AccountStore,
        credential_store: CredentialStore,
        resolver: CredentialResolver,
        console_discovery: (
            OrganizationDiscovery | Mapping[ProviderId, OrganizationDiscovery] | None
        ),
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.host = host
        self.accounts = account_store
        self.credentials = credential_store
        self.resolver = resolver
        self.console_discovery = console_discovery
        self.service = AccountService(account_store, credential_store)
        self._monotonic = monotonic
        self.revision_key = secrets.token_bytes(32)
        self.secure_store_available = False
        self._records = PrepareStore(credential_store, monotonic, self.MAX_PREPARES)
        self._sources = SourceParser(self._records)
        self._commits = AccountCommits(host, account_store)
        self._reconnects: dict[str, float] = {}
        self._file_read = FileProbes(resolver, self.FILE_READ_CONCURRENCY)
        self._discovery = Discovery(
            self._records,
            self._file_read,
            monotonic,
            self.DISCOVERY_BUDGET,
            self.DISCOVERY_COOLDOWN,
        )
        self._discovery_starts = self._discovery.starts

    def discovery_for(self, provider: ProviderId) -> OrganizationDiscovery | None:
        """The explicit organization discovery for ``provider``, if the host supplies one.

        ``console_discovery`` is ``{ProviderId: async callable}`` (Claude Platform and
        Claude subscription), or, for older hosts, the Console callable alone.
        """
        return discovery_for(self.console_discovery, provider)

    async def start(self) -> None:
        """Probe the secure backend type once, off the loop; GET polling never re-probes."""
        await self._refresh_secure()

    async def _refresh_secure(self) -> None:
        self.secure_store_available = bool(
            await asyncio.to_thread(self.credentials.secure_available)
        )

    # --- views ------------------------------------------------------------------

    def revision(self, account: Account) -> str:
        canonical = json.dumps(
            account.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
        return hmac.new(self.revision_key, canonical, hashlib.sha256).hexdigest()[:32]

    def config_view(self, account: Account) -> dict[str, Any]:
        present = None
        if storage_class(account) == "session":
            present = self.credentials.session_present(account.credential_ref)
        return config_view(account, revision=self.revision(account), session_present=present)

    # --- infrastructure -----------------------------------------------------------

    async def _load(self) -> tuple[Account, ...]:
        try:
            return await asyncio.to_thread(self.accounts.load)
        except ConfigError:
            raise OperationError(503, "config_unavailable") from None

    async def _existing(self, account_id: str, revision: str) -> Account:
        current = await self._load()
        existing = next((item for item in current if item.id == account_id), None)
        if existing is None:
            raise OperationError(404, "not_found")
        if not hmac.compare_digest(self.revision(existing), revision):
            raise await self._commits.conflict()
        return existing

    async def _console_secret(self, source: Source) -> None:
        record = source.record
        if (
            record is None
            or record.temp_ref is None
            or source.kind != CredentialKind.CONSOLE_SESSION
        ):
            return
        try:
            source.secret = await asyncio.to_thread(self.credentials.get, record.temp_ref)
        except Exception:  # noqa: BLE001 - The temporary entry is gone.
            raise OperationError(410, "prepare_expired") from None

    async def _write(
        self,
        draft: Account,
        original: Account | None,
        source: Source | None,
        invalidate: Collection[str],
    ) -> MutationResult:
        expired = None
        save = PendingSave(self.service, draft, original)
        on_commit = None
        if source is not None:
            try:
                expired = await self._file_read.check(draft, source)
                await self._console_secret(source)
                save.secret = source.secret
                save.persist = source.persist
                if source.record is not None:
                    on_commit = partial(self._records.discard, source.record)
            finally:
                source.secret = None
        storing = save.secret is not None and save.persist
        try:
            updated, warning = await self._commits.run(
                save, invalidate, on_commit=on_commit, release=save.release
            )
        except OperationError as error:
            if storing and error.code == "secure_store_unavailable":
                await self._refresh_secure()
            raise
        if storing:
            await self._refresh_secure()
        account = next((item for item in updated if item.id == draft.id), None)
        return MutationResult(account=account, accounts=updated, warning=warning or expired)

    # --- operations -------------------------------------------------------------

    async def create(self, body: dict) -> MutationResult:
        self._records.sweep()
        validate.keys(
            body,
            {"provider", "label", "poll_interval_seconds", "enabled", "source", "organization_id"},
            required=("provider", "label", "source"),
        )
        provider = validate.provider(body["provider"])
        label = validate.label(body["label"])
        interval = validate.interval(
            body.get("poll_interval_seconds", default_poll_interval_seconds(provider))
        )
        enabled = validate.boolean(body.get("enabled", True))
        openai_organization = validate.openai_organization(provider, body, None)
        source = self._sources.parse(
            body["source"], provider, account_id=None, existing=None, revision=None
        )
        account_id = source.record.account_id if source.record is not None else str(uuid4())
        try:
            draft = Account(
                id=account_id,
                provider=provider,
                label=label,
                credential_kind=source.kind,
                credential_ref=source.ref,
                credential_selector=source.selector,
                organization_id=(
                    openai_organization
                    if provider == ProviderId.OPENAI_PLATFORM
                    else source.organization
                ),
                poll_interval_seconds=interval,
                enabled=enabled,
            )
        except DomainError:
            source.secret = None
            raise validate.invalid() from None
        return await self._write(draft, None, source, frozenset({account_id}))

    async def update(self, account_id: str, revision: str, body: dict) -> MutationResult:
        self._records.sweep()
        validate.keys(
            body, {"label", "poll_interval_seconds", "enabled", "source", "organization_id"}
        )
        account_id = validate.uuid(account_id)
        revision = validate.revision(revision)
        fields: dict[str, Any] = {}
        if "label" in body:
            fields["label"] = validate.label(body["label"])
        if "poll_interval_seconds" in body:
            fields["poll_interval_seconds"] = validate.interval(body["poll_interval_seconds"])
        if "enabled" in body:
            fields["enabled"] = validate.boolean(body["enabled"])
        existing = await self._existing(account_id, revision)
        openai_organization = validate.openai_organization(
            existing.provider, body, existing.organization_id
        )
        source = None
        if "source" in body:
            source = self._sources.parse(
                body["source"],
                existing.provider,
                account_id=account_id,
                existing=existing,
                revision=revision,
            )
            fields.update(
                credential_kind=source.kind,
                credential_ref=source.ref,
                credential_selector=source.selector,
                organization_id=source.organization,
            )
        if existing.provider == ProviderId.OPENAI_PLATFORM:
            # Account metadata, required with or without a credential.
            fields["organization_id"] = openai_organization
        try:
            draft = replace(existing, **fields)
        except DomainError:
            if source is not None:
                source.secret = None
            raise validate.invalid() from None
        # A rename or toggle keeps scheduler state; any source submission (or a new
        # OpenAI organization, which the read is bound to) does not.
        rebind = source is not None or draft.organization_id != existing.organization_id
        invalidate = frozenset({account_id}) if rebind else frozenset()
        return await self._write(draft, existing, source, invalidate)

    async def remove(self, account_id: str, revision: str) -> MutationResult:
        account_id = validate.uuid(account_id)
        existing = await self._existing(account_id, validate.revision(revision))
        updated, warning = await self._commits.run(
            partial(self.service.remove, existing), frozenset({account_id})
        )
        return MutationResult(account=None, accounts=updated, warning=warning)

    async def reorder(self, body: dict) -> MutationResult:
        validate.keys(body, {"ids"}, required=("ids",))
        ids = body["ids"]
        if type(ids) is not list or len(ids) > MAX_ACCOUNTS:
            raise validate.invalid()
        ids = [validate.uuid(item) for item in ids]
        updated, warning = await self._commits.run(partial(self.service.reorder, ids), frozenset())
        return MutationResult(account=None, accounts=updated, warning=warning)

    async def reconnect(self, account_id: str) -> None:
        """Explicit re-poll; coalesced per account, never bypassing scheduler embargoes."""
        account = next((item for item in self.host.accounts if item.id == account_id), None)
        if account is None:
            raise OperationError(404, "not_found")
        ids = {item.id for item in self.host.accounts}
        self._reconnects = {key: value for key, value in self._reconnects.items() if key in ids}
        now = self._monotonic()
        last = self._reconnects.get(account_id)
        spacing = max(self.RECONNECT_SPACING, account.effective_poll_interval_seconds)
        if last is not None and now - last < spacing:
            return
        # Reserve before awaiting, so concurrent requests coalesce into one refresh.
        self._reconnects[account_id] = now
        if account.credential_kind is not None:
            try:
                await self._file_read(self.resolver.resolve, account)
            except CredentialResolutionError as error:
                if error.code != "credential_expired":
                    self._unreserve(account_id, now)
                    raise OperationError(422, "credential_unavailable") from None
            except BaseException:
                self._unreserve(account_id, now)
                raise
        await self.host.reconnect(account_id)

    def _unreserve(self, account_id: str, reserved: float) -> None:
        # Nothing was refreshed: a later request may try again at once.
        if self._reconnects.get(account_id) == reserved:
            del self._reconnects[account_id]

    async def prepare(self, body: dict) -> dict[str, Any]:
        """Read Grok scopes or discover organizations; never auto-selects.

        Organizations are discovered for Claude Platform (Console session) and for
        the optional Claude subscription prepaid-credits read (its Claude login).
        """
        self._records.sweep()
        validate.keys(
            body,
            {"account_id", "revision", "provider", "credential_kind", "reference", "secret"},
            required=("credential_kind",),
        )
        account_id = body.get("account_id")
        existing = None
        revision = None
        if account_id is not None:
            account_id = validate.uuid(account_id)
            if "revision" not in body:
                raise validate.invalid()
            revision = validate.revision(body["revision"])
        elif body.get("revision") is not None:
            raise validate.invalid()
        if "provider" in body:
            provider = validate.provider(body["provider"])
        elif account_id is None:
            raise validate.invalid()
        kind_value = body["credential_kind"]
        if account_id is not None and revision is not None:
            existing = await self._existing(account_id, revision)
            if "provider" in body and provider != existing.provider:
                raise validate.invalid()
            provider = existing.provider
        kind = validate.kind(kind_value, provider)
        record = self._records.new(provider, kind, account_id, revision, ttl=self.PREPARE_TTL)
        return await self._discovery.prepare(
            body,
            record,
            existing,
            discovery=self.discovery_for(provider),
            timeout=self.DISCOVERY_SECONDS,
        )

    async def aclose(self) -> None:
        """Await outstanding commits (bounded) and delete temporary refs; idempotent."""
        await self._commits.wait(self.CLOSE_SECONDS)
        self._records.close()
