"""Read-only details and source provenance, independent of Textual widgets."""

from __future__ import annotations

from datetime import datetime

from cli_usage_api.domain import Account, MetricState, Snapshot, group_thousands, sanitize_text
from cli_usage_api.i18n import Lang, render
from cli_usage_api.i18n.account_text import GUIDANCE
from cli_usage_api.i18n.tui import TUI
from cli_usage_api.observations import freshness
from cli_usage_api.tui.dashboard import lookup, visible_snapshot
from cli_usage_api.tui.formatting import (
    catalog_text,
    countdown,
    exact_balance_text,
    local_time,
    metric_label,
    metric_value,
    state_label,
    utc_time,
)


def row_text(
    account: Account, metric_id: str, snapshot: Snapshot | None, now: datetime, lang: Lang
) -> str:
    text = TUI[lang]
    metric = lookup(snapshot, metric_id)
    label = metric_label(metric_id, metric, lang)
    heading = f"{sanitize_text(account.label, max_length=80)} · {label}"
    if not account.enabled:
        return heading + text.row_disabled
    if snapshot is None:
        return heading + text.row_pending
    # A missing required row falls back to account-level freshness. Exclude
    # hidden rows just as the card and dashboard summary do.
    if metric is None:
        snapshot = visible_snapshot(snapshot)
    state = freshness(snapshot, now, account.effective_poll_interval_seconds, metric=metric)
    flags = (text.flag_last_known if state.last_known else "") + (
        text.flag_stale if state.stale else ""
    )
    value = metric_value(metric, lang) if metric else text.value_unknown
    lines = [
        heading,
        f"  {value}",
        f"  {state_label(snapshot.fetch_state, lang)} ({snapshot.fetch_state}){flags}",
    ]
    exact = exact_balance_text(metric) if metric and metric.state == MetricState.READY else None
    if exact is not None and exact[1]:
        lines.append("  " + catalog_text("value.rounded", lang))
    if metric and metric.detail:
        lines.append("  " + sanitize_text(render(metric.detail, lang), max_length=1024))
    if metric and metric.reset_at:
        lines.append(
            text.row_reset.format(
                time=local_time(metric.reset_at),
                countdown=countdown(metric.reset_at, now, lang),
            )
        )
    if metric and metric.expires_at:
        lines.append(text.row_expiry.format(time=local_time(metric.expires_at)))
    lines.append(
        text.row_observed.format(
            fetched=local_time(snapshot.fetched_at),
            attempted=local_time(snapshot.attempted_at),
        )
    )
    if snapshot.retry_at:
        lines.append(
            text.row_retry.format(
                time=local_time(snapshot.retry_at),
                countdown=countdown(snapshot.retry_at, now, lang),
            )
        )
    if snapshot.diagnostic:
        lines.append("  " + render(snapshot.diagnostic.text, lang))
    return "\n".join(lines)


def details(
    account: Account, metric_id: str, snapshot: Snapshot | None, now: datetime, lang: Lang
) -> str:
    text = TUI[lang]
    lines = [row_text(account, metric_id, snapshot, now, lang), "", GUIDANCE[account.provider]]
    metric = lookup(snapshot, metric_id)
    if metric:
        lines.extend(
            [
                text.d_provenance.format(kind=metric.source.kind),
                text.d_contract.format(contract=metric.source.contract),
                text.d_version.format(flag=metric.source.version_sensitive),
                text.d_reset_utc.format(time=utc_time(metric.reset_at)),
                text.d_expiry_utc.format(time=utc_time(metric.expires_at)),
            ]
        )
        if metric.shared_pool_id:
            lines.append(text.d_pool.format(pool=metric.shared_pool_id))
        if metric.exact_balance is not None:
            # The row shows cents; the exact server amount stays inspectable here.
            exact = metric.exact_balance
            lines.append(
                text.d_exact.format(
                    amount=group_thousands(format(exact.amount, "f")), currency=exact.currency
                )
            )
    if snapshot:
        lines.extend(
            [
                text.d_fetched_utc.format(time=utc_time(snapshot.fetched_at)),
                text.d_attempted_utc.format(time=utc_time(snapshot.attempted_at)),
                text.d_retry_utc.format(time=utc_time(snapshot.retry_at)),
            ]
        )
        if snapshot.organization_id:
            lines.append(text.d_org.format(org=snapshot.organization_id))
        for grant in snapshot.grants:
            lines.append(
                text.d_grant.format(
                    category=grant.category,
                    name=grant.name or "—",
                    program=grant.program_id or "—",
                    id=grant.id or "—",
                    granted=grant.granted.format(),
                    remaining=grant.remaining.format(),
                    local=local_time(grant.expires_at),
                    utc=utc_time(grant.expires_at),
                )
            )
    return "\n".join(lines)
