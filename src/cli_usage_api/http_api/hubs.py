"""Standalone and embedded snapshot lifecycles and public dashboard projections."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, Protocol

from cli_usage_api.domain import SCHEMA_VERSION, Account, Snapshot, format_timestamp
from cli_usage_api.observations import freshness, retained_ids


class SnapshotSource(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...


class SnapshotHub:
    """Latest published snapshot per configured account, held in memory only.

    The source (live Scheduler or DemoSource) is created on start inside the
    serving event loop and stopped on shutdown. A live hub is also the standalone
    server's account host: ``account_lock`` serializes every writer's commit and
    publication, and ``accounts_changed`` updates the list, keeps snapshots whose
    credential identity is unchanged (unless invalidated), notifies observers and
    reconfigures the source. Edits from other processes apply on the next write.
    """

    def __init__(
        self,
        *,
        mode: str,
        accounts: Iterable[Account],
        source_factory: Callable[[Callable[[Snapshot], None]], SnapshotSource],
        now: Callable[[], datetime] | None = None,
        close: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown API mode.")
        self.mode = mode
        self.accounts = tuple(accounts)
        self._ids = {account.id for account in self.accounts}
        self._source_factory = source_factory
        self._now = now if now is not None else (lambda: datetime.now(UTC))
        self._close = close
        self.snapshots: dict[str, Snapshot] = {}
        self.source: SnapshotSource | None = None
        self.account_lock = asyncio.Lock()
        self._observers: list = []
        self._stopped = False

    def now(self) -> datetime:
        return self._now()

    def publish(self, snapshot: Snapshot) -> None:
        if not self._stopped and snapshot.account_id in self._ids:
            self.snapshots[snapshot.account_id] = snapshot

    def add_observer(self, observer) -> None:
        """Register a sync ``observer.accounts_changed(accounts)`` (e.g. keepalive)."""
        self._observers.append(observer)

    async def accounts_changed(
        self, accounts: Iterable[Account], *, invalidate: Iterable[str] | None = None
    ) -> None:
        """Publish a committed account tuple; the caller holds ``account_lock``."""
        if self.mode != "live":
            raise RuntimeError("Demo accounts are fixed.")
        previous, self.accounts = self.accounts, tuple(accounts)
        self._ids = {account.id for account in self.accounts}
        invalid = None if invalidate is None else frozenset(invalidate)
        keep = retained_ids(previous, self.accounts, invalid)
        self.snapshots = {key: value for key, value in self.snapshots.items() if key in keep}
        for observer in tuple(self._observers):
            with contextlib.suppress(Exception):
                observer.accounts_changed(self.accounts)
        # The minimal source interface covers lifecycle. Live writes also need edits.
        if self.source is not None and not self._stopped:
            update = getattr(self.source, "update_accounts", None)
            if update is None:
                raise RuntimeError("Live source cannot apply account changes.")
            await update(self.accounts, invalidate=invalid)

    async def reconnect(self, account_id: str) -> None:
        refresh = getattr(self.source, "refresh", None)
        if refresh is not None and not self._stopped:
            await refresh(account_id)

    async def start(self) -> None:
        if self._stopped:
            raise RuntimeError("Snapshot hub is stopped.")
        if self.source is None:
            self.source = self._source_factory(self.publish)
            await self.source.start()

    async def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        if self.source is not None:
            await self.source.stop()
        if self._close is not None:
            await self._close()


def live_hub(accounts: Sequence[Account], scheduler_factory) -> SnapshotHub:
    """Compose the production scheduler; ``scheduler_factory`` is a cli.LiveFactory.

    The scheduler starts with the hub's accounts at start time, which may already
    include API writes made before startup completed.
    """
    hub = SnapshotHub(
        mode="live",
        accounts=tuple(accounts),
        source_factory=lambda publish: scheduler_factory(hub.accounts, publish=publish),
        close=getattr(scheduler_factory, "aclose", None),
    )
    return hub


class AppHub:
    """Mirror of a running dashboard's accounts and accepted snapshots.

    Fed by ``UsageApp`` observer callbacks: ``publish`` for every snapshot the TUI
    accepts and ``accounts_changed`` when accounts are added, edited, removed,
    toggled or reordered. On an account change it mirrors the app's own,
    already-filtered snapshots, so the API never holds an observation the TUI
    dropped. ``start``/``stop`` never touch the app's scheduler; stopping only
    detaches the mirror.
    """

    def __init__(
        self, *, mode: str, accounts: Iterable[Account], now: Callable[[], datetime]
    ) -> None:
        if mode not in {"live", "demo"}:
            raise ValueError("Unknown API mode.")
        self.mode = mode
        self.accounts: tuple[Account, ...] = tuple(accounts)
        self._ids = {account.id for account in self.accounts}
        self._now = now
        self.snapshots: dict[str, Snapshot] = {}
        self._app = None
        self._stopped = False

    @classmethod
    def attach(cls, app) -> AppHub:
        """Observe ``app`` (a UsageApp); it must not have started yet."""
        hub = cls(mode=app.mode, accounts=app.accounts, now=app.now)
        hub._app = app
        for snapshot in app.snapshots.values():
            hub.publish(snapshot)
        app.add_observer(hub)
        return hub

    def now(self) -> datetime:
        return self._now()

    def publish(self, snapshot: Snapshot) -> None:
        if not self._stopped and snapshot.account_id in self._ids:
            self.snapshots[snapshot.account_id] = snapshot

    def accounts_changed(self, accounts: Iterable[Account]) -> None:
        if self._stopped:
            return
        self.accounts = tuple(accounts)
        self._ids = {account.id for account in self.accounts}
        app = self._app
        if app is None:
            self.snapshots = {}
        else:
            self.snapshots = {
                key: value for key, value in app.snapshots.items() if key in self._ids
            }

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        self._stopped = True
        self.snapshots = {}


def dashboard_view(hub: SnapshotHub | AppHub) -> dict[str, Any]:
    """Serialize a single instant for the HTTP endpoint and deterministic web fixtures."""
    now = hub.now()
    return {
        "mode": hub.mode,
        "schema_version": SCHEMA_VERSION,
        "server_time": format_timestamp(now),
        "accounts": [account_view(hub, account, now) for account in hub.accounts],
    }


def account_view(hub: SnapshotHub | AppHub, account: Account, now: datetime) -> dict[str, Any]:
    interval = account.effective_poll_interval_seconds
    snapshot = hub.snapshots.get(account.id) if account.enabled else None
    view: dict[str, Any] = {
        "account": {
            "id": account.id,
            "provider": account.provider.value,
            "label": account.label,
            "enabled": account.enabled,
            "credential_kind": (
                None if account.credential_kind is None else account.credential_kind.value
            ),
            "poll_interval_seconds": interval,
        },
        "snapshot": None,
        "freshness": None,
    }
    if snapshot is not None:
        data = snapshot.to_dict()
        data["organization_id"] = None
        view["snapshot"] = data
        view["freshness"] = asdict(freshness(snapshot, now, interval))
    return view
