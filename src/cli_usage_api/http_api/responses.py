"""Every HTTP reply, including failures, uses one JSON and security-header boundary."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from starlette.types import Send

from cli_usage_api.http_api.routes import ALL_METHODS
from cli_usage_api.management.validation import OperationError

_SECURITY_HEADERS = (
    (b"cache-control", b"no-store"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'"),
)


@dataclass(frozen=True, slots=True)
class Reply:
    status: int
    payload: dict[str, Any] | None = None
    extra: tuple[tuple[bytes, bytes], ...] = ()

    async def send(self, send: Send, method: str, origin: str | None = None) -> None:
        payload = self.payload
        body = (
            b""
            if payload is None
            else json.dumps(
                payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
        )
        headers = [*_SECURITY_HEADERS, (b"vary", b"Origin"), *self.extra]
        if payload is not None:
            headers.append((b"content-type", b"application/json; charset=utf-8"))
        headers.append((b"content-length", str(len(body)).encode("ascii")))
        if origin is not None:
            headers.append((b"access-control-allow-origin", origin.encode("ascii")))
            # Let the frontend read rate-limit and challenge headers cross-origin.
            headers.append((b"access-control-expose-headers", b"Retry-After, WWW-Authenticate"))
        await send({"type": "http.response.start", "status": self.status, "headers": headers})
        await send({"type": "http.response.body", "body": b"" if method == "HEAD" else body})


def not_allowed(allow: str) -> Reply:
    return Reply(405, {"error": "method_not_allowed"}, ((b"allow", allow.encode("ascii")),))


def preflight(has_origin: bool, origin: str | None) -> Reply:
    if not has_origin:
        return Reply(204, extra=((b"allow", ALL_METHODS.encode("ascii")),))
    if origin is None:
        return Reply(403, {"error": "forbidden_origin"})
    # Even read-only hosts advertise all methods, for a browser-readable 403.
    return Reply(
        204,
        extra=(
            (b"access-control-allow-headers", b"Authorization, Content-Type, If-Match"),
            (b"access-control-allow-methods", ALL_METHODS.encode("ascii")),
            (b"access-control-max-age", b"600"),
        ),
    )


def write_error(error: OperationError) -> Reply:
    body: dict[str, Any] = {"error": error.code}
    if error.retry_after is None:
        return Reply(error.status, body)
    body["retry_after"] = error.retry_after
    return Reply(error.status, body, ((b"retry-after", str(error.retry_after).encode("ascii")),))
