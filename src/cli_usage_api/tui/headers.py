"""Measure account headers once, then align their clocks to the shared grid."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime

from rich.cells import cell_len
from rich.text import Text

from cli_usage_api.domain import sanitize_text
from cli_usage_api.i18n import render
from cli_usage_api.observations import freshness
from cli_usage_api.tui.dashboard import Card
from cli_usage_api.tui.formatting import (
    STATE_CHIPS,
    age,
    cell,
    relative_reset,
    reserve,
    short_local_time,
    state_label,
)
from cli_usage_api.tui.layout import Layout


@dataclass(frozen=True, slots=True)
class Clocks:
    times: Text
    retry: Text
    times_width: int = 0
    retry_width: int = 0
    minimum: int = 0
    split: int = 0

    def segments(self, width: int) -> Iterator[tuple[Text, int]]:
        if self.minimum + 2 > width:
            # At the narrowest age, put the attempt clock on its own line.
            fetched, attempted = self.times.divide([self.split])
            if attempted.plain.startswith(" · "):
                attempted = attempted[len(" · ") :]
            yield fetched, fetched.cell_len + self.times_width - self.times.cell_len
            yield attempted, 0
        else:
            yield self.times, self.times_width
        yield self.retry, self.retry_width


def _clocks(card: Card, layout: Layout) -> Clocks:
    snapshot = card.snapshot
    if not card.account.enabled or snapshot is None:
        return Clocks(Text(), Text())
    lang, text, now = layout.lang, layout.text, layout.now
    times, later = Text(), Text()
    retry_width = 0

    def clock(value: datetime, fmt: str = "%H:%M") -> str:
        return short_local_time(value, now, fmt, lang=lang, bare_today=True)

    times.style = "dim"
    elapsed = "" if snapshot.fetched_at is None else age(snapshot.fetched_at, now, lang)
    times.append(
        text.clock_fetched
        + ("—" if snapshot.fetched_at is None else f"{clock(snapshot.fetched_at)} ({elapsed})")
    )
    split = len(times.plain)
    times.append(text.clock_attempted.format(clock=clock(snapshot.attempted_at)))
    times_width = times.cell_len + max(0, reserve("age", lang) - cell_len(elapsed))
    minimum = times.cell_len + (reserve("age_min", lang) - cell_len(elapsed) if elapsed else 0)
    if snapshot.retry_at:
        remaining = relative_reset(snapshot.retry_at, now, precise=True, lang=lang)
        later.append(
            text.clock_retry.format(clock=clock(snapshot.retry_at, "%H:%M:%S")) + remaining,
            style=layout.color("warning"),
        )
        retry_width = later.cell_len + max(0, reserve("retry", lang) - cell_len(remaining))
    return Clocks(times, later, times_width, retry_width, minimum, split)


def _chips(card: Card, layout: Layout) -> Text:
    account, snapshot = card.account, card.snapshot
    tier, now = layout.viewport.tier, layout.now
    chips = Text()
    text = layout.text
    if not account.enabled:
        chips.append(text.chip_disabled, style="dim")
        return chips
    if snapshot is None:
        chips.append(text.chip_pending, style="dim italic")
        return chips
    code = str(snapshot.fetch_state)
    icon, color = STATE_CHIPS.get(code, ("✖", "error"))
    chips.append(
        f"{icon} {state_label(code, layout.lang)}" + (f" ({code})" if tier == "wide" else ""),
        style=f"bold {layout.color(color)}",
    )
    state = freshness(snapshot, now, account.effective_poll_interval_seconds)
    if state.last_known:
        chips.append(" · ")
        chips.append(text.chip_last_known, style=f"bold {layout.color('warning')}")
    shown = snapshot.metrics
    stale = (
        sum(
            freshness(snapshot, now, account.effective_poll_interval_seconds, metric=metric).stale
            for metric in shown
        )
        if shown
        else int(state.stale)
    )
    # Fresh is the normal state, so only staleness is flagged; a fresh
    # header reserves the widest stale chip so ticks never re-wrap it.
    if stale:
        count = f" {stale}/{len(shown)}" if shown else ""
        chips.append(" · ")
        chips.append(text.chip_stale.format(count=count), style=f"bold {layout.color('warning')}")
    else:
        count = f" {len(shown)}/{len(shown)}" if shown else ""
        chips.append(" " * cell_len(" · " + text.chip_stale.format(count=count)))
    return chips


@dataclass(frozen=True, slots=True)
class Header:
    card: Card
    label: str
    chips: Text
    clocks: Clocks


def headers(cards: Sequence[Card], layout: Layout) -> Iterator[Text]:
    """Use one label width and clock column across all visible accounts."""
    measured = [
        Header(
            c, sanitize_text(c.account.label, max_length=80), _chips(c, layout), _clocks(c, layout)
        )
        for c in cards
    ]
    width = layout.viewport.width
    longest = max((cell_len(item.label) for item in measured), default=0)
    chips = max((item.chips.cell_len for item in measured), default=0)
    padding = max(30, min(longest, width - 4 - chips))
    widest = max((item.clocks.times_width for item in measured), default=0)
    starts = () if layout.viewport.tier == "narrow" else layout.columns.starts()
    column = next((x for x in reversed(starts) if x + widest <= width), None)
    for item in measured:
        yield _header(item, layout, padding, column)


def _header(item: Header, layout: Layout, pad: int, column: int | None) -> Text:
    tier, width, compact = layout.viewport
    chips_first = compact or tier == "narrow"
    chips = item.chips
    name = Text(item.label, style="bold")
    if not chips_first and 1 + pad + 3 + chips.cell_len <= width:
        name = cell(name, max(pad, name.cell_len))
    segments = [chips, name] if chips_first else [name, chips]
    packed: list[Text] = []
    footprint = 0
    for segment, reserved, anchored in [
        *((s, 0, False) for s in segments),
        *((s, space, True) for s, space in item.clocks.segments(width)),
    ]:
        if not segment.plain:
            continue
        # Clock-driven text packs at its widest form so ticks never reflow lines.
        size = max(segment.cell_len, reserved)
        start = column if anchored and column is not None and column + size <= width else None
        if not packed:
            packed.append(Text("▌", style="bold").append_text(segment))
            footprint = 1 + size
        elif start is not None and footprint + 2 <= start:
            packed[-1].append(" " * (start - footprint)).append_text(segment)
            footprint = start + size
        elif start is None and footprint + 3 + size <= width:
            packed[-1].append("   ").append_text(segment)
            footprint += 3 + size
        else:
            indent = 2 if start is None else start
            packed.append(Text(" " * indent).append_text(segment))
            footprint = indent + size
    result = Text(no_wrap=True, overflow="ellipsis")
    for index, line in enumerate(packed):
        result.append("\n" if index else "")
        result.append_text(cell(line, width))
    card = item.card
    snapshot = card.snapshot
    if card.account.enabled and snapshot is not None:
        if snapshot.diagnostic:
            color = "warning" if str(snapshot.fetch_state) in STATE_CHIPS else "error"
            message = sanitize_text(render(snapshot.diagnostic.text, layout.lang), max_length=256)
            result.append_text(layout.wrapped("⚠ " + message, "  ", layout.color(color)))
        if card.shared_detail:
            detail = sanitize_text(render(card.shared_detail, layout.lang), max_length=1024)
            if detail:
                result.append_text(layout.wrapped("ⓘ " + detail, "  ", "dim"))
    return result
