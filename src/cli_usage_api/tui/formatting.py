"""Localized number, time, label and Rich cell formatting for the TUI."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from functools import cache, lru_cache

from rich.cells import cell_len
from rich.text import Text

from cli_usage_api.domain import Metric, MetricId, MetricState, format_two_decimals, sanitize_text
from cli_usage_api.i18n import Lang, label_text, render, t
from cli_usage_api.i18n.catalog import template
from cli_usage_api.i18n.tui import TUI

# zh views of the shared catalog, kept for callers that predate i18n.
METRIC_LABELS = {
    metric_id.value: template(f"metric.{metric_id.value}", "zh") for metric_id in MetricId
}


@lru_cache(maxsize=8192)
def catalog_text(key: str, lang: Lang, params: tuple[tuple[str, int | str], ...] = ()) -> str:
    """Cached catalog rendering for the int/text parameters clocks re-render every tick."""
    return t(key, lang, **dict(params))


# The catalog label of a known metric ID in one language, else None.
known_label = lru_cache(maxsize=256)(label_text)


def credit_text(metric: Metric, lang: Lang = "zh") -> str | None:
    """Non-currency credits rounded half-even to two decimals, or a positive unlimited report.

    Display only: snapshots and API JSON keep the exact value.
    """
    if metric.credits is not None:
        # Plain fixed-point, always two decimals, never currency.
        return f"{format_two_decimals(metric.credits)} credits"
    if metric.unlimited and metric.spent is None:
        return catalog_text("value.unlimited", lang)
    return None


def exact_balance_text(metric: Metric) -> tuple[str, bool] | None:
    """An exact money amount at cents (half-even) and whether rounding changed it."""
    if metric.exact_balance is None:
        return None
    return metric.exact_balance.format_cents(), metric.exact_balance.rounded_to_cents()[1]


def metric_label(metric_id: str, metric: Metric | None, lang: Lang = "zh") -> str:
    # An aggregate without proven pool semantics is not labelled a shared pool.
    if metric_id == MetricId.GROK_SHARED_POOL and metric and metric.share_percent is not None:
        return catalog_text("metric_alt.grok_aggregate", lang)
    return known_label(metric_id, lang) or sanitize_text(
        render(metric.label, lang) if metric else metric_id, max_length=120
    )


def state_label(code: str, lang: Lang = "zh") -> str:
    return catalog_text(f"state.{code}", lang)


def local_time(value: datetime | None) -> str:
    if value is None:
        return "—"
    try:
        return value.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    except OverflowError:
        # Saturated UTC deadlines may be outside the local timezone's range.
        return utc_time(value) + " (UTC)"


def utc_time(value: datetime | None) -> str:
    return "—" if value is None else value.astimezone(UTC).isoformat()


def countdown(value: datetime, now: datetime, lang: Lang = "zh") -> str:
    seconds = max(0, int((value - now).total_seconds()))
    if not seconds:
        return TUI[lang].awaiting_refresh
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    return TUI[lang].countdown.format(days=days, hh=hours, mm=minutes, ss=seconds)


def metric_value(metric: Metric, lang: Lang = "zh") -> str:
    text = TUI[lang]
    if metric.state != MetricState.READY:
        return {
            MetricState.UNKNOWN: text.value_unknown,
            MetricState.BLOCKED: text.value_blocked,
            MetricState.NOT_APPLICABLE: text.value_not_applicable,
        }[metric.state]
    if metric.balance is not None:
        return metric.balance.format()
    if (exact := exact_balance_text(metric)) is not None:
        return exact[0]
    if (credits := credit_text(metric, lang)) is not None:
        return credits
    if metric.share_percent is not None:
        # A pool share has no remaining of its own.
        filled = int(min(Decimal(100), metric.share_percent) / 10)
        return text.value_share.format(
            pct=metric.share_percent, bar="#" * filled + "-" * (10 - filled)
        )
    if metric.quota is not None:
        quota = metric.quota
        parts = []
        if quota.used_percent is not None:
            used = quota.used_percent
            filled = int(min(Decimal(100), used) / 10)
            parts.append(
                text.value_quota.format(
                    used=used,
                    remaining=quota.remaining_percent
                    if quota.remaining_percent is not None
                    else "—",
                )
            )
            parts.append("[" + "#" * filled + "-" * (10 - filled) + "]")
        if any(
            value is not None
            for value in (quota.used_count, quota.limit_count, quota.remaining_count)
        ):
            parts.append(
                text.value_counts.format(
                    **{
                        name: "—" if value is None else value
                        for name, value in (
                            ("used", quota.used_count),
                            ("limit", quota.limit_count),
                            ("left", quota.remaining_count),
                        )
                    }
                )
            )
        return " ".join(parts) or text.value_unknown
    return text.value_unknown


WEEKDAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@cache
def reserve(kind: str, lang: Lang) -> int:
    """Widest ordinary clock-driven text per language: an hour-scale age or the retry wait."""
    if kind == "age":
        return cell_len(
            catalog_text(
                "time.ago",
                lang,
                (("span", catalog_text("time.span.h_m", lang, (("h", 23), ("m", 59)))),),
            )
        )
    if kind == "age_min":
        # The narrowest age: "just now" or a one-minute age.
        return min(
            cell_len(catalog_text("time.just_now", lang)),
            cell_len(
                catalog_text(
                    "time.ago", lang, (("span", catalog_text("time.span.m", lang, (("m", 1),))),)
                )
            ),
        )
    if kind == "retry":
        return cell_len(TUI[lang].awaiting_refresh)
    raise ValueError(kind)


FALLBACK_COLORS = {
    "success": "green",
    "warning": "yellow",
    "error": "red",
    "secondary": "magenta",
    "accent": "cyan",
}
STATE_CHIPS = {"ok": ("●", "success"), "partial": ("◑", "warning")} | {
    state: ("▲", "warning") for state in ("rate_limited", "network_error")
}


def _span(seconds: int, *, precise: bool = False, coarse: bool = False, lang: Lang = "zh") -> str:
    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if days:
        if hours and not coarse:
            return catalog_text("time.span.d_h", lang, (("d", days), ("h", hours)))
        return catalog_text("time.span.d", lang, (("d", days),))
    if hours:
        if minutes and not coarse:
            return catalog_text("time.span.h_m", lang, (("h", hours), ("m", minutes)))
        return catalog_text("time.span.h", lang, (("h", hours),))
    if minutes:
        if precise and seconds:
            return catalog_text("time.span.m_s", lang, (("m", minutes), ("s", seconds)))
        return catalog_text("time.span.m", lang, (("m", minutes),))
    return catalog_text("time.span.s", lang, (("s", seconds),))


def relative_reset(
    value: datetime,
    now: datetime,
    *,
    precise: bool = False,
    coarse: bool = False,
    lang: Lang = "zh",
) -> str:
    """Relative countdown on the app clock; zero waits for refresh, never resets."""
    seconds = max(0, int((value - now).total_seconds()))
    if not seconds:
        return TUI[lang].awaiting_refresh
    span = _span(seconds, precise=precise, coarse=coarse, lang=lang)
    return catalog_text("time.in", lang, (("span", span),))


def age(value: datetime, now: datetime, lang: Lang = "zh") -> str:
    seconds = max(0, int((now - value).total_seconds()))
    if seconds < 60:
        return catalog_text("time.just_now", lang)
    return catalog_text("time.ago", lang, (("span", _span(seconds, lang=lang)),))


def short_local_time(
    value: datetime,
    now: datetime,
    fmt: str = "%H:%M",
    *,
    lang: Lang = "zh",
    bare_today: bool = False,
) -> str:
    """Compact local time; ``bare_today`` drops the "today" word for header clocks."""
    try:
        local, current = value.astimezone(), now.astimezone()
    except OverflowError:
        # Saturated deadlines keep their UTC value; nothing is clamped.
        return value.astimezone(UTC).strftime("%Y-%m-%d " + fmt) + " UTC"
    days = (local.date() - current.date()).days
    clock = local.strftime(fmt)
    if days == 0 and bare_today:
        return clock
    if days in (-1, 0, 1):
        key = ("time.yesterday", "time.today", "time.tomorrow")[days + 1]
        return catalog_text(key, lang, (("clock", clock),))
    if 1 < days < 7:
        key = f"time.weekday.{WEEKDAY_KEYS[local.weekday()]}"
        return catalog_text(key, lang, (("clock", clock),))
    return local.strftime("%m-%d " if local.year == current.year else "%Y-%m-%d ") + clock


def severity(used: Decimal) -> str:
    if used > 100:
        return "error"
    return "error" if used >= 90 else "warning" if used >= 70 else "success"


def overage(used: Decimal, lang: Lang = "zh") -> str:
    return TUI[lang].overage.format(pct=used - Decimal(100))


def bar(used: Decimal, width: int, *, style: str, dim: bool = False) -> Text:
    """Drawing alone is clamped at 100%; the numeric value is shown separately."""
    filled = int(min(used, Decimal(100)) * width / 100)
    text = Text("█" * filled, style=f"dim {style}" if dim else style)
    text.append("░" * (width - filled), style="dim")
    if used > 100:
        text.append("▶", style=f"bold {style}")
    return text


def middle(value: str, width: int) -> str:
    """Ellipsize inside a label so distinguishing tails ("购买余额") stay visible."""
    if cell_len(value) <= width:
        return value
    tail = ""
    for char in reversed(value):
        if cell_len(char + tail) > max(1, (width - 1) // 2):
            break
        tail = char + tail
    word = tail.rsplit(" ", 1)[-1]
    tail = word if cell_len(word) >= 4 else tail
    head = ""
    for char in value:
        if cell_len(head + char) > width - 1 - cell_len(tail):
            break
        head += char
    return head.rstrip() + "…" + tail.lstrip()


def cell(value: Text | str, width: int, *, justify: str = "left", truncate: bool = True) -> Text:
    """Pad by terminal cells; values that must stay whole are never ellipsized."""
    text = Text(value) if isinstance(value, str) else value.copy()
    text.no_wrap = True
    if truncate and text.cell_len > width:
        text.truncate(width, overflow="ellipsis")
    gap = max(0, width - text.cell_len)
    if justify == "right":
        text.pad_left(gap)
    else:
        text.pad_right(gap)
    return text
