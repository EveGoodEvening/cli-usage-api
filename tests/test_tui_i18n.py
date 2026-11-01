"""TUI language: zh/en catalogs, persisted command-palette switch and live re-render."""

import re
import string
import time
from dataclasses import fields, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from rich.cells import cell_len
from textual.app import ComposeResult
from textual.screen import Screen
from textual.widgets import Input

from cli_usage_api.app import (
    METRIC_LABELS,
    InformationScreen,
    UsageApp,
    age,
    countdown,
    metric_label,
    metric_value,
    overage,
    relative_reset,
    reserve,
    short_local_time,
    state_label,
)
from cli_usage_api.demo import DEMO_NOW
from cli_usage_api.domain import (
    Diagnostic,
    FetchState,
    MetricId,
    MetricState,
    Money,
    msg,
)
from cli_usage_api.i18n.tui import TUI, TUI_EN, TUI_ZH, TuiText
from cli_usage_api.storage import SettingsStore

GOLDEN = Path(__file__).parent / "golden" / "tui"
CJK = re.compile(r"[　-〿一-鿿＀-￯]")
# Endonyms/bilingual titles, identical in both languages.
CJK_ALLOWED = {"palette_zh_title", "palette_en_title"}


@pytest.fixture(autouse=True)
def utc_timezone(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "private" / "settings.json")


def names(template: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(template) if field is not None}


def prompts(app) -> list[str]:
    return [
        str(app.listing.get_option_at_index(index).prompt)
        for index in range(app.listing.option_count)
    ]


def dump(app) -> str:
    """The same surfaces the zh golden captures."""
    parts = [
        "== banner",
        str(app.banner.content),
        "== hint",
        str(app.hint.content),
        "== status",
        str(app.status_line.content),
        "== selector",
        *(str(label) for label, _ in app.selector._options),
        "== options",
    ]
    for index, text in enumerate(prompts(app)):
        parts.append(f"-- option {index}")
        parts.append(text)
    parts.append("== details")
    for account, metric_id in app.rows:
        parts.append(f"-- {account.id} {metric_id}")
        parts.append(app.details(account, metric_id))
    return "\n".join(parts) + "\n"


def column(line: str, token: str) -> int:
    return cell_len(line[: line.index(token)])


# --- catalogs -------------------------------------------------------------------


def test_tui_text_parity_and_english_has_no_cjk():
    for field in fields(TuiText):
        zh, en = getattr(TUI_ZH, field.name), getattr(TUI_EN, field.name)
        assert zh and en, field.name
        assert names(zh) == names(en), field.name
        if field.name not in CJK_ALLOWED:
            assert not CJK.search(en), field.name
    assert TUI["zh"] is TUI_ZH and TUI["en"] is TUI_EN
    assert TUI_ZH.palette_zh_title == TUI_EN.palette_zh_title == "语言 / Language: 中文"
    assert TUI_ZH.palette_en_title == TUI_EN.palette_en_title == "语言 / Language: English"


def test_zh_views_equal_pre_i18n_literals():
    assert METRIC_LABELS == {
        "claude.subscription.five_hour": "Claude 5h 用量",
        "claude.subscription.weekly": "Claude 每周用量",
        "claude.subscription.fable_weekly": "Claude Fable 每周用量",
        "claude.platform.purchased_balance": "Claude Platform 购买余额",
        "claude.platform.promotional_balance": "Claude Platform 赠送余额",
        "claude.platform.total_balance": "Claude Platform 总余额",
        "codex.subscription.weekly": "Codex weekly (7d)",
        "codex.subscription.five_hour": "Codex 5h",
        "codex.subscription.credits": "Codex credits 余额",
        "claude.subscription.credit_balance": "Claude credits 余额",
        "openai.platform.available_balance": "OpenAI 可用余额",
        "openai.platform.paid_available_balance": "OpenAI 付费余额",
        "claude.subscription.extra_usage": "Claude 额外用量",
        "grok.subscription.shared_pool": "Grok 共享池",
        "grok.product.build": "GrokBuild",
        "grok.product.chat": "GrokChat",
    }
    assert {state.value: state_label(state.value) for state in FetchState} == {
        "ok": "正常",
        "partial": "部分数据",
        "unconfigured": "未配置",
        "auth_required": "需要重新连接",
        "permission_denied": "权限不足",
        "rate_limited": "限流",
        "network_error": "网络错误",
        "provider_error": "服务错误",
        "schema_error": "数据格式错误",
        "upstream_contract_missing": "阻塞：上游契约缺失",
    }
    assert reserve("age", "zh") == cell_len("23小时59分前")
    assert reserve("retry", "zh") == cell_len("等待刷新 / awaiting refresh")
    assert reserve("age_min", "zh") == cell_len("刚刚")
    assert reserve("age_min", "en") == cell_len("1m ago")


