"""HTTP write preconditions and bounded streaming JSON input."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from starlette.datastructures import Headers
from starlette.types import Receive

from cli_usage_api.core.json_input import strict_json
from cli_usage_api.management.validation import OperationError

_IF_MATCH = re.compile(r'"?([0-9a-f]{32})"?')


class Disconnected(Exception):
    """The client went away while its body was read; no response is sent."""


def _content_type_ok(headers: Headers) -> bool:
    values = headers.getlist("content-type")
    if len(values) != 1:
        return False
    media, *params = (part.strip() for part in values[0].split(";"))
    if media.casefold() != "application/json" or len(params) > 1:
        return False
    return not params or params[0].casefold().replace(" ", "") == "charset=utf-8"


def _has_surrogates(value: object) -> bool:
    """Iteratively scan parsed JSON (keys too) for lone surrogates."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if any("\ud800" <= char <= "\udfff" for char in item):
                return True
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    return False


def parse_json_body(raw: bytes) -> dict[str, Any]:
    """Strict UTF-8 JSON object: no duplicate keys, NaN/Infinity, deep nesting or surrogates.

    The parser exception (whose ``doc`` holds the body) is discarded, never chained.
    """
    try:
        value = strict_json(raw.decode("utf-8"))
    except (ValueError, UnicodeError, RecursionError):
        value = None
    if not isinstance(value, dict) or _has_surrogates(value):
        raise OperationError(400, "invalid_request")
    return value


def if_match(headers: Headers) -> str:
    values = headers.getlist("if-match")
    if not values:
        raise OperationError(428, "precondition_required")
    match = _IF_MATCH.fullmatch(values[0].strip()) if len(values) == 1 else None
    value = values[0].strip()
    if match is None or (value.startswith('"') != value.endswith('"')):
        raise OperationError(400, "invalid_request")
    return match.group(1)


async def read_body(
    receive: Receive, headers: Headers, *, empty: bool, max_bytes: int, timeout: float
) -> bytes:
    if not empty and not _content_type_ok(headers):
        raise OperationError(415, "unsupported_media_type")
    lengths = headers.getlist("content-length")
    if len(lengths) > 1:
        raise OperationError(400, "invalid_request")
    if lengths:
        text = lengths[0].strip()
        if not text.isascii() or not text.isdigit():
            raise OperationError(400, "invalid_request")
        # Bound conversion even for an arbitrarily long decimal header.
        digits = text.lstrip("0") or "0"
        if len(digits) > len(str(max_bytes)) or int(digits) > max_bytes:
            raise OperationError(413, "payload_too_large")
    body = bytearray()
    try:
        async with asyncio.timeout(timeout):
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    raise Disconnected
                if message["type"] != "http.request":
                    continue
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > max_bytes:
                    raise OperationError(413, "payload_too_large")
                body.extend(chunk)
                if not message.get("more_body", False):
                    break
    except TimeoutError:
        raise OperationError(408, "request_timeout") from None
    if empty and body:
        raise OperationError(400, "invalid_request")
    return bytes(body)
