"""Read-only, fixed-origin HTTP with a deliberately small safe error boundary."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from importlib.metadata import PackageNotFoundError, version

import httpx

from cli_usage_api import debuglog
from cli_usage_api.core.identity import is_cookie_value, is_header_token
from cli_usage_api.core.json_input import reject_constant
from cli_usage_api.domain import (
    DomainError,
    FetchState,
    ProviderId,
    ResolvedCredential,
    TransportError,
    openai_session_key,
    validate_credential_binding,
)

MAX_RESPONSE_BYTES = 1_048_576
TOTAL_TIMEOUT_SECONDS = 10.0
DEBUG_BODY_TIMEOUT_SECONDS = 2.0
CONNECT_TIMEOUT_SECONDS = 5.0
_ORGANIZATION_PATH = re.compile(r"/api/organizations/[A-Za-z0-9-]{1,64}/prepaid/credits")
CODEX_USAGE_PATH = "/backend-api/wham/usage"
GROK_BILLING_PATH = "/v1/billing?format=credits"
CONSOLE_ORGANIZATIONS_PATH = "/api/organizations"
CLAUDE_USAGE_PATH = "/api/oauth/usage"
CLAUDE_PROFILE_PATH = "/api/oauth/profile"
# Read-only prepaid balance; ``contracts/prepaid/credits`` (a purchase) never matches.
_CLAUDE_CREDITS_PATH = re.compile(
    r"/api/oauth/organizations/"
    r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})/prepaid/credits"
)
# GET only: POST on this same path purchases credits and is never callable here.
OPENAI_CREDIT_GRANTS_PATH = "/v1/dashboard/billing/credit_grants"
_ANTHROPIC_VERSION = "2023-06-01"
# Release-pinned from https://x.ai/cli/stable; never fetched at runtime.
_GROK_CLIENT_VERSION = "1.0.70"
_ORIGINS = {
    ProviderId.CLAUDE_SUBSCRIPTION: "https://api.anthropic.com",
    ProviderId.CLAUDE_PLATFORM: "https://platform.claude.com",
    ProviderId.GROK_SUBSCRIPTION: "https://cli-chat-proxy.grok.com",
    ProviderId.CODEX_SUBSCRIPTION: "https://chatgpt.com",
    ProviderId.OPENAI_PLATFORM: "https://api.openai.com",
}


def claude_credits_path(organization_id: str) -> str:
    """The prepaid-credits read path for an explicitly selected organization."""
    return f"/api/oauth/organizations/{organization_id}/prepaid/credits"


def _user_agent() -> str:
    try:
        installed_version = version("cli-usage-api")
    except PackageNotFoundError:
        installed_version = "0.1.0"
    return f"cli-usage-api/{installed_version}"


def _allowed_path(provider: ProviderId, path: str, credential: ResolvedCredential) -> bool:
    if not isinstance(path, str):
        return False
    if provider == ProviderId.CLAUDE_SUBSCRIPTION:
        if path in (CLAUDE_USAGE_PATH, CLAUDE_PROFILE_PATH):
            return True
        match = _CLAUDE_CREDITS_PATH.fullmatch(path)
        # The path organization is bound to the account's saved selection.
        return match is not None and match[1] == credential.organization_id
    if provider == ProviderId.OPENAI_PLATFORM:
        return path == OPENAI_CREDIT_GRANTS_PATH
    if provider == ProviderId.CODEX_SUBSCRIPTION:
        return path == CODEX_USAGE_PATH
    if provider == ProviderId.GROK_SUBSCRIPTION:
        return path == GROK_BILLING_PATH
    if provider == ProviderId.CLAUDE_PLATFORM:
        return path == CONSOLE_ORGANIZATIONS_PATH or _ORGANIZATION_PATH.fullmatch(path) is not None
    return False


def _retry_at(value: str | None, now: datetime) -> datetime | None:
    if value is None:
        return None
    value = value.strip()
    minimum = now + timedelta(seconds=60)
    if value and value.isascii() and value.isdecimal():
        # Avoid parsing arbitrarily large integers supplied by a hostile server.
        if len(value.lstrip("0")) > 12:
            return datetime.max.replace(tzinfo=UTC)
        seconds = int(value.lstrip("0") or "0")
        try:
            return max(minimum, now + timedelta(seconds=seconds))
        except OverflowError:
            return datetime.max.replace(tzinfo=UTC)
    try:
        deadline = parsedate_to_datetime(value)
        if deadline.tzinfo is not None:
            return max(minimum, deadline.astimezone(UTC))
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def _openai_error(decoded: object, status: int) -> TransportError | None:
    """Curated classification of an OpenAI dashboard error body; never echoes it.

    Session expiry is signalled by ``error.code``, not by status alone; an API key
    is rejected with a "must be made with a session key" message.
    """
    error = decoded.get("error") if isinstance(decoded, dict) else None
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    message = error.get("message")
    if code == "expired_session_key":
        return TransportError(FetchState.AUTH_REQUIRED, "credential_expired", status=status)
    if isinstance(message, str) and "must be made with a session key" in message[:4096]:
        return TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch", status=status)
    return None


class Transport:
    """Inject only the HTTP I/O boundary, never a configurable URL or client.

    Each read owns a fresh client, so upstream Set-Cookie values cannot influence
    later requests or another account. Construction performs no I/O.
    """

    def __init__(
        self,
        *,
        http_transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._http_transport = http_transport
        self._clock = clock or (lambda: datetime.now(UTC))

    def _headers(
        self, provider: ProviderId, path: str, credential: ResolvedCredential
    ) -> dict[str, str]:
        """Build the complete header set only for a bound, allowlisted GET."""
        binding_valid = True
        try:
            validate_credential_binding(provider, credential)
        except (DomainError, TypeError, ValueError):
            binding_valid = False
        if not binding_valid:
            raise TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")
        if not _allowed_path(provider, path, credential):
            raise TransportError(FetchState.PERMISSION_DENIED, "forbidden_request")
        if not is_header_token(credential.secret) or (
            provider == ProviderId.CLAUDE_PLATFORM and not is_cookie_value(credential.secret)
        ):
            raise TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")
        if credential.user_id is not None and not is_header_token(credential.user_id):
            raise TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")
        common = {
            "Accept": "application/json",
            "Accept-Encoding": "identity",
            "User-Agent": _user_agent(),
        }
        if provider == ProviderId.CLAUDE_PLATFORM:
            return {**common, "Cookie": f"sessionKey={credential.secret}"}

        headers: dict[str, str] = {}
        if provider == ProviderId.CODEX_SUBSCRIPTION:
            selected = credential.codex_account_id
            if (
                not isinstance(selected, str)
                or len(selected) > 256
                or not is_header_token(selected)
            ):
                raise TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")
            if credential.expires_at is not None and credential.expires_at <= self._clock():
                raise TransportError(FetchState.AUTH_REQUIRED, "credential_expired")
            headers["ChatGPT-Account-Id"] = selected
        elif provider == ProviderId.CLAUDE_SUBSCRIPTION:
            if path == CLAUDE_USAGE_PATH:
                headers["anthropic-beta"] = "oauth-2025-04-20"
            elif path == CLAUDE_PROFILE_PATH:
                headers["Cache-Control"] = "no-cache"
            else:
                # The allowlist already bound this path to the saved organization.
                if credential.organization_id is None:
                    raise TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")
                headers["anthropic-version"] = _ANTHROPIC_VERSION
                headers["x-organization-uuid"] = credential.organization_id
        elif provider == ProviderId.OPENAI_PLATFORM:
            try:
                bare = openai_session_key(credential.secret) == credential.secret
            except DomainError:
                bare = False
            organization = credential.organization_id
            if not bare or not isinstance(organization, str) or not is_header_token(organization):
                raise TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")
            headers["OpenAI-Organization"] = organization
        elif provider == ProviderId.GROK_SUBSCRIPTION:
            headers["x-xai-token-auth"] = "xai-grok-cli"
            headers["x-grok-client-version"] = _GROK_CLIENT_VERSION
            if credential.user_id is not None:
                headers["x-userid"] = credential.user_id
        else:
            raise TransportError(FetchState.PERMISSION_DENIED, "forbidden_request")
        return {**common, "Authorization": f"Bearer {credential.secret}", **headers}

    async def get_json(
        self, provider: ProviderId, path: str, *, credential: ResolvedCredential
    ) -> dict | list:
        headers = self._headers(provider, path, credential)
        scrub = (credential.secret, credential.user_id, credential.codex_account_id)
        # Raise outside exception handlers: even __context__ must not retain the
        # original upstream exception (which may contain credentials or bodies).
        error = None
        try:
            async with (
                asyncio.timeout(TOTAL_TIMEOUT_SECONDS) as deadline,
                httpx.AsyncClient(
                    transport=self._http_transport,
                    trust_env=False,
                    follow_redirects=False,
                    verify=True,
                    timeout=httpx.Timeout(TOTAL_TIMEOUT_SECONDS, connect=CONNECT_TIMEOUT_SECONDS),
                ) as client,
                client.stream("GET", _ORIGINS[provider] + path, headers=headers) as response,
            ):
                classify = provider == ProviderId.OPENAI_PLATFORM and (
                    400 <= response.status_code < 500 and response.status_code != 429
                )
                if not 200 <= response.status_code < 300 and (
                    classify or debuglog.enabled(provider)
                ):
                    # Classify from headers first; a failed body read cannot replace it.
                    try:
                        self._check_status(provider, path, response)
                    except TransportError as status_error:
                        decoded = await self._error_body(provider, path, response, scrub, deadline)
                        refined = _openai_error(decoded, response.status_code) if classify else None
                        raise (refined or status_error) from None
                self._check_status(provider, path, response)
                # Do not allow a compressed chunk to expand without a
                # bound inside httpx's automatic content decoder.
                encoding = response.headers.get("Content-Encoding", "identity")
                if encoding.strip().lower() != "identity":
                    raise TransportError(
                        FetchState.SCHEMA_ERROR,
                        "schema_error",
                        status=response.status_code,
                    )
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                        raise TransportError(
                            FetchState.SCHEMA_ERROR,
                            "response_too_large",
                            status=response.status_code,
                        )
                    body.extend(chunk)
                result = self._decode_response(provider, path, response.status_code, body, scrub)
                if result is None:
                    raise TransportError(
                        FetchState.SCHEMA_ERROR, "schema_error", status=response.status_code
                    )
                return result
        except TransportError as failure:
            error = failure
            debuglog.http_error(
                provider,
                path,
                code=failure.code,
                fetch_state=failure.fetch_state.value,
                status=failure.status,
            )
        except Exception as failure:  # noqa: BLE001 - Redact arbitrary transport failures.
            error = TransportError(FetchState.NETWORK_ERROR, "network_error")
            # Only the type name: exception text may contain URLs, headers or bodies.
            debuglog.http_error(
                provider,
                path,
                code=error.code,
                fetch_state=error.fetch_state.value,
                exception=type(failure).__name__,
            )
        raise error from None

    @staticmethod
    async def _error_body(
        provider: ProviderId,
        path: str,
        response: httpx.Response,
        scrub: tuple,
        deadline: asyncio.Timeout,
    ) -> dict | list | None:
        """Bounded best-effort read of a non-2xx body; failures keep the status error.

        Used for debug logging and OpenAI's curated error-code classification only.
        The read has its own deadline ending before the request's, so a slow body
        times out here instead of cancelling the request into a network error.
        """
        body = None
        loop = asyncio.get_running_loop()
        outer = deadline.when()
        limit = loop.time() + DEBUG_BODY_TIMEOUT_SECONDS
        if outer is not None:
            limit = min(limit, outer - 0.25)
        try:
            if response.headers.get("Content-Encoding", "identity").strip().lower() == "identity":
                body = bytearray()
                async with asyncio.timeout_at(limit):
                    async for chunk in response.aiter_bytes():
                        if len(body) + len(chunk) > MAX_RESPONSE_BYTES:
                            break
                        body.extend(chunk)
        except Exception:  # noqa: BLE001 - Best-effort diagnostics never change the result.
            body = None
        return Transport._decode_response(provider, path, response.status_code, body, scrub)

    @staticmethod
    def _decode_response(
        provider: ProviderId,
        path: str,
        status: int,
        body: bytearray | None,
        scrub: tuple,
    ) -> dict | list | None:
        """Decode once for both status paths, preserving the original wire precision."""
        result = None
        if body is not None:
            try:
                result = json.loads(body, parse_float=Decimal, parse_constant=reject_constant)
            except RecursionError:
                # The decoder can fail before the recursive redactor on some runtimes.
                # Never downgrade deeply nested JSON to plain-text redaction.
                result = debuglog.UNLOGGABLE_BODY
            except (ValueError, UnicodeError, InvalidOperation):
                pass
        debuglog.http_response(provider, path, status, body, decoded=result, scrub=scrub)
        return result if isinstance(result, (dict, list)) else None

    def _check_status(self, provider: ProviderId, path: str, response: httpx.Response) -> None:
        status = response.status_code
        if 200 <= status < 300:
            return
        if status == 401 or (
            status == 403
            and provider == ProviderId.CLAUDE_PLATFORM
            and path == CONSOLE_ORGANIZATIONS_PATH
        ):
            raise TransportError(FetchState.AUTH_REQUIRED, "auth_required", status=status)
        if status == 403:
            raise TransportError(FetchState.PERMISSION_DENIED, "permission_denied", status=status)
        if status == 429:
            raise TransportError(
                FetchState.RATE_LIMITED,
                "rate_limited",
                status=status,
                retry_at=_retry_at(response.headers.get("Retry-After"), self._clock()),
            )
        raise TransportError(FetchState.PROVIDER_ERROR, "provider_error", status=status)