def test_helpers_render_english():
    now = datetime(2026, 10, 28, 12, 0, tzinfo=UTC)
    assert countdown(now + timedelta(days=1, seconds=3723), now, "en") == "1d 01:02:03"
    assert countdown(now, now, "en") == "awaiting refresh"
    assert relative_reset(now + timedelta(minutes=4, seconds=5), now, lang="en") == "in 4m"
    assert (
        relative_reset(now + timedelta(minutes=4, seconds=5), now, precise=True, lang="en")
        == "in 4m 05s"
    )
    assert relative_reset(now + timedelta(days=2, hours=3), now, lang="en") == "in 2d 3h"
    assert relative_reset(now + timedelta(days=2, hours=3), now, coarse=True, lang="en") == (
        "in 2d"
    )
    assert age(now - timedelta(minutes=10), now, "en") == "10m ago"
    assert age(now - timedelta(seconds=5), now, "en") == "just now"
    assert short_local_time(now + timedelta(hours=2), now, lang="en") == "Today 14:00"
    assert short_local_time(now + timedelta(days=1), now, lang="en") == "Tomorrow 12:00"
    assert short_local_time(now - timedelta(days=1), now, lang="en") == "Yesterday 12:00"
    assert short_local_time(now + timedelta(days=2), now, lang="en") == "Fri 12:00"
    assert short_local_time(now + timedelta(hours=2), now, lang="en", bare_today=True) == "14:00"
    # The zh defaults are unchanged.
    assert short_local_time(now + timedelta(days=2), now) == "周五 12:00"
    assert relative_reset(now + timedelta(days=2, hours=3), now) == "2天3小时后"
    assert overage(Decimal("110.25"), "en") == "Over +10.25%"
    assert overage(Decimal("110.25")) == "超额 +10.25%"


async def test_metric_helpers_render_english():
    app = UsageApp(mode="demo")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        weekly = next(
            app._metric(account, metric_id)
            for account, metric_id in app.rows
            if metric_id == MetricId.CODEX_WEEKLY
        )
        assert metric_value(weekly, "en") == "Used 24% left 76% [##--------]"
        assert metric_value(weekly) == "已用 24% 剩余 76% [##--------]"
        unknown = replace(weekly, state=MetricState.UNKNOWN, quota=None)
        assert metric_value(unknown, "en") == "— no data"
        assert metric_label(MetricId.CLAUDE_FIVE_HOUR, None, "en") == "Claude 5h usage"
        assert metric_label(MetricId.CLAUDE_FIVE_HOUR, None) == "Claude 5h 用量"
        await pilot.press("q")


# --- preferences ----------------------------------------------------------------


async def test_startup_restores_saved_language_without_writing(store):
    store.save_theme("dracula")
    store.save_language("en")
    before = store.path.read_bytes()
    app = UsageApp(mode="demo", settings_store=store)
    # Restored before mount, so the first frame is already English.
    assert app.language == "en"
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.language == "en" and app.theme == "dracula"
        assert str(app.banner.content).startswith("DEMO offline synthetic data")
        assert app.selector._options[0][0] == "All accounts"
        assert not list(app._notifications)
        await pilot.press("q")
    assert store.path.read_bytes() == before


