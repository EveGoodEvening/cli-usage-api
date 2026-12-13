"""Serialized HTTP account mutations and publication to the active host."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from typing import Protocol

from cli_usage_api.account_input import AccountFlowError
from cli_usage_api.accounts import AccountService
from cli_usage_api.domain import Account
from cli_usage_api.management.validation import OperationError
from cli_usage_api.storage import AccountStore

# Uncommitted AccountFlowError codes -> (status, fixed error code).
_FLOW_ERRORS = {
    "conflict": (409, "conflict"),
    "secure_store_unavailable": (503, "secure_store_unavailable"),
    "config_unavailable": (503, "config_unavailable"),
    "too_many_accounts": (422, "too_many_accounts"),
    "credential_cleanup_failed": (500, "credential_cleanup_failed"),
}


class AccountHost(Protocol):
    """The process's account owner: ``SnapshotHub`` (standalone) or ``UsageApp``."""

    accounts: tuple[Account, ...]
    account_lock: asyncio.Lock

    async def accounts_changed(
        self, accounts: tuple[Account, ...], *, invalidate: Collection[str] | None = None
    ) -> None: ...

    async def reconnect(self, account_id: str) -> None: ...


@dataclass(slots=True, repr=False)
class PendingSave:
    """One-shot input owned by the commit, even if the request disconnects."""

    service: AccountService
    draft: Account
    original: Account | None
    secret: str | None = None
    persist: bool = False
    _consumed: bool = field(default=False, init=False)

    def release(self) -> None:
        self.secret = None
        self._consumed = True

    def __call__(self) -> tuple[Account, ...]:
        if self._consumed:
            # A second save could commit a placeholder where the secret belongs.
            raise OperationError(500, "save_failed")
        secret = self.secret
        self.release()
        return self.service.save(
            self.draft, original=self.original, secret=secret, persist=self.persist
        )


class AccountCommits:
    """Serialize storage and notification together. TUI writers take the same lock."""

    def __init__(self, host: AccountHost, accounts: AccountStore) -> None:
        self.host = host
        self.accounts = accounts
        self._tasks: set[asyncio.Task] = set()

    def __len__(self) -> int:
        return len(self._tasks)

    async def _resync_locked(self) -> None:
        """Publish the stored tuple when it differs; the caller holds ``account_lock``."""
        try:
            current = await asyncio.to_thread(self.accounts.load)
        except Exception:  # noqa: BLE001 - A failed resync still reports the conflict.
            return
        if current != tuple(self.host.accounts):
            with contextlib.suppress(Exception):
                await self.host.accounts_changed(current, invalidate=frozenset())

    async def conflict(self) -> OperationError:
        async with self.host.account_lock:
            await self._resync_locked()
        return OperationError(409, "conflict")

    async def run(
        self,
        work: Callable[[], tuple[Account, ...]],
        invalidate: Collection[str],
        *,
        on_commit: Callable[[], None] | None = None,
        release: Callable[[], None] | None = None,
    ) -> tuple[tuple[Account, ...], str | None]:
        """Commit in a shielded task that owns everything ``work`` needs.

        ``release`` runs only when that task ends, never when the request is
        cancelled, so a secret the commit still has to store stays available to it.
        """
        task = asyncio.create_task(self._commit_locked(work, invalidate, on_commit))
        self._tasks.add(task)

        def done(future: asyncio.Future) -> None:
            self._tasks.discard(future)
            if release is not None:
                release()
            if not future.cancelled():
                future.exception()

        task.add_done_callback(done)
        return await asyncio.shield(task)

    async def _commit_locked(
        self,
        work: Callable[[], tuple[Account, ...]],
        invalidate: Collection[str],
        on_commit: Callable[[], None] | None,
    ) -> tuple[tuple[Account, ...], str | None]:
        # Acquired inside the shielded task: a cancelled request still publishes,
        # and no writer can publish an older tuple after a newer one.
        async with self.host.account_lock:
            try:
                updated = await asyncio.to_thread(work)
                warning = None
            except AccountFlowError as error:
                if error.updated is None:
                    code = error.code
                    if code == "conflict":
                        await self._resync_locked()
                    status, public = _FLOW_ERRORS.get(code, (500, "save_failed"))
                    raise OperationError(status, public) from None
                updated, warning = error.updated, error.code
            if on_commit is not None:
                on_commit()
            try:
                await self.host.accounts_changed(updated, invalidate=invalidate)
            except Exception:  # noqa: BLE001 - Committed; report, never undo.
                warning = warning or "host_refresh_failed"
            return updated, warning

    async def wait(self, timeout: float) -> None:
        """Bound shutdown without cancelling an already submitted write."""
        pending = {task for task in self._tasks if not task.done()}
        if pending:
            with contextlib.suppress(Exception):
                await asyncio.wait(pending, timeout=timeout)
