"""Uvicorn integration. The standalone host owns signals, the embedded host leaves them to Textual."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import signal
import socket
import sys
import threading
from collections.abc import Sequence
from typing import Any

import uvicorn

from cli_usage_api.api import UsageApi
from cli_usage_api.domain import (
    Msg,
    msg,
)
from cli_usage_api.i18n import normalize_language, t


class _Server(uvicorn.Server):
    """Graceful SIGINT/SIGTERM shutdown without re-raising the signal afterward.

    Repeated signals do not force-exit: shutdown is already bounded by the
    graceful-shutdown timeout and the scheduler's bounded stop.
    """

    def handle_exit(self, sig, frame) -> None:
        self.should_exit = True

    @contextlib.contextmanager
    def capture_signals(self):
        if threading.current_thread() is not threading.main_thread():
            yield
            return
        handled = (signal.SIGINT, signal.SIGTERM)
        original = {sig: signal.signal(sig, self.handle_exit) for sig in handled}
        try:
            yield
        finally:
            for sig, handler in original.items():
                signal.signal(sig, handler)


class ServeError(RuntimeError):
    """The server or its usage source failed to start; carries no detail."""


class BindError(OSError):
    """The listening socket could not be created; carries no OS detail."""


class AddressInUseError(BindError):
    """The requested host/port is already in use (EADDRINUSE)."""


def bind_socket(host: str, port: int) -> socket.socket:
    """Bind one listening socket for ``host``.

    ``localhost`` is bound explicitly as IPv4 ``127.0.0.1``: resolvers commonly
    list ``::1`` first, and the IPv6 socket is ``IPV6_V6ONLY``, so clients using
    ``127.0.0.1`` could not connect. Use ``--host ::1`` for IPv6 loopback.
    """
    if host.casefold() == "localhost":
        host = "127.0.0.1"
    try:
        infos = socket.getaddrinfo(
            host.strip("[]"), port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE
        )
        family, _, _, _, address = infos[0]
        sock = socket.socket(family, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                sock.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            sock.bind(address)
            sock.listen(128)
            sock.setblocking(False)
            sock.set_inheritable(True)
        except BaseException:
            sock.close()
            raise
        return sock
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            raise AddressInUseError from None
        raise BindError from None
    except (IndexError, UnicodeError):
        raise BindError from None


def harden_process() -> None:
    """Best-effort: keep session-only secrets out of core dumps; errors are ignored."""
    with contextlib.suppress(Exception):
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if sys.platform.startswith("linux"):
        with contextlib.suppress(Exception):
            import ctypes

            pr_set_dumpable = 4
            ctypes.CDLL(None, use_errno=True).prctl(pr_set_dumpable, 0, 0, 0, 0)


async def serve(app: UsageApi, sock: socket.socket, services: Sequence[Any] = ()) -> None:
    """Serve on a pre-bound socket in this loop; always stop the source afterward.

    ``services`` (``async start(None)``/``async stop()``, e.g. keepalive) run in the
    same loop and stop before the usage source. Account operations start (one
    secure-backend probe, off the loop) before binding and close before the hub.
    """
    harden_process()
    config = uvicorn.Config(
        app,
        lifespan="on",
        server_header=False,
        proxy_headers=False,
        access_log=False,
        log_level="warning",
        date_header=True,
        timeout_graceful_shutdown=5,
    )
    server = _Server(config)
    started = []
    try:
        if app.operations is not None:
            await app.operations.start()
        for service in services:
            await service.start(None)
            started.append(service)
        await server.serve(sockets=[sock])
    except SystemExit:
        # uvicorn calls sys.exit(STARTUP_FAILURE) when lifespan startup fails;
        # surface our curated error instead. Any other exit propagates.
        if not app.startup_failed:
            raise
    finally:
        for service in reversed(started):
            with contextlib.suppress(Exception):
                await service.stop()
        sock.close()
        if app.operations is not None:
            with contextlib.suppress(Exception):
                await app.operations.aclose()
        await app.hub.stop()
    if app.startup_failed:
        raise ServeError


_UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access", "uvicorn.asgi")


def silence_uvicorn_logging() -> None:
    """The TUI owns the terminal: uvicorn records must never reach stderr.

    Without handlers, records would propagate to the root logger and Python's
    last-resort handler would print warnings over the dashboard.
    """
    for name in _UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        if not any(isinstance(handler, logging.NullHandler) for handler in logger.handlers):
            logger.addHandler(logging.NullHandler())
        logger.propagate = False
        logger.setLevel(logging.CRITICAL + 1)


class _EmbeddedUvicorn(uvicorn.Server):
    """No signal handlers: the host app (Textual) owns Ctrl-C and shutdown."""

    @contextlib.contextmanager
    def capture_signals(self):
        yield

    def handle_exit(self, sig, frame) -> None:
        self.should_exit = True


class EmbeddedServer:
    """Serve a ``UsageApi`` as a task in the dashboard's own event loop.

    The socket is bound by the caller before the TUI starts, so bind errors are
    reported before the terminal switches modes. Lifespan is off: the API never
    starts or stops the app's scheduler. A server failure is reported through
    ``on_failure``/the host app's notification, never by crashing the dashboard.
    """

    SHUTDOWN_SECONDS = 3.0

    def __init__(self, app: UsageApi, sock: socket.socket, *, address: str) -> None:
        self.api = app
        self.address = address
        self._sock = sock
        self._server: _EmbeddedUvicorn | None = None
        self._task: asyncio.Task | None = None
        self._stopping = False
        self.failed = False

    @property
    def note(self) -> Msg | None:
        if self.failed:
            return msg("service.api.stopped", address=self.address)
        if self._task is None or self._stopping:
            return None
        key = (
            "service.api.running_open"
            if self.api.auth_mode == "none"
            else "service.api.running_token"
        )
        return msg(key, address=self.address)

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self, host=None) -> None:
        if self._task is not None:
            raise RuntimeError("Embedded API already started.")
        silence_uvicorn_logging()
        if self.api.operations is not None:
            await self.api.operations.start()
        config = uvicorn.Config(
            self.api,
            lifespan="off",
            server_header=False,
            proxy_headers=False,
            access_log=False,
            log_config=None,
            log_level="critical",
            date_header=True,
            timeout_graceful_shutdown=2,
        )
        self._server = _EmbeddedUvicorn(config)
        self._task = asyncio.create_task(self._run(host), name="usage-embedded-api")
        # Let the listener attach (create_server on a pre-bound socket is immediate).
        for _ in range(50):
            if self._server.started or self._task.done():
                break
            await asyncio.sleep(0.01)

    async def _run(self, host) -> None:
        try:
            if self._server is not None:
                await self._server.serve(sockets=[self._sock])
        except asyncio.CancelledError:
            raise
        except (Exception, SystemExit):  # noqa: BLE001, S110 - uvicorn may sys.exit; never crash.
            pass
        if not self._stopping:
            self.failed = True
            with contextlib.suppress(Exception):
                self._sock.close()
            if host is not None:
                with contextlib.suppress(Exception):
                    host.notify(
                        t(
                            "service.api.crashed",
                            normalize_language(getattr(host, "language", "zh")),
                        ),
                        title="API",
                        severity="error",
                        timeout=30,
                    )

    async def stop(self) -> None:
        self._stopping = True
        try:
            if self._server is not None:
                self._server.should_exit = True
            if self._task is not None and not self._task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(self._task), self.SHUTDOWN_SECONDS)
                except TimeoutError:
                    if self._server is not None:
                        self._server.force_exit = True
                    self._task.cancel()
                    with contextlib.suppress(BaseException):
                        await self._task
        finally:
            self._sock.close()
            if self.api.operations is not None:
                with contextlib.suppress(Exception):
                    await self.api.operations.aclose()
            await self.api.hub.stop()
