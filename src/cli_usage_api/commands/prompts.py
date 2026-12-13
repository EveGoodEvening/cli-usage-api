"""TTY prompts for account drafts. Only the local command commits the result."""

from __future__ import annotations

import getpass
import warnings
from collections.abc import Callable
from dataclasses import replace
from typing import TypeVar

from cli_usage_api.account_input import (
    AccountFlowError,
    same_login,
    validate_reference,
    validate_secret,
)
from cli_usage_api.commands.arguments import Cancelled, CommandError, number_in_range
from cli_usage_api.core.identity import MAX_SECRET_LENGTH
from cli_usage_api.core.policy import (
    MAX_POLL_INTERVAL_SECONDS,
    MIN_POLL_INTERVAL_SECONDS,
    allowed_kinds,
    supports_prepaid_credits,
)
from cli_usage_api.credentials import CredentialResolver
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    ResolvedCredential,
    openai_organization_id,
    sanitize_text,
)
from cli_usage_api.i18n.account_text import (
    CONSOLE_SESSION_WARNING,
    CREDITS_ORGANIZATION_HELP,
    KINDS,
    OPENAI_SESSION_WARNING,
)
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.provider_contract import OrganizationChoice
from cli_usage_api.storage import CredentialStore

Discover = Callable[
    [ProviderId, ResolvedCredential, CredentialResolver], tuple[OrganizationChoice, ...]
]
T = TypeVar("T")
_HIGH_SENSITIVITY_WARNINGS = {
    CredentialKind.CONSOLE_SESSION: CONSOLE_SESSION_WARNING,
    CredentialKind.OPENAI_PLATFORM_SESSION: OPENAI_SESSION_WARNING,
}
_SECURE_STORE_REQUIRED = (
    "CLI secrets require encrypted OS-keyring persistence, which is unavailable; no secret "
    "was requested and no changes were made. Unlock the keyring, or use the TUI (usage, "
    "then Accounts) for explicit session-only mode."
)


def _ask(prompt: str, default: str | None = None) -> str:
    value = input(prompt + (f" [{default}]" if default is not None else "") + ": ")
    if "\x1b" in value:
        raise Cancelled
    return value.strip() or (default if default is not None else "")


def confirm(prompt: str) -> bool:
    value = _ask(prompt + " [y/N]").casefold()
    if value not in {"", "n", "no", "y", "yes"}:
        raise CommandError("Enter yes or no; no changes were made.")
    return value in {"y", "yes"}


def _choose(prompt: str, choices: list[tuple[str, T]]) -> T:
    if not choices:
        raise CommandError("No eligible organizations or scopes found; reconnect and retry.", 3)
    for index, (label, _) in enumerate(choices, 1):
        print(f"  {index}. {sanitize_text(label, max_length=120)}")
    index = number_in_range(
        _ask(prompt), 1, len(choices), "Select a listed number explicitly; no changes were made."
    )
    return choices[index - 1][1]


def openai_organization(current: str | None) -> str:
    """The user-entered, nonsecret OpenAI organization ID (no discovery is evidenced)."""
    value = _ask("OpenAI organization ID (org-..., from platform.openai.com settings)", current)
    try:
        return openai_organization_id(value)
    except DomainError:
        raise CommandError(
            "Enter the OpenAI organization ID: org- followed by 8-64 letters or digits. "
            "No changes were made."
        ) from None


def metadata(account: Account) -> Account:
    label = _ask("Label", account.label)
    interval = number_in_range(
        _ask("Poll interval seconds (30..3600)", str(account.poll_interval_seconds)),
        MIN_POLL_INTERVAL_SECONDS,
        MAX_POLL_INTERVAL_SECONDS,
        "Poll interval must be an integer from 30 to 3600.",
    )
    enabled = _ask("Enabled: yes/no", "yes" if account.enabled else "no").casefold()
    if enabled not in {"yes", "no"}:
        raise CommandError("Enabled must be yes or no.")
    return replace(account, label=label, poll_interval_seconds=interval, enabled=enabled == "yes")


