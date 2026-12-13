"""Shared mechanics of a provider's primary usage read.

The adapters own endpoints, additional credential checks, payload interpretation
and optional follow-up reads. Transport independently enforces the request policy.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from cli_usage_api.domain import (
    REQUIRED_METRIC_IDS,
    Account,
    Diagnostic,
    DomainError,
    FetchState,
    Metric,
    MetricState,
    Msg,
    ProviderId,
    ResolvedCredential,
    Snapshot,
    SourceRef,
    TransportError,
    metric_label_msg,
    percent,
    validate_credential_binding,
)
from cli_usage_api.transport import Transport


def wire_percent(value: object) -> Decimal:
    """Transport decodes Decimal. Injected clients may still supply a float."""
    if type(value) is float:
        value = str(value)
    if not isinstance(value, (Decimal, int, str)):
        raise DomainError("Invalid percentage.")
    return percent(value)


def require_current(credential: ResolvedCredential, now: datetime) -> None:
    if credential.expires_at is not None and credential.expires_at <= now:
        raise TransportError(FetchState.AUTH_REQUIRED, "credential_expired")


def mismatch() -> TransportError:
    return TransportError(FetchState.AUTH_REQUIRED, "credential_mismatch")


@dataclass(frozen=True, slots=True)
class ProviderRead:
    provider: ProviderId
    source: SourceRef
    unavailable: Msg

    def bind(
        self, credential: ResolvedCredential | None, account: Account | None = None
    ) -> ResolvedCredential:
        """Check provider and read kind. Explicit discovery can precede an account."""
        if account is not None and account.provider != self.provider:
            raise mismatch()
        if credential is None:
            raise TransportError(FetchState.AUTH_REQUIRED, "credential_unavailable")
        try:
            validate_credential_binding(self.provider, credential)
        except DomainError:
            raise mismatch() from None
        return credential

    async def get(self, transport: Transport, path: str, credential: ResolvedCredential) -> dict:
        """Primary endpoints return objects. Discovery uses its own response shape."""
        payload = await transport.get_json(self.provider, path, credential=credential)
        if not isinstance(payload, dict):
            raise TransportError(FetchState.SCHEMA_ERROR, "schema_error")
        return payload

    def failure(
        self,
        account: Account,
        now: datetime,
        error: TransportError,
        *,
        detail: Msg | None = None,
    ) -> Snapshot:
        """Failures emit exactly the required rows. Only the scheduler merges history."""
        return Snapshot(
            account_id=account.id,
            metrics=tuple(
                Metric(
                    metric_id,
                    metric_label_msg(metric_id),
                    MetricState.UNKNOWN,
                    self.source,
                    detail=detail or self.unavailable,
                )
                for metric_id in REQUIRED_METRIC_IDS[self.provider]
            ),
            grants=(),
            fetch_state=error.fetch_state,
            attempted_at=now,
            retry_at=error.retry_at,
            diagnostic=Diagnostic(error.code),
            organization_id=account.organization_id if account.provider == self.provider else None,
        )
