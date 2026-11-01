"""zh byte-identity safety net for the TUI: demo output captured before i18n.

Regenerate only for an approved zh text change: ``UPDATE_GOLDEN=1 uv run pytest
tests/test_tui_zh_golden.py``. Without the variable the test compares.
"""

import os
import time
from pathlib import Path

import pytest

from cli_usage_api.app import UsageApp
from cli_usage_api.demo import DEMO_NOW

GOLDEN = Path(__file__).parent / "golden" / "tui"
WIDTHS = (60, 80, 100, 140)
SCENARIOS = ("healthy", "errors")


@pytest.fixture(autouse=True)
def utc_timezone(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


async def capture(scenario: str, width: int) -> str:
    app = UsageApp(mode="demo", scenario=scenario)
    async with app.run_test(size=(width, 40)) as pilot:
        await pilot.pause()
        # The demo clock ticks every second: pin presentation time.
        app.now = lambda: DEMO_NOW
        app._rebuild()
        await pilot.pause()
        app._rebuild()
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
        for index in range(app.listing.option_count):
            parts.append(f"-- option {index}")
            parts.append(str(app.listing.get_option_at_index(index).prompt))
        parts.append("== details")
        for account, metric_id in app.rows:
            parts.append(f"-- {account.id} {metric_id}")
            parts.append(app.details(account, metric_id))
    return "\n".join(parts) + "\n"


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("width", WIDTHS)
async def test_tui_zh_output_matches_golden(scenario, width):
    text = await capture(scenario, width)
    path = GOLDEN / f"{scenario}_{width}.txt"
    if os.environ.get("UPDATE_GOLDEN") == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert text == path.read_text(encoding="utf-8")
