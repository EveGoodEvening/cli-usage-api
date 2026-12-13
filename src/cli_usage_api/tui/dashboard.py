"""Account and metric visibility on the dashboard, independent of Textual.

A card indexes the snapshot once, in display order. The original observation
remains intact for API clients, debug logs and future refreshes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime

from rich.cells import cell_len

from cli_usage_api.core.policy import PARSE_ONLY_METRIC_IDS
from cli_usage_api.domain import (
    REQUIRED_METRIC_IDS,
    Account,
    Metric,
    MetricState,
    MsgText,
    ProviderId,
    Snapshot,
)
from cli_usage_api.i18n import Lang
from cli_usage_api.i18n.tui import TUI
from cli_usage_api.observations import freshness
from cli_usage_api.tui.formatting import countdown, metric_label, relative_reset

Row = tuple[Account, str]


def displayed_metrics(snapshot: Snapshot) -> tuple[Metric, ...]:
    """The snapshot's metrics minus the parse-only ones the dashboard never shows."""
    return tuple(m for m in snapshot.metrics if m.id not in PARSE_ONLY_METRIC_IDS)


def visible_snapshot(snapshot: Snapshot) -> Snapshot:
    if all(m.id not in PARSE_ONLY_METRIC_IDS for m in snapshot.metrics):
        return snapshot
    return replace(snapshot, metrics=displayed_metrics(snapshot))


def lookup(snapshot: Snapshot | None, metric_id: str) -> Metric | None:
    if snapshot is None or metric_id in PARSE_ONLY_METRIC_IDS:
        return None
    return next((m for m in snapshot.metrics if m.id == metric_id), None)


def _shared_detail(account: Account, metrics: tuple[Metric, ...]) -> MsgText | None:
    if not metrics:
        return None
    if account.provider == ProviderId.CLAUDE_PLATFORM and any(
        metric.state == MetricState.READY and metric.balance is not None for metric in metrics
    ):
        # Keep hidden balance explanations out of the account header too.
        return None
    first = metrics[0].detail
    return first if first and all(metric.detail == first for metric in metrics) else None


def _branches(ids: Sequence[str], metrics: Mapping[str, Metric]) -> dict[str, str]:
    """A product can name a preceding shared pool by metric ID or by pool ID."""
    pools: set[str] = set()
    nested: list[str] = []
    for metric_id in ids:
        metric = metrics.get(metric_id)
        if metric is None:
            continue
        if metric.quota is not None:
            pools.update(filter(None, (metric.id, metric.shared_pool_id)))
        elif metric.shared_pool_id and metric.shared_pool_id in pools:
            nested.append(metric_id)
    return {key: ("└" if key == nested[-1] else "├") for key in nested}


@dataclass(frozen=True, slots=True)
class Card:
    account: Account
    snapshot: Snapshot | None
    ids: tuple[str, ...]
    metrics: Mapping[str, Metric]
    branches: Mapping[str, str]
    shared_detail: MsgText | None

    @classmethod
    def build(cls, account: Account, snapshot: Snapshot | None) -> Card:
        visible = visible_snapshot(snapshot) if snapshot is not None else None
        rows = visible.metrics if visible else ()
        metrics = {m.id: m for m in rows}
        # Always include required IDs. Add other reported metrics in source order.
        ids = tuple(dict.fromkeys((*REQUIRED_METRIC_IDS[account.provider], *metrics)))
        return cls(
            account, visible, ids, metrics, _branches(ids, metrics), _shared_detail(account, rows)
        )


def cards_for(
    accounts: Iterable[Account],
    snapshots: Mapping[str, Snapshot],
    selected: str | None,
) -> list[Card]:
    return [
        Card.build(a, snapshots.get(a.id)) for a in accounts if selected is None or a.id == selected
    ]


def status_message(
    cards: Sequence[Card], *, now: datetime, lang: Lang, width: int, compact: bool
) -> str:
    """Summarize only enabled accounts and visible metrics at the same instant."""
    text = TUI[lang]
    if not cards:
        return text.no_accounts
    visible = [card for card in cards if card.account.enabled]
    observed = [(card.account, card.snapshot) for card in visible if card.snapshot is not None]
    stale = sum(
        freshness(snapshot, now, account.effective_poll_interval_seconds).stale
        for account, snapshot in observed
    )
    retries = [
        snapshot.retry_at
        for _, snapshot in observed
        if snapshot.retry_at is not None and snapshot.retry_at > now
    ]
    message = text.status_counts.format(
        fresh=len(observed) - stale, stale=stale, pending=len(visible) - len(observed)
    )
    if retries:
        message += text.status_retry.format(countdown=countdown(min(retries), now, lang))
    upcoming = [
        (metric.reset_at, metric)
        for _, snapshot in observed
        for metric in snapshot.metrics
        if metric.state == MetricState.READY
        and metric.reset_at is not None
        and metric.reset_at > now
    ]
    if upcoming and not compact:
        reset_at, metric = min(upcoming, key=lambda item: item[0])
        soonest = text.status_soonest.format(
            label=metric_label(metric.id, metric, lang),
            when=relative_reset(reset_at, now, lang=lang),
        )
        if cell_len(message + soonest) <= width - 2:
            message += soonest
    return message
