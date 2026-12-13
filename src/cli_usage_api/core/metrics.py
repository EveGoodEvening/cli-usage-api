"""Provenance, grants, metric value invariants and curated fetch failures."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from cli_usage_api.core.amounts import ExactMoney, Money, QuotaValue, credit_amount, percent
from cli_usage_api.core.messages import DIAGNOSTIC_MESSAGES, Diagnostic, Msg, MsgJoin, MsgText, raw
from cli_usage_api.core.policy import FetchState, GrantCategory, MetricState, SourceKind
from cli_usage_api.core.validation import (
    DomainError,
    display,
    enum_value,
    fail,
    identifier,
    integer,
    optional_time,
    sanitize_text,
)


@dataclass(frozen=True, slots=True)
class SourceRef:
    kind: SourceKind
    contract: str
    version_sensitive: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", enum_value(SourceKind, self.kind))
        identifier(self.contract)
        if type(self.version_sensitive) is not bool:
            fail()


@dataclass(frozen=True, slots=True)
class Grant:
    category: GrantCategory
    granted: Money
    remaining: Money
    id: str | None = None
    program_id: str | None = None
    name: str | None = None
    expires_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "category", enum_value(GrantCategory, self.category))
        if not isinstance(self.granted, Money) or not isinstance(self.remaining, Money):
            fail()
        if (self.granted.currency, self.granted.exponent) != (
            self.remaining.currency,
            self.remaining.exponent,
        ):
            fail()
        for name in ("id", "program_id", "name"):
            object.__setattr__(self, name, display(getattr(self, name)))
        object.__setattr__(self, "expires_at", optional_time(self.expires_at))


@dataclass(frozen=True, slots=True)
class Metric:
    id: str
    label: Msg
    state: MetricState
    source: SourceRef
    quota: QuotaValue | None = None
    balance: Money | None = None
    reset_at: datetime | None = None
    expires_at: datetime | None = None
    shared_pool_id: str | None = None
    detail: MsgText | None = None
    # Reported consumption (a product's pool share, or an aggregate without proven
    # pool semantics); never an allowance or a source for a derived remaining.
    share_percent: Decimal | None = None
    # Reported consumption against a spending cap; never a balance or allowance.
    spent: Money | None = None
    # The spending cap; same currency/exponent as ``spent`` when both are present.
    spend_limit: Money | None = None
    # Non-currency credit balance (unit "credits"); never converted to money.
    credits: Decimal | None = None
    # The source positively reported "no cap / unlimited".
    unlimited: bool = False
    # Exact money without a reported minor-unit scale; exclusive with every other value.
    exact_balance: ExactMoney | None = None

    def __post_init__(self) -> None:
        identifier(self.id)
        if isinstance(self.label, str):
            # Convenience for tests and the scheduler; providers pass messages.
            object.__setattr__(self, "label", raw(sanitize_text(self.label, max_length=120)))
        if not isinstance(self.label, Msg):
            fail()
        object.__setattr__(self, "state", enum_value(MetricState, self.state))
        if not isinstance(self.source, SourceRef):
            fail()
        self._validate_values()
        if self.share_percent is not None:
            object.__setattr__(self, "share_percent", percent(self.share_percent))
        if self.credits is not None:
            object.__setattr__(self, "credits", credit_amount(self.credits))
        object.__setattr__(self, "reset_at", optional_time(self.reset_at))
        object.__setattr__(self, "expires_at", optional_time(self.expires_at))
        if self.shared_pool_id is not None:
            identifier(self.shared_pool_id)
        if self.detail is not None and not isinstance(self.detail, (Msg, MsgJoin)):
            raise DomainError("Metric detail must be a message.")

    def _validate_values(self) -> None:
        """One measurement per row. A quota can describe spend against a cap."""
        if self.quota is not None and not isinstance(self.quota, QuotaValue):
            fail()
        if self.exact_balance is not None and not isinstance(self.exact_balance, ExactMoney):
            fail()
        for value in (self.balance, self.spent, self.spend_limit):
            if value is not None and not isinstance(value, Money):
                fail()

        measurements = (
            self.quota is not None or self.spent is not None or self.spend_limit is not None,
            self.balance is not None,
            self.exact_balance is not None,
            self.share_percent is not None,
            self.credits is not None,
        )
        if sum(measurements) > 1:
            fail()
        if (
            self.spent is not None
            and self.spend_limit is not None
            and (self.spent.currency, self.spent.exponent)
            != (self.spend_limit.currency, self.spend_limit.exponent)
        ):
            fail()
        if type(self.unlimited) is not bool:
            fail()
        if self.unlimited and (
            self.spend_limit is not None
            or self.credits is not None
            or self.exact_balance is not None
        ):
            fail()


class TransportError(Exception):
    """Safe structured transport failure; no arbitrary message/body is accepted."""

    def __init__(
        self,
        fetch_state: FetchState,
        code: str,
        *,
        status: int | None = None,
        retry_at: datetime | None = None,
    ) -> None:
        self.fetch_state = enum_value(FetchState, fetch_state)
        self.code = Diagnostic(code).code
        if self.fetch_state in (FetchState.OK, FetchState.PARTIAL):
            fail()
        self.status = None if status is None else integer(status, minimum=100, maximum=599)
        self.retry_at = optional_time(retry_at)
        super().__init__(DIAGNOSTIC_MESSAGES[self.code])
