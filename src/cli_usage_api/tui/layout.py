"""One width calculation, language, palette and instant per dashboard refresh."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from cli_usage_api.i18n import Lang
from cli_usage_api.i18n.tui import TUI, TuiText
from cli_usage_api.tui.dashboard import Card
from cli_usage_api.tui.formatting import known_label


class Viewport(NamedTuple):
    tier: str
    width: int
    compact: bool


class Columns(NamedTuple):
    label: int
    bar: int
    used: int
    remaining: int

    def starts(self) -> tuple[int, int, int]:
        """Offsets of the bar, used value and remaining value on an unstacked row."""
        bar_at = self.label + 1
        used_at = bar_at + self.bar + 2
        return bar_at, used_at, used_at + self.used + 1


def measure(cards: Sequence[Card], viewport: Viewport, lang: Lang) -> Columns:
    """Shrink labels only when a minimal bar and a short reset cannot fit."""
    tier, width, _ = viewport
    longest = max(
        (
            cell_len(known_label(key, lang) or "")
            for card in cards
            if card.account.enabled
            for key in card.ids
        ),
        default=0,
    )
    label_cap = min(30, max(26, longest + 2))
    used, remaining = 12, 11
    values_width = 1 + used + 1 + remaining + 1
    label = min(label_cap, max(20, width - 1 - (6 + 1) - values_width - 10))
    spare = width - label - 2 - values_width
    if tier == "wide":
        bar = 24
    elif tier == "narrow":
        bar = 8
    else:
        # Keep an absolute reset where possible, then spend spare width on the bar.
        bar = max(6, min(24, max(spare - 22, min(8, spare - 10))))
    return Columns(label, bar, used, remaining)


@dataclass(frozen=True, slots=True)
class Layout:
    viewport: Viewport
    columns: Columns
    lang: Lang
    now: datetime
    console: Console
    color: Callable[[str], str]

    @property
    def text(self) -> TuiText:
        return TUI[self.lang]

    def wrapped(self, text: str, indent: str, style: str) -> Text:
        result = Text()
        width = max(10, self.viewport.width - cell_len(indent))
        for line in Text(text).wrap(self.console, width):
            result.append("\n" + indent, style="dim")
            result.append(line.plain, style=style)
        return result
