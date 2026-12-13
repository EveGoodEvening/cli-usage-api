"""Shared interpretation of observations across the scheduler and both dashboard hosts."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import datetime

from cli_usage_api.domain import Account, FetchState, Metric, Snapshot, utc_datetime

STALE_MIN_SECONDS = 120
STALE_INTERVALS = 2
SUCCESS = frozenset({FetchState.OK, FetchState.PARTIAL})


def credential_identity(account: Account) -> tuple[object, ...]:
    """Fields whose change makes prior observations belong to another connection."""
    return (
        account.provider,
        account.credential_kind,
        account.credential_ref,
        account.credential_selector,
        account.organization_id,
    )


def same_generation(
    previous: Account, current: Account, invalidate: Collection[str] | None
) -> bool:
    """Only an explicitly preserved connection can keep earlier usage.

    A source submission can change the login behind an unchanged path. Omitting
    the invalidation set is the original replace-all operation.
    """
    return (
        invalidate is not None
        and previous.id == current.id
        and current.id not in invalidate
        and credential_identity(previous) == credential_identity(current)
    )


def retained_ids(
    previous: Iterable[Account], current: Iterable[Account], invalidate: Collection[str] | None
) -> set[str]:
    old = {account.id: account for account in previous}
    return {
        account.id
        for account in current
        if account.id in old and same_generation(old[account.id], account, invalidate)
    }


@dataclass(frozen=True, slots=True)
class Freshness:
    age_seconds: float | None
    attempted_age_seconds: float
    stale: bool
    reset_passed: bool
    last_known: bool


def freshness(
    snapshot: Snapshot,
    now: datetime,
    poll_interval_seconds: int = 60,
    *,
    metric: Metric | None = None,
) -> Freshness:
    """Describe observed age without changing values or inventing a reset.

    With a metric, only that row's reset is considered. Otherwise any elapsed
    reset marks the account stale. A reset already passed at observation time
    does not imply that a *later* observation has been missed.
    """
    now = utc_datetime(now)
    fetched = snapshot.fetched_at
    age = None if fetched is None else max(0.0, (now - fetched).total_seconds())
    metrics = snapshot.metrics if metric is None else (metric,)
    passed = fetched is not None and any(
        row.reset_at is not None and fetched < row.reset_at <= now for row in metrics
    )
    return Freshness(
        age_seconds=age,
        attempted_age_seconds=max(0.0, (now - snapshot.attempted_at).total_seconds()),
        stale=age is None
        or age > max(STALE_INTERVALS * poll_interval_seconds, STALE_MIN_SECONDS)
        or passed,
        reset_passed=passed,
        last_known=fetched is not None and snapshot.fetch_state not in SUCCESS,
    )
