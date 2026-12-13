"""Live or read-only account list, reorder and transaction notifications."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import ClassVar

from textual import on
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal
from textual.screen import Screen
from textual.widgets import Button, Label, Static
from textual.widgets.option_list import Option

from cli_usage_api.account_input import detach_credential
from cli_usage_api.accounts import (
    AccountFlowError,
    AccountService,
    storage_class,
)
from cli_usage_api.credentials import CredentialResolutionError, CredentialResolver
from cli_usage_api.domain import (
    Account,
    DomainError,
    ProviderId,
    sanitize_text,
)
from cli_usage_api.i18n.account_text import (
    GUIDANCE,
    PROVIDERS,
    STORAGE_LABELS,
)
from cli_usage_api.provider_contract import (
    OrganizationDiscovery,
    discovery_for,
)
from cli_usage_api.reorder import ReorderableOptionList
from cli_usage_api.storage import (
    AccountStore,
    ConfigError,
    CredentialStore,
)
from cli_usage_api.tui.widgets import ConfirmDialog, on_confirm


class AccountManagerScreen(Screen[None]):
    """Inject stores/resolver/discovery; readonly mode performs no service calls.

    Discovery is ``{ProviderId: async callable}`` (see ``discovery_for``); a bare
    callable is the Console discovery only.

    Every mutation holds the host's ``account_lock`` (or a screen-local lock for a
    host without one) across the service call and the ``on_changed`` notification,
    so publication order matches commit order with other writers such as the API.
    ``on_changed(updated, invalidate=...)`` receives the committed tuple and the
    account IDs whose credential generation must be replaced; a one-argument
    callback is also accepted.
    """

    BINDINGS: ClassVar[list[BindingType]] = [
        ("escape", "back", "Back"),
        ("a", "add", "Add"),
        ("e", "edit", "Edit"),
        ("space", "toggle", "Enable/disable"),
        ("d", "remove", "Remove"),
        ("k", "delete_key", "Delete key"),
        ("r", "reconnect", "Reconnect"),
        # Ctrl+↑/↓ are aliases; the footer shows the first key only.
        ("shift+up,ctrl+up", "move(-1)", "Move up"),
        ("shift+down,ctrl+down", "move(1)", "Move down"),
    ]
    DEFAULT_CSS = """
    AccountManagerScreen { padding: 1; }
    AccountManagerScreen #accounts { height: 1fr; min-height: 2; }
    AccountManagerScreen #account-status { height: auto; max-height: 5; }
    AccountManagerScreen Horizontal { height: auto; }
    """
    HINT = (
        "a Add · e Edit · Space enable/disable · d Remove · k Delete key · r Reconnect · "
        "Shift+↑/↓ or drag Move · Esc Back"
    )
    MOVE_CONFLICT = "Accounts changed elsewhere; reloaded. Move again."
    CONFLICT = "Accounts changed elsewhere; reloaded. Try again."

    def __init__(
        self,
        account_store: AccountStore | None = None,
        credential_store: CredentialStore | None = None,
        resolver: CredentialResolver | None = None,
        console_discovery: OrganizationDiscovery
        | Mapping[ProviderId, OrganizationDiscovery]
        | None = None,
        *,
        on_changed: Callable | None = None,
        on_reconnect: Callable | None = None,
        readonly: bool = False,
        accounts: tuple[Account, ...] = (),
    ) -> None:
        super().__init__()
        self.account_store = account_store
        self.credential_store = credential_store
        self.resolver = resolver
        self.console_discovery = console_discovery
        self.service = None
        if not readonly:
            if account_store is None or credential_store is None or resolver is None:
                raise ValueError("Live account management requires injected stores and resolver.")
            self.service = AccountService(account_store, credential_store)
        self.publishing = False
        self.readonly = readonly
        self.accounts = tuple(accounts)
        self.on_changed = on_changed
        self.on_reconnect = on_reconnect
        self._local_lock = asyncio.Lock()

    @property
    def writer(self) -> AccountService:
        if self.readonly or self.service is None:
            raise AccountFlowError("Accounts are read only.")
        return self.service

    @property
    def login_resolver(self) -> CredentialResolver:
        if self.readonly or self.resolver is None:
            raise AccountFlowError("Accounts are read only.")
        return self.resolver

    def discovery_for(self, provider: ProviderId) -> OrganizationDiscovery | None:
        """The explicit discovery operation for ``provider``, if this host supplies one.

        ``console_discovery`` is either a mapping keyed by provider (Claude Platform
        and Claude subscription) or, for older hosts, the Console callable alone.
        """
        return discovery_for(self.console_discovery, provider)

    def compose(self) -> ComposeResult:
        yield Label("DEMO — Accounts (read only)" if self.readonly else "Accounts")
        listing = ReorderableOptionList(id="accounts")
        listing.readonly = self.readonly
        yield listing
        yield Static("", id="account-status", markup=False)
        with Horizontal():
            yield Button("Add", id="add", disabled=self.readonly)
            yield Button("Edit", id="edit", disabled=self.readonly)
            yield Button("Back", id="back")
        yield Static(self.HINT, id="account-hint", markup=False)

    async def on_mount(self) -> None:
        await self.reload()
        self.query_one("#accounts", ReorderableOptionList).focus()

    def account_lock(self):
        """The host's account lock, else this screen's own (a standalone manager)."""
        lock = getattr(self.app, "account_lock", None)
        return lock if lock is not None else self._local_lock

    async def reload(self, accounts: Sequence[Account] | None = None) -> None:
        """Render ``accounts`` without disk I/O, or load the store when omitted."""
        listing = self.query_one("#accounts", ReorderableOptionList)
        listing.cancel_drag("reloaded")
        if accounts is not None:
            self.accounts = tuple(accounts)
        elif not self.readonly:
            try:
                self.accounts = self.writer.accounts.load()
            except ConfigError:
                self.status(
                    "Cannot load accounts. Check private config permissions/schema. Legacy ChatGPT "
                    "profiles require usage accounts migrate-chatgpt-to-codex in a terminal; "
                    "migration disables and detaches them, retaining old secrets. No data was overwritten."
                )
                return
        previous = listing.highlighted
        selected = self._option_id(previous)
        listing.clear_options()
        for account in self.accounts:
            text = (
                f"{sanitize_text(account.label, max_length=80)} — {PROVIDERS[account.provider]} — "
                f"{'enabled' if account.enabled else 'disabled'} — "
                f"{STORAGE_LABELS[storage_class(account)]}"
            )
            listing.add_option(Option(text, id=account.id))
        if self.accounts:
            # Selection follows the account, not the row it used to occupy.
            if not self._highlight(selected):
                listing.highlighted = min(previous or 0, len(self.accounts) - 1)
        else:
            self.status(
                "No accounts. Press a to add." if not self.readonly else "DEMO — no accounts."
            )

    def _option_id(self, index: int | None) -> str | None:
        listing = self.query_one("#accounts", ReorderableOptionList)
        if index is None or not 0 <= index < listing.option_count:
            return None
        return listing.get_option_at_index(index).id

    def _highlight(self, account_id: str | None) -> bool:
        index = next(
            (number for number, item in enumerate(self.accounts) if item.id == account_id), None
        )
        if index is None:
            return False
        self.query_one("#accounts", ReorderableOptionList).highlighted = index
        return True

    def _dragging(self) -> bool:
        """Mid-drag the highlight is the hover target, not the grabbed account."""
        if self.query_one("#accounts", ReorderableOptionList).dragging:
            self.status("Finish the move first: release to drop or Esc to cancel.")
            return True
        return False

    def selected(self) -> Account | None:
        account_id = self._option_id(self.query_one("#accounts", ReorderableOptionList).highlighted)
        return next((item for item in self.accounts if item.id == account_id), None)

    def status(self, message: str) -> None:
        self.query_one("#account-status", Static).update(message)

    async def changed(
        self, updated: tuple[Account, ...], invalidate: frozenset[str] | None = None
    ) -> None:
        """Render the committed tuple, then notify the host (caller holds the lock)."""
        self.accounts = tuple(updated)
        await self.reload(self.accounts)
        await self._notify(self.accounts, invalidate)

    async def _notify(
        self, updated: tuple[Account, ...], invalidate: frozenset[str] | None
    ) -> None:
        if not self.on_changed:
            return
        # The host reloads other open managers. This screen already has the tuple.
        self.publishing = True
        try:
            if _accepts_invalidate(self.on_changed):
                result = self.on_changed(updated, invalidate=invalidate)
            else:
                result = self.on_changed(updated)
            if inspect.isawaitable(result):
                await result
        except Exception:  # noqa: BLE001 - Redact arbitrary injected host callback errors.
            self.status("Account saved; host refresh failed. Reopen the manager to refresh.")
        finally:
            self.publishing = False

    async def resync(self, message: str | None = None) -> None:
        """Reload after a conflict and publish the stored set if the host lags (lock held)."""
        before = tuple(getattr(self.app, "accounts", self.accounts))
        await self.reload()
        if message:
            self.status(message)
        if not self.readonly and self.accounts != before:
            await self._notify(self.accounts, frozenset())

    def _open_form(self, account: Account | None = None) -> None:
        from cli_usage_api.tui.account_form import AccountForm

        self.app.push_screen(AccountForm(self, account))

    def action_add(self) -> None:
        if not self.readonly and not self._dragging():
            self._open_form()

    def action_edit(self) -> None:
        if not self.readonly and not self._dragging() and (account := self.selected()):
            self._open_form(account)

    async def action_toggle(self, attribute_name: str | None = None) -> None:
        # Keep Textual's toggle(attribute) action alongside our no-argument shortcut.
        if attribute_name is not None:
            await super().action_toggle(attribute_name)
            return
        if not self.readonly and not self._dragging() and (account := self.selected()):
            await self._change(
                lambda: self.writer.save(
                    replace(account, enabled=not account.enabled), original=account
                ),
                frozenset(),
            )

    async def _change(
        self,
        change: Callable[[], tuple[Account, ...]],
        invalidate: frozenset[str],
        *,
        conflict: str = CONFLICT,
    ) -> None:
        async with self.account_lock():
            await self._apply(change, invalidate, conflict=conflict)

    async def _apply(
        self,
        change: Callable[[], tuple[Account, ...]],
        invalidate: frozenset[str],
        *,
        conflict: str = CONFLICT,
    ) -> None:
        try:
            updated = change()
        except DomainError:
            # An invalid draft is rejected before any write; never crash the app.
            self.status("Account change rejected: invalid account values.")
        except AccountFlowError as error:
            if error.updated is not None:
                await self.changed(error.updated, invalidate)
                self.status(str(error))
            elif error.code == "conflict":
                # Nothing was written: show the stored order and catch the host up.
                await self.resync(conflict)
            else:
                self.status(str(error))
        else:
            await self.changed(updated, invalidate)

    async def action_move(self, delta: int) -> None:
        if not self.readonly and not self._dragging() and (account := self.selected()):
            index = self.accounts.index(account)
            if 0 <= index + delta < len(self.accounts):
                await self._move(account.id, index + delta)

    async def _move(self, account_id: str, target: int) -> None:
        async with self.account_lock():
            # Built under the lock, so another writer's commit is already rendered.
            ids = [item.id for item in self.accounts]
            if account_id not in ids:
                self.status("List changed; drag again.")
                return
            target = max(0, min(target, len(ids) - 1))
            if ids.index(account_id) == target:
                return
            ids.remove(account_id)
            ids.insert(target, account_id)
            await self._apply(
                lambda: self.writer.reorder(ids), frozenset(), conflict=self.MOVE_CONFLICT
            )
            order = [item.id for item in self.accounts]
            if account_id in order and order.index(account_id) == target:
                account = self.accounts[target]
                label = sanitize_text(account.label, max_length=80)
                self.status(f"Moved “{label}” to position {target + 1}/{len(order)}.")
        self._highlight(account_id)

    async def on_reorderable_option_list_moved(self, event) -> None:
        event.stop()
        if not self.readonly:
            await self._move(event.account_id, event.target_index)

    def on_reorderable_option_list_drag_ended(self, event) -> None:
        event.stop()
        messages = {
            "cancelled": "Move cancelled.",
            "unchanged": "Order unchanged.",
            "reloaded": "Move cancelled: accounts changed. Drag again.",
            # A Moved message follows and reports the saved position.
            "moved": "",
        }
        self.status(messages.get(event.reason, ""))

    def on_reorderable_option_list_drag_status(self, event) -> None:
        event.stop()
        account = next((item for item in self.accounts if item.id == event.account_id), None)
        if account is None:
            return
        label = sanitize_text(account.label, max_length=80)
        self.status(f"Moving “{label}” → position {event.target + 1}/{event.total} (Esc cancels)")

    def action_remove(self) -> None:
        if not self.readonly and not self._dragging() and (account := self.selected()):
            self.app.push_screen(
                ConfirmDialog(
                    "Remove account and this tool's secret? External files are never deleted. "
                    "This does not revoke any remote login session."
                ),
                on_confirm(
                    lambda: self._change(
                        lambda: self.writer.remove(account), frozenset({account.id})
                    )
                ),
            )

    def action_delete_key(self) -> None:
        if (
            not self.readonly
            and not self._dragging()
            and (account := self.selected())
            and account.credential_ref
        ):

            def detach() -> tuple[Account, ...]:
                return self.writer.save(detach_credential(account), original=account)

            self.app.push_screen(
                ConfirmDialog(
                    "Delete this tool's secret / detach external reference? External files are never deleted."
                ),
                on_confirm(lambda: self._change(detach, frozenset({account.id}))),
            )

    async def action_reconnect(self) -> None:
        if self.readonly or self._dragging() or not (account := self.selected()):
            return
        self.status(GUIDANCE[account.provider])
        try:
            self.login_resolver.resolve(account)
        except CredentialResolutionError:
            # The guidance covers missing profile scope without echoing file/backend errors.
            return
        if self.on_reconnect:
            try:
                result = self.on_reconnect(account.id)
                if inspect.isawaitable(result):
                    await result
            except Exception:  # noqa: BLE001 - Redact arbitrary injected host callback errors.
                self.status("Reconnect failed. " + GUIDANCE[account.provider])

    def action_back(self) -> None:
        self.query_one("#accounts", ReorderableOptionList).cancel_drag()
        self.dismiss(None)

    @on(Button.Pressed)
    def buttons(self, event: Button.Pressed) -> None:
        actions = {"add": self.action_add, "edit": self.action_edit, "back": self.action_back}
        if event.button.id in actions:
            actions[event.button.id]()


def _accepts_invalidate(callback: Callable) -> bool:
    """Whether a host callback takes ``invalidate``; older hosts take the tuple only."""
    try:
        parameters = inspect.signature(callback).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(
        parameter.kind == parameter.VAR_KEYWORD
        or (parameter.name == "invalidate" and parameter.kind != parameter.POSITIONAL_ONLY)
        for parameter in parameters
    )
