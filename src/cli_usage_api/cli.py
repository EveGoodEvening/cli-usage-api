"""Composition root for the dashboard, headless server and local CLI commands."""

from __future__ import annotations

import asyncio
import contextlib
import getpass  # noqa: F401 - existing clients substitute the masked input backend here
import sys
from argparse import Namespace
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cli_usage_api import api as api_server
from cli_usage_api import debuglog, keepalive
from cli_usage_api.account_input import grok_scopes, validate_reference, validate_secret
from cli_usage_api.accounts import AccountFlowError, AccountService
from cli_usage_api.api import DEFAULT_HOST, DEFAULT_PORT, OriginError, is_loopback_host
from cli_usage_api.commands.arguments import (
    PROVIDER_NAMES,
    Cancelled,
    CommandError,
    Parser,
    check_keepalive_options,
    validate_options,
)
from cli_usage_api.commands.arguments import parser_for_usage as _parser
from cli_usage_api.commands.endpoint import ApiPlan, serve_bound
from cli_usage_api.commands.local import api_tokens, manage_accounts
from cli_usage_api.commands.worker import KeepaliveService
from cli_usage_api.commands.worker import keepalive_lock as _keepalive_lock
from cli_usage_api.core.policy import allowed_kinds
from cli_usage_api.credentials import CredentialResolutionError, CredentialResolver
from cli_usage_api.domain import (
    READ_CREDENTIAL_KINDS,
    Account,
    CredentialKind,
    DomainError,
    ProviderId,
    ResolvedCredential,
    default_poll_interval_seconds,
    openai_organization_id,
    sanitize_text,
)
from cli_usage_api.i18n.account_text import (
    CONSOLE_SESSION_WARNING,
    CREDITS_ORGANIZATION_HELP,
    GUIDANCE,
    KINDS,
    OPENAI_SESSION_WARNING,
)
from cli_usage_api.login import FILE_KINDS
from cli_usage_api.operations import AccountOperations
from cli_usage_api.provider_contract import (
    DISCOVERY_PROVIDERS,
    OrganizationChoice,
    organization_provider,
)
from cli_usage_api.providers.base import build_providers
from cli_usage_api.scheduler import Scheduler
from cli_usage_api.storage import (
    MAX_API_TOKENS,
    AccountStore,
    ApiTokenLimitError,
    ApiTokenStore,
    ConfigCommittedError,
    ConfigError,
    CredentialError,
    CredentialStore,
    SettingsStore,
)
from cli_usage_api.transport import Transport, TransportError

__all__ = [
    "CONSOLE_SESSION_WARNING",
    "CREDITS_ORGANIZATION_HELP",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "FILE_KINDS",
    "GUIDANCE",
    "KINDS",
    "MAX_API_TOKENS",
    "OPENAI_SESSION_WARNING",
    "PROVIDER_NAMES",
    "READ_CREDENTIAL_KINDS",
    "Account",
    "AccountFlowError",
    "AccountOperations",
    "AccountService",
    "AccountStore",
    "ApiPlan",
    "ApiTokenLimitError",
    "ApiTokenStore",
    "Cancelled",
    "CommandError",
    "ConfigCommittedError",
    "ConfigError",
    "CredentialError",
    "CredentialKind",
    "CredentialResolutionError",
    "CredentialResolver",
    "CredentialStore",
    "DomainError",
    "KeepaliveService",
    "LiveFactory",
    "OriginError",
    "Parser",
    "ProviderId",
    "Scheduler",
    "SettingsStore",
    "Transport",
    "TransportError",
    "UsageApp",
    "allowed_kinds",
    "api_server",
    "build_providers",
    "debuglog",
    "default_poll_interval_seconds",
    "grok_scopes",
    "is_loopback_host",
    "keepalive",
    "main",
    "openai_organization_id",
    "sanitize_text",
    "validate_reference",
    "validate_secret",
]

if TYPE_CHECKING:
    from cli_usage_api.app import UsageApp


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))


def __getattr__(name: str):
    """Expose the historical app import without loading Textual for CLI and HTTP."""
    if name == "UsageApp":
        from cli_usage_api.app import UsageApp

        return UsageApp
    raise AttributeError(name)


# AccountFlowError codes: exit 2 (config/conflict) and the keyring hint set match
# the earlier context-based mapping, so CLI messages and exit codes are unchanged.
_CONFIG_EXIT_CODES = frozenset({"conflict", "config_unavailable", "committed_uncertain"})
_KEYRING_HINT_CODES = frozenset(
    {"secure_store_unavailable", "cleanup_failed", "credential_cleanup_failed"}
)


