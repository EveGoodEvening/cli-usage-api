"""Per-connection polling transitions with explicit clocks and randomness.

No tasks, filesystem or provider I/O. Only a successful observation replaces
usage, and the monotonic deadline always takes precedence over a refresh request.
"""

from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from cli_usage_api.core.policy import MIN_POLL_INTERVAL_SECONDS
from cli_usage_api.domain import (
    POLL_FLOOR_SECONDS,
    Account,
    FetchState,
    Metric,
    MetricState,
    ProviderId,
    Snapshot,
    SourceKind,
    SourceRef,
    metric_label_msg,
)
from cli_usage_api.observations import SUCCESS

_SUSPEND = frozenset(
    {FetchState.AUTH_REQUIRED, FetchState.PERMISSION_DENIED, FetchState.UNCONFIGURED}
)


def _retry_time(wall: datetime, delay: float) -> datetime:
    try:
        return wall + timedelta(seconds=delay)
    except OverflowError:
        # Rounding at datetime.max must never shorten the monotonic embargo.
        return datetime.max.replace(tzinfo=UTC)


def _backoff(provider: ProviderId, failures: int, *, limited: bool) -> int:
    if limited and provider == ProviderId.CLAUDE_SUBSCRIPTION:
        return min(180 * 2 ** min(failures, 3), 900)
    return min(60 * 2 ** min(failures, 4), 900)


@dataclass(slots=True)
class PollState:
    account: Account
    due: float
    retry_deadline: float = 0.0
    failures: int = 0
    # Consecutive partial observations carrying a secondary request's embargo
    # (e.g. Claude prepaid credits 429); drives a conservative escalating floor.
    embargoes: int = 0
    suspended: bool = False
    pending: bool = False
    snapshot: Snapshot | None = None
    capability_done: bool = False

    def inherit_backoff(self, old: PollState) -> None:
        self.retry_deadline = old.retry_deadline
        self.failures = old.failures
        self.embargoes = old.embargoes

    def update_metadata(self, account: Account, current: float) -> None:
        """Same generation. Keep work and retry state, applying a shorter interval now."""
        if account.enabled and not self.account.enabled:
            self.pending = True
            self.suspended = False
        seconds = account.effective_poll_interval_seconds
        if seconds < self.account.effective_poll_interval_seconds:
            self.due = min(self.due, current + seconds)
        self.account = account

    def unknown_metrics(self, metric_ids: tuple[str, ...]) -> tuple[Metric, ...]:
        """Retain only label and provenance when a required row is missing."""
        previous = {row.id: row for row in self.snapshot.metrics} if self.snapshot else {}
        source = SourceRef(SourceKind.UNRESOLVED, "scheduler.unobserved")
        return tuple(
            Metric(key, previous[key].label, MetricState.UNKNOWN, previous[key].source)
            if key in previous
            else Metric(key, metric_label_msg(key), MetricState.UNKNOWN, source)
            for key in metric_ids
        )

    def record(
        self,
        result: Snapshot,
        metric_ids: tuple[str, ...],
        *,
        attempted_at: datetime,
        current: float,
        wall_time: Callable[[], datetime],
        rng: random.Random,
    ) -> Snapshot:
        if result.fetch_state in SUCCESS:
            present = {metric.id for metric in result.metrics}
            missing = tuple(key for key in metric_ids if key not in present)
            embargo = result.retry_at if result.fetch_state == FetchState.PARTIAL else None
            self.failures = 0
            retry_at = self._schedule_success(embargo, current, wall_time, rng)
            result = replace(
                result,
                metrics=result.metrics + self.unknown_metrics(missing),
                fetched_at=attempted_at,
                retry_at=retry_at,
            )
        elif result.fetch_state == FetchState.UPSTREAM_CONTRACT_MISSING:
            self.capability_done = True
        else:
            previous = self.snapshot
            if previous is not None and previous.fetched_at is not None:
                result = replace(
                    result,
                    metrics=previous.metrics,
                    grants=previous.grants,
                    fetched_at=previous.fetched_at,
                )
            retry_at = self._schedule_failure(result, current, wall_time, rng)
            result = replace(result, retry_at=retry_at)
        self.snapshot = result
        return result

    def _schedule_success(
        self,
        embargo: datetime | None,
        current: float,
        wall_time: Callable[[], datetime],
        rng: random.Random,
    ) -> datetime | None:
        self.retry_deadline = 0.0
        provider = self.account.provider
        if embargo is None:
            self.embargoes = 0
        else:
            # A partial response may contain a secondary request's 429. Historical
            # secondary retries cap the exponent at 3 even outside Claude.
            local = _backoff(provider, min(self.embargoes, 3), limited=True)
            self.embargoes += 1
            wall = wall_time()
            delay = max(float(local), (embargo - wall).total_seconds())
            self.retry_deadline = current + delay
            embargo = max(embargo, _retry_time(wall, delay))
        # The interval may have changed during the fetch.
        seconds = self.account.effective_poll_interval_seconds
        offset = rng.uniform(-seconds * 0.1, seconds * 0.1)
        floor = seconds if provider in POLL_FLOOR_SECONDS else MIN_POLL_INTERVAL_SECONDS
        interval = max(float(floor), seconds + offset)
        self.due = max(current if self.pending else current + interval, self.retry_deadline)
        return embargo

    def _schedule_failure(
        self,
        result: Snapshot,
        current: float,
        wall_time: Callable[[], datetime],
        rng: random.Random,
    ) -> datetime | None:
        if result.fetch_state in _SUSPEND:
            self.suspended = True
            self.pending = False
            return None
        provider = self.account.provider
        base = _backoff(
            provider, self.failures, limited=result.fetch_state == FetchState.RATE_LIMITED
        )
        if provider in POLL_FLOOR_SECONDS:
            base = max(base, self.account.effective_poll_interval_seconds)
        self.failures += 1
        delay = base + rng.uniform(0.0, base * 0.1)
        if result.retry_at is not None:
            delay = max(delay, (result.retry_at - wall_time()).total_seconds())
        self.retry_deadline = max(self.retry_deadline, current + delay)
        self.due = self.retry_deadline
        return _retry_time(wall_time(), self.retry_deadline - current)
