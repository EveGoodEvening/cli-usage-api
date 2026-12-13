"""Rich metric rows. Decide the value first, then pack it for the viewport."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from rich.cells import cell_len
from rich.text import Text

from cli_usage_api.core.messages import GROK_MISSING_KEY
from cli_usage_api.domain import (
    Metric,
    MetricId,
    MetricState,
    ProviderId,
    QuotaValue,
    sanitize_text,
)
from cli_usage_api.i18n import render, without_key
from cli_usage_api.observations import freshness
from cli_usage_api.tui.dashboard import Card
from cli_usage_api.tui.formatting import (
    bar,
    catalog_text,
    cell,
    credit_text,
    exact_balance_text,
    metric_label,
    middle,
    overage,
    relative_reset,
    severity,
    short_local_time,
)
from cli_usage_api.tui.layout import Layout


@dataclass(slots=True)
class Value:
    cells: list[Text]
    # Narrow screens lift the bare amount or the used cell to the label line.
    amount: Text | None = None
    numeric: bool = True
    counts: str | None = None
    note: str | None = None


def _placeholder(kind: MetricState, layout: Layout) -> Value:
    text = layout.text
    _, bar_w, used_w, rest_w = layout.columns
    if kind == MetricState.BLOCKED:
        placeholder = Text(text.cell_blocked, style=f"bold {layout.color('secondary')}")
    elif kind == MetricState.NOT_APPLICABLE:
        placeholder = Text(text.cell_not_applicable, style="dim italic")
    else:
        unknown = text.cell_unknown
        fill = max(2, (bar_w + 1 - cell_len(unknown)) // 2)
        placeholder = Text("┄" * fill + unknown + "┄" * fill, style="dim")
    if cell_len(placeholder.plain) <= bar_w + 1:
        cells = [cell(placeholder, bar_w + 1), cell(Text("—", style="dim"), used_w)]
    else:
        cells = [cell(placeholder, bar_w + 1 + 1 + used_w, truncate=False)]
    cells.append(cell(Text("—", style="dim"), rest_w))
    return Value(cells, numeric=False)


def _amount(amount: Text, layout: Layout, note: str | None = None) -> Value:
    """Wide amounts start in the remaining column, with no misleading used value."""
    _, bar_width, used, remaining = layout.columns
    return Value(
        [cell("", bar_width + 1), cell("", used), cell(amount, remaining, truncate=False)],
        amount=amount,
        note=note,
    )


def _percent_cells(used: Decimal | None, layout: Layout, dim: bool) -> list[Text]:
    """The two cells shared by quota percentages and consumption-only shares."""
    _, bar_w, used_w, _ = layout.columns
    color = layout.color(severity(used)) if used is not None else "default"
    style = f"{'dim ' if dim else ''}bold {color}"
    return [
        cell(bar(used, bar_w, style=color, dim=dim), bar_w + 1)
        if used is not None
        else cell(Text("—", style="dim"), bar_w + 1),
        cell(
            Text(
                layout.text.cell_used.format(value="—" if used is None else f"{used}%"), style=style
            ),
            used_w,
            truncate=False,
        ),
    ]


def _quota(quota: QuotaValue, layout: Layout, dim: bool) -> Value:
    text = layout.text
    _, bar_w, used_w, rest_w = layout.columns
    counts = (quota.used_count, quota.limit_count, quota.remaining_count)
    parts = ["—" if value is None else str(value) for value in counts]
    has_counts = any(value is not None for value in counts)
    if quota.used_percent is None and quota.remaining_percent is None:
        if not has_counts:
            return _placeholder(MetricState.UNKNOWN, layout)
        return Value(
            [
                cell(
                    Text(text.counts_short.format(used=parts[0], limit=parts[1]), style="bold"),
                    bar_w + 1,
                    truncate=False,
                ),
                cell(
                    Text(text.cell_used.format(value=parts[0]), style="bold"),
                    used_w,
                    truncate=False,
                ),
                cell(
                    Text(text.cell_left.format(value=parts[2]), style="bold"),
                    rest_w,
                    truncate=False,
                ),
            ]
        )
    cells = _percent_cells(quota.used_percent, layout, dim)
    remaining = "—" if quota.remaining_percent is None else f"{quota.remaining_percent}%"
    cells.append(
        cell(
            Text(text.cell_left.format(value=remaining), style="dim bold" if dim else "bold"),
            rest_w,
            truncate=False,
        )
    )
    line = (
        text.counts_line.format(used=parts[0], limit=parts[1], left=parts[2])
        if has_counts
        else None
    )
    return Value(cells, counts=line)


def _value(card: Card, metric: Metric | None, layout: Layout, dim: bool) -> Value:
    if not card.account.enabled or card.snapshot is None:
        text = layout.text.cell_disabled if not card.account.enabled else layout.text.cell_no_data
        return Value([Text(text, style="dim")], numeric=False)
    if metric is None or metric.state != MetricState.READY:
        return _placeholder(MetricState.UNKNOWN if metric is None else metric.state, layout)
    if metric.balance is not None:
        style = (
            f"bold {layout.color('accent')}"
            if metric.id == MetricId.CLAUDE_TOTAL_BALANCE
            else "bold"
        )
        return _amount(Text(metric.balance.format(), style=style), layout)
    if (exact := exact_balance_text(metric)) is not None:
        note = catalog_text("value.rounded", layout.lang) if exact[1] else None
        return _amount(Text(exact[0], style="bold"), layout, note)
    if metric.quota is not None:
        return _quota(metric.quota, layout, dim)
    if (credits := credit_text(metric, layout.lang)) is not None:
        return _amount(Text(credits, style="bold"), layout)
    if metric.share_percent is not None:
        cells = _percent_cells(metric.share_percent, layout, dim)
        cells.append(cell("", layout.columns.remaining))
        return Value(cells)
    return _placeholder(MetricState.UNKNOWN, layout)


def _reset_variants(
    value: Value, metric: Metric | None, layout: Layout, dim: bool, reset_passed: bool
) -> list[Text]:
    """Full to compact. A balance can expire, and only a quota can reset."""
    if not value.numeric or metric is None:
        return [Text("—", style="dim")] if len(value.cells) > 1 else [Text()]
    text, lang, now = layout.text, layout.lang, layout.now
    if metric.expires_at is not None:
        when = short_local_time(metric.expires_at, now, lang=lang)
        expiry = catalog_text("expiry.at", lang, (("when", when),))
        return [Text(expiry, style=f"italic {layout.color('secondary')}")]
    if metric.balance is not None or metric.exact_balance is not None:
        return [Text(text.cell_no_reset, style="dim"), Text(text.cell_no_reset_short, style="dim")]
    if metric.quota is None:
        return [Text()]
    heads = [Text()]
    used = metric.quota.used_percent
    if used is not None and used > 100:
        style = f"bold {layout.color('error')}"
        heads = [
            Text(f"{overage(used, lang)} · ", style=style),
            Text(text.overage_word, style=style),
        ]
    if metric.reset_at is None:
        unknown = Text(catalog_text("reset.unknown", lang), style="dim")
        return [head + unknown for head in heads] + [Text(text.reset_dash, style="dim")]
    if reset_passed:
        passed = (text.reset_passed_full, text.reset_passed_short)
        bodies = [Text(body, style=layout.color("warning")) for body in passed]
    else:
        style = "dim" if dim else ""
        full = Text(relative_reset(metric.reset_at, now, lang=lang), style=style)
        coarse = Text(relative_reset(metric.reset_at, now, coarse=True, lang=lang), style=style)
        bodies = [full, coarse]
        if metric.reset_at > now:
            absolute = " · " + short_local_time(metric.reset_at, now, lang=lang)
            bodies.insert(0, full + Text(absolute, style="dim"))
    return [head + body for head in heads for body in bodies]


def _detail(card: Card, metric: Metric | None, numeric: bool, layout: Layout) -> str:
    if metric is None or not metric.detail or card.shared_detail:
        return ""
    if numeric and card.account.provider in (
        ProviderId.GROK_SUBSCRIPTION,
        ProviderId.CLAUDE_PLATFORM,
    ):
        return ""
    detail = metric.detail
    if card.account.provider == ProviderId.GROK_SUBSCRIPTION:
        # The unknown placeholder covers this. The details screen retains the message.
        detail = without_key(detail, GROK_MISSING_KEY)
    return sanitize_text(render(detail, layout.lang), max_length=1024) if detail else ""


def _append_reset(prompt: Text, resets: list[Text], width: int, indent: str) -> None:
    """Prefer a variant that fits; otherwise continue whole on the next line."""
    if not resets[0].plain:
        return
    line = prompt.plain.rsplit("\n", 1)[-1]
    room = width - cell_len(line)
    choice = next((text for text in resets if text.cell_len <= room), None)
    if choice is not None:
        prompt.append_text(choice)
    else:
        prompt.rstrip()
        prompt.append("\n" + indent).append_text(resets[0])


def _narrow(
    value: Value, layout: Layout, name: str, nest: str, indent: str, resets: list[Text]
) -> Text:
    width = layout.viewport.width
    prefix = "  " + (nest + " " if nest else "")
    prompt = Text()
    body = list(value.cells)
    lifted = value.amount
    if lifted is not None:
        body = []
    elif len(body) > 1:
        lifted = body.pop(1)
    value_width = max(layout.columns.used, lifted.cell_len) if lifted is not None else 0
    room = width - (value_width + 1) if lifted is not None else width
    prompt.append_text(cell(prefix + middle(name, room - cell_len(prefix)), room))
    if lifted is not None:
        prompt.append(" ").append_text(cell(lifted, value_width, justify="right", truncate=False))
    if body or resets[0].plain:
        line = Text("  ")
        line.append(("│ " if nest == "├" else "  ") if nest else "", style="dim")
        for part in body:
            line.append_text(part).append(" ")
        prompt.append("\n").append_text(line)
        _append_reset(prompt, resets, width, indent)
    return prompt


def metric_prompt(card: Card, metric_id: str, layout: Layout) -> Text:
    metric = card.metrics.get(metric_id)
    state = (
        freshness(
            card.snapshot, layout.now, card.account.effective_poll_interval_seconds, metric=metric
        )
        if card.snapshot is not None
        else None
    )
    dim = bool(state and state.last_known)
    nest = card.branches.get(metric_id, "")
    indent = "  " + ("│   " if nest == "├" else "    ")
    name = metric_label(metric_id, metric, layout.lang) + (" ⟲" if dim else "")
    value = _value(card, metric, layout, dim)
    resets = _reset_variants(value, metric, layout, dim, bool(state and state.reset_passed))
    if layout.viewport.tier == "narrow":
        prompt = _narrow(value, layout, name, nest, indent, resets)
    else:
        label_w = layout.columns.label
        prefix = "  " + (nest + " " if nest else "")
        prompt = Text()
        prompt.append_text(cell(prefix + middle(name, label_w - cell_len(prefix)), label_w))
        prompt.append(" ")
        for part in value.cells:
            prompt.append_text(part).append(" ")
        _append_reset(prompt, resets, layout.viewport.width, indent)
    if value.counts:
        prompt.append("\n" + indent, style="dim").append(value.counts, style="dim")
    if value.note:
        prompt.append_text(layout.wrapped(value.note, indent, "dim"))
    detail = _detail(card, metric, value.numeric, layout)
    if detail:
        prompt.append_text(layout.wrapped(detail, indent, "dim"))
    return prompt