class LiveFactory:
    """Own live composition; UsageApp stops schedulers and awaits aclose on exit.

    Transport owns a fresh async HTTP client inside every request, not a persistent
    client. Closing this factory also stops any scheduler created before app startup
    completed, and prevents its reuse after shutdown.
    """

    def __init__(self, credential_store: CredentialStore) -> None:
        self.resolver = CredentialResolver(credential_store)
        self.transport = Transport()
        self.providers = build_providers(self.transport, self.resolver)
        # Per-provider explicit discovery, the shape AccountManagerScreen accepts.
        self.organization_discovery = {
            provider: organization_provider(self.providers[provider]).discover_organizations
            for provider in sorted(DISCOVERY_PROVIDERS)
        }
        self.console_discovery = self.organization_discovery[ProviderId.CLAUDE_PLATFORM]
        self._schedulers: list[Scheduler] = []
        self._closed = False

    def __call__(self, accounts, *, publish) -> Scheduler:
        if self._closed:
            raise RuntimeError("Live services are closed.")
        scheduler = Scheduler(accounts, self.providers, self.resolver, publish=publish)
        self._schedulers.append(scheduler)
        return scheduler

    async def aclose(self) -> None:
        self._closed = True
        for scheduler in self._schedulers:
            await scheduler.stop()
        self._schedulers.clear()


def _tty() -> None:
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise CommandError("Interactive account and secret input requires a TTY. Use a terminal.")


def _discover(
    provider: ProviderId, credential: ResolvedCredential, resolver: CredentialResolver
) -> tuple[OrganizationChoice, ...]:
    """One explicit, read-only discovery request; errors are curated, never echoed."""
    transport = Transport()
    providers = build_providers(transport, resolver)
    try:
        adapter = organization_provider(providers[provider])
        return tuple(asyncio.run(adapter.discover_organizations(credential)))
    except (TransportError, CredentialResolutionError, DomainError):
        raise CommandError(
            "Organization discovery failed. Check the credential and reconnect guidance; "
            "no changes were made.",
            3,
        ) from None


def _accounts(args: Namespace) -> int:
    return manage_accounts(args, AccountStore(), CredentialStore, _tty, _discover)


def _configure_debug(path: str, providers: list[str] | None) -> None:
    try:
        debuglog.configure(
            path,
            None if providers is None else {PROVIDER_NAMES[name] for name in providers},
        )
    except debuglog.DebugLogError:
        raise CommandError(
            "Cannot open debug log. Its directory must exist; the file must be "
            "your own regular file (not a symlink) without group/other access."
        ) from None


@dataclass(slots=True)
class _LiveSession:
    """One set of stores and adapters for an entire live process."""

    store: AccountStore
    accounts: tuple[Account, ...]
    credentials: CredentialStore
    factory: LiveFactory
    worker: KeepaliveService | None

    def attach(self, host, plan: ApiPlan | None) -> AccountOperations | None:
        """Attach the worker and optional writes to the host owning the scheduler."""
        if self.worker is not None:
            host.add_observer(self.worker)
        if plan is None or plan.read_only:
            return None
        return AccountOperations(
            host=host,
            account_store=self.store,
            credential_store=self.credentials,
            resolver=self.factory.resolver,
            console_discovery=self.factory.organization_discovery,
        )


def _live_session(
    stack: contextlib.ExitStack,
    *,
    debug_log: str | None,
    debug_provider: list[str] | None,
    keepalive: bool,
    keepalive_cli: list[str] | None,
    keepalive_claude_mode: str | None,
    echo: bool,
) -> _LiveSession:
    if debug_log is not None:
        _configure_debug(debug_log, debug_provider)
    store = AccountStore()
    accounts = store.load()
    worker = None
    if keepalive:
        worker = KeepaliveService(keepalive_cli, keepalive_claude_mode, accounts, echo=echo)
        stack.enter_context(_keepalive_lock(worker))
    credentials = CredentialStore()
    return _LiveSession(store, accounts, credentials, LiveFactory(credentials), worker)


def _serve(args) -> int:
    plan = ApiPlan(
        args.host,
        args.port,
        args.allow_origins,
        demo=args.serve_demo,
        trust_proxy=args.trust_proxy,
        read_only=args.serve_read_only,
    )
    if args.serve_scenario is not None and not args.serve_demo:
        raise CommandError("--scenario requires --demo.")
    if args.serve_debug_provider is not None and args.serve_debug_log is None:
        raise CommandError("--debug-provider requires --debug-log.")
    if args.serve_debug_log is not None and args.serve_demo:
        raise CommandError("--debug-log cannot be combined with --demo.")
    check_keepalive_options(
        args.serve_keepalive,
        args.serve_keepalive_cli,
        args.serve_keepalive_claude_mode,
        demo=args.serve_demo,
    )
    plan.authorize()
    with contextlib.ExitStack() as stack:
        services = []
        operations = None
        # Branch demo before constructing any live store, resolver, provider or transport.
        if args.serve_demo:
            hub = api_server.demo_hub(args.serve_scenario or "healthy")
        else:
            session = _live_session(
                stack,
                debug_log=args.serve_debug_log,
                debug_provider=args.serve_debug_provider,
                keepalive=args.serve_keepalive,
                keepalive_cli=args.serve_keepalive_cli,
                keepalive_claude_mode=args.serve_keepalive_claude_mode,
                echo=True,
            )
            hub = api_server.live_hub(session.accounts, session.factory)
            operations = session.attach(hub, plan)
            if session.worker is not None:
                services.append(session.worker)
        app = plan.create_app(hub, operations)
        try:
            sock = plan.bind()
        except CommandError:
            if hub.mode == "live":
                asyncio.run(hub.stop())
            raise
        return serve_bound(plan, hub, app, sock, services)


