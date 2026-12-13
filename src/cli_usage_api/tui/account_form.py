"""Staged input, explicit discovery and confirmation for one account."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from typing import ClassVar
from uuid import uuid4

from textual import on
from textual.app import ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, Select, Static

from cli_usage_api.account_input import (
    NO_ORGANIZATION,
    AccountFlowError,
    validate_secret,
)
from cli_usage_api.core.identity import MAX_SECRET_LENGTH
from cli_usage_api.core.policy import (
    MAX_ACCOUNT_LABEL,
    MAX_REFERENCE_LENGTH,
    allowed_kinds,
    supports_prepaid_credits,
)
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    ProviderId,
    sanitize_text,
)
from cli_usage_api.i18n.account_text import (
    CONSOLE_SESSION_WARNING,
    CREDITS_ORGANIZATION_HELP,
    GUIDANCE,
    KINDS,
    OPENAI_SESSION_WARNING,
    PROVIDERS,
)
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.provider_contract import OrganizationChoice
from cli_usage_api.tui.account_draft import AccountDraft
from cli_usage_api.tui.account_manager import AccountManagerScreen
from cli_usage_api.tui.widgets import ConfirmDialog, on_confirm


class AccountForm(ModalScreen[bool]):
    """A credential-free initial form; discovery uses a short-lived session ref."""

    DISCOVERY_SECONDS = 30.0

    BINDINGS: ClassVar[list[BindingType]] = [("escape", "cancel", "Cancel")]
    DEFAULT_CSS = """
    AccountForm { align: center middle; }
    AccountForm > VerticalScroll { width: 76; max-width: 100%; max-height: 96%; border: round $accent; padding: 1; }
    AccountForm Horizontal { height: auto; }
    AccountForm Select { margin-bottom: 1; }
    AccountForm #form-status { height: auto; min-height: 2; }
    """

    def __init__(self, manager: AccountManagerScreen, account: Account | None = None) -> None:
        super().__init__()
        self.manager = manager
        self.original = account
        self.account_id = account.id if account else str(uuid4())
        self.organizations: set[str] = set()
        # Claude subscription prepaid-credits organizations from the latest discovery.
        self.credit_organizations: set[str] = set()
        self._busy = False
        # An explicit source submission invalidates the scheduler generation and
        # snapshot even when the saved value is equal (file contents can change).
        self.source_dirty = False
        self._initial: dict[str, object] = {}
        self._source_version = 0

    def compose(self) -> ComposeResult:
        account = self.original
        provider = account.provider if account else ProviderId.CLAUDE_SUBSCRIPTION
        kind = account.credential_kind if account and account.credential_kind else "none"
        reference = (
            account.credential_ref
            if account and account.credential_kind in FILE_KINDS
            else "default"
        )
        self._initial = {
            "kind": kind,
            "reference": reference,
            "secret": "",
            "scope": Select.NULL,
            "organization": Select.NULL,
            "credits-organization": Select.NULL,
            "openai-organization": (
                account.organization_id
                if account and account.provider == ProviderId.OPENAI_PLATFORM
                else ""
            ),
        }
        saved_credits = bool(
            account
            and account.provider == ProviderId.CLAUDE_SUBSCRIPTION
            and account.organization_id
        )
        with VerticalScroll():
            yield Label("Edit account" if account else "Add account")
            yield Input(
                account.label if account else "",
                placeholder="Account label",
                max_length=MAX_ACCOUNT_LABEL,
                id="label",
            )
            yield Select(
                [(label, value) for value, label in PROVIDERS.items()],
                value=provider,
                allow_blank=False,
                id="provider",
                disabled=account is not None,
            )
            yield Static(GUIDANCE[provider], id="guidance", markup=False)
            yield Input(
                str(self._initial["openai-organization"]),
                placeholder="OpenAI organization ID (org-...)",
                max_length=80,
                id="openai-organization",
            )
            yield Select(self._kinds(provider), value=kind, allow_blank=False, id="kind")
            yield Input(
                reference,
                placeholder="External file: default or absolute path",
                max_length=MAX_REFERENCE_LENGTH,
                id="reference",
            )
            yield Static(CONSOLE_SESSION_WARNING, id="session-warning", markup=False)
            yield Static(OPENAI_SESSION_WARNING, id="openai-session-warning", markup=False)
            yield Input(
                "",
                password=True,
                max_length=MAX_SECRET_LENGTH,
                placeholder="New secret only; blank keeps existing",
                id="secret",
            )
            yield Select(
                [
                    ("Session only — lost on exit", False),
                    ("Encrypted OS store — must be available/unlocked", True),
                ],
                value=False,
                allow_blank=False,
                id="persist",
            )
            yield Static(
                "Session-only secrets disappear on exit. Process-memory zeroization is not promised.",
                markup=False,
            )
            yield Static(CREDITS_ORGANIZATION_HELP, id="credits-help", markup=False)
            yield Button("Discover organizations / Grok scopes (explicit check)", id="discover")
            yield Select([], prompt="Select discovered organization", id="organization")
            yield Select(
                self._credit_options(()),
                prompt=(
                    "Keep saved prepaid-credits organization"
                    if saved_credits
                    else "No prepaid-credits organization"
                ),
                id="credits-organization",
            )
            yield Select([], prompt="Select discovered Grok scope", id="scope")
            yield Static("No secret is ever prefilled or revealed.", id="form-status", markup=False)
            with Horizontal():
                yield Button("Cancel", id="cancel")
                yield Button("Save", id="save", variant="primary")

    @staticmethod
    def _kinds(provider: ProviderId) -> list[tuple[str, str]]:
        return [
            ("No credential / local profile", "none"),
            *((KINDS[kind], kind) for kind in allowed_kinds(provider)),
        ]

    @staticmethod
    def _credit_options(choices: Sequence[OrganizationChoice]) -> list[tuple[str, str]]:
        return [
            ("No organization — skip the prepaid credits read", NO_ORGANIZATION),
            *((sanitize_text(choice.label, max_length=120), choice.id) for choice in choices),
        ]

    def on_mount(self) -> None:
        self._visibility()
        self.query_one("#label", Input).focus()

    @on(Select.Changed, "#provider")
    def provider_changed(self, event: Select.Changed) -> None:
        if event.value is Select.NULL:
            return
        provider = ProviderId(event.value)
        if self.original and provider == self.original.provider:
            return
        # No pending value, persistence choice or path belongs to a different provider.
        self._reset_secret_input()
        self.query_one("#reference", Input).value = "default"
        self.query_one("#openai-organization", Input).value = ""
        self.query_one("#kind", Select).set_options(self._kinds(provider))
        self.query_one("#kind", Select).value = {
            ProviderId.CODEX_SUBSCRIPTION: CredentialKind.CODEX_AUTH_FILE,
            ProviderId.OPENAI_PLATFORM: CredentialKind.OPENAI_PLATFORM_SESSION,
        }.get(provider, "none")
        self.query_one("#guidance", Static).update(GUIDANCE[provider])
        self._invalidate_discovery()
        self._visibility()

    @on(Select.Changed, "#kind")
    def kind_changed(self, event: Select.Changed) -> None:
        self._reset_secret_input()
        self._mark_source(event)
        self._visibility()
        self._invalidate_discovery()

    @on(Input.Changed, "#secret")
    @on(Input.Changed, "#reference")
    def source_changed(self, event: Input.Changed) -> None:
        self._mark_source(event)
        self._invalidate_discovery()

    @on(Select.Changed, "#scope")
    @on(Select.Changed, "#organization")
    @on(Select.Changed, "#credits-organization")
    @on(Input.Changed, "#openai-organization")
    def selection_changed(self, event: Select.Changed | Input.Changed) -> None:
        # An organization belongs to the credential identity: a change invalidates
        # prior observations, but it does not replace the stored secret.
        self._mark_source(event)

    def _mark_source(self, event: Input.Changed | Select.Changed) -> None:
        # Mount-time and reset events carry the initial value; any user edit of a
        # source field passes through a different value, even if it ends equal.
        if event.value != self._initial.get(event.control.id or ""):
            self.source_dirty = True

    def _reset_secret_input(self) -> None:
        self._clear_secret()
        self.query_one("#persist", Select).value = False

    def _invalidate_discovery(self) -> None:
        self._source_version += 1
        self.organizations.clear()
        self.credit_organizations.clear()
        self.query_one("#organization", Select).set_options([])
        self.query_one("#credits-organization", Select).set_options(self._credit_options(()))
        self.query_one("#scope", Select).set_options([])

    def _visibility(self) -> None:
        kind = self.query_one("#kind", Select).value
        self.query_one("#reference").display = kind in FILE_KINDS
        self.query_one("#secret").display = kind != "none" and kind not in FILE_KINDS
        self.query_one("#persist").display = kind != "none" and kind not in FILE_KINDS
        self.query_one("#session-warning").display = kind == CredentialKind.CONSOLE_SESSION
        self.query_one("#openai-session-warning").display = (
            kind == CredentialKind.OPENAI_PLATFORM_SESSION
        )
        provider = self.query_one("#provider", Select).value
        self.query_one("#openai-organization").display = provider == ProviderId.OPENAI_PLATFORM
        self.query_one("#organization").display = provider == ProviderId.CLAUDE_PLATFORM
        credits = (
            isinstance(provider, str)
            and isinstance(kind, str)
            and kind != "none"
            and supports_prepaid_credits(ProviderId(provider), CredentialKind(kind))
        )
        self.query_one("#credits-organization").display = credits
        self.query_one("#credits-help").display = credits
        self.query_one("#scope").display = kind == CredentialKind.GROK_AUTH_FILE
        discover = self.query_one("#discover", Button)
        discover.display = (
            kind == CredentialKind.CONSOLE_SESSION
            or kind == CredentialKind.GROK_AUTH_FILE
            or credits
        )
        if credits:
            discover.label = "Discover organization for prepaid credits (read-only check)"
        elif kind == CredentialKind.GROK_AUTH_FILE:
            discover.label = "Discover Grok scopes (explicit check)"
        else:
            discover.label = "Discover organizations (explicit check)"

    def _selected(self, selector: str) -> str | None:
        selected = self.query_one(selector, Select).value
        return None if selected is Select.NULL else str(selected)

    def _fields(self) -> AccountDraft:
        provider = ProviderId(self.query_one("#provider", Select).value)
        raw_kind = self.query_one("#kind", Select).value
        kind = None if raw_kind == "none" else CredentialKind(raw_kind)
        organization = None
        if provider == ProviderId.OPENAI_PLATFORM:
            organization = self.query_one("#openai-organization", Input).value
        elif provider == ProviderId.CLAUDE_SUBSCRIPTION:
            organization = self._selected("#credits-organization")
        elif provider == ProviderId.CLAUDE_PLATFORM:
            organization = self._selected("#organization")
        return AccountDraft(
            original=self.original,
            account_id=self.account_id,
            provider=provider,
            label=self.query_one("#label", Input).value,
            kind=kind,
            reference=self.query_one("#reference", Input).value,
            scope=self._selected("#scope"),
            organization=organization,
            has_secret=kind is not None
            and kind not in FILE_KINDS
            and bool(self.query_one("#secret", Input).value),
        )

    def _draft(self) -> Account:
        return self._fields().account()

    def _secret(self, kind: CredentialKind | None) -> str | None:
        if kind is None or kind in FILE_KINDS:
            return None
        value = self.query_one("#secret", Input).value
        return validate_secret(kind, value) if value else None

    @on(Button.Pressed, "#discover")
    async def discover(self) -> None:
        if self._busy:
            return
        self._busy = True
        button = self.query_one("#discover", Button)
        button.disabled = True
        version = self._source_version
        try:
            draft = self._draft()
            kind = draft.credential_kind
            credits = supports_prepaid_credits(draft.provider, kind)
            if kind in (CredentialKind.GROK_AUTH_FILE, CredentialKind.CONSOLE_SESSION):
                self.source_dirty = True
            if kind == CredentialKind.GROK_AUTH_FILE:
                scopes = self.manager.login_resolver.grok_scopes(draft)
                self.query_one("#scope", Select).set_options(
                    [(f"Grok scope {index + 1}", scope) for index, scope in enumerate(scopes)]
                )
                self._status("Select the intended Grok scope explicitly.")
            elif credits or kind == CredentialKind.CONSOLE_SESSION:
                choices = await self._discover_organizations(draft, credits=credits)
                if version != self._source_version:
                    self._status("The login changed. Discover again for the current login.")
                    return
                self._show_organizations(choices, credits=credits)
        except AccountFlowError as error:
            self._status(str(error))
        except Exception:  # noqa: BLE001 - Redact injected discovery errors and response bodies.
            self._status(
                "Discovery failed. Check credentials, file permissions and reconnect guidance."
            )
        finally:
            self._busy = False
            button.disabled = False

    async def _discover_organizations(
        self, draft: Account, *, credits: bool
    ) -> tuple[OrganizationChoice, ...]:
        """Resolve this login for one bounded discovery, then release any temporary ref."""
        discovery = self.manager.discovery_for(draft.provider)
        if discovery is None:
            raise AccountFlowError("Organization discovery is unavailable in this host.")
        if credits:
            # The subscription profile read is unscoped.
            draft = replace(draft, organization_id=None)
        temporary = None
        try:
            secret = self._secret(draft.credential_kind)
            if secret is not None:
                temporary = self.manager.writer.credentials.put(draft.id, secret, persist=False)
                draft = replace(draft, credential_ref=temporary)
            credential = self.manager.login_resolver.resolve(draft)
            async with asyncio.timeout(self.DISCOVERY_SECONDS):
                return tuple(await discovery(credential))
        finally:
            if temporary is not None:
                try:
                    self.manager.writer.credentials.delete(temporary)
                except Exception:  # noqa: BLE001 - Redact injected credential cleanup errors.
                    raise AccountFlowError(
                        "Temporary credential cleanup failed; close this session to discard it."
                    ) from None

    def _show_organizations(self, choices: Sequence[OrganizationChoice], *, credits: bool) -> None:
        if not credits:
            self.organizations = {choice.id for choice in choices}
            self.query_one("#organization", Select).set_options(
                [(sanitize_text(choice.label, max_length=120), choice.id) for choice in choices]
            )
            self._status("Select an organization explicitly; no automatic selection is saved.")
            return
        self.credit_organizations = {choice.id for choice in choices}
        self.query_one("#credits-organization", Select).set_options(self._credit_options(choices))
        if not choices:
            self._status(
                "The profile reported no organization; prepaid credits cannot be read for this "
                "login. Choose no organization."
            )
        else:
            self._status(
                "Select the organization explicitly to read its prepaid credits on each refresh "
                "(one extra read-only request), or choose no organization. Nothing was selected."
            )

    def _status(self, text: str) -> None:
        self.query_one("#form-status", Static).update(text)

    @on(Button.Pressed, "#save")
    async def save(self) -> None:
        if self._busy:
            return
        try:
            fields = self._fields()
            draft = fields.account()
            changed_source = fields.validate_selection(
                draft,
                organizations=self.organizations,
                credit_organizations=self.credit_organizations,
            )
            secret = self._secret(draft.credential_kind)
            self._clear_secret()
            if changed_source:
                self.app.push_screen(
                    ConfirmDialog(
                        "Replace/remove the existing credential reference? Its old value will never be shown. "
                        "Only this tool's old secret is deleted; external login files are never deleted."
                    ),
                    on_confirm(lambda: self._commit(draft, secret)),
                )
            else:
                await self._commit(draft, secret)
        except AccountFlowError as error:
            self._clear_secret()
            self._status(str(error))
        except (ValueError, TypeError):
            self._clear_secret()
            self._status("Invalid account settings. Check label, source and selection.")

    async def _commit(self, draft: Account, secret: str | None) -> None:
        self._busy = True
        persist = self.query_one("#persist", Select).value is True
        self._clear_secret()
        # A rename/interval edit keeps observations; a source submission or create does not.
        invalidate = (
            frozenset({draft.id}) if self.original is None or self.source_dirty else frozenset()
        )
        try:
            async with self.manager.account_lock():
                try:
                    updated = self.manager.writer.save(
                        draft, original=self.original, secret=secret, persist=persist
                    )
                except AccountFlowError as error:
                    if error.updated is None:
                        if error.code == "conflict":
                            await self.manager.resync()
                        raise
                    await self.manager.changed(error.updated, invalidate)
                    self.manager.status(str(error))
                else:
                    await self.manager.changed(updated, invalidate)
        except AccountFlowError as error:
            self._status(str(error))
        else:
            self.dismiss(True)
        finally:
            self._busy = False

    def _clear_secret(self) -> None:
        for field in self.query(Input):
            if field.id == "secret":
                field.value = ""

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        if not self._busy:
            self._clear_secret()
            self.dismiss(False)

    def on_unmount(self) -> None:
        self._clear_secret()
