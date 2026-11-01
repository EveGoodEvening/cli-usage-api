"""Dependency-injected zh/en terminal dashboard; demo stays completely offline."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import inspect
from collections.abc import Callable, Collection, Iterable
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache, lru_cache

from rich.cells import cell_len
from rich.errors import StyleSyntaxError
from rich.style import Style
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.geometry import Region
from textual.message import Message
from textual.reactive import reactive
from textual.screen import Screen
from textual.widgets import Footer, Label, OptionList, Select, Static
from textual.widgets.option_list import Option

from cli_usage_api.accounts import GUIDANCE, AccountManagerScreen, credential_identity
from cli_usage_api.demo import DemoSource
from cli_usage_api.domain import (
    REQUIRED_METRIC_IDS,
    Account,
    Metric,
    MetricId,
    MetricState,
    ProviderId,
    Snapshot,
    format_two_decimals,
    group_thousands,
    sanitize_text,
)
from cli_usage_api.i18n import LANGUAGES, Lang, label_text, render, t, without_key
from cli_usage_api.i18n.catalog import template
from cli_usage_api.i18n.tui import TUI, TuiText
from cli_usage_api.providers.grok import MISSING_KEY as GROK_MISSING_KEY
from cli_usage_api.scheduler import freshness
from cli_usage_api.storage import ConfigError, SettingsStore, UiPreferences

# zh views of the shared catalog, kept for callers that predate i18n.
METRIC_LABELS = {
    metric_id.value: template(f"metric.{metric_id.value}", "zh") for metric_id in MetricId
}

# Metrics a provider parses and publishes (snapshots, debug log, API JSON) that the
# dashboard deliberately does not display: no row, no details, no header, hoisting
# or stale-count effect. This is a user-requested exception to keeping every
# provider extra visible; see PLAN.md. The provider still emits the metric.
PARSE_ONLY_METRIC_IDS: frozenset[str] = frozenset({MetricId.CLAUDE_EXTRA_USAGE})


def displayed_metrics(snapshot: Snapshot) -> tuple[Metric, ...]:
    """The snapshot's metrics minus the parse-only ones the dashboard never shows."""
    return tuple(m for m in snapshot.metrics if m.id not in PARSE_ONLY_METRIC_IDS)


@lru_cache(maxsize=8192)
def _text(key: str, lang: Lang, params: tuple[tuple[str, int | str], ...] = ()) -> str:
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
        return _text("value.unlimited", lang)
    return None


def exact_balance_text(metric: Metric) -> tuple[str, bool] | None:
    """An exact money amount at cents (half-even) and whether rounding changed it."""
    if metric.exact_balance is None:
        return None
    return metric.exact_balance.format_cents(), metric.exact_balance.rounded_to_cents()[1]


def metric_label(metric_id: str, metric: Metric | None, lang: Lang = "zh") -> str:
    # An aggregate without proven pool semantics is not labelled a shared pool.
    if metric_id == MetricId.GROK_SHARED_POOL and metric and metric.share_percent is not None:
        return _text("metric_alt.grok_aggregate", lang)
    return known_label(metric_id, lang) or sanitize_text(
        render(metric.label, lang) if metric else metric_id, max_length=120
    )