async def test_legacy_theme_only_file_starts_in_zh_and_stays_schema_1(store):
    store.path.parent.mkdir(mode=0o700, parents=True)
    store.path.write_bytes(b'{"schema_version": 1, "theme": "dracula"}')
    store.path.chmod(0o600)
    app = UsageApp(mode="demo", settings_store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.language == "zh" and app.theme == "dracula"
        assert not list(app._notifications)
        await pilot.press("q")
    assert store.path.read_bytes() == b'{"schema_version": 1, "theme": "dracula"}'


async def test_unsupported_saved_language_falls_back_to_zh_with_notice(store):
    store.save_language("fr")
    app = UsageApp(mode="demo", settings_store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert app.language == "zh"
        notices = [(n.title, n.message) for n in app._notifications]
        assert notices == [(TUI_ZH.language_title, TUI_ZH.language_unavailable)]
        await pilot.press("q")
    # Startup never repairs or overwrites the saved value.
    assert store.load_preferences().language == "fr"


async def test_unreadable_preferences_keep_one_notice(store):
    store.path.parent.mkdir(mode=0o700, parents=True)
    store.path.write_bytes(b"not json")
    store.path.chmod(0o600)
    app = UsageApp(mode="demo", settings_store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        notices = [(n.title, n.message) for n in app._notifications]
        assert notices == [(TUI_ZH.theme_title, TUI_ZH.theme_unreadable)]
        await pilot.press("q")


async def test_palette_commands_switch_and_persist_across_a_fresh_app(store):
    app = UsageApp(mode="demo", settings_store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        commands = {command.title: command for command in app.get_system_commands(app.screen)}
        assert {"语言 / Language: 中文", "语言 / Language: English"} <= set(commands)
        assert commands["语言 / Language: English"].help == TUI_ZH.palette_en_help
        # Through the actual command palette.
        await pilot.press("ctrl+p")
        await pilot.pause()
        await pilot.press(*"Language: English")
        for _ in range(20):
            await pilot.pause(0.05)
        await pilot.press("enter")
        for _ in range(20):
            await pilot.pause(0.05)
            if app.language == "en":
                break
        assert app.language == "en"
        assert store.load_preferences().language == "en"
        commands = {command.title: command for command in app.get_system_commands(app.screen)}
        assert commands["语言 / Language: 中文"].help == TUI_EN.palette_zh_help
        await pilot.press("q")
    fresh = UsageApp(mode="demo", settings_store=SettingsStore(store.path))
    assert fresh.language == "en"
    async with fresh.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        commands = {command.title: command for command in fresh.get_system_commands(fresh.screen)}
        commands["语言 / Language: 中文"].callback()
        await pilot.pause()
        assert fresh.language == "zh"
        await pilot.press("q")
    assert SettingsStore(store.path).load_preferences().language == "zh"


async def test_theme_change_keeps_saved_language(store):
    store.save_language("en")
    app = UsageApp(mode="demo", settings_store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        app.theme = "dracula"
        await pilot.pause()
        await pilot.press("q")
    preferences = store.load_preferences()
    assert (preferences.theme, preferences.language) == ("dracula", "en")


async def test_unsaved_language_keeps_the_switch_and_warns(store, monkeypatch):
    app = UsageApp(mode="demo", settings_store=store)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        def fail(language):
            from cli_usage_api.storage import ConfigError

            raise ConfigError("synthetic")

        monkeypatch.setattr(store, "save_language", fail)
        app.language = "en"
        await pilot.pause()
        assert app.language == "en"
        assert "Fetched" in "".join(prompts(app))
        notices = [(n.title, n.message) for n in app._notifications]
        assert notices == [(TUI_EN.language_title, TUI_EN.language_unsaved)]
        await pilot.press("q")


# --- live switch ----------------------------------------------------------------


@pytest.mark.parametrize("scenario", ["healthy", "errors"])
async def test_switch_rerenders_received_snapshots_and_back_to_golden(scenario):
    app = UsageApp(mode="demo", scenario=scenario)
    async with app.run_test(size=(100, 40)) as pilot:
        await pilot.pause()
        app.now = lambda: DEMO_NOW
        app._rebuild()
        assert app.listing.highlighted is None
        app.language = "en"
        await pilot.pause()
        english = dump(app)
        # Account labels are ASCII user data, so the demo has no CJK at all in en.
        assert not CJK.search(english), CJK.findall(english)[:10]
        text = "\n".join(prompts(app))
        assert "Claude 5h usage" in text and "Used" in text and "Fetched" in text
        assert app.listing.highlighted is None
        assert app.selector.value == "all"
        app.language = "zh"
        await pilot.pause()
        app._rebuild()
        await pilot.pause()
        app._rebuild()
        assert dump(app) == (GOLDEN / f"{scenario}_100.txt").read_text(encoding="utf-8")
        await pilot.press("q")


async def test_switch_shows_unknown_reset_and_keeps_selection_and_filter():
    app = UsageApp(mode="demo")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        weekly = next(row for row in app.rows if row[1] == MetricId.CODEX_WEEKLY)
        snapshot = app.snapshots[weekly[0].id]
        metric = replace(app._metric(*weekly), reset_at=None)
        app.publish_snapshot(replace(snapshot, metrics=(metric, *snapshot.metrics[1:])))
        app.selector.value = weekly[0].id
        await pilot.pause()
        app.listing.highlighted = app.option_index(weekly)
        app.language = "en"
        await pilot.pause()
        assert app.selector.value == weekly[0].id
        assert app.selected_account == weekly[0].id
        assert app.highlighted_row() == weekly
        text = str(app.listing.get_option_at_index(app.option_index(weekly)).prompt)
        assert "Used 24%" in text and "Left 76%" in text and "Resets — unknown" in text
        # The selector's current label and its "all" option are relabelled.
        assert app.selector._options[0] == ("All accounts", "all")
        app.selector.value = "all"
        await pilot.pause()
        assert app.selected_account is None
        await pilot.press("q")


async def test_footer_bindings_relabel_and_q_stays_nonpriority():
    class Entry(Screen):
        def compose(self) -> ComposeResult:
            yield Input(id="entry")

    app = UsageApp(mode="demo")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()

        def described():
            return {
                key: active.binding.description
                for key, active in app.screen.active_bindings.items()
            }

        assert described()["r"] == "刷新"
        app.language = "en"
        await pilot.pause()
        assert {key: described()[key] for key in ("q", "r", "a", "escape", "question_mark")} == {
            "q": "Quit",
            "r": "Refresh",
            "a": "Accounts",
            "escape": "Clear selection",
            "question_mark": "Help",
        }
        quit_bindings = app._bindings.key_to_bindings
        assert [b.priority for b in quit_bindings["q"]] == [False]
        assert [b.priority for b in quit_bindings["ctrl+c"]] == [True]
        # The class-level merged map shared by later instances is never mutated.
        merged = UsageApp._merged_bindings.key_to_bindings
        assert merged["q"][0].description == "退出" and merged["r"][0].description == "刷新"
        await app.push_screen(Entry())
        await pilot.pause()
        await pilot.press(*"quota")
        await pilot.pause()
        assert app.is_running
        assert app.screen.query_one("#entry", Input).value == "quota"
        app.pop_screen()
        await pilot.pause()
        await pilot.press("q")


async def test_open_information_screens_relocalize():
    app = UsageApp(mode="demo")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("down", "enter")
        assert isinstance(app.screen, InformationScreen)
        details = app.screen
        assert details.heading == "用量详情 / Details" and "来源 / provenance" in details.content
        app.language = "en"
        await pilot.pause()
        assert details.heading == "Details"
        assert "Provenance:" in details.content and "来源" not in details.content
        assert str(details._footer.content) == TUI_EN.info_footer
        assert app.screen.active_bindings["escape"].binding.description == "Back"
        await pilot.press("escape", "?")
        assert isinstance(app.screen, InformationScreen)
        assert app.screen.heading == "Help" and app.screen.content == TUI_EN.help_body
        app.language = "zh"
        await pilot.pause()
        assert app.screen.heading == "帮助 / Help" and app.screen.content == TUI_ZH.help_body
        await pilot.press("escape", "q")


async def test_refresh_notice_follows_language():
    app = UsageApp(mode="demo")
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await pilot.press("r")
        await pilot.pause()
        assert TUI_ZH.refresh_pending in str(app.status_line.content)
        app.language = "en"
        await pilot.pause()
        assert TUI_EN.refresh_pending in str(app.status_line.content)
        await pilot.press("q")


# --- English layout -------------------------------------------------------------


@pytest.mark.parametrize("scenario", ["healthy", "errors"])
@pytest.mark.parametrize("width", [60, 80, 100, 140])
async def test_english_rows_fit_and_keep_numbers_whole(scenario, width):
    app = UsageApp(mode="demo", scenario=scenario)
    async with app.run_test(size=(width, 40)) as pilot:
        await pilot.pause()
        app.now = lambda: DEMO_NOW
        app.language = "en"
        await pilot.pause()
        app._rebuild()
        tier, layout_width, _ = app._layout()
        for text in prompts(app):
            assert all(cell_len(line) <= layout_width for line in text.split("\n")), text
        for account, metric_id in app.rows:
            metric = app._metric(account, metric_id)
            text = " ".join(
                str(
                    app.listing.get_option_at_index(app.option_index((account, metric_id))).prompt
                ).split()
            )
            if metric is None or metric.state != MetricState.READY:
                continue
            if metric.balance is not None:
                assert metric.balance.format() in text
            if metric.quota is not None and metric.quota.used_percent is not None:
                assert f"Used {metric.quota.used_percent}%" in text
                if tier == "narrow":
                    # The used cell is lifted onto the label line.
                    first = str(
                        app.listing.get_option_at_index(
                            app.option_index((account, metric_id))
                        ).prompt
                    ).split("\n")[0]
                    assert first.rstrip().endswith(f"Used {metric.quota.used_percent}%")
        if tier != "narrow":
            clocks = {
                column(line, "Fetched")
                for account in app.accounts
                for line in str(
                    app.listing.get_option_at_index(
                        app.option_index(next(r for r in app.rows if r[0] == account)) - 1
                    ).prompt
                ).split("\n")
                if "Fetched" in line
            }
            assert len(clocks) == 1
        await pilot.press("q")


async def test_english_console_mismatch_amount_is_whole_in_details():
    app = UsageApp(mode="demo")
    async with app.run_test(size=(80, 40)) as pilot:
        await pilot.pause()
        total = next(row for row in app.rows if row[1] == MetricId.CLAUDE_TOTAL_BALANCE)
        snapshot = app.snapshots[total[0].id]
        metrics = tuple(
            replace(
                metric,
                detail=msg("console.total_mismatch", difference=Money(-1, "USD", 2)),
            )
            if metric.id == MetricId.CLAUDE_TOTAL_BALANCE
            else metric
            for metric in snapshot.metrics
        )
        app.publish_snapshot(
            replace(
                snapshot,
                metrics=metrics,
                fetch_state=FetchState.OK,
                diagnostic=Diagnostic("balance_mismatch"),
            )
        )
        app.language = "en"
        await pilot.pause()
        first = next(row for row in app.rows if row[0] == total[0])
        header = str(app.listing.get_option_at_index(app.option_index(first) - 1).prompt)
        assert "Balance items don't match the total" in " ".join(header.split())
        row = str(app.listing.get_option_at_index(app.option_index(total)).prompt)
        assert "55.00 USD" in row
        assert "Total − items = -0.01 USD" in app.details(*total)
        assert "总额 − 明细合计 = -0.01 USD" in app.details(*total, "zh")
        await pilot.press("q")


async def test_narrow_english_header_moves_the_attempt_clock_instead_of_cutting_it():
    app = UsageApp(mode="demo")
    async with app.run_test(size=(40, 12)) as pilot:
        await pilot.pause()
        app.now = lambda: DEMO_NOW
        app._rebuild()
        await pilot.pause()

        def headers() -> list[str]:
            return [prompt for prompt in prompts(app) if prompt.startswith("▌")]

        # zh fits on one line, as before.
        assert all("成功 12:00 (刚刚) · 尝试 12:00" in header for header in headers())
        app.language = "en"
        await pilot.pause()
        english = headers()
        assert english
        for header in english:
            lines = [line.strip() for line in header.split("\n")]
            assert lines[2] == "Fetched 12:00 (just now)" and lines[3] == "Tried 12:00"
        # The split is chosen by the narrowest age form, so ticks never reflow it.
        app.now = lambda: DEMO_NOW + timedelta(hours=9, minutes=59)
        app._rebuild()
        await pilot.pause()
        assert [header.count("\n") for header in headers()] == [
            header.count("\n") for header in english
        ]
        for header in headers():
            lines = [line.strip() for line in header.split("\n")]
            assert lines[2] == "Fetched 12:00 (9h 59m ago)" and lines[3] == "Tried 12:00"
        await pilot.press("q")