def _dashboard(args) -> int:
    """The TUI, optionally hosting the API and keepalive in the same event loop.

    Every refusal (validation, tokens, keepalive lock/logins, bind) happens before
    the TUI takes the terminal, so errors print normally and exit 2/3.
    """
    check_keepalive_options(
        args.keepalive, args.keepalive_cli, args.keepalive_claude_mode, demo=args.demo
    )
    plan = None
    if args.api:
        plan = ApiPlan(
            args.api_host if args.api_host is not None else DEFAULT_HOST,
            args.api_port if args.api_port is not None else str(DEFAULT_PORT),
            args.dashboard_allow_origins,
            demo=args.demo,
            trust_proxy=args.dashboard_trust_proxy,
            read_only=args.dashboard_read_only,
            options=("--api-host", "--api-port"),
        )
        plan.authorize()
    from cli_usage_api.app import UsageApp

    settings = SettingsStore()
    with contextlib.ExitStack() as stack:
        services = []
        operations = None
        if args.demo:
            app = UsageApp(
                mode="demo", scenario=args.scenario or "healthy", settings_store=settings
            )
        else:
            session = _live_session(
                stack,
                debug_log=args.debug_log,
                debug_provider=args.debug_provider,
                keepalive=args.keepalive,
                keepalive_cli=args.keepalive_cli,
                keepalive_claude_mode=args.keepalive_claude_mode,
                echo=False,
            )
            app = UsageApp(
                mode="live",
                accounts=session.accounts,
                scheduler_factory=session.factory,
                account_store=session.store,
                credential_store=session.credentials,
                settings_store=settings,
            )
            operations = session.attach(app, plan)
            if session.worker is not None:
                services.append(session.worker)
        if plan is not None:
            api_server.harden_process()
            # One app hub mirrors what the TUI shows: same scheduler, same credentials.
            usage_api = plan.create_app(api_server.AppHub.attach(app), operations)
            sock = plan.bind()
            stack.callback(sock.close)
            services.append(api_server.EmbeddedServer(usage_api, sock, address=plan.address))
        for service in services:
            app.add_service(service)
        app.run()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the actual CLI. Errors use fixed safe messages and exit codes 2/3."""
    try:
        args = _parser().parse_args(argv)
        validate_options(args)
        if args.command == "accounts":
            return _accounts(args)
        if args.command == "api":
            return _serve(args) if args.api_action == "serve" else api_tokens(args, _tty)
        return _dashboard(args)
    except SystemExit as error:
        return int(error.code or 0)
    except (Cancelled, KeyboardInterrupt, EOFError):
        print("Cancelled; no pending account changes were saved.")
        return 0
    except CommandError as error:
        print(str(error), file=sys.stderr)
        return error.code
    except AccountFlowError as error:
        # The reusable service distinguishes a committed write from rejection.
        # Its curated messages may be printed, but never its arbitrary context.
        print(str(error), file=sys.stderr)
        if error.code == "failed":
            # Unclassified host errors keep the original context-based mapping.
            keyring_hint = isinstance(error.__context__, CredentialError)
            config = isinstance(error.__context__, (ConfigError, AccountFlowError))
        else:
            keyring_hint = error.code in _KEYRING_HINT_CODES
            config = error.code in _CONFIG_EXIT_CODES
        if keyring_hint:
            print(
                "CLI secrets require encrypted OS-keyring persistence. Unlock the keyring "
                "or use the TUI for explicit session-only mode.",
                file=sys.stderr,
            )
        return 2 if config else 3
    except ConfigError:
        print(
            "Cannot read/write config. Check private directory/file permissions and schema. "
            "For legacy ChatGPT profiles run usage accounts migrate-chatgpt-to-codex in a terminal; "
            "migration disables and detaches profiles and retains old secrets.",
            file=sys.stderr,
        )
        return 2
    except DomainError:
        print(
            "Invalid account or credential metadata; no pending changes were saved.",
            file=sys.stderr,
        )
        return 2
    except (CredentialError, CredentialResolutionError, TransportError):
        print(
            "Connection/credential failed. Check private import-file permissions, official login "
            "and source kind; unlock the encrypted OS keyring. CLI secrets require secure "
            "persistence; use the TUI for explicit session-only mode.",
            file=sys.stderr,
        )
        return 3
    except Exception:  # noqa: BLE001 - Never print arbitrary backend/provider/input exceptions.
        print(
            "Operation failed safely. Check configuration, secure keyring and reconnect guidance.",
            file=sys.stderr,
        )
        return 3
    finally:
        debuglog.close()
