"""Endpoint validation, bearer requirements and headless server announcements."""

from __future__ import annotations

from collections.abc import Sequence

from cli_usage_api import api as api_server
from cli_usage_api.api import OriginError, is_loopback_host
from cli_usage_api.commands.arguments import CommandError, number_in_range
from cli_usage_api.operations import AccountOperations
from cli_usage_api.storage import ApiTokenStore


class ApiPlan:
    """Validated API endpoint and authentication policy, shared by both API modes."""

    def __init__(
        self,
        host: str,
        port_text: str,
        allow_origins: Sequence[str] | None,
        *,
        demo: bool,
        trust_proxy: bool,
        read_only: bool = False,
        options: tuple[str, str] = ("--host", "--port"),
    ) -> None:
        host_option, port_option = options
        if (
            not host
            or len(host) > 253
            or any(ord(char) <= 32 or ord(char) == 127 for char in host)
            or "/" in host
        ):
            raise CommandError(f"{host_option} must be a hostname or IP address.")
        port = number_in_range(
            port_text, 1, 65535, f"{port_option} must be an integer from 1 to 65535."
        )
        try:
            self.origins = tuple(
                dict.fromkeys(api_server.normalize_origin(item) for item in allow_origins or ())
            )
        except OriginError:
            raise CommandError(
                "--allow-origin must be an exact http(s) origin like https://app.example.com "
                "(scheme://host[:port]; no path, query, fragment or wildcard)."
            ) from None
        self.host = host
        self.port = port
        self.port_option = port_option
        self.host_option = host_option
        self.demo = demo
        self.trust_proxy = trust_proxy
        # Demo is always read-only; live writes are on unless --read-only.
        self.read_only = read_only or demo
        self.loopback = is_loopback_host(host)
        self.token_store: ApiTokenStore | None = None
        self.allow_unauthenticated = False

    def authorize(self) -> None:
        """Apply the token policy; live mode always requires at least one token."""
        token_store = ApiTokenStore()
        has_tokens = bool(token_store.load())
        # An unauthenticated loopback demo stays open only while zero tokens exist.
        self.allow_unauthenticated = self.demo and self.loopback
        if not has_tokens and not self.allow_unauthenticated:
            raise CommandError(
                "No API tokens configured; refusing to serve unauthenticated data. "
                "Create one in a terminal with usage api token create."
            )
        self.token_store = token_store

    def create_app(self, hub, operations: AccountOperations | None = None) -> api_server.UsageApi:
        return api_server.create_app(
            hub,
            self.token_store,
            self.origins,
            trust_proxy=self.trust_proxy,
            allow_unauthenticated=self.allow_unauthenticated,
            operations=None if self.read_only or self.demo else operations,
        )

    def bind(self):
        try:
            return api_server.bind_socket(self.host, self.port)
        except api_server.BindError as error:
            if isinstance(error, api_server.AddressInUseError):
                raise CommandError(
                    "Cannot listen: the requested host/port is already in use. "
                    f"Stop the other server or choose another {self.port_option}.",
                    3,
                ) from None
            raise CommandError(
                f"Cannot listen on the requested host/port. Check that {self.host_option} is "
                "a local address of this machine (localhost binds 127.0.0.1).",
                3,
            ) from None

    @property
    def address(self) -> str:
        shown = "127.0.0.1" if self.host.casefold() == "localhost" else self.host
        shown = f"[{shown}]" if ":" in shown and not shown.startswith("[") else shown
        return f"{shown}:{self.port}"


def serve_bound(plan: ApiPlan, hub, app, sock, services) -> int:
    origins, loopback = plan.origins, plan.loopback
    print(f"usage api serving {hub.mode} data on http://{plan.address} (Ctrl-C to stop).")
    if app.auth_mode == "none":
        print(
            "NOTICE: no API tokens configured; demo data is readable without authentication "
            "on this loopback address only until a token is created (then a bearer token "
            "is required within seconds)."
        )
    else:
        print("Bearer token required. Token revocation applies within seconds.")
    if hub.mode == "live":
        writable = app.operations is not None
        if writable:
            print(
                f"{len(hub.accounts)} account(s) loaded. Account changes over the API are "
                "ENABLED for every API token (use --read-only to disable)."
            )
        else:
            print(f"{len(hub.accounts)} account(s) loaded. API is read-only (--read-only).")
        print("Credentials are resolved by the server process only.")
        if not hub.accounts:
            if writable:
                print(
                    "No accounts configured. Add accounts in the web UI or with usage accounts "
                    "add --provider ..."
                )
            else:
                print(
                    "No accounts configured. Add accounts with usage accounts add --provider "
                    "..., then restart serve."
                )
    if origins:
        print("Allowed browser origins: " + ", ".join(origins))
    elif not loopback:
        print(
            "NOTICE: no --allow-origin configured; browsers on other origins are blocked by "
            "CORS (curl and same-origin clients still work with a token)."
        )
    if services:
        print(
            "keepalive running for "
            + ", ".join(services[0].names)
            + "; log ~/.local/state/usage-keepalive/keepalive.log"
        )
    try:
        api_server.run(app, sock, services)
    except api_server.ServeError:
        raise CommandError("API server failed to start its usage source.", 3) from None
    print("usage api stopped.")
    return 0
