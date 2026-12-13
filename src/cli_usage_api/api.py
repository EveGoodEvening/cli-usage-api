"""Token-authenticated HTTP API over published usage snapshots and account config.

The API exposes nonsecret account metadata and the latest in-memory snapshot per
account; it never reveals credential references, paths, selectors or
organization IDs. Every response uses the same JSON boundary with fixed error codes and security
headers. Account writes are on by default for live token-authenticated serving
and opt-out via ``--read-only`` (demo is always read-only). Request bodies are
read only on authenticated, writable routes: bounded in size and time, strict
JSON, never echoed.

Bearer tokens are compared by SHA-256 digest with ``hmac.compare_digest`` over
every stored digest. The token file is re-checked (one no-follow stat at most
once per second) so creation and revocation apply without a restart; a token
file that cannot be read fails closed. A valid token is verified first and
never touches the failed-authentication limiter, so unauthenticated traffic
cannot lock out token holders; only missing or invalid tokens are limited per
client and globally with bounded memory.

An explicitly allowed unauthenticated demo (loopback only, decided by the CLI)
stays open only while the token file is readable and holds zero tokens; creating
a token switches the running server to bearer authentication within a second.

One-process mode (``usage --api``) embeds the same ASGI app in the dashboard's
event loop: ``AppHub`` mirrors the snapshots and account list the TUI shows (so a
TUI session-only credential feeds the API through the one scheduler), and
``EmbeddedServer`` serves it on a pre-bound socket without signal handlers or
terminal logging. Writes drive the host (``SnapshotHub`` or ``UsageApp``) through
``AccountOperations``, which may reconfigure the scheduler via the host's
``accounts_changed``/``reconnect``; the API never starts or stops the scheduler.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac  # noqa: F401 - expose the same digest module used by the verifier
import socket
import time
from collections.abc import Iterable, Sequence
from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any

from starlette.datastructures import Headers
from starlette.types import Receive, Scope, Send

from cli_usage_api.demo import DemoSource
from cli_usage_api.domain import SCHEMA_VERSION, Account, Msg, Snapshot, format_timestamp, msg
from cli_usage_api.http_api import routes
from cli_usage_api.http_api.access import (
    FAILURE_WINDOW_SECONDS,
    GLOBAL_FAILURES,
    MAX_TOKEN_LENGTH,
    MAX_TRACKED_CLIENTS,
    PER_CLIENT_FAILURES,
    TOKEN_RELOAD_SECONDS,
    Clock,
    FailureLimiter,
    OriginError,
    TokenVerifier,
    bearer,
    is_loopback_host,
    normalize_origin,
)
from cli_usage_api.http_api.access import client_key as _client_key
from cli_usage_api.http_api.hubs import (
    AppHub,
    SnapshotHub,
    SnapshotSource,
    account_view,
    dashboard_view,
    live_hub,
)
from cli_usage_api.http_api.requests import Disconnected, if_match, parse_json_body, read_body
from cli_usage_api.http_api.responses import Reply, not_allowed, preflight, write_error
from cli_usage_api.http_api.routes import KNOWN_METHODS
from cli_usage_api.i18n import normalize_language, t
from cli_usage_api.observations import credential_identity, freshness
from cli_usage_api.operations import (
    UUID_PATTERN,
    AccountOperations,
    MutationResult,
    OperationError,
    config_view,
)
from cli_usage_api.storage import API_TOKEN_PREFIX, ApiTokenStore, ConfigError, api_token_digest

if TYPE_CHECKING:
    from cli_usage_api.http_api.server import (
        AddressInUseError,
        BindError,
        EmbeddedServer,
        ServeError,
        bind_socket,
        harden_process,
        silence_uvicorn_logging,
    )

__all__ = [
    "API_TOKEN_PREFIX",
    "BODY_TIMEOUT_SECONDS",
    "DEFAULT_HOST",
    "DEFAULT_PORT",
    "FAILURE_WINDOW_SECONDS",
    "GLOBAL_FAILURES",
    "KNOWN_METHODS",
    "MAX_BODY_BYTES",
    "MAX_PATH_LENGTH",
    "MAX_TOKEN_LENGTH",
    "MAX_TRACKED_CLIENTS",
    "PER_CLIENT_FAILURES",
    "SCHEMA_VERSION",
    "TOKEN_RELOAD_SECONDS",
    "UUID_PATTERN",
    "Account",
    "AccountOperations",
    "AddressInUseError",
    "ApiTokenStore",
    "AppHub",
    "BindError",
    "Clock",
    "ConfigError",
    "DemoSource",
    "EmbeddedServer",
    "FailureLimiter",
    "Msg",
    "MutationResult",
    "OperationError",
    "OriginError",
    "ServeError",
    "Snapshot",
    "SnapshotHub",
    "SnapshotSource",
    "TokenVerifier",
    "UsageApi",
    "account_view",
    "api_token_digest",
    "bind_socket",
    "config_view",
    "create_app",
    "credential_identity",
    "demo_hub",
    "format_timestamp",
    "freshness",
    "harden_process",
    "is_loopback_host",
    "live_hub",
    "msg",
    "normalize_language",
    "normalize_origin",
    "package_version",
    "parse_json_body",
    "run",
    "serve",
    "silence_uvicorn_logging",
    "t",
]

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
MAX_PATH_LENGTH = 512
MAX_BODY_BYTES = 65_536
BODY_TIMEOUT_SECONDS = 10.0


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__))


def __getattr__(name: str):
    """The ASGI application and its clients can run without loading Uvicorn."""
    if name in {
        "AddressInUseError",
        "BindError",
        "EmbeddedServer",
        "ServeError",
        "bind_socket",
        "harden_process",
        "silence_uvicorn_logging",
    }:
        from cli_usage_api.http_api import server

        return getattr(server, name)
    raise AttributeError(name)


def package_version() -> str:
    try:
        return version("cli-usage-api")
    except PackageNotFoundError:
        return "0.0.0"


def demo_hub(scenario: str = "healthy", *, monotonic: Clock = time.monotonic) -> SnapshotHub:
    """Packaged synthetic data only; no account config, credentials or transport.

    Demo time is the fixture clock, advanced by elapsed process time purely for
    presentation (like the TUI's countdown tick); it never fabricates refreshes.
    """
    source = DemoSource(scenario=scenario, publish=lambda snapshot: hub.publish(snapshot))
    last = [monotonic()]

    def now() -> datetime:
        current = monotonic()
        if current > last[0]:
            source.tick(current - last[0])
            last[0] = current
        return source.clock.now()

    hub = SnapshotHub(
        mode="demo",
        accounts=source.accounts,
        source_factory=lambda publish: source,
        now=now,
    )
    return hub


class UsageApi:
    """Single dispatch ASGI application; every response is a Reply."""

    def __init__(
        self,
        hub: SnapshotHub | AppHub,
        *,
        verifier: TokenVerifier | None,
        allowed_origins: Iterable[str] = (),
        trust_proxy: bool = False,
        limiter: FailureLimiter | None = None,
        allow_unauthenticated: bool = False,
        operations: AccountOperations | None = None,
    ) -> None:
        if (verifier is None or allow_unauthenticated) and hub.mode != "demo":
            raise ValueError("Live API mode requires token authentication.")
        if operations is not None and hub.mode != "live":
            raise ValueError("Demo API mode is always read-only.")
        self.hub = hub
        self.verifier = verifier
        self.allow_unauthenticated = allow_unauthenticated
        self.allowed_origins = frozenset(normalize_origin(item) for item in allowed_origins)
        self.trust_proxy = trust_proxy
        self.limiter = limiter if limiter is not None else FailureLimiter()
        self.operations = operations
        self.version = package_version()
        self.startup_failed = False

    @property
    def auth_mode(self) -> str:
        """Current mode; an allowed unauthenticated demo turns "token" once one exists."""
        return "none" if self._anonymous() else "token"

    def _anonymous(self) -> bool:
        if self.verifier is None:
            return True
        return self.allow_unauthenticated and self.verifier.anonymous_allowed()

    def _writer(self, anonymous: bool) -> AccountOperations | None:
        """Return the write capability for this request, before reading its body."""
        return self.operations if self.hub.mode == "live" and not anonymous else None

    @staticmethod
    def _capabilities(writer: AccountOperations | None) -> dict[str, bool]:
        return {
            "writable": writer is not None,
            # Cached at operations start / after relevant writes; never probed here.
            "secure_store_available": writer is not None and bool(writer.secure_store_available),
        }

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(receive, send)
        elif scope["type"] == "http":
            await self._http(scope, receive, send)

    async def _lifespan(self, receive: Receive, send: Send) -> None:
        while True:
            message = await receive()
            if message["type"] == "lifespan.startup":
                try:
                    await self.hub.start()
                except Exception:  # noqa: BLE001 - Never log arbitrary source exceptions.
                    self.startup_failed = True
                    await send(
                        {"type": "lifespan.startup.failed", "message": "Usage source failed."}
                    )
                    return
                await send({"type": "lifespan.startup.complete"})
            elif message["type"] == "lifespan.shutdown":
                if self.operations is not None:
                    # Finish outstanding commits and drop temporary refs first.
                    with contextlib.suppress(Exception):
                        await self.operations.aclose()
                with contextlib.suppress(Exception):
                    await self.hub.stop()
                await send({"type": "lifespan.shutdown.complete"})
                return

    def _cors_origin(self, headers: Headers) -> str | None:
        values = headers.getlist("origin")
        if len(values) != 1:
            return None
        try:
            origin = normalize_origin(values[0])
        except OriginError:
            return None
        return values[0] if origin in self.allowed_origins and origin == values[0] else None

    async def _http(self, scope: Scope, receive: Receive, send: Send) -> None:
        method = scope.get("method", "GET")
        started = False

        async def tracked(message) -> None:
            nonlocal started
            started = True
            await send(message)

        try:
            headers = Headers(scope=scope)
            origin = self._cors_origin(headers)
            reply = await self._dispatch(scope, method, headers, origin, receive)
            await reply.send(tracked, method, origin)
        except Disconnected:
            return
        except Exception:  # noqa: BLE001 - Curated body; never echo exception text.
            if not started:
                await Reply(500, {"error": "internal_error"}).send(send, method)

    def _auth_failure(self, scope: Scope, headers: Headers) -> Reply | None:
        # Valid tokens bypass the failure limiter even when it is saturated.
        if self.verifier is not None and self.verifier.verify(bearer(headers)):
            return None
        key = _client_key(scope, headers, self.trust_proxy)
        retry = self.limiter.retry_after(key)
        if retry is not None:
            return Reply(
                429, {"error": "rate_limited"}, ((b"retry-after", str(retry).encode("ascii")),)
            )
        self.limiter.record(key)
        return Reply(401, {"error": "unauthorized"}, ((b"www-authenticate", b"Bearer"),))

    async def _dispatch(
        self, scope: Scope, method: str, headers: Headers, origin: str | None, receive: Receive
    ) -> Reply:
        """Public preflight/health, then auth, route, write permission, then body."""
        if method == "OPTIONS":
            return preflight("origin" in headers, origin)
        if method not in KNOWN_METHODS:
            return not_allowed(routes.ALL_METHODS)
        path = scope.get("path", "")
        if len(path) > MAX_PATH_LENGTH or len(scope.get("raw_path") or b"") > MAX_PATH_LENGTH:
            return Reply(404, {"error": "not_found"})
        if path == "/healthz":
            if method in {"GET", "HEAD"}:
                return Reply(200, {"status": "ok"})
            return not_allowed(routes.READ_METHODS)

        anonymous = self._anonymous()
        if not anonymous:
            failure = self._auth_failure(scope, headers)
            if failure is not None:
                return failure
        match = routes.resolve(path, method)
        if match.route is None:
            if match.allow is not None:
                return not_allowed(match.allow)
            return Reply(404, {"error": "not_found"})
        if method not in routes.WRITE_METHODS:
            payload = self._read_route(match.route, match.account_id, anonymous)
            return (
                Reply(200, payload) if payload is not None else Reply(404, {"error": "not_found"})
            )
        writer = self._writer(anonymous)
        if writer is None:
            return Reply(403, {"error": "read_only"})
        try:
            status, payload = await self._write_route(
                match.route, match.account_id, receive, headers, writer
            )
            return Reply(status, payload)
        except OperationError as error:
            return write_error(error)

    def _read_route(
        self, route: str, account_id: str | None, anonymous: bool
    ) -> dict[str, Any] | None:
        hub = self.hub
        writer = self._writer(anonymous)
        if route == "session":
            return {
                "mode": hub.mode,
                "version": self.version,
                "server_time": format_timestamp(hub.now()),
                "auth": "none" if anonymous else "token",
                "capabilities": self._capabilities(writer),
            }
        if route == "dashboard":
            return dashboard_view(hub)
        if route == "accounts":
            view = writer.config_view if writer is not None else config_view
            return {
                "accounts": [view(account) for account in hub.accounts],
                "capabilities": self._capabilities(writer),
            }
        for account in hub.accounts:
            if account.id == account_id:
                return account_view(hub, account, hub.now())
        return None

    def _mutation(self, result: MutationResult, writer: AccountOperations) -> dict[str, Any]:
        return {
            "account": None if result.account is None else writer.config_view(result.account),
            "accounts": [writer.config_view(account) for account in result.accounts],
            "capabilities": self._capabilities(writer),
            "warning": result.warning,
        }

    async def _write_route(
        self,
        route: str,
        account_id: str | None,
        receive: Receive,
        headers: Headers,
        operations: AccountOperations,
    ) -> tuple[int, dict[str, Any]]:
        raw = await read_body(
            receive,
            headers,
            empty=route in routes.NO_BODY_ROUTES,
            max_bytes=MAX_BODY_BYTES,
            timeout=BODY_TIMEOUT_SECONDS,
        )
        if route == "reconnect" and account_id is not None:
            await operations.reconnect(account_id)
            return 200, {"status": "queued"}
        if route == "remove" and account_id is not None:
            result = await operations.remove(account_id, if_match(headers))
            return 200, self._mutation(result, operations)
        body = parse_json_body(raw)
        del raw
        try:
            if route == "prepare":
                return 200, await operations.prepare(body)
            if route == "create":
                return 201, self._mutation(await operations.create(body), operations)
            if route == "order":
                return 200, self._mutation(await operations.reorder(body), operations)
            if route != "update" or account_id is None:
                raise OperationError(404, "not_found")
            result = await operations.update(account_id, if_match(headers), body)
            return 200, self._mutation(result, operations)
        finally:
            # The body may hold a secret; drop it as soon as the handler returns.
            body.clear()


def create_app(
    hub: SnapshotHub | AppHub,
    token_store: ApiTokenStore | None,
    allowed_origins: Iterable[str] = (),
    *,
    trust_proxy: bool = False,
    limiter: FailureLimiter | None = None,
    monotonic: Clock = time.monotonic,
    allow_unauthenticated: bool = False,
    operations: AccountOperations | None = None,
) -> UsageApi:
    """Build the ASGI app.

    ``token_store=None`` means permanently unauthenticated reads (demo only).
    ``allow_unauthenticated=True`` (demo only) serves without authentication
    only while ``token_store`` holds zero tokens, rechecked on reload.
    ``operations`` enables account writes (live only; ``None`` is read-only).
    """
    verifier = None if token_store is None else TokenVerifier(token_store, monotonic=monotonic)
    return UsageApi(
        hub,
        verifier=verifier,
        allowed_origins=allowed_origins,
        trust_proxy=trust_proxy,
        limiter=limiter if limiter is not None else FailureLimiter(monotonic=monotonic),
        allow_unauthenticated=allow_unauthenticated,
        operations=operations,
    )


async def serve(app: UsageApi, sock: socket.socket, services: Sequence[Any] = ()) -> None:
    """Serve the application and its optional services on a pre-bound socket."""
    from cli_usage_api.http_api import server

    await server.serve(app, sock, services)


def run(app: UsageApi, sock: socket.socket, services: Sequence[Any] = ()) -> None:
    asyncio.run(serve(app, sock, services))
