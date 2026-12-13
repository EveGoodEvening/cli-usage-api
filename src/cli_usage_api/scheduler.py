"""Bounded event-loop polling, cancellation and provider start spacing.

Clock.sleep uses monotonic elapsed time. Wall time is used only for observations
and converting a server retry deadline once, never to schedule periodic work.
Periodic jitter adds a bounded offset to the interval so exact endpoint deadlines
remain predictable without tolerances that could start a provider early.
Providers/transports are borrowed; their owner remains responsible for closing them.
"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Callable, Collection, Iterable, Mapping
from datetime import UTC, datetime
from typing import Protocol

from cli_usage_api import debuglog
from cli_usage_api.credentials import CredentialResolutionError, CredentialResolver
from cli_usage_api.domain import (
    POLL_FLOOR_SECONDS,
    Account,
    Diagnostic,
    FetchState,
    Metric,
    MetricState,
    ProviderId,
    Snapshot,
    SourceKind,
    SourceRef,
    TransportError,
    metric_label_msg,
    utc_datetime,
)
from cli_usage_api.observations import Freshness, credential_identity, freshness, same_generation
from cli_usage_api.polling import PollState
from cli_usage_api.provider_contract import Provider

__all__ = [
    "POLL_FLOOR_SECONDS",
    "Account",
    "Clock",
    "CredentialResolutionError",
    "CredentialResolver",
    "Diagnostic",
    "FetchState",
    "Freshness",
    "Metric",
    "MetricState",
    "Provider",
    "ProviderId",
    "Scheduler",
    "Snapshot",
    "SourceKind",
    "SourceRef",
    "SystemClock",
    "TransportError",
    "credential_identity",
    "debuglog",
    "freshness",
    "metric_label_msg",
    "utc_datetime",
]


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def monotonic(self) -> float:
        return time.monotonic()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class Scheduler:
    """Two global fetches, one per account, and five-second provider start spacing.

    refresh() is an explicit reconnect attempt for suspended accounts and may
    bypass the normal polling interval, including Claude's three-minute floor.
    Requests during a fetch coalesce into one follow-up, still subject to retry
    embargoes and provider start spacing.
    update_accounts() without ``invalidate`` replaces every supplied generation,
    even when a secret was replaced behind an unchanged reference. With an
    ``invalidate`` set it keeps the generation of each account outside that set
    whose credential identity is unchanged (a rename, interval, enable or order
    change). That is sound because keyring and session secrets never change
    behind an unchanged reference (each put mints a new one); file contents can,
    so an explicit source submission must name the account in ``invalidate``.
    Same-provider retry embargoes survive replacement. Removed/replaced
    generations can never publish.
    Eligible accounts run oldest account deadline first, before origin spacing is
    applied, so periodic polls cannot overtake an account's initial observation.
    """

    def __init__(
        self,
        accounts: Iterable[Account],
        providers: Mapping[ProviderId, Provider],
        resolver: CredentialResolver,
        *,
        clock: Clock | None = None,
        rng: random.Random | None = None,
        publish: Callable[[Snapshot], None],
    ) -> None:
        self._clock = clock if clock is not None else SystemClock()
        self._rng = rng if rng is not None else random.Random()
        self._providers = providers
        self._resolver = resolver
        self._publish = publish
        self._states = self._make_states(accounts)
        self._origin_next: dict[ProviderId, float] = {}
        self._active: dict[asyncio.Task, str] = {}
        self._wake = asyncio.Event()
        self._runner: asyncio.Task | None = None
        self._running = False
        self._closed = False

    def _make_states(self, accounts: Iterable[Account]) -> dict[str, PollState]:
        states = {}
        for account in accounts:
            if account.id in states:
                raise ValueError("Duplicate account ID.")
            if account.provider not in self._providers:
                raise ValueError("Missing provider.")
            states[account.id] = PollState(account, self._clock.monotonic())
        return states

    async def start(self) -> None:
        if self._closed:
            raise RuntimeError("Scheduler is stopped.")
        if not self._running:
            self._running = True
            self._runner = asyncio.create_task(self._run())

    async def refresh(self, account_id: str | None = None) -> None:
        if self._closed:
            return
        for key, state in self._states.items():
            provider = self._providers[state.account.provider]
            if (account_id is not None and key != account_id) or not state.account.enabled:
                continue
            if not provider.requires_credential:
                continue
            state.suspended = False
            state.pending = True
            state.due = self._clock.monotonic()
        self._wake.set()

    async def update_accounts(
        self, accounts: Iterable[Account], *, invalidate: Collection[str] | None = None
    ) -> None:
        if self._closed:
            return
        states = self._make_states(accounts)
        kept = set()
        for key, state in states.items():
            old = self._states.get(key)
            if old is None:
                continue
            if same_generation(old.account, state.account, invalidate):
                old.update_metadata(state.account, self._clock.monotonic())
                states[key] = old
                kept.add(key)
            elif old.account.provider == state.account.provider:
                # A login change cannot lift a server embargo or recover the old login's usage.
                state.inherit_backoff(old)
        self._states = states
        for task, key in tuple(self._active.items()):
            if key not in kept:
                task.cancel()
        self._wake.set()

    async def stop(self) -> None:
        """Cancel promptly, with bounded loop turns even for a broken adapter.

        Cancellation-resistant providers remain tracked until they finish; their
        results are discarded. We never await an unbounded adapter cancellation.
        """
        self._closed = True
        self._running = False
        tasks = tuple(self._active) + ((self._runner,) if self._runner else ())
        for task in tasks:
            task.cancel()
        self._wake.set()
        for _ in range(3):
            if all(task.done() for task in tasks):
                break
            await asyncio.sleep(0)

    def _deadline(self, state: PollState) -> float:
        account = state.account
        return max(
            state.due,
            state.retry_deadline,
            self._origin_next.get(account.provider, 0.0),
        )

    async def _run(self) -> None:
        try:
            while self._running:
                self._wake.clear()
                active_ids = set(self._active.values())
                deadlines = []
                # Origin deadlines are shared: sorting by them would hide which
                # account has waited longest when several are already overdue.
                states = sorted(
                    self._states.items(),
                    key=lambda item: max(item[1].due, item[1].retry_deadline),
                )
                dispatched = False
                for key, state in states:
                    if (
                        not state.account.enabled
                        or state.suspended
                        or state.capability_done
                        or key in active_ids
                    ):
                        continue
                    deadline = self._deadline(state)
                    if len(self._active) < 2 and deadline <= self._clock.monotonic():
                        state.pending = False
                        dispatched = True
                        task = asyncio.create_task(self._fetch(state))
                        self._active[task] = key
                        task.add_done_callback(self._finished)
                        break
                    deadlines.append(deadline)
                if dispatched:
                    # Let credential resolution and the actual start gate run
                    # before choosing another account from the same origin.
                    await asyncio.sleep(0)
                    continue
                if len(self._active) >= 2 or not deadlines:
                    await self._wake.wait()
                else:
                    await self._wait_until(min(deadlines))
        except asyncio.CancelledError:
            pass

    async def _wait_until(self, deadline: float) -> None:
        sleeper = asyncio.create_task(
            self._clock.sleep(max(0.0, deadline - self._clock.monotonic()))
        )
        wake = asyncio.create_task(self._wake.wait())
        try:
            await asyncio.wait((sleeper, wake), return_when=asyncio.FIRST_COMPLETED)
        finally:
            sleeper.cancel()
            wake.cancel()
            await asyncio.gather(sleeper, wake, return_exceptions=True)

    def _finished(self, task: asyncio.Task) -> None:
        self._active.pop(task, None)
        if not task.cancelled():
            task.exception()  # Retrieve exceptions without logging unsafe adapter text.
        self._wake.set()

    def _failure(self, state: PollState, now: datetime, error: Exception) -> Snapshot:
        if isinstance(error, (TransportError, CredentialResolutionError)):
            fetch_state, code = error.fetch_state, error.code
            retry_at = getattr(error, "retry_at", None)
        else:
            fetch_state, code, retry_at = FetchState.PROVIDER_ERROR, "provider_error", None
        return Snapshot(
            state.account.id,
            state.unknown_metrics(self._providers[state.account.provider].metric_ids),
            (),
            fetch_state,
            now,
            retry_at=retry_at,
            diagnostic=Diagnostic(code),
            organization_id=state.account.organization_id,
        )

    async def _start_origin(self, provider: ProviderId) -> None:
        """Reserve spacing at the actual start, not before credential lookup.

        Recheck after every monotonic wait. No await separates checking and
        updating the deadline, serializing concurrent starters on this loop.
        """
        while True:
            current = self._clock.monotonic()
            remaining = self._origin_next.get(provider, 0.0) - current
            if remaining <= 0:
                self._origin_next[provider] = current + 5.0
                return
            await self._clock.sleep(remaining)

    async def _fetch(self, state: PollState) -> None:
        account = state.account
        provider = self._providers[account.provider]
        now = self._clock.now()
        try:
            credential = self._resolver.resolve(account) if provider.requires_credential else None
            if not self._running or self._states.get(account.id) is not state:
                return
            await self._start_origin(account.provider)
            now = self._clock.now()
            result = await provider.fetch(account, credential, now)
            if not isinstance(result, Snapshot) or result.account_id != account.id:
                raise TransportError(FetchState.SCHEMA_ERROR, "schema_error")
        except asyncio.CancelledError:
            return
        except Exception as error:  # noqa: BLE001 - Adapter failures must never expose secrets.
            result = self._failure(state, now, error)
        if not self._running or self._states.get(account.id) is not state:
            return
        # The adapter's own observation, before retained/unknown rows are merged.
        debuglog.snapshot(account.provider, result)
        snapshot = state.record(
            result,
            provider.metric_ids,
            attempted_at=now,
            current=self._clock.monotonic(),
            wall_time=self._clock.now,
            rng=self._rng,
        )
        if not provider.requires_credential:
            state.capability_done = True
        self._publish(snapshot)