class AccountPrompts:
    """Bind interactive checks to the same credential store used at save time."""

    def __init__(
        self, credentials: CredentialStore, require_tty: Callable[[], None], discover: Discover
    ) -> None:
        self.credentials = credentials
        self.require_tty = require_tty
        self.discover = discover

    def _secret(self, kind: CredentialKind) -> str:
        self.require_tty()
        if not self.credentials.secure_available():
            # Never collect a secret the CLI cannot persist; no session-only CLI fallback.
            raise CommandError(_SECURE_STORE_REQUIRED, 3)
        if kind in _HIGH_SENSITIVITY_WARNINGS:
            # The sensitivity warning always precedes the hidden input.
            print(_HIGH_SENSITIVITY_WARNINGS[kind])
        if kind == CredentialKind.API_KEY:
            print(
                "API key: local secure storage only; does not enable subscription or balance reads."
            )
        print(
            "Stored only in the encrypted OS keyring. No CLI session-only persistence is offered."
        )
        print("No saved value is shown. Escape then Enter or Ctrl-C cancels without changes.")
        with warnings.catch_warnings():
            # Never permit getpass's fallback to echoed input if /dev/tty is unavailable.
            warnings.simplefilter("error", getpass.GetPassWarning)
            try:
                value = getpass.getpass("New secret (hidden): ")
            except getpass.GetPassWarning:
                raise CommandError(
                    "Cannot disable terminal echo; no secret was accepted."
                ) from None
        if "\x1b" in value:
            raise Cancelled
        if not value or len(value) > MAX_SECRET_LENGTH:
            raise CommandError("Secret must be nonempty and at most 1 MiB; no changes were made.")
        try:
            return validate_secret(kind, value)
        except AccountFlowError as error:
            raise CommandError(str(error)) from None

    def _credits_organization(
        self,
        account: Account,
        credential: ResolvedCredential,
        resolver: CredentialResolver,
        *,
        unchanged: bool,
    ) -> str | None:
        """Optional Claude subscription prepaid-credits organization, chosen explicitly.

        Keeping the saved organization is offered only while the login is unchanged
        (same kind and reference, no newly entered secret), matching HTTP and the TUI.
        """
        print(CREDITS_ORGANIZATION_HELP)
        if not confirm(
            "Discover the organization for prepaid credits now (read-only profile check)?"
        ):
            if account.organization_id is not None:
                if unchanged:
                    if confirm("Keep the saved prepaid-credits organization?"):
                        return account.organization_id
                else:
                    print(
                        "The login changed: the saved prepaid-credits organization is not kept. "
                        "Discover and explicitly select it again to read prepaid credits."
                    )
            print("No prepaid-credits organization; only the usage request will be made.")
            return None
        choices = self.discover(ProviderId.CLAUDE_SUBSCRIPTION, credential, resolver)
        if not choices:
            print(
                "The profile reported no organization; prepaid credits cannot be read for this "
                "login. No organization was selected."
            )
            return None
        return _choose(
            "Select organization explicitly (even for one result), or no organization",
            [(choice.label, choice.id) for choice in choices]
            + [("No organization — skip the prepaid credits read", None)],
        )

    def source(
        self, account: Account, *, ask_organization: bool = True
    ) -> tuple[Account, str | None]:
        kind = _choose(
            "Credential source number",
            [("No credential / local profile", None)]
            + [(KINDS[kind], kind) for kind in allowed_kinds(account.provider)],
        )
        organization = None
        if account.provider == ProviderId.OPENAI_PLATFORM:
            # Required for this provider, even without a credential; never discovered.
            organization = (
                openai_organization(account.organization_id)
                if ask_organization
                else account.organization_id
            )
        draft = replace(
            account,
            credential_kind=kind,
            credential_ref=None if kind is None else "default",
            organization_id=organization,
            credential_selector=None,
        )
        if kind is None:
            return draft, None
        credentials = self.credentials
        resolver = CredentialResolver(credentials)
        secret = None
        temporary = None
        try:
            if kind in FILE_KINDS:
                reference = _ask(
                    "External credential reference: default or absolute file path", "default"
                )
                try:
                    reference = validate_reference(kind, reference)
                except AccountFlowError as error:
                    raise CommandError(str(error)) from None
                draft = replace(draft, credential_ref=reference)
                if kind == CredentialKind.GROK_AUTH_FILE:
                    try:
                        scopes = resolver.grok_scopes(draft)
                    except AccountFlowError:
                        raise CommandError(
                            "Invalid Grok auth file; sign in with Grok again.", 3
                        ) from None
                    selector = _choose(
                        "Select intended Grok scope explicitly",
                        [
                            (f"Grok scope {index + 1}: {scope}", scope)
                            for index, scope in enumerate(scopes)
                        ],
                    )
                    draft = replace(draft, credential_selector=selector)
            else:
                secret = self._secret(kind)
                temporary = credentials.put(account.id, secret, persist=False)
                draft = replace(draft, credential_ref=temporary)
            credential = resolver.resolve(draft)
            if kind == CredentialKind.CONSOLE_SESSION:
                if not confirm("Discover Console organizations now (read-only connection check)?"):
                    raise Cancelled
                choices = self.discover(ProviderId.CLAUDE_PLATFORM, credential, resolver)
                organization = _choose(
                    "Select organization explicitly (even for one result)",
                    [(choice.label, choice.id) for choice in choices],
                )
                draft = replace(draft, organization_id=organization)
            elif supports_prepaid_credits(account.provider, kind):
                unchanged = same_login(
                    account,
                    draft.provider,
                    kind,
                    draft.credential_ref,
                    new_secret=secret is not None,
                )
                draft = replace(
                    draft,
                    organization_id=self._credits_organization(
                        account, credential, resolver, unchanged=unchanged
                    ),
                )
            return draft, secret
        finally:
            if temporary is not None:
                credentials.delete(temporary)
