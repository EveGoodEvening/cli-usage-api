"""Blocking credential probes share a bounded set of slots across HTTP requests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from cli_usage_api.account_input import AccountFlowError
from cli_usage_api.credentials import CredentialResolutionError, CredentialResolver
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    ResolvedCredential,
)
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.management.sources import Source
from cli_usage_api.management.validation import OperationError


class FileProbes:
    def __init__(self, resolver: CredentialResolver, concurrency: int) -> None:
        self.resolver = resolver
        self._file_slots = asyncio.Semaphore(concurrency)

    async def __call__(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Run a blocking file probe; a slot is held until its thread returns.

        A cancelled request does not free the slot early, so probes against a hung
        mount stay bounded and cannot exhaust the executor the scheduler shares.
        """
        await self._file_slots.acquire()
        try:
            future = asyncio.ensure_future(asyncio.to_thread(fn, *args))
        except BaseException:
            self._file_slots.release()
            raise

        def done(task: asyncio.Future) -> None:
            self._file_slots.release()
            if not task.cancelled():
                task.exception()

        future.add_done_callback(done)
        return await asyncio.shield(future)

    async def resolve(self, account: Account) -> ResolvedCredential:
        if account.credential_kind in FILE_KINDS:
            return await self(self.resolver.resolve, account)
        return await asyncio.to_thread(self.resolver.resolve, account)

    async def grok_scopes(self, draft: Account) -> tuple[str, ...]:
        try:
            return await self(self.resolver.grok_scopes, draft)
        except (CredentialResolutionError, AccountFlowError):
            raise OperationError(422, "credential_unavailable") from None

    async def check(self, draft: Account, source: Source) -> str | None:
        """Resolve a file source now; only an expired token passes (as a warning)."""
        if draft.credential_kind not in FILE_KINDS:
            return None
        if draft.credential_kind == CredentialKind.GROK_AUTH_FILE:
            scopes = await self.grok_scopes(draft)
            if source.selector not in scopes:
                raise OperationError(410, "prepare_expired")
        try:
            await self.resolve(draft)
        except CredentialResolutionError as error:
            if error.code == "credential_expired":
                return "credential_expired"
            raise OperationError(422, "credential_unavailable") from None
        return None
