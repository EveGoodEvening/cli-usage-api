"""Local account transactions and API token commands, with explicit TTY gates."""

from __future__ import annotations

from argparse import Namespace
from collections.abc import Callable, Sequence
from uuid import uuid4

from cli_usage_api.account_input import detach_credential
from cli_usage_api.accounts import AccountService
from cli_usage_api.commands.arguments import PROVIDER_NAMES, Cancelled, CommandError
from cli_usage_api.commands.prompts import (
    AccountPrompts,
    Discover,
    confirm,
    metadata,
    openai_organization,
)
from cli_usage_api.domain import (
    Account,
    CredentialKind,
    ProviderId,
    default_poll_interval_seconds,
    sanitize_text,
)
from cli_usage_api.i18n.account_text import GUIDANCE
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.storage import (
    MAX_API_TOKENS,
    AccountStore,
    ApiTokenLimitError,
    ApiTokenStore,
    ConfigCommittedError,
    CredentialStore,
)


def _migrate(store: AccountStore) -> int:
    profiles = store.legacy_chatgpt_profiles()
    if not profiles:
        print("No legacy ChatGPT profiles to migrate.")
        return 0
    print("Migrate every listed legacy ChatGPT profile to Codex:")
    for account_id, label in profiles:
        print(f"{account_id}  {sanitize_text(label, max_length=120)}")
    print(
        "All listed profiles will be disabled and their credential references detached. "
        "Old keyring secrets are retained, never read or deleted. Configure a file-backed "
        "Codex login before enabling them; other accounts are unchanged."
    )
    if not confirm("Migrate the complete listed set?"):
        raise Cancelled
    try:
        store.migrate_legacy_chatgpt_to_codex(
            confirmed_account_ids=tuple(account_id for account_id, _ in profiles)
        )
    except ConfigCommittedError:
        raise CommandError(
            "Migration saved, but crash durability could not be confirmed. Profiles are "
            "disabled and detached; old secrets were retained. Reopen accounts list before retrying.",
            2,
        ) from None
    print("Migration saved. Profiles are disabled and detached; old secrets were retained.")
    return 0


def _list(accounts: Sequence[Account]) -> int:
    if not accounts:
        print("No accounts configured. Use usage accounts add --provider PROVIDER.")
    for account in accounts:
        kind = account.credential_kind.value if account.credential_kind else "none"
        print(
            f"{account.id}  {account.provider.value}  {sanitize_text(account.label, max_length=120)}"
            f"  {'enabled' if account.enabled else 'disabled'}  source={kind}"
            f"  poll={account.effective_poll_interval_seconds}s"
        )
    return 0


def manage_accounts(
    args: Namespace,
    store: AccountStore,
    create_credentials: Callable[[], CredentialStore],
    require_tty: Callable[[], None],
    discover: Discover,
) -> int:
    if args.action == "migrate-chatgpt-to-codex":
        require_tty()
        return _migrate(store)
    accounts = store.load()
    if args.action == "list":
        return _list(accounts)
    require_tty()
    original = None
    if args.action != "add":
        original = next((item for item in accounts if item.id == args.account_id), None)
        if original is None:
            raise CommandError("Account not found. Use usage accounts list for a local account ID.")
    credentials = create_credentials()
    service = AccountService(store, credentials)
    if original is not None and args.action == "remove":
        print(
            "Removes only cli-usage-api config/owned secrets. External login files are not deleted."
        )
        print("This does not revoke any remote session.")
        if not confirm("Remove this account?"):
            raise Cancelled
        service.remove(original)
        print("Account removed.")
        return 0
    if original is not None and args.action == "key" and args.key_action == "delete":
        print("External login files are never deleted; remote sessions are not revoked.")
        if not confirm("Delete this account's saved credential/reference?"):
            raise Cancelled
        draft = detach_credential(original)
        service.save(draft, original=original)
        print("Credential removed from account.")
        return 0
    prompts = AccountPrompts(credentials, require_tty, discover)
    return _save(args, original, prompts, service)


def _save(
    args: Namespace, original: Account | None, prompts: AccountPrompts, service: AccountService
) -> int:
    if original is None:
        provider = PROVIDER_NAMES[args.provider]
        print(GUIDANCE[provider])
        draft = Account(
            id=str(uuid4()),
            provider=provider,
            label="New account",
            credential_ref=None,
            # OpenAI requires its organization before any other field can be drafted.
            organization_id=(
                openai_organization(None) if provider == ProviderId.OPENAI_PLATFORM else None
            ),
            poll_interval_seconds=default_poll_interval_seconds(provider),
        )
    else:
        draft = original
        print(GUIDANCE[draft.provider])
    secret = None
    if args.action in {"add", "edit"}:
        draft = metadata(draft)
    if args.action in {"add", "key"} or confirm("Change credential source / organization / scope?"):
        draft, secret = prompts.source(draft, ask_organization=args.action != "add")
    if not confirm("Save account and replace any changed credential/reference?"):
        raise Cancelled
    service.save(draft, original=original, secret=secret, persist=True)
    print(f"Account saved: {draft.id}")
    if draft.credential_kind == CredentialKind.API_KEY:
        print("API key stored securely for local management only; no usage reads enabled.")
    elif secret is not None:
        print("Credential stored securely in OS keyring.")
    elif draft.credential_kind in FILE_KINDS:
        print("External credential reference saved; login file was not modified.")
    return 0


def api_tokens(args: Namespace, require_tty: Callable[[], None]) -> int:
    store = ApiTokenStore()
    if args.token_action == "list":
        tokens = store.load()
        if not tokens:
            print("No API tokens. Create one in a terminal with usage api token create.")
        for item in tokens:
            print(f"{item.id}  {item.label}  created={item.created_at}")
        return 0
    require_tty()
    if args.token_action == "create":
        try:
            token, record = store.create(args.label)
        except ApiTokenLimitError:
            raise CommandError(
                f"At most {MAX_API_TOKENS} API tokens are supported; no token was created. "
                "Revoke unused tokens with usage api token revoke ID "
                "(see usage api token list)."
            ) from None
        print(f"API token created: id={record.id}  label={record.label}")
        print("Copy it now; it is shown only once and only its SHA-256 digest is stored.")
        print(token)
        print("Use it as: Authorization: Bearer <token>. Revoke with usage api token revoke ID.")
        print(
            "This token can add, edit and remove accounts unless the server runs with --read-only."
        )
        return 0
    token_id = args.token_id
    if not any(item.id == token_id for item in store.load()):
        raise CommandError("API token not found. Use usage api token list for a token ID.")
    if not confirm("Revoke this API token? Running servers stop accepting it within seconds."):
        raise Cancelled
    if not store.revoke(token_id):
        raise CommandError("API token not found. Use usage api token list for a token ID.")
    print("API token revoked.")
    return 0
