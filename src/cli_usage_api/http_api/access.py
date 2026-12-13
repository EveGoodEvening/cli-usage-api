"""Exact origins, bearer verification and failed-authentication throttling."""

from __future__ import annotations

import hmac
import ipaddress
import math
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Protocol
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.types import Scope

from cli_usage_api.storage import (
    API_TOKEN_PREFIX,
    ApiTokenStore,
    ConfigError,
    api_token_digest,
)

MAX_TOKEN_LENGTH = 256
FAILURE_WINDOW_SECONDS = 60.0
PER_CLIENT_FAILURES = 10
GLOBAL_FAILURES = 100
MAX_TRACKED_CLIENTS = 10_000
TOKEN_RELOAD_SECONDS = 1.0

_TOKEN_SHAPE = re.compile(r"[A-Za-z0-9_-]+")
_HOST_LABELS = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?")


class OriginError(ValueError):
    """A configured CORS origin is not an exact http(s) origin."""


def normalize_origin(value: str) -> str:
    """Return the serialized ``scheme://host[:port]`` origin or raise OriginError.

    Scheme and host are lowercased and default ports dropped, matching how
    browsers serialize the Origin header. Paths, queries, fragments, user info,
    wildcards and the opaque ``null`` origin are rejected.
    """
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 2048
        or "*" in value
        or any(ord(char) <= 32 or ord(char) == 127 or char == "\\" for char in value)
    ):
        raise OriginError
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise OriginError from None
    scheme = parts.scheme.lower()
    if (
        scheme not in {"http", "https"}
        or parts.path
        or parts.query
        or parts.fragment
        or "?" in value
        or "#" in value
        or parts.username is not None
        or parts.password is not None
        or "@" in parts.netloc
        or not parts.hostname
    ):
        raise OriginError
    host = parts.hostname.lower()
    if ":" in host:
        try:
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        except ValueError:
            raise OriginError from None
    elif not _HOST_LABELS.fullmatch(host) or ".." in host or len(host) > 253:
        raise OriginError
    if port is not None and port != {"http": 80, "https": 443}[scheme]:
        if not 1 <= port <= 65535:
            raise OriginError
        return f"{scheme}://{host}:{port}"
    return f"{scheme}://{host}"


def is_loopback_host(host: str) -> bool:
    if host.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


class Clock(Protocol):
    def __call__(self) -> float: ...


class TokenVerifier:
    """Constant-time digest matching with cheap, fail-closed reload on file change."""

    def __init__(self, store: ApiTokenStore, *, monotonic: Clock = time.monotonic) -> None:
        self._store = store
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._digests: tuple[bytes, ...] = ()
        self._signature: object = object()
        self._checked: float | None = None
        self._empty = False
        self._reload(force=True)

    @property
    def count(self) -> int:
        return len(self._digests)

    def anonymous_allowed(self) -> bool:
        """True only while the token file was read successfully and holds no tokens.

        An unreadable token file is fail-closed, never "no tokens".
        """
        with self._lock:
            self._reload()
            return self._empty

    def _reload(self, *, force: bool = False) -> None:
        now = self._monotonic()
        if not force and self._checked is not None and now - self._checked < TOKEN_RELOAD_SECONDS:
            return
        self._checked = now
        signature = self._store.signature()
        if not force and signature == self._signature:
            return
        try:
            tokens = self._store.load()
        except ConfigError:
            # Fail closed and retry on the next check, even without a new signature.
            self._digests = ()
            self._signature = object()
            self._empty = False
            return
        self._digests = tuple(bytes.fromhex(item.sha256) for item in tokens)
        self._empty = not self._digests
        self._signature = signature

    def verify(self, token: str | None) -> bool:
        with self._lock:
            self._reload()
            digests = self._digests
        presented = bytes.fromhex(api_token_digest(token if isinstance(token, str) else ""))
        matched = False
        for digest in digests:
            matched |= hmac.compare_digest(presented, digest)
        return (
            matched
            and isinstance(token, str)
            and token.startswith(API_TOKEN_PREFIX)
            and len(token) <= MAX_TOKEN_LENGTH
            and _TOKEN_SHAPE.fullmatch(token[len(API_TOKEN_PREFIX) :]) is not None
        )


class FailureLimiter:
    """Sliding-window failed-authentication limits with bounded client tracking."""

    def __init__(
        self,
        *,
        monotonic: Clock = time.monotonic,
        per_client: int = PER_CLIENT_FAILURES,
        global_limit: int = GLOBAL_FAILURES,
        window: float = FAILURE_WINDOW_SECONDS,
        max_clients: int = MAX_TRACKED_CLIENTS,
    ) -> None:
        self._monotonic = monotonic
        self._per_client = per_client
        self._global_limit = global_limit
        self._window = window
        self._max_clients = max_clients
        self._clients: OrderedDict[str, deque[float]] = OrderedDict()
        self._global: deque[float] = deque()

    def _prune(self, events: deque[float], now: float) -> None:
        while events and events[0] <= now - self._window:
            events.popleft()

    def _retry(self, events: deque[float], now: float) -> int:
        return max(1, math.ceil(events[0] + self._window - now))

    def retry_after(self, key: str) -> int | None:
        """Seconds until another attempt is accepted, or None when not limited."""
        now = self._monotonic()
        self._prune(self._global, now)
        events = self._clients.get(key)
        if events is not None:
            self._prune(events, now)
            if not events:
                del self._clients[key]
            elif len(events) >= self._per_client:
                return self._retry(events, now)
        if len(self._global) >= self._global_limit:
            return self._retry(self._global, now)
        return None

    def record(self, key: str) -> None:
        now = self._monotonic()
        events = self._clients.pop(key, None)
        if events is None:
            events = deque()
            while len(self._clients) >= self._max_clients:
                self._clients.popitem(last=False)
        self._prune(events, now)
        events.append(now)
        self._clients[key] = events
        self._global.append(now)
        self._prune(self._global, now)

    @property
    def tracked_clients(self) -> int:
        return len(self._clients)


def client_key(scope: Scope, headers: Headers, trust_proxy: bool) -> str:
    if trust_proxy:
        values = ",".join(headers.getlist("x-forwarded-for"))
        entries = [entry.strip() for entry in values.split(",") if entry.strip()]
        if entries:
            try:
                return ipaddress.ip_address(entries[-1]).compressed
            except ValueError:
                pass
    client = scope.get("client")
    if client and isinstance(client[0], str):
        return client[0]
    return "unknown"


def bearer(headers: Headers) -> str | None:
    values = headers.getlist("authorization")
    if len(values) != 1:
        return None
    scheme, _, token = values[0].partition(" ")
    if scheme.casefold() != "bearer" or not token or len(token) > MAX_TOKEN_LENGTH:
        return None
    return token.strip(" ") or None
