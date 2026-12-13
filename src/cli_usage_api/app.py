"""Textual host. Compose the dashboard, manage selection and own the service lifecycle."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from collections.abc import Collection, Iterable, Iterator
from datetime import UTC, datetime
from typing import ClassVar

from rich.errors import StyleSyntaxError
from rich.style import Style
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding, BindingType
from textual.reactive import reactive
from textual.screen import Screen
from textual.widgets import Footer, OptionList, Select, Static
from textual.widgets.option_list import Option

from cli_usage_api.core.catalog import template
from cli_usage_api.core.messages import GROK_MISSING_KEY
from cli_usage_api.core.policy import PARSE_ONLY_METRIC_IDS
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
from cli_usage_api.i18n.account_text import GUIDANCE
from cli_usage_api.i18n.tui import TUI, TuiText
from cli_usage_api.observations import credential_identity, freshness, retained_ids
from cli_usage_api.storage import ConfigError, SettingsStore, UiPreferences
from cli_usage_api.tui.account_manager import AccountManagerScreen
from cli_usage_api.tui.dashboard import (
    Card,
    Row,
    cards_for,
    displayed_metrics,
    lookup,
    status_message,
)
from cli_usage_api.tui.details import details as metric_details
from cli_usage_api.tui.details import row_text
from cli_usage_api.tui.formatting import (
    FALLBACK_COLORS,
    METRIC_LABELS,
    STATE_CHIPS,
    WEEKDAY_KEYS,
    age,
    bar,
    cell,
    countdown,
    credit_text,
    exact_balance_text,
    known_label,
    local_time,
    metric_label,
    metric_value,
    middle,
    overage,
    relative_reset,
    reserve,
    severity,
    short_local_time,
    state_label,
    utc_time,
)
from cli_usage_api.tui.headers import headers
from cli_usage_api.tui.layout import Layout, Viewport, measure
from cli_usage_api.tui.rows import metric_prompt
from cli_usage_api.tui.widgets import InformationScreen, Localized, MetricList, relabel_bindings

# Established application and formatting imports for Python clients.
__all__ = [
    "FALLBACK_COLORS",
    "GROK_MISSING_KEY",
    "GUIDANCE",
    "LANGUAGES",
    "METRIC_LABELS",
    "PARSE_ONLY_METRIC_IDS",
    "REQUIRED_METRIC_IDS",
    "STATE_CHIPS",
    "TUI",
    "WEEKDAY_KEYS",
    "Account",
    "AccountManagerScreen",
    "ConfigError",
    "DemoSource",
    "InformationScreen",
    "Lang",
    "Localized",
    "Metric",
    "MetricId",
    "MetricList",
    "MetricState",
    "ProviderId",
    "SettingsStore",
    "Snapshot",
    "TuiText",
    "UiPreferences",
    "UsageApp",
    "age",
    "bar",
    "cell",
    "countdown",
    "credential_identity",
    "credit_text",
    "displayed_metrics",
    "exact_balance_text",
    "format_two_decimals",
    "freshness",
    "group_thousands",
    "known_label",
    "label_text",
    "local_time",
    "metric_label",
    "metric_value",
    "middle",
    "overage",
    "relabel_bindings",
    "relative_reset",
    "render",
    "reserve",
    "sanitize_text",
    "severity",
    "short_local_time",
    "state_label",
    "t",
    "template",
    "utc_time",
    "without_key",
]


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
    BINDINGS: ClassVar[list[BindingType]] = [
        # Declared in zh; ``_relabel_bindings`` swaps descriptions per language.
        # ``q`` stays nonpriority so focused text entry can contain it.
        Binding("q", "quit", TUI["zh"].bind_quit),
        Binding("ctrl+c", "quit", TUI["zh"].bind_quit, priority=True),
        Binding("r", "refresh", TUI["zh"].bind_refresh),
        Binding("a", "accounts", TUI["zh"].bind_accounts),
        Binding("escape", "clear_selection", TUI["zh"].bind_clear_selection),
        Binding("?", "help", TUI["zh"].bind_help),
    ]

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
        if self.mode == "demo" and self.scheduler is not None:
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
        if self.mode == "demo" and self.scheduler is not None:
            self.scheduler.tick()
        self._render_rows()

    def on_resize(self) -> None:
        if self.listing.is_mounted:
            self._render_rows()

    @on(MetricList.Resized)
    def _reflow(self) -> None:
        # The list's own size settles after the screen resize: re-flow tiers then.
        self._render_rows()

    def _render_header(self, cards: list[Card] | None = None, now: datetime | None = None) -> None:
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
        self.hint.update(text.hint_compact if compact else text.hint_full)
        message = status_message(
            self._cards() if cards is None else cards,
            now=now if now is not None else self.now(),
            lang=lang,
            width=self.size.width,
            compact=compact,
        )
        notice = getattr(text, self._notice) if self._notice else ""
        self.status_line.update(message + ("\n" + notice if notice else ""))

    def _cards(self) -> list[Card]:
        return cards_for(self.accounts, self.snapshots, self.selected_account)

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

    def _rebuild(self) -> None:
        self._render_rows(rebuild=True)

    def _prompts(self, cards: list[Card], layout: Layout) -> Iterator[tuple[str, Text]]:
        # Disabled headers have their own namespace. A metric ID always points into rows.
        index = 0
        for number, (card, header) in enumerate(zip(cards, headers(cards, layout), strict=True)):
            yield f"h{number}", header
            for metric_id in card.ids:
                yield f"m{index}", metric_prompt(card, metric_id, layout)
                index += 1

    def _render_rows(self, *, rebuild: bool = False) -> None:
        cards = self._cards()
        rows = [(card.account, metric_id) for card in cards for metric_id in card.ids]
        now = self.now()
        viewport = self._layout()
        layout = Layout(
            viewport, measure(cards, viewport, self.lang), self.lang, now, self.console, self._color
        )
        if rebuild or rows != self.rows:
            self._replace_rows(rows, cards, layout)
        else:
            before = self.listing.highlight_span()
            for option_id, prompt in self._prompts(cards, layout):
                self.listing.replace_option_prompt(option_id, prompt)
            self.listing.keep_highlight_in_view(before)
        self._render_header(cards, now)

    def _replace_rows(self, rows: list[Row], cards: list[Card], layout: Layout) -> None:
        selected = self.highlighted_row()
        previous = self._row_index(self.listing.highlighted)
        self.rows = rows
        self._row_option = []
        self.listing.clear_options()
        options = []
        for option_id, prompt in self._prompts(cards, layout):
            header = option_id.startswith("h")
            if not header:
                self._row_option.append(len(options))
            options.append(Option(prompt, id=option_id, disabled=header))
        self.listing.add_options(options)
        self._restore_selection(selected, previous)

    def _restore_selection(self, selected: Row | None, previous: int | None) -> None:
        if selected is not None:
            # A rename or reorder preserves identity by account and metric ID.
            for index, (account, key) in enumerate(self.rows):
                if account.id == selected[0].id and key == selected[1]:
                    self.listing.highlighted = self._row_option[index]
                    return
        if previous is not None and self.rows:
            self.listing.highlighted = self._row_option[min(previous, len(self.rows) - 1)]
        else:
            # Startup and later unselected states stay unselected through rebuilds.
            self.listing.highlighted = None

    def _metric(self, account: Account, metric_id: str) -> Metric | None:
        return lookup(self.snapshots.get(account.id), metric_id)

    def _row_text(self, account: Account, metric_id: str, lang: Lang | None = None) -> str:
        return row_text(
            account, metric_id, self.snapshots.get(account.id), self.now(), lang or self.lang
        )

    def _layout(self) -> Viewport:
        compact = self.size.width < 80 or self.size.height < 24
        mounted = self.listing.is_mounted and self.listing.size.width > 0
        outer = self.listing.size.width - 2 if mounted else self.size.width - 4
        region = self.listing.scrollable_content_region.width if mounted else 0
        width = region - 2 if region > 2 else outer - 3
        tier = "wide" if outer >= 100 else "medium" if outer >= 72 else "narrow"
        return Viewport(tier, max(20, width), compact)

    def _color(self, name: str) -> str:
        if getattr(self, "_palette", (None,))[0] != self.theme:
            variables = self.get_css_variables()
            palette = {}
            for key, fallback in FALLBACK_COLORS.items():
                try:
                    color = Style.parse(variables.get(key, fallback)).color
                    palette[key] = color.name if color is not None else fallback
                except (StyleSyntaxError, AttributeError):
                    palette[key] = fallback
            self._palette = (self.theme, palette)
        return self._palette[1][name]

    def _label(self, account: Account, metric_id: str) -> str:
        return metric_label(metric_id, self._metric(account, metric_id), self.lang)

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
        return metric_details(
            account, metric_id, self.snapshots.get(account.id), self.now(), lang or self.lang
        )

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
        previous, self.accounts = self.accounts, tuple(accounts)
        keep = retained_ids(previous, self.accounts, invalidate)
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
            if isinstance(screen, AccountManagerScreen) and not screen.publishing:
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
