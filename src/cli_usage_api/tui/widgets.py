"""Textual-specific scrolling, key binding localization and information screens."""

from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable
from typing import ClassVar

from textual import on
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.geometry import Region
from textual.message import Message
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, Label, OptionList, Static

from cli_usage_api.i18n import Lang
from cli_usage_api.i18n.tui import TUI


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

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "back", TUI["zh"].bind_back),
        ("?", "back", TUI["zh"].bind_back),
    ]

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


def on_confirm(
    action: Callable[[], Awaitable[None]],
) -> Callable[[bool | None], Awaitable[None]]:
    """Textual may dismiss a modal without a result. Only explicit confirmation acts."""

    async def confirmed(yes: bool | None) -> None:
        if yes:
            await action()

    return confirmed


class ConfirmDialog(ModalScreen[bool]):
    BINDINGS: ClassVar[list[BindingType]] = [("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    ConfirmDialog { align: center middle; }
    ConfirmDialog > VerticalScroll { width: 64; max-height: 90%; border: round $accent; padding: 1; }
    ConfirmDialog Horizontal { height: auto; }
    """

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            yield Static(self.message, markup=False)
            with Horizontal():
                yield Button("Cancel", id="cancel")
                yield Button("Confirm", id="confirm", variant="warning")

    @on(Button.Pressed)
    def pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "confirm")

    def action_cancel(self) -> None:
        self.dismiss(False)
