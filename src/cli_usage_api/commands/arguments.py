"""Command syntax and validation. Parsing never echoes untrusted arguments."""

from __future__ import annotations

import argparse
from typing import Never

from cli_usage_api import keepalive
from cli_usage_api.api import DEFAULT_HOST, DEFAULT_PORT
from cli_usage_api.domain import ProviderId

PROVIDER_NAMES: dict[str, ProviderId] = {
    provider.value.replace("_", "-"): provider for provider in ProviderId
}


class CommandError(ValueError):
    """A curated error, never arbitrary input or backend exception text."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


class Cancelled(Exception):
    """Interactive cancellation before any local transaction."""


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        # argparse normally echoes unrecognized arguments, which may be a pasted secret.
        raise CommandError("Invalid command. Run usage --help for supported arguments.")


def number_in_range(text: str, minimum: int, maximum: int, error: str) -> int:
    """Parse only small ASCII integers, even with arbitrarily long pasted input."""
    if text.isascii() and text.isdigit():
        digits = text.lstrip("0") or "0"
        if len(digits) <= len(str(maximum)) and minimum <= (value := int(digits)) <= maximum:
            return value
    raise CommandError(error)


def _keepalive_arguments(parser: argparse.ArgumentParser, *, prefix: str) -> None:
    # Subcommand destinations are prefixed: a subparser's defaults would otherwise
    # overwrite the same-named dashboard options in the shared namespace.
    parser.add_argument(
        "--keepalive",
        dest=prefix + "keepalive",
        action="store_true",
        help="Live only: run usage-keepalive in this process so official CLIs renew their "
        "own file-backed logins (log: ~/.local/state/usage-keepalive/keepalive.log).",
    )
    parser.add_argument(
        "--keepalive-cli",
        dest=prefix + "keepalive_cli",
        action="append",
        choices=tuple(keepalive.LOGIN_PATHS),
        metavar="NAME",
        default=None,
        help="With --keepalive: login to keep alive (repeatable; default: every CLI with a "
        f"login file). One of: {', '.join(keepalive.LOGIN_PATHS)}.",
    )
    parser.add_argument(
        "--keepalive-claude-mode",
        dest=prefix + "keepalive_claude_mode",
        choices=tuple(keepalive.CLAUDE_MODES),
        default=None,
        help="With --keepalive: hybrid (default; auth status, then a minimal Haiku request "
        "only if needed), status or model.",
    )


def parser_for_usage() -> Parser:
    parser = Parser(prog="usage", description="Read-only terminal account usage dashboard.")
    _dashboard_arguments(parser)
    commands = parser.add_subparsers(dest="command")
    _account_arguments(
        commands.add_parser("accounts", help="Manage local accounts and secure credentials")
    )
    _api_arguments(
        commands.add_parser("api", help="HTTP API for usage data and account management")
    )
    return parser


def _dashboard_arguments(parser: Parser) -> None:
    parser.add_argument(
        "--demo", action="store_true", help="Offline synthetic demo; no live files."
    )
    parser.add_argument("--scenario", choices=("healthy", "errors"), default=None)
    parser.add_argument(
        "--debug-log",
        metavar="PATH",
        default=None,
        help="Live dashboard only: append JSON-lines provider responses/snapshots to a "
        "private file. Contains raw response bodies; secrets are redacted best-effort.",
    )
    parser.add_argument(
        "--debug-provider",
        action="append",
        choices=tuple(PROVIDER_NAMES),
        metavar="PROVIDER",
        default=None,
        help="Limit --debug-log to this provider (repeatable; default: all). "
        f"One of: {', '.join(PROVIDER_NAMES)}.",
    )
    parser.add_argument(
        "--api",
        action="store_true",
        help="Also serve the HTTP API from this dashboard process; it reads the same "
        "snapshots the TUI shows (including session-only credentials entered here), and "
        "accounts can be managed over HTTP unless --read-only.",
    )
    parser.add_argument(
        "--api-host", default=None, help=f"With --api: bind host (default {DEFAULT_HOST})"
    )
    parser.add_argument(
        "--api-port", default=None, help=f"With --api: bind port 1..65535 (default {DEFAULT_PORT})"
    )
    parser.add_argument(
        "--allow-origin",
        dest="dashboard_allow_origins",
        action="append",
        default=None,
        metavar="ORIGIN",
        help="With --api: exact browser origin allowed by CORS (repeatable).",
    )
    parser.add_argument(
        "--trust-proxy",
        dest="dashboard_trust_proxy",
        action="store_true",
        help="With --api: use the right-most X-Forwarded-For entry for failed-auth limiting.",
    )
    parser.add_argument(
        "--read-only",
        dest="dashboard_read_only",
        action="store_true",
        help="With --api: disable account changes over HTTP.",
    )
    _keepalive_arguments(parser, prefix="")


def _account_arguments(accounts: Parser) -> None:
    actions = accounts.add_subparsers(dest="action", required=True)
    actions.add_parser("list", help="List local nonsecret account metadata")
    actions.add_parser(
        "migrate-chatgpt-to-codex",
        help="Explicitly migrate all legacy profiles, disabled and detached",
    )
    add = actions.add_parser("add", help="Interactively add an account")
    add.add_argument("--provider", required=True, choices=tuple(PROVIDER_NAMES))
    for name in ("edit", "remove"):
        action = actions.add_parser(name)
        action.add_argument("account_id")
    key = actions.add_parser("key", help="Set or delete a credential without revealing it")
    key_actions = key.add_subparsers(dest="key_action", required=True)
    for name in ("set", "delete"):
        action = key_actions.add_parser(name)
        action.add_argument("account_id")


def _api_arguments(api: Parser) -> None:
    api_actions = api.add_subparsers(dest="api_action", required=True)
    serve = api_actions.add_parser(
        "serve",
        help="Serve usage JSON (headless). Account changes made over the API apply "
        "immediately; changes from `usage accounts` in another process apply on the next "
        "API write or restart.",
    )
    serve.add_argument("--host", default=DEFAULT_HOST, help=f"Bind host (default {DEFAULT_HOST})")
    serve.add_argument(
        "--port", default=str(DEFAULT_PORT), help=f"Bind port 1..65535 (default {DEFAULT_PORT})"
    )
    serve.add_argument(
        "--allow-origin",
        dest="allow_origins",
        action="append",
        default=None,
        metavar="ORIGIN",
        help="Exact browser origin scheme://host[:port] allowed by CORS (repeatable).",
    )
    serve.add_argument(
        "--demo", dest="serve_demo", action="store_true", help="Offline synthetic data only."
    )
    serve.add_argument(
        "--scenario", dest="serve_scenario", choices=("healthy", "errors"), default=None
    )
    serve.add_argument(
        "--trust-proxy",
        action="store_true",
        help="Use the right-most X-Forwarded-For entry as the client address for "
        "failed-auth limiting (only behind a trusted reverse proxy).",
    )
    serve.add_argument(
        "--read-only",
        dest="serve_read_only",
        action="store_true",
        help="Disable account changes over HTTP (demo is always read-only).",
    )
    serve.add_argument("--debug-log", dest="serve_debug_log", metavar="PATH", default=None)
    serve.add_argument(
        "--debug-provider",
        dest="serve_debug_provider",
        action="append",
        choices=tuple(PROVIDER_NAMES),
        metavar="PROVIDER",
        default=None,
    )
    _keepalive_arguments(serve, prefix="serve_")
    token = api_actions.add_parser("token", help="Manage API bearer tokens")
    token_actions = token.add_subparsers(dest="token_action", required=True)
    create = token_actions.add_parser("create", help="Create a token; it is shown only once")
    create.add_argument("--label", default=None)
    token_actions.add_parser("list", help="List token IDs, labels and creation times")
    revoke = token_actions.add_parser("revoke", help="Revoke a token by ID")
    revoke.add_argument("token_id")


def check_keepalive_options(
    enabled: bool, names: list[str] | None, claude_mode: str | None, *, demo: bool
) -> None:
    if (names is not None or claude_mode is not None) and not enabled:
        raise CommandError("--keepalive-cli and --keepalive-claude-mode require --keepalive.")
    if enabled and demo:
        raise CommandError("--keepalive cannot be combined with --demo; it is live only.")


def validate_options(args: argparse.Namespace) -> None:
    if args.scenario is not None and not args.demo:
        raise CommandError("--scenario requires --demo.")
    if args.command is not None and args.demo:
        raise CommandError("--demo cannot be combined with account commands.")
    if args.debug_provider is not None and args.debug_log is None:
        raise CommandError("--debug-provider requires --debug-log.")
    if args.debug_log is not None and args.demo:
        raise CommandError("--debug-log cannot be combined with --demo.")
    if args.debug_log is not None and args.command is not None:
        raise CommandError(
            "--debug-log applies only to the live dashboard; use usage api serve --debug-log."
        )
    dashboard_api_options = (
        args.api_host is not None
        or args.api_port is not None
        or args.dashboard_allow_origins is not None
        or args.dashboard_trust_proxy
        or args.dashboard_read_only
    )
    keepalive_options = (
        args.keepalive or args.keepalive_cli is not None or args.keepalive_claude_mode is not None
    )
    if args.command is not None and (args.api or dashboard_api_options or keepalive_options):
        raise CommandError(
            "--api, --allow-origin, --trust-proxy, --read-only and --keepalive options "
            "before a command apply only to the dashboard; use usage api serve options "
            "instead."
        )
    if dashboard_api_options and not args.api:
        raise CommandError(
            "--api-host, --api-port, --allow-origin, --trust-proxy and --read-only require --api."
        )
