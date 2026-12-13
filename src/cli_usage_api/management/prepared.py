"""Short-lived, single-host account choices and their credential lifetimes."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import secrets
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from cli_usage_api.domain import CredentialKind, ProviderId
from cli_usage_api.management import validation as validate
from cli_usage_api.management.validation import OperationError
from cli_usage_api.storage import CredentialStore


@dataclass(slots=True, repr=False)
class Prepared:
    """A discovery result awaiting an explicit choice; never stores an exception."""

    id: str
    ttl: float
    account_id: str
    original_revision: str | None
    provider: ProviderId
    kind: CredentialKind
    reference: str | None
    expires: float = 0.0
    choices: dict[str, str] = field(default_factory=dict)
    temp_ref: str | None = None
    timer: asyncio.TimerHandle | None = None
    # Claude credits discovery with a typed bearer: a keyed digest binds the choice
    # to that exact bearer; the bearer itself is not kept after discovery.
    secret_digest: bytes | None = None

    def check_binding(
        self,
        provider: ProviderId,
        kind: CredentialKind | None,
        account_id: str | None,
        revision: str | None,
    ) -> None:
        if (
            self.provider != provider
            or self.kind != kind
            or self.original_revision != revision
            or (account_id is not None and self.account_id != account_id)
        ):
            raise OperationError(410, "prepare_expired")

    def selection(self, choice: str) -> str:
        if choice not in self.choices:
            raise OperationError(422, "invalid_choice")
        return self.choices[choice]


class PrepareStore(Mapping[str, Prepared]):
    """Per-host bounded choices. Own every temporary Console reference and timer."""

    def __init__(
        self, credentials: CredentialStore, monotonic: Callable[[], float], limit: int
    ) -> None:
        self.credentials = credentials
        self._monotonic = monotonic
        self._limit = limit
        self._records: dict[str, Prepared] = {}
        self._digest_key = secrets.token_bytes(32)
        # Temporary session refs exist during discovery, before any choice is public.
        self._pending: dict[str, Prepared] = {}
        self._closed = False

    def __len__(self) -> int:
        return len(self._records)

    def __iter__(self) -> Iterator[str]:
        return iter(self._records)

    def __getitem__(self, key: str) -> Prepared:
        return self._records[key]

    def close(self) -> None:
        self._closed = True
        for record in (*self._pending.values(), *self._records.values()):
            self.discard(record)

    def _ensure_open(self) -> None:
        if self._closed:
            raise OperationError(410, "prepare_expired")

    def hold_secret(self, record: Prepared, secret: str) -> str:
        """A synchronous memory-only put. A cancelled thread could orphan the reference."""
        self._ensure_open()
        try:
            ref = self.credentials.put(record.account_id, secret, persist=False)
        except Exception:  # noqa: BLE001 - Keep backend failures private.
            raise OperationError(500, "internal_error") from None
        record.temp_ref = ref
        self._pending[record.id] = record
        return ref

    def release_secret(self, record: Prepared) -> None:
        self._pending.pop(record.id, None)
        if record.temp_ref is not None:
            with contextlib.suppress(Exception):
                self.credentials.delete(record.temp_ref)
            record.temp_ref = None

    def digest(self, secret: str) -> bytes:
        return hmac.new(self._digest_key, secret.encode("utf-8"), hashlib.sha256).digest()

    def sweep(self) -> None:
        now = self._monotonic()
        for record in tuple(self._records.values()):
            if record.expires <= now:
                self.discard(record)

    def discard(self, record: Prepared) -> None:
        self._records.pop(record.id, None)
        if record.timer is not None:
            record.timer.cancel()
            record.timer = None
        self.release_secret(record)

    def get_required(self, prepare_id: object) -> Prepared:
        presented = validate.string(prepare_id).encode("utf-8")
        found = None
        for key, record in self._records.items():
            if hmac.compare_digest(presented, key.encode("utf-8")):
                found = record
        if found is None:
            raise OperationError(410, "prepare_expired")
        if found.expires <= self._monotonic():
            self.discard(found)
            raise OperationError(410, "prepare_expired")
        return found

    def store(self, record: Prepared) -> dict[str, Any]:
        self._ensure_open()
        while len(self._records) >= self._limit:
            self.discard(next(iter(self._records.values())))
        # Both expiry checks start when the client can actually make a choice.
        record.expires = self._monotonic() + record.ttl
        self._pending.pop(record.id, None)
        self._records[record.id] = record

        def expire() -> None:
            # Expiry deletes the temporary secret itself, not only at the next write.
            record.timer = None
            if self._records.get(record.id) is record:
                self.discard(record)

        record.timer = asyncio.get_running_loop().call_later(record.ttl, expire)
        return {"prepare_id": record.id, "expires_in": int(record.ttl)}

    def new(
        self,
        provider: ProviderId,
        kind: CredentialKind,
        account_id: str | None,
        revision: str | None,
        *,
        ttl: float,
    ) -> Prepared:
        self._ensure_open()
        return Prepared(
            id=secrets.token_urlsafe(32),
            ttl=ttl,
            account_id=account_id if account_id is not None else str(uuid4()),
            original_revision=revision,
            provider=provider,
            kind=kind,
            reference=None,
        )
