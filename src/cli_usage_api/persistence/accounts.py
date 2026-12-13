"""Account schema, explicit legacy migration and atomic read-modify-write."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TypeGuard

from cli_usage_api.core.json_input import strict_json
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    ProviderId,
)
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.persistence.files import MAX_FILE_BYTES, ConfigError, ConfigFile, config_error
from cli_usage_api.persistence.references import (
    CredentialError,
    reference_parts,
)


class ConfigCommittedError(ConfigError):
    """Replacement committed, but crash durability could not be confirmed."""

    def __init__(self, accounts: tuple[Account, ...]) -> None:
        super().__init__(
            "Account configuration changed, but crash durability could not be confirmed."
        )
        self.accounts = accounts


def _migration_error() -> ConfigError:
    return ConfigError(
        "Legacy ChatGPT profiles require explicit migration. Run "
        "usage accounts migrate-chatgpt-to-codex, then configure a file-backed Codex login. "
        "Migration disables profiles and detaches credentials; old keyring secrets are retained."
    )


def _account_tuple(value: object) -> TypeGuard[tuple[Account, ...]]:
    return type(value) is tuple and all(isinstance(item, Account) for item in value)


def _accounts(value: object) -> tuple[Account, ...]:
    if not _account_tuple(value):
        raise config_error()
    if len({item.id for item in value}) != len(value):
        raise config_error()
    for item in value:
        if item.credential_ref is None:
            continue
        if item.credential_kind in FILE_KINDS:
            if any(ord(char) < 32 or ord(char) == 127 for char in item.credential_ref):
                raise config_error()
        else:
            try:
                parts = reference_parts(item.credential_ref)
            except CredentialError:
                raise config_error() from None
            if parts[0] == "keyring" and parts[1] != item.id:
                raise config_error()
    return value


class AccountStore(ConfigFile):
    """Version-one account config; mutate is the read/modify/write transaction.

    A stable sibling lock inode is held across reread and same-directory replace.
    Callbacks must be synchronous and return a tuple; callback exceptions leave
    configuration unchanged. ConfigCommittedError reports replacement with uncertain
    crash durability. save also refuses to overwrite an invalid config.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        super().__init__(path, "accounts.json")

    def _read_config(
        self, directory: int
    ) -> tuple[tuple[Account, ...], tuple[tuple[str, str], ...]]:
        content = self._read_content(directory)
        if content is None:
            return (), ()
        try:
            data = strict_json(content)
            if (
                type(data) is not dict
                or set(data) != {"schema_version", "accounts"}
                or type(data["schema_version"]) is not int
                or data["schema_version"] != 1
                or type(data["accounts"]) is not list
            ):
                raise config_error()
            accounts = []
            legacy = []
            for record in data["accounts"]:
                if type(record) is dict and record.get("provider") == "chatgpt_subscription":
                    # Validate the historical shape with ordinary domain/reference rules,
                    # without exposing a legacy provider or allowing its secrets into Codex.
                    if record.get("credential_kind") not in (
                        None,
                        CredentialKind.MANUAL_BEARER,
                        CredentialKind.API_KEY,
                    ):
                        raise config_error()
                    old = Account.from_dict({**record, "provider": ProviderId.CLAUDE_SUBSCRIPTION})
                    _accounts((old,))
                    legacy.append((old.id, old.label))
                    accounts.append(
                        replace(
                            old,
                            provider=ProviderId.CODEX_SUBSCRIPTION,
                            enabled=False,
                            credential_kind=None,
                            credential_ref=None,
                            credential_selector=None,
                            organization_id=None,
                        )
                    )
                else:
                    accounts.append(Account.from_dict(record))
            return _accounts(tuple(accounts)), tuple(legacy)
        except (ValueError, TypeError, RecursionError, UnicodeError):
            raise config_error() from None

    def _read(self, directory: int) -> tuple[Account, ...]:
        accounts, legacy = self._read_config(directory)
        if legacy:
            raise _migration_error()
        return accounts

    def legacy_chatgpt_profiles(self) -> tuple[tuple[str, str], ...]:
        """List validated local migration targets without accessing credentials."""
        with self._locked() as directory:
            _, legacy = self._read_config(directory)
            return legacy

    def migrate_legacy_chatgpt_to_codex(
        self, *, confirmed_account_ids: tuple[str, ...]
    ) -> tuple[Account, ...]:
        """Detach and disable the complete explicitly confirmed legacy profile set.

        Old keyring entries remain retained and unmanaged. No credential backend or
        imported file is accessed. ConfigCommittedError carries committed accounts
        when replacement succeeded but directory durability could not be confirmed.
        """
        with self._locked() as directory:
            accounts, legacy = self._read_config(directory)
            if (
                type(confirmed_account_ids) is not tuple
                or not all(isinstance(item, str) for item in confirmed_account_ids)
                or len(set(confirmed_account_ids)) != len(confirmed_account_ids)
                or set(confirmed_account_ids) != {item[0] for item in legacy}
            ):
                raise ConfigError(
                    "Legacy profile selection changed. List profiles and confirm again."
                )
            if legacy:
                self._write(directory, accounts)
            return accounts

    def _write(self, directory: int, accounts: tuple[Account, ...]) -> None:
        accounts = _accounts(accounts)
        try:
            content = json.dumps(
                {"schema_version": 1, "accounts": [item.to_dict() for item in accounts]},
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode("utf-8")
        except (ValueError, UnicodeError):
            raise config_error() from None
        if len(content) > MAX_FILE_BYTES:
            raise config_error()
        self._replace(directory, content)
        try:
            os.fsync(directory)
        except OSError:
            raise ConfigCommittedError(accounts) from None

    def load(self) -> tuple[Account, ...]:
        with self._locked() as directory:
            return self._read(directory)

    def save(self, accounts: tuple[Account, ...]) -> None:
        with self._locked() as directory:
            self._read(directory)
            self._write(directory, accounts)

    def mutate(
        self, change: Callable[[tuple[Account, ...]], tuple[Account, ...]]
    ) -> tuple[Account, ...]:
        with self._locked() as directory:
            accounts = change(self._read(directory))
            self._write(directory, accounts)
            return accounts
