"""Local account validation and transactions shared by all entry points.

The legacy screen imports are resolved only when requested, so a headless client
can use the account service without loading the interactive UI.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import TYPE_CHECKING

from cli_usage_api.account_input import (
    MAX_HTTP_SECRET,
    NO_ORGANIZATION,
    AccountFlowError,
    grok_scopes,
    storage_class,
    validate_reference,
    validate_secret,
)
from cli_usage_api.core.policy import MAX_REFERENCE_LENGTH, allowed_kinds
from cli_usage_api.credentials import CredentialResolver
from cli_usage_api.domain import (
    READ_CREDENTIAL_KINDS,
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    ResolvedCredential,
    default_poll_interval_seconds,
    openai_organization_id,
    openai_session_key,
    sanitize_text,
    validate_credential_kind,
)
from cli_usage_api.i18n.account_text import (
    CONSOLE_SESSION_WARNING,
    CREDITS_ORGANIZATION_HELP,
    GUIDANCE,
    KINDS,
    OPENAI_SESSION_WARNING,
    PROVIDERS,
    STORAGE_LABELS,
)
from cli_usage_api.login import FILE_KINDS, CredentialResolutionError
from cli_usage_api.observations import credential_identity
from cli_usage_api.provider_contract import (
    DISCOVERY_PROVIDERS,
    OrganizationChoice,
    OrganizationDiscovery,
)
from cli_usage_api.storage import (
    AccountStore,
    ConfigCommittedError,
    ConfigError,
    CredentialError,
    CredentialStore,
)

if TYPE_CHECKING:
    from cli_usage_api.tui.account_form import AccountForm
    from cli_usage_api.tui.account_manager import AccountManagerScreen
    from cli_usage_api.tui.widgets import ConfirmDialog

__all__ = [
    "CONSOLE_SESSION_WARNING",
    "CREDITS_ORGANIZATION_HELP",
    "DISCOVERY_PROVIDERS",
    "FILE_KINDS",
    "GUIDANCE",
    "KINDS",
    "MAX_ACCOUNTS",
    "MAX_HTTP_SECRET",
    "MAX_REFERENCE_LENGTH",
    "NO_ORGANIZATION",
    "OPENAI_SESSION_WARNING",
    "PROVIDERS",
    "READ_CREDENTIAL_KINDS",
    "STORAGE_LABELS",
    "Account",
    "AccountFlowError",
    "AccountForm",
    "AccountManagerScreen",
    "AccountService",
    "AccountStore",
    "ConfigCommittedError",
    "ConfigError",
    "ConfirmDialog",
    "CredentialError",
    "CredentialKind",
    "CredentialResolutionError",
    "CredentialResolver",
    "CredentialStore",
    "DomainError",
    "OrganizationChoice",
    "OrganizationDiscovery",
    "ProviderId",
    "ResolvedCredential",
    "allowed_kinds",
    "credential_identity",
    "default_poll_interval_seconds",
    "grok_scopes",
    "openai_organization_id",
    "openai_session_key",
    "sanitize_text",
    "storage_class",
    "validate_credential_kind",
    "validate_reference",
    "validate_secret",
]


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))


def __getattr__(name: str):
    """Keep the original screen imports available to embedding applications."""
    if name == "AccountManagerScreen":
        from cli_usage_api.tui.account_manager import AccountManagerScreen

        return AccountManagerScreen
    if name == "AccountForm":
        from cli_usage_api.tui.account_form import AccountForm

        return AccountForm
    if name == "ConfirmDialog":
        from cli_usage_api.tui.widgets import ConfirmDialog

        return ConfirmDialog
    raise AttributeError(name)


MAX_ACCOUNTS = 100


def _too_many() -> AccountFlowError:
    return AccountFlowError(f"Too many accounts (limit {MAX_ACCOUNTS}).", code="too_many_accounts")


class AccountService:
    """Synchronous local transactions; network discovery is a separate UI action.

    Failures carry ``AccountFlowError.code``. Errors raised while handling another
    exception keep it as ``__context__`` for hosts, but never print its text.
    """

    def __init__(self, account_store: AccountStore, credential_store: CredentialStore) -> None:
        self.accounts = account_store
        self.credentials = credential_store

    def save(
        self,
        account: Account,
        *,
        original: Account | None = None,
        secret: str | None = None,
        persist: bool = False,
    ) -> tuple[Account, ...]:
        new_ref = None
        storing = False
        try:
            if secret is not None:
                storing = True
                new_ref = self.credentials.put(account.id, secret, persist=persist)
                storing = False
                account = replace(account, credential_ref=new_ref)

            def change(current: tuple[Account, ...]) -> tuple[Account, ...]:
                existing = next((item for item in current if item.id == account.id), None)
                if existing != original:
                    raise AccountFlowError(
                        "Account changed elsewhere; reopen the form.", code="conflict"
                    )
                if original is None:
                    if len(current) >= MAX_ACCOUNTS:
                        raise _too_many()
                    return current + (account,)
                return tuple(account if item.id == account.id else item for item in current)

            updated = self.accounts.mutate(change)
        except AccountFlowError:
            # A curated rejection from the change callback: nothing was committed.
            self._rollback(new_ref)
            raise
        except ConfigCommittedError as error:
            raise AccountFlowError(
                "Config saved, but crash durability could not be confirmed. Credentials were "
                "retained; reopen the account manager and save again before removing obsolete secrets.",
                updated=error.accounts,
                code="committed_uncertain",
            ) from None
        except Exception as error:  # noqa: BLE001 - Injected stores may expose secrets; rollback new refs.
            if storing and persist and isinstance(error, CredentialError):
                code = "secure_store_unavailable"
            elif isinstance(error, ConfigError):
                code = "config_unavailable"
            else:
                code = "save_failed"
            self._rollback(new_ref)
            raise AccountFlowError(
                "Cannot save account. Check private config permissions and unlock the secure store; "
                "or explicitly choose session only. No config change was accepted.",
                code=code,
            ) from None
        if original and original.credential_ref != account.credential_ref:
            self._delete_owned(original, updated)
        return updated

    def _rollback(self, new_ref: str | None) -> None:
        if new_ref is None:
            return
        try:
            self.credentials.delete(new_ref)
        except Exception:  # noqa: BLE001 - Redact injected credential cleanup errors.
            raise AccountFlowError(
                "Save failed; new credential cleanup failed. Unlock the secure store and retry.",
                code="credential_cleanup_failed",
            ) from None

    def _delete_owned(self, account: Account, updated: tuple[Account, ...]) -> None:
        if account.credential_kind not in FILE_KINDS and account.credential_ref:
            try:
                self.credentials.delete(account.credential_ref)
            except Exception:  # noqa: BLE001 - Redact injected credential cleanup errors.
                raise AccountFlowError(
                    "Config saved, but old credential cleanup failed. Unlock the secure store "
                    "and remove the obsolete cli-usage-api entry there. External files were not touched.",
                    updated=updated,
                    code="cleanup_failed",
                ) from None

    def remove(self, account: Account) -> tuple[Account, ...]:
        def change(current: tuple[Account, ...]) -> tuple[Account, ...]:
            if account not in current:
                raise AccountFlowError(
                    "Account changed elsewhere; reopen the manager.", code="conflict"
                )
            return tuple(item for item in current if item.id != account.id)

        try:
            updated = self.accounts.mutate(change)
        except AccountFlowError:
            raise
        except ConfigCommittedError as error:
            raise AccountFlowError(
                "Account removed, but crash durability could not be confirmed. Its credential "
                "was retained; reopen the manager before removing the obsolete secret.",
                updated=error.accounts,
                code="committed_uncertain",
            ) from None
        except Exception as error:  # noqa: BLE001 - Redact injected account-store errors.
            code = "config_unavailable" if isinstance(error, ConfigError) else "save_failed"
            raise AccountFlowError(
                "Cannot remove account; config was not changed.", code=code
            ) from None
        self._delete_owned(account, updated)
        return updated

    def reorder(self, ids: Sequence[str]) -> tuple[Account, ...]:
        """Persist a permutation of the current accounts; no credential effects.

        The permutation is validated against the stored tuple under the config lock,
        so a list built from a stale view is a conflict rather than a lost update.
        """

        def change(current: tuple[Account, ...]) -> tuple[Account, ...]:
            by_id = {item.id: item for item in current}
            if (
                not isinstance(ids, (list, tuple))
                or len(ids) > MAX_ACCOUNTS
                or not all(type(item) is str for item in ids)
                or len(set(ids)) != len(ids)
                or set(ids) != set(by_id)
            ):
                raise AccountFlowError(
                    "Accounts changed elsewhere; reopen the manager.", code="conflict"
                )
            return tuple(by_id[item] for item in ids)

        try:
            return self.accounts.mutate(change)
        except AccountFlowError:
            raise
        except ConfigCommittedError as error:
            raise AccountFlowError(
                "Account order saved, but crash durability could not be confirmed; "
                "reopen the manager before making further changes.",
                updated=error.accounts,
                code="committed_uncertain",
            ) from None
        except Exception as error:  # noqa: BLE001 - Redact injected account-store errors.
            code = "config_unavailable" if isinstance(error, ConfigError) else "save_failed"
            raise AccountFlowError(
                "Cannot reorder accounts; config was not changed.", code=code
            ) from None