def state_label(code: str, lang: Lang = "zh") -> str:
    return _text(f"state.{code}", lang)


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
            _text(
                "time.ago", lang, (("span", _text("time.span.h_m", lang, (("h", 23), ("m", 59)))),)
            )
        )
    if kind == "age_min":
        # The narrowest age: "just now" or a one-minute age.
        return min(
            cell_len(_text("time.just_now", lang)),
            cell_len(_text("time.ago", lang, (("span", _text("time.span.m", lang, (("m", 1),))),))),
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
            return _text("time.span.d_h", lang, (("d", days), ("h", hours)))
        return _text("time.span.d", lang, (("d", days),))
    if hours:
        if minutes and not coarse:
            return _text("time.span.h_m", lang, (("h", hours), ("m", minutes)))
        return _text("time.span.h", lang, (("h", hours),))
    if minutes:
        if precise and seconds:
            return _text("time.span.m_s", lang, (("m", minutes), ("s", seconds)))
        return _text("time.span.m", lang, (("m", minutes),))
    return _text("time.span.s", lang, (("s", seconds),))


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
    return _text("time.in", lang, (("span", span),))


def age(value: datetime, now: datetime, lang: Lang = "zh") -> str:
    seconds = max(0, int((now - value).total_seconds()))
    if seconds < 60:
        return _text("time.just_now", lang)
    return _text("time.ago", lang, (("span", _span(seconds, lang=lang)),))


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
        return _text(key, lang, (("clock", clock),))
    if 1 < days < 7:
        key = f"time.weekday.{WEEKDAY_KEYS[local.weekday()]}"
        return _text(key, lang, (("clock", clock),))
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


class MetricList(OptionList):
    """Option list whose scroll keeps an account header above its first metric."""

    class Resized(Message):
        pass

    def on_resize(self) -> None:
        self.post_message(self.Resized())

    def _move_page(self, direction) -> None:
        # A page can land on a disabled header with no metric beyond it; keep a
        # metric selected (the nearest one at that end) rather than clearing it.
        super()._move_page(direction)
        if self.highlighted is None and self.option_count:
            (self.action_first if direction < 0 else self.action_last)()

    def keep_highlight_in_view(self, before: tuple[int, int] | None) -> None:
        """After prompts change height, keep a previously visible selection visible."""
        span = self.highlight_span()
        if before is not None and span is not None and span != before:
            top = self.scroll_offset.y
            if not (top <= span[0] and span[1] <= top + self.scrollable_content_region.height):
                self.scroll_to_highlight()

    def highlight_span(self) -> tuple[int, int] | None:
        highlighted = self.highlighted
        if highlighted is None or not self.is_mounted:
            return None
        self._update_lines()
        try:
            start = self._index_to_line[highlighted]
            return start, start + self._heights[highlighted]
        except KeyError:
            return None

    def scroll_to_highlight(self, top: bool = False) -> None:
        highlighted = self.highlighted
        if highlighted and self.is_mounted and self.get_option_at_index(highlighted - 1).disabled:
            self._update_lines()
            try:
                start = self._index_to_line[highlighted - 1]
                end = self._index_to_line[highlighted] + self._heights[highlighted]
            except KeyError:
                pass
            else:
                if end - start <= self.scrollable_content_region.height:
                    self.scroll_to_region(
                        Region(0, start, self.scrollable_content_region.width, end - start),
                        force=True,
                        animate=False,
                        top=top,
                        immediate=True,
                    )
                    return
        super().scroll_to_highlight(top)


def relabel_bindings(node, descriptions: dict[str, str]) -> None:
    """Replace binding descriptions by action on one node's own bindings map.

    ``BindingsMap.copy()`` is shallow: the per-key lists are shared with the
    class-level merged map, so each list is replaced, never mutated in place.
    Keys, priorities and every other binding field stay as declared.
    """
    bindings = node._bindings.key_to_bindings
    for key, old in tuple(bindings.items()):
        bindings[key] = [
            dataclasses.replace(binding, description=descriptions[binding.action])
            if binding.action in descriptions
            else binding
            for binding in old
        ]
    node.refresh_bindings()


Localized = str | Callable[[Lang], str]


class InformationScreen(Screen[None]):
    """Read-only text; callable title/content re-render when the language changes."""

    BINDINGS = (("escape", "back", TUI["zh"].bind_back), ("?", "back", TUI["zh"].bind_back))

    def __init__(self, title: Localized, content: Localized, lang: Lang = "zh") -> None:
        super().__init__()
        self._title_source = title
        self._content_source = content
        self.lang = lang
        self.heading = self._resolve(title)
        self.content = self._resolve(content)
        self._heading_label = Label(self.heading, markup=False)
        self._body = Static(self.content, markup=False)
        self._footer = Static(TUI[lang].info_footer, markup=False)
        relabel_bindings(self, {"back": TUI[lang].bind_back})

    def _resolve(self, source: Localized) -> str:
        return source if isinstance(source, str) else source(self.lang)

    def compose(self) -> ComposeResult:
        yield self._heading_label
        with VerticalScroll():
            yield self._body
        yield self._footer

    def relocalize(self, lang: Lang) -> None:
        self.lang = lang
        self.heading = self._resolve(self._title_source)
        self.content = self._resolve(self._content_source)
        self._heading_label.update(self.heading)
        self._body.update(self.content)
        self._footer.update(TUI[lang].info_footer)
        relabel_bindings(self, {"back": TUI[lang].bind_back})

    def action_back(self) -> None:
        self.dismiss(None)


class UsageApp(App[None]):
    """Live factory signature: factory(accounts, *, publish) -> scheduler.

    The callable may expose resolver, organization_discovery (``{ProviderId:
    bound discover_organizations}``; preferred) or console_discovery (the bound
    ConsoleProvider.discover_organizations method alone), and async aclose(). The app
    owns the returned scheduler lifecycle and closes factory-owned clients after
    stopping it. A configured live dashboard requires this explicit factory.

    Observers (``add_observer``) mirror accepted snapshots and account changes, e.g.
    the embedded API hub; they never own or drive the scheduler. Every account
    writer (the account manager, the embedded API) holds ``account_lock`` across
    its commit and ``accounts_changed`` so publication order matches commit order;
    ``accounts_changed`` itself never takes it. Services
    (``add_service``: ``async start(app)``, ``async stop()``, optional ``note``)
    start after the scheduler on mount and stop before it on unmount.
    """

    CSS_PATH = "app.tcss"
    BINDINGS = (
        # Declared in zh; ``_relabel_bindings`` swaps descriptions per language.
        # ``q`` stays nonpriority so focused text entry can contain it.
        Binding("q", "quit", TUI["zh"].bind_quit),
        Binding("ctrl+c", "quit", TUI["zh"].bind_quit, priority=True),
        Binding("r", "refresh", TUI["zh"].bind_refresh),
        Binding("a", "accounts", TUI["zh"].bind_accounts),
        Binding("escape", "clear_selection", TUI["zh"].bind_clear_selection),
        Binding("?", "help", TUI["zh"].bind_help),
    )

    language: reactive[str] = reactive("zh")

    def __init__(
        self,
        *,
        mode: str,
        accounts=(),
        scheduler_factory=None,
        account_store=None,
        credential_store=None,
        settings_store: SettingsStore | None = None,
        scenario: str = "healthy",
    ) -> None:
        if mode not in {"live", "demo"}:
            raise ValueError("Mode must be live or demo.")
        if (
            mode == "live"
            and scheduler_factory is None
            and (accounts or account_store is not None or credential_store is not None)
        ):
            raise ValueError("Configured live mode requires a scheduler factory.")
        super().__init__()
        self.theme = "nord"
        self._settings_store = settings_store
        # TuiText (title field, message field) pairs, rendered on mount in the restored language.
        self._pending_notices: list[tuple[str, str]] = []
        lang: Lang = "zh"
        if settings_store is not None:
            try:
                preferences = settings_store.load_preferences()
            except ConfigError:
                preferences = UiPreferences()
                self._pending_notices.append(("theme_title", "theme_unreadable"))
            if preferences.theme is not None:
                if preferences.theme in self.available_themes:
                    self.theme = preferences.theme
                else:
                    self._pending_notices.append(("theme_title", "theme_unavailable"))
            if preferences.language is not None:
                if preferences.language in LANGUAGES:
                    lang = preferences.language  # type: ignore[assignment]
                else:
                    self._pending_notices.append(("language_title", "language_unavailable"))
        # Restored before mount; the persistence watcher registers afterwards (init=False).
        self.set_reactive(UsageApp.language, lang)
        self._relabel_bindings()
        self.mode = mode
        self.accounts = tuple(accounts)
        self.scheduler_factory = scheduler_factory
        self.account_store = account_store
        self.credential_store = credential_store
        self.snapshots: dict[str, Snapshot] = {}
        self.selected_account: str | None = None
        self.rows: list[tuple[Account, str]] = []
        self._row_option: list[int] = []
        self._usage_closed = False
        self._refreshing = False
        # A TuiText field name, rendered in the current language.
        self._notice = ""
        self._observers: list = []
        self.account_lock = asyncio.Lock()
        # The manager reporting a change reloads itself; others reload from the tuple.
        self._account_origin = None
        self.services: list = []
        self._services_started: list = []
        self.scheduler = None
        if mode == "demo":
            self.scheduler = DemoSource(scenario=scenario, publish=self.publish_snapshot)
            self.accounts = self.scheduler.accounts
        self.banner = Static(id="banner", markup=False)
        self.selector = Select(
            self._account_options(), value="all", allow_blank=False, id="account-selector"
        )
        self.status_line = Static(id="dashboard-status", markup=False)
        self.listing = MetricList(id="metrics")
        self.hint = Static(id="resize-hint", markup=False)

    def add_observer(self, observer) -> None:
        """Register ``observer.publish(snapshot)`` / ``observer.accounts_changed(accounts)``."""
        self._observers.append(observer)

    def add_service(self, service) -> None:
        if self.is_running:
            raise RuntimeError("Add services before the app starts.")
        self.services.append(service)

    def _notify_observers(self, method: str, value) -> None:
        for observer in self._observers:
            # A mirror must never break the dashboard it observes.
            with contextlib.suppress(Exception):
                getattr(observer, method)(value)

    @property
    def text(self) -> TuiText:
        return TUI[self.lang]

    @property
    def lang(self) -> Lang:
        return self.language if self.language in LANGUAGES else "zh"  # type: ignore[return-value]

    def _validate_language(self, value: str) -> str:
        return value if value in LANGUAGES else "zh"

    def _relabel_bindings(self) -> None:
        text = self.text
        relabel_bindings(
            self,
            {
                "quit": text.bind_quit,
                "refresh": text.bind_refresh,
                "accounts": text.bind_accounts,
                "clear_selection": text.bind_clear_selection,
                "help": text.bind_help,
            },
        )

    def get_system_commands(self, screen: Screen) -> Iterable[SystemCommand]:
        yield from super().get_system_commands(screen)
        text = self.text
        yield SystemCommand(
            text.palette_zh_title, text.palette_zh_help, lambda: setattr(self, "language", "zh")
        )
        yield SystemCommand(
            text.palette_en_title, text.palette_en_help, lambda: setattr(self, "language", "en")
        )

    def _on_language(self, language: str) -> None:
        """Re-render everything already shown, then persist the choice."""
        self._relocalize()
        if self._settings_store is None:
            return
        try:
            self._settings_store.save_language(language)
        except ConfigError:
            # The switch stays applied for this session either way.
            self.notify(
                self.text.language_unsaved,
                title=self.text.language_title,
                severity="warning",
                timeout=10,
            )

    def _relocalize(self) -> None:
        self._relabel_bindings()
        value = self.selector.value
        # The "all" value is the filter identity; only its label is localized.
        with self.selector.prevent(Select.Changed):
            self.selector.set_options(self._account_options())
            self.selector.value = value
            # Re-label the current choice even when the value did not change.
            self.selector.mutate_reactive(Select.value)
        if self.listing.is_mounted:
            # Rebuild every prompt from the stored snapshots; selection is by option id.
            self._rebuild()
        else:
            self._render_header()
        for screen in self.screen_stack:
            if isinstance(screen, InformationScreen):
                screen.relocalize(self.lang)

    def _account_options(self):
        return [(self.text.filter_all, "all")] + [
            (sanitize_text(account.label, max_length=80), account.id) for account in self.accounts
        ]

    def compose(self) -> ComposeResult:
        yield self.banner
        yield self.selector
        yield self.status_line
        yield self.listing
        yield self.hint
        yield Footer()

    async def on_mount(self) -> None:
        if self.mode == "live" and self.scheduler_factory is not None:
            self.scheduler = self.scheduler_factory(self.accounts, publish=self.publish_snapshot)
        self._rebuild()
        if self.scheduler is not None:
            await self.scheduler.start()
        for service in self.services:
            try:
                await service.start(self)
            except Exception:  # noqa: BLE001 - Curated notice; never echo exception text.
                self.notify(
                    self.text.service_failed,
                    title=self.text.service_title,
                    severity="error",
                    timeout=15,
                )
            else:
                self._services_started.append(service)
        self.set_interval(1, self._tick)
        self.listing.focus()
        self.watch(self, "theme", self._save_theme, init=False)
        self.watch(self, "language", self._on_language, init=False)
        for title, message in self._pending_notices:
            self.notify(
                getattr(self.text, message),
                title=getattr(self.text, title),
                severity="warning",
                timeout=10,
            )

    def _save_theme(self, theme: str) -> None:
        if self._settings_store is None:
            return
        try:
            self._settings_store.save_theme(theme)
        except ConfigError:
            self.notify(
                self.text.theme_unsaved,
                title=self.text.theme_title,
                severity="warning",
                timeout=10,
            )

    def now(self) -> datetime:
        if self.mode == "demo":
            return self.scheduler.clock.now()
        return datetime.now(UTC)

    def publish_snapshot(self, snapshot: Snapshot) -> None:
        if self._usage_closed or snapshot.account_id not in {
            account.id for account in self.accounts
        }:
            return
        self.snapshots[snapshot.account_id] = snapshot
        self._notify_observers("publish", snapshot)
        if self.listing.is_mounted:
            self._render_rows()

    def _tick(self) -> None:
        if self._usage_closed:
            return
        if self.mode == "demo":
            self.scheduler.tick()
        self._render_rows()

    def on_resize(self) -> None:
        if self.listing.is_mounted:
            self._render_rows()

    @on(MetricList.Resized)
    def _reflow(self) -> None:
        # The list's own size settles after the screen resize: re-flow tiers then.
        self._render_rows()

    def _render_header(self) -> None:
        demo = self.mode == "demo"
        lang, text = self.lang, self.text
        compact = self.size.width < 80 or self.size.height < 24
        if self.screen_stack:
            self.screen_stack[0].set_class(compact, "compact")
        banner = text.banner_demo if demo else text.banner_live
        # Service notes (e.g. "API 127.0.0.1:8787") follow the mode banner.
        notes = [
            note if isinstance(note, str) else render(note, lang)
            for service in self.services
            if (note := getattr(service, "note", None))
        ]
        self.banner.update(" · ".join([banner, *notes]))
        self.hint.update(
            text.hint_compact if self.size.width < 80 or self.size.height < 24 else text.hint_full
        )
        if not self.accounts:
            message = text.no_accounts
        else:
            visible = [
                account
                for account in self.accounts
                if account.enabled
                and (self.selected_account is None or account.id == self.selected_account)
            ]
            observed = [
                (account, self.snapshots[account.id])
                for account in visible
                if account.id in self.snapshots
            ]
            stale = sum(
                freshness(snapshot, self.now(), account.effective_poll_interval_seconds).stale
                for account, snapshot in observed
            )
            retries = [
                snapshot.retry_at
                for _, snapshot in observed
                if snapshot.retry_at is not None and snapshot.retry_at > self.now()
            ]
            message = text.status_counts.format(
                fresh=len(observed) - stale, stale=stale, pending=len(visible) - len(observed)
            )
            if retries:
                message += text.status_retry.format(
                    countdown=countdown(min(retries), self.now(), lang)
                )
            upcoming = [
                (metric.reset_at, account, metric)
                for account, snapshot in observed
                for metric in displayed_metrics(snapshot)
                if metric.state == MetricState.READY
                and metric.reset_at is not None
                and metric.reset_at > self.now()
            ]
            if upcoming and not compact:
                reset_at, account, metric = min(upcoming, key=lambda item: item[0])
                soonest = text.status_soonest.format(
                    label=self._label(account, metric.id),
                    when=relative_reset(reset_at, self.now(), lang=lang),
                )
                if cell_len(message + soonest) <= self.size.width - 2:
                    message += soonest
        notice = getattr(text, self._notice) if self._notice else ""
        self.status_line.update(message + ("\n" + notice if notice else ""))

    def _visible_rows(self) -> list[tuple[Account, str]]:
        rows = []
        for account in self.accounts:
            if self.selected_account is not None and account.id != self.selected_account:
                continue
            seen = set(REQUIRED_METRIC_IDS[account.provider])
            rows.extend((account, metric_id) for metric_id in REQUIRED_METRIC_IDS[account.provider])
            snapshot = self.snapshots.get(account.id)
            if snapshot is not None:
                for metric in displayed_metrics(snapshot):
                    if metric.id not in seen:
                        rows.append((account, metric.id))
                        seen.add(metric.id)
        return rows

    def option_index(self, row: tuple[Account, str]) -> int:
        return self._row_option[self.rows.index(row)]

    def metric_option_count(self) -> int:
        return len(self.rows)

    def _row_index(self, option_index: int | None) -> int | None:
        if option_index is None or not 0 <= option_index < self.listing.option_count:
            return None
        option_id = self.listing.get_option_at_index(option_index).id or ""
        return int(option_id[1:]) if option_id.startswith("m") else None

    def highlighted_row(self) -> tuple[Account, str] | None:
        index = self._row_index(self.listing.highlighted)
        return None if index is None or index >= len(self.rows) else self.rows[index]

    def _groups(self) -> list[tuple[Account, list[int]]]:
        groups: list[tuple[Account, list[int]]] = []
        for index, (account, _) in enumerate(self.rows):
            if not groups or groups[-1][0] != account:
                groups.append((account, []))
            groups[-1][1].append(index)
        return groups

    def _rebuild(self, rows: list[tuple[Account, str]] | None = None) -> None:
        selected = self.highlighted_row()
        previous = self._row_index(self.listing.highlighted)
        self.rows = self._visible_rows() if rows is None else rows
        if selected is not None:
            # Row identity is the account ID and metric: a rename or reorder keeps it.
            selected = next(
                (row for row in self.rows if row[0].id == selected[0].id and row[1] == selected[1]),
                selected,
            )
        self._row_option = []
        self.listing.clear_options()
        options = []
        for number, (account, indexes) in enumerate(self._groups()):
            options.append(Option(self._account_header(account), id=f"h{number}", disabled=True))
            for index in indexes:
                self._row_option.append(len(options))
                options.append(Option(self._metric_prompt(*self.rows[index]), id=f"m{index}"))
        self.listing.add_options(options)
        if selected in self.rows:
            self.listing.highlighted = self._row_option[self.rows.index(selected)]
        elif previous is not None and self.rows:
            # If a selected row disappeared, keep the nearest surviving metric.
            self.listing.highlighted = self._row_option[min(previous, len(self.rows) - 1)]
        else:
            # Startup and later unselected states stay unselected through rebuilds.
            self.listing.highlighted = None
        self._render_header()

    def _metric(self, account: Account, metric_id: str) -> Metric | None:
        snapshot = self.snapshots.get(account.id)
        return (
            next((metric for metric in displayed_metrics(snapshot) if metric.id == metric_id), None)
            if snapshot
            else None
        )

    def _row_text(self, account: Account, metric_id: str, lang: Lang | None = None) -> str:
        lang = self.lang if lang is None else lang
        text = TUI[lang]
        snapshot = self.snapshots.get(account.id)
        metric = self._metric(account, metric_id)
        label = metric_label(metric_id, metric, lang)
        heading = f"{sanitize_text(account.label, max_length=80)} · {label}"
        if not account.enabled:
            return heading + text.row_disabled
        if snapshot is None:
            return heading + text.row_pending
        state = freshness(
            snapshot, self.now(), account.effective_poll_interval_seconds, metric=metric
        )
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
            lines.append("  " + _text("value.rounded", lang))
        if metric and metric.detail:
            lines.append("  " + sanitize_text(render(metric.detail, lang), max_length=1024))
        if metric and metric.reset_at:
            lines.append(
                text.row_reset.format(
                    time=local_time(metric.reset_at),
                    countdown=countdown(metric.reset_at, self.now(), lang),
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
                    countdown=countdown(snapshot.retry_at, self.now(), lang),
                )
            )
        if snapshot.diagnostic:
            lines.append("  " + render(snapshot.diagnostic.text, lang))
        return "\n".join(lines)

    def _render_rows(self) -> None:
        rows = self._visible_rows()
        if rows != self.rows:
            self._rebuild(rows)
            return
        before = self.listing.highlight_span()
        for number, (account, indexes) in enumerate(self._groups()):
            self.listing.replace_option_prompt(f"h{number}", self._account_header(account))
            for index in indexes:
                self.listing.replace_option_prompt(
                    f"m{index}", self._metric_prompt(*self.rows[index])
                )
        self.listing.keep_highlight_in_view(before)
        self._render_header()

    def _layout(self) -> tuple[str, int, bool]:
        compact = self.size.width < 80 or self.size.height < 24
        mounted = self.listing.is_mounted and self.listing.size.width > 0
        outer = self.listing.size.width - 2 if mounted else self.size.width - 4
        region = self.listing.scrollable_content_region.width if mounted else 0
        width = region - 2 if region > 2 else outer - 3
        tier = "wide" if outer >= 100 else "medium" if outer >= 72 else "narrow"
        return tier, max(20, width), compact

    def _color(self, name: str) -> str:
        if getattr(self, "_palette", (None,))[0] != self.theme:
            variables = self.get_css_variables()
            palette = {}
            for key, fallback in FALLBACK_COLORS.items():
                try:
                    palette[key] = str(Style.parse(variables.get(key, fallback)).color.name)
                except (StyleSyntaxError, AttributeError):
                    palette[key] = fallback
            self._palette = (self.theme, palette)
        return self._palette[1][name]

    def _label(self, account: Account, metric_id: str) -> str:
        return metric_label(metric_id, self._metric(account, metric_id), self.lang)

    def _wrapped(self, text: str, width: int, indent: str, style: str) -> Text:
        result = Text()
        for line in Text(text).wrap(self.console, max(10, width - cell_len(indent))):
            result.append("\n" + indent, style="dim")
            result.append(line.plain, style=style)
        return result

    def _account_header(self, account: Account) -> Text:
        tier, width, compact = self._layout()
        chips_first = compact or tier == "narrow"
        label = sanitize_text(account.label, max_length=80)
        snapshot = self.snapshots.get(account.id)
        now = self.now()
        chips = self._chips(account, tier, now)
        times, later, reserves, split = self._clocks(account, now)
        clocks = [(times, reserves[0], True)]
        if reserves[2] + 2 > width:
            # Too wide for any line even at its narrowest age (e.g. English in a
            # narrow terminal): the attempt clock moves to its own line instead of
            # being ellipsized. Ticks never change this choice.
            fetched, attempted = times.divide([split])
            attempted = attempted[len(" · ") :] if attempted.plain.startswith(" · ") else attempted
            slack = reserves[0] - times.cell_len
            clocks = [(fetched, fetched.cell_len + slack, True), (attempted, 0, True)]
        lines: list[Text] = []
        hoisted: str | None = None
        if account.enabled and snapshot is not None:
            code = str(snapshot.fetch_state)
            if snapshot.diagnostic:
                lines.append(
                    Text(
                        "⚠ "
                        + sanitize_text(
                            render(snapshot.diagnostic.text, self.lang), max_length=256
                        ),
                        style=self._color("error" if code not in STATE_CHIPS else "warning"),
                    )
                )
            if self._hoisted(account):
                hoisted = sanitize_text(
                    render(displayed_metrics(snapshot)[0].detail, self.lang), max_length=1024
                )
        name = Text(label, style="bold")
        # One chip column across accounts: pad to the longest visible label,
        # capped so every account's chips still fit beside the padded label.
        pad = max(30, min(self._longest_label(), width - 4 - self._widest_chips(tier, now)))
        if not chips_first and 1 + pad + 3 + chips.cell_len <= width:
            name = cell(name, max(pad, name.cell_len))
        segments = [chips, name] if chips_first else [name, chips]
        packed: list[Text] = []
        footprint = 0
        # Clock segments share one board-wide metric-grid column when they fit there.
        column = self._clock_column(tier, width, now)
        for segment, reserve, anchored in [
            *((s, 0, False) for s in segments),
            *clocks,
            (later, reserves[1], True),
        ]:
            if not segment.plain:
                continue
            # Clock-driven text packs at its widest form so ticks never reflow lines.
            size = max(segment.cell_len, reserve)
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
        # Diagnostics and unknown-value notes wrap whole in every tier.
        for line in lines:
            result.append_text(self._wrapped(line.plain, width, "  ", str(line.style)))
        if hoisted:
            result.append_text(self._wrapped("ⓘ " + hoisted, width, "  ", "dim"))
        return result

    def _clocks(self, account: Account, now: datetime) -> tuple[Text, Text, list[int], int]:
        """Header success/attempt and retry text, each with its widest clock-driven form.

        ``reserves`` holds both texts' widest forms and the success/attempt text's
        narrowest form; the last item is where its attempt clock starts.
        """
        snapshot = self.snapshots.get(account.id)
        times, later = Text(), Text()
        reserves = [0, 0, 0]
        if not account.enabled or snapshot is None:
            return times, later, reserves, 0

        lang, text = self.lang, self.text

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
        reserves[0] = times.cell_len + max(0, reserve("age", lang) - cell_len(elapsed))
        reserves[2] = times.cell_len + (
            reserve("age_min", lang) - cell_len(elapsed) if elapsed else 0
        )
        if snapshot.retry_at:
            remaining = relative_reset(snapshot.retry_at, now, precise=True, lang=lang)
            later.append(
                text.clock_retry.format(clock=clock(snapshot.retry_at, "%H:%M:%S")) + remaining,
                style=self._color("warning"),
            )
            reserves[1] = later.cell_len + max(0, reserve("retry", lang) - cell_len(remaining))
        return times, later, reserves, split

    def _clock_column(self, tier: str, width: int, now: datetime) -> int | None:
        """One board-wide grid column for header clocks: 剩余, else 已用, else the bar.

        Sized by every visible account's success/attempt text so all headers agree.
        """
        grid = self._grid(tier, width)
        widest = max((self._clocks(account, now)[2][0] for account, _ in self._groups()), default=0)
        return next((start for start in reversed(grid or ()) if start + widest <= width), None)

    def _chips(self, account: Account, tier: str, now: datetime) -> Text:
        chips = Text()
        text = self.text
        snapshot = self.snapshots.get(account.id)
        if not account.enabled:
            chips.append(text.chip_disabled, style="dim")
            return chips
        if snapshot is None:
            chips.append(text.chip_pending, style="dim italic")
            return chips
        code = str(snapshot.fetch_state)
        icon, color = STATE_CHIPS.get(code, ("✖", "error"))
        chips.append(
            f"{icon} {state_label(code, self.lang)}" + (f" ({code})" if tier == "wide" else ""),
            style=f"bold {self._color(color)}",
        )
        state = freshness(snapshot, now, account.effective_poll_interval_seconds)
        if state.last_known:
            chips.append(" · ")
            chips.append(text.chip_last_known, style=f"bold {self._color('warning')}")
        shown = displayed_metrics(snapshot)
        stale = (
            sum(
                freshness(
                    snapshot, now, account.effective_poll_interval_seconds, metric=metric
                ).stale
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
            chips.append(
                text.chip_stale.format(count=count), style=f"bold {self._color('warning')}"
            )
        else:
            count = f" {len(shown)}/{len(shown)}" if shown else ""
            chips.append(" " * cell_len(" · " + text.chip_stale.format(count=count)))
        return chips

    def _widest_chips(self, tier: str, now: datetime) -> int:
        return max(
            (self._chips(account, tier, now).cell_len for account, _ in self._groups()),
            default=0,
        )

    def _longest_label(self) -> int:
        return max(
            (
                cell_len(sanitize_text(account.label, max_length=80))
                for account, _ in self._groups()
            ),
            default=0,
        )

    def _metric_prompt(self, account: Account, metric_id: str) -> Text:
        tier, width, _ = self._layout()
        now = self.now()
        lang, text = self.lang, self.text
        snapshot = self.snapshots.get(account.id)
        metric = self._metric(account, metric_id)
        state = (
            freshness(snapshot, now, account.effective_poll_interval_seconds, metric=metric)
            if snapshot is not None
            else None
        )
        dim = bool(state and state.last_known)
        nest, last = self._nesting(account).get(metric_id, ("", False))
        prefix = "  " + (nest + " " if nest else "")
        name = self._label(account, metric_id) + (" ⟲" if dim else "")
        label_w, bar_w, used_w, rest_w = self._columns(tier, width)
        extra: list[str] = []
        notes: list[str] = []
        reset = Text()
        # A shorter variant of a fixed reset text, tried when the full one does not fit.
        short_reset: Text | None = None
        amount: Text | None = None
        heads = [Text()]
        cells: list[Text] = []
        # Index of the cell narrow rows lift onto the label line (the used/"—" cell).
        used_index: int | None = None
        if not account.enabled or snapshot is None:
            cells = [
                Text(
                    text.cell_disabled if not account.enabled else text.cell_no_data,
                    style="dim",
                )
            ]
        elif (
            metric is None
            or metric.state != MetricState.READY
            or (
                metric.quota is None
                and metric.balance is None
                and metric.exact_balance is None
                and metric.share_percent is None
                and credit_text(metric, lang) is None
            )
            or (
                metric.quota is not None
                and all(
                    value is None
                    for value in (
                        metric.quota.used_percent,
                        metric.quota.remaining_percent,
                        metric.quota.used_count,
                        metric.quota.limit_count,
                        metric.quota.remaining_count,
                    )
                )
            )
        ):
            kind = MetricState.UNKNOWN if metric is None else metric.state
            if kind == MetricState.BLOCKED:
                placeholder = Text(text.cell_blocked, style=f"bold {self._color('secondary')}")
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
            used_index = 1
            reset = Text("—", style="dim")
        elif metric.balance is not None:
            amount = Text(
                metric.balance.format(),
                style=f"bold {self._color('accent')}"
                if metric_id == "claude.platform.total_balance"
                else "bold",
            )
            reset = Text(text.cell_no_reset, style="dim")
            short_reset = Text(text.cell_no_reset_short, style="dim")
        elif (exact := exact_balance_text(metric)) is not None:
            # Exact server money shown at cents; the data keeps the exact amount.
            amount = Text(exact[0], style="bold")
            reset = Text(text.cell_no_reset, style="dim")
            short_reset = Text(text.cell_no_reset_short, style="dim")
            if exact[1]:
                notes.append(_text("value.rounded", lang))
        elif metric.quota is None and (credits := credit_text(metric, lang)) is not None:
            # Credits are not money and carry no inferred expiry or reset.
            amount = Text(credits, style="bold")
        elif metric.share_percent is not None:
            # A pool share draws bar + used only: no derived remaining, no reset.
            share = metric.share_percent
            color = self._color(severity(share))
            cells = [
                cell(bar(share, bar_w, style=color, dim=dim), bar_w + 1),
                cell(
                    Text(
                        text.cell_used.format(value=f"{share}%"),
                        style=f"{'dim ' if dim else ''}bold {color}",
                    ),
                    used_w,
                    truncate=False,
                ),
                cell("", rest_w),
            ]
            used_index = 1
        else:
            quota = metric.quota
            parts = [quota.used_count, quota.limit_count, quota.remaining_count]
            parts = ["—" if value is None else str(value) for value in parts]
            if quota.used_percent is not None or quota.remaining_percent is not None:
                used = quota.used_percent
                color = self._color(severity(used)) if used is not None else "default"
                style = f"{'dim ' if dim else ''}bold {color}"
                cells = [
                    cell(bar(used, bar_w, style=color, dim=dim), bar_w + 1)
                    if used is not None
                    else cell(Text("—", style="dim"), bar_w + 1),
                    cell(
                        Text(
                            text.cell_used.format(value="—" if used is None else f"{used}%"),
                            style=style,
                        ),
                        used_w,
                        truncate=False,
                    ),
                    cell(
                        Text(
                            text.cell_left.format(
                                value="—"
                                if quota.remaining_percent is None
                                else f"{quota.remaining_percent}%"
                            ),
                            style=("dim bold" if dim else "bold"),
                        ),
                        rest_w,
                        truncate=False,
                    ),
                ]
                used_index = 1
                if used is not None and used > 100:
                    heads = [
                        Text(f"{overage(used, lang)} · ", style=f"bold {self._color('error')}"),
                        Text(text.overage_word, style=f"bold {self._color('error')}"),
                    ]
                    reset = heads[0][:-3]
                if any(
                    value is not None
                    for value in (quota.used_count, quota.limit_count, quota.remaining_count)
                ):
                    extra.append(
                        text.counts_line.format(used=parts[0], limit=parts[1], left=parts[2])
                    )
            else:
                cells = [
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
                used_index = 1
        if amount is not None:
            # Amounts start in the 剩余 column; the label already says it is a balance.
            cells = [cell("", bar_w + 1), cell("", used_w), cell(amount, rest_w, truncate=False)]
            used_index = None
        resets = [reset] if short_reset is None else [reset, short_reset]
        if (
            metric is not None
            and account.enabled
            and snapshot is not None
            and cells
            and reset.plain != "—"
            and metric.state == MetricState.READY
        ):
            if metric.reset_at is None and metric.quota is not None and metric.expires_at is None:
                # A missing or invalid reset is unknown, never blank.
                unknown = Text(_text("reset.unknown", lang), style="dim")
                resets = [head + unknown for head in heads] + [Text(text.reset_dash, style="dim")]
            elif metric.reset_at is not None and metric.quota is not None:
                if state is not None and state.reset_passed:
                    passed = (text.reset_passed_full, text.reset_passed_short)
                    bodies = [Text(body, style=self._color("warning")) for body in passed]
                else:
                    style = "dim" if dim else ""
                    full = Text(relative_reset(metric.reset_at, now, lang=lang), style=style)
                    coarse = Text(
                        relative_reset(metric.reset_at, now, coarse=True, lang=lang), style=style
                    )
                    bodies = [full, coarse]
                    if metric.reset_at > now:
                        absolute = " · " + short_local_time(metric.reset_at, now, lang=lang)
                        bodies.insert(0, full + Text(absolute, style="dim"))
                resets = [head + body for head in heads for body in bodies]
            if metric.expires_at is not None:
                when = short_local_time(metric.expires_at, now, lang=lang)
                expiry = _text("expiry.at", lang, (("when", when),))
                resets = [Text(expiry, style=f"italic {self._color('secondary')}")]
        # Numeric Grok/Console rows need no explanation; failure details stay visible.
        numeric = (
            account.enabled
            and snapshot is not None
            and metric is not None
            and metric.state == MetricState.READY
            and reset.plain != "—"
        )
        detail = (
            metric.detail
            if metric is not None
            and metric.detail
            and not self._hoisted(account)
            and not (
                numeric
                and account.provider in (ProviderId.GROK_SUBSCRIPTION, ProviderId.CLAUDE_PLATFORM)
            )
            else None
        )
        if detail and account.provider == ProviderId.GROK_SUBSCRIPTION:
            # The `未知 / no data` placeholder already says this; Enter details keeps it.
            detail = without_key(detail, GROK_MISSING_KEY)
        detail = sanitize_text(render(detail, lang), max_length=1024) or None if detail else None
        indent = "  " + ("│   " if nest and not last else "    ")
        prompt = Text()
        if tier == "narrow":
            body = list(cells)
            value = None
            if amount is not None:
                # The bare amount (not its wide padded cell) sits on the label line.
                body = []
                value = amount
            elif used_index is not None and len(body) > used_index:
                value = body.pop(used_index)
            value_w = max(used_w, value.cell_len) if value is not None else 0
            room = width - (value_w + 1) if value is not None else width
            prompt.append_text(cell(prefix + middle(name, room - cell_len(prefix)), room))
            if value is not None:
                prompt.append(" ").append_text(
                    cell(value, value_w, justify="right", truncate=False)
                )
            line = Text("  ")
            line.append(("│ " if not last else "  ") if nest else "", style="dim")
            for part in body:
                line.append_text(part).append(" ")
            # An amount without a reset (credits) needs no empty second line.
            if body or resets[0].plain:
                prompt.append("\n").append_text(line)
                self._append_reset(prompt, resets, width, indent)
        else:
            prompt.append_text(cell(prefix + middle(name, label_w - cell_len(prefix)), label_w))
            prompt.append(" ")
            for part in cells:
                prompt.append_text(part).append(" ")
            self._append_reset(prompt, resets, width, indent)
        for line in extra:
            prompt.append("\n" + indent, style="dim").append(line, style="dim")
        for note in notes:
            # Value notes wrap whole in every tier, independent of hoisted details.
            prompt.append_text(self._wrapped(note, width, indent, "dim"))
        if detail:
            prompt.append_text(self._wrapped(detail, width, indent, "dim"))
        return prompt

    def _columns(self, tier: str, width: int) -> tuple[int, int, int, int]:
        """Metric row cell widths: label (with indent), bar, used and remaining."""
        used_w, rest_w = 12, 11
        values_w = 1 + used_w + 1 + rest_w + 1
        # Labels shrink only when the row (minimal bar plus a short reset) cannot fit.
        label_w = min(self._label_cap(), max(20, width - 1 - (6 + 1) - values_w - 10))
        spare = width - label_w - 2 - values_w
        # Spare width grows the bar while the absolute reset time still fits.
        bar_w = (
            24
            if tier == "wide"
            else 8
            if tier == "narrow"
            else max(6, min(24, max(spare - 22, min(8, spare - 10))))
        )
        return label_w, bar_w, used_w, rest_w

    def _grid(self, tier: str, width: int) -> tuple[int, int, int] | None:
        """Start columns of the bar, 已用 and 剩余 cells (amounts start at 剩余).

        Narrow rows stack their cells, so they have no shared columns.
        """
        if tier == "narrow":
            return None
        label_w, bar_w, used_w, _ = self._columns(tier, width)
        bar_at = label_w + 1
        used_at = bar_at + bar_w + 1 + 1
        return bar_at, used_at, used_at + used_w + 1

    def _label_cap(self) -> int:
        """26 cells, widened (to 30 at most) only when a visible known label needs it."""
        longest = max(
            (
                cell_len(known_label(metric_id, self.lang) or "")
                for account, metric_id in self.rows
                if account.enabled
            ),
            default=0,
        )
        # Two cells of row indent precede the label.
        return min(30, max(26, longest + 2))

    @staticmethod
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

    def _hoisted(self, account: Account) -> bool:
        snapshot = self.snapshots.get(account.id)
        metrics = displayed_metrics(snapshot) if snapshot is not None else ()
        if snapshot is None or not metrics:
            return False
        if account.provider == ProviderId.CLAUDE_PLATFORM and any(
            metric.state == MetricState.READY and metric.balance is not None for metric in metrics
        ):
            # Do not move hidden balance explanations back into the account header.
            return False
        details = {metric.detail for metric in metrics}
        return len(details) == 1 and bool(details.pop())

    def _nesting(self, account: Account) -> dict[str, tuple[str, bool]]:
        pools: set[str] = set()
        nested: list[str] = []
        for row_account, metric_id in self.rows:
            metric = self._metric(account, metric_id) if row_account == account else None
            if metric is None:
                continue
            if metric.quota is not None:
                # A product may name its pool by metric id or by a shared pool id.
                pools.update(filter(None, (metric.id, metric.shared_pool_id)))
            elif metric.shared_pool_id and metric.shared_pool_id in pools:
                nested.append(metric_id)
        return {
            metric_id: ("└" if index == len(nested) - 1 else "├", index == len(nested) - 1)
            for index, metric_id in enumerate(nested)
        }

    @on(Select.Changed, "#account-selector")
    def select_account(self, event: Select.Changed) -> None:
        self.selected_account = None if event.value == "all" else str(event.value)
        self._rebuild()

    @on(OptionList.OptionSelected, "#metrics")
    def show_details(self, event: OptionList.OptionSelected) -> None:
        option_id = event.option.id or ""
        if option_id.startswith("m") and int(option_id[1:]) < len(self.rows):
            account, metric_id = self.rows[int(option_id[1:])]
            self.push_screen(
                InformationScreen(
                    lambda lang: TUI[lang].details_title,
                    lambda lang: self.details(account, metric_id, lang),
                    self.lang,
                )
            )

    def details(self, account: Account, metric_id: str, lang: Lang | None = None) -> str:
        lang = self.lang if lang is None else lang
        text = TUI[lang]
        lines = [self._row_text(account, metric_id, lang), "", GUIDANCE[account.provider]]
        snapshot = self.snapshots.get(account.id)
        metric = self._metric(account, metric_id)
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

    def action_clear_selection(self) -> None:
        if self.screen is self.listing.screen:
            self.listing.highlighted = None

    async def action_refresh(self) -> None:
        if self.scheduler is None or self._refreshing:
            return
        self._refreshing = True
        try:
            await self.scheduler.refresh(self.selected_account)
            self._notice = "refresh_pending"
            self._render_header()
        finally:
            self._refreshing = False

    async def accounts_changed(
        self, accounts: tuple[Account, ...], *, invalidate: Collection[str] | None = None
    ) -> None:
        """Publish a committed account tuple; the caller holds ``account_lock``.

        ``invalidate=None`` discards every observation (legacy). With a set, a
        snapshot survives when its account remains, is not named in the set, and
        keeps its credential identity, so a rename, toggle or reorder keeps data.
        """
        old = {account.id: account for account in self.accounts}
        self.accounts = tuple(accounts)
        if invalidate is None:
            self.snapshots.clear()
        else:
            keep = {
                account.id
                for account in self.accounts
                if account.id not in invalidate
                and account.id in old
                and credential_identity(old[account.id]) == credential_identity(account)
            }
            for account_id in tuple(self.snapshots):
                if account_id not in keep:
                    del self.snapshots[account_id]
        # Observers (the embedded API hub) mirror the already-filtered snapshots.
        self._notify_observers("accounts_changed", self.accounts)
        if self.selected_account not in {account.id for account in self.accounts}:
            self.selected_account = None
        self.selector.set_options(self._account_options())
        self.selector.value = self.selected_account or "all"
        self._rebuild()
        if self.scheduler is not None:
            await self.scheduler.update_accounts(self.accounts, invalidate=invalidate)
        for screen in tuple(self.screen_stack):
            if isinstance(screen, AccountManagerScreen) and screen is not self._account_origin:
                # Another writer (e.g. the web) changed accounts: render without disk I/O.
                with contextlib.suppress(Exception):
                    await screen.reload(self.accounts)

    async def reconnect(self, account_id: str) -> None:
        if self.scheduler is not None:
            await self.scheduler.refresh(account_id)

    def action_accounts(self) -> None:
        if self.mode == "demo":
            self.push_screen(AccountManagerScreen(readonly=True, accounts=self.accounts))
            return
        if self.account_store is None or self.credential_store is None:
            self.push_screen(
                InformationScreen(
                    lambda lang: TUI[lang].accounts_title,
                    lambda lang: TUI[lang].accounts_empty,
                    self.lang,
                )
            )
            return
        from cli_usage_api.credentials import CredentialResolver

        resolver = getattr(self.scheduler_factory, "resolver", None)
        if resolver is None:
            resolver = CredentialResolver(self.credential_store)
        # Per-provider explicit discovery when the factory offers it; older
        # factories expose only the Console callable.
        discovery = getattr(self.scheduler_factory, "organization_discovery", None)
        if discovery is None:
            discovery = getattr(self.scheduler_factory, "console_discovery", None)
        self.push_screen(
            AccountManagerScreen(
                self.account_store,
                self.credential_store,
                resolver,
                discovery,
                on_changed=self.accounts_changed,
                on_reconnect=self.reconnect,
            )
        )

    def action_help(self) -> None:
        self.push_screen(
            InformationScreen(
                lambda lang: TUI[lang].help_title, lambda lang: TUI[lang].help_body, self.lang
            )
        )

    async def on_unmount(self) -> None:
        if self._usage_closed:
            return
        self._usage_closed = True
        try:
            # Services (embedded API, keepalive) stop before the scheduler and factory.
            while self._services_started:
                service = self._services_started.pop()
                with contextlib.suppress(Exception):
                    await service.stop()
            if self.scheduler is not None:
                await self.scheduler.stop()
        finally:
            if self.mode == "live":
                close = getattr(self.scheduler_factory, "aclose", None)
                if close is not None:
                    result = close()
                    if inspect.isawaitable(result):
                        await result
