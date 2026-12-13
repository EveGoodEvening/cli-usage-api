"""Read-only, version-sensitive Claude Platform prepaid credit contract."""

from datetime import datetime

from cli_usage_api.core.identity import is_cookie_value
from cli_usage_api.domain import (
    REQUIRED_METRIC_IDS,
    Account,
    Diagnostic,
    DomainError,
    FetchState,
    Grant,
    GrantCategory,
    Joiner,
    Metric,
    MetricState,
    Money,
    MsgText,
    ProviderId,
    ResolvedCredential,
    Snapshot,
    SourceKind,
    SourceRef,
    TransportError,
    join,
    metric_label_msg,
    msg,
    parse_timestamp,
    safe_money,
    sanitize_text,  # noqa: F401 - existing import path
    utc_datetime,
    validate_credential_binding,  # noqa: F401 - existing module export
)
from cli_usage_api.provider_contract import ORGANIZATION_ID, OrganizationChoice
from cli_usage_api.providers.read import ProviderRead, mismatch, require_current
from cli_usage_api.transport import CONSOLE_ORGANIZATIONS_PATH, Transport

_PROVIDER = ProviderId.CLAUDE_PLATFORM
_SOURCE = SourceRef(
    SourceKind.PRIVATE_HTTP, "claude.platform.prepaid.credits", version_sensitive=True
)
_LABELS = tuple(metric_label_msg(metric_id) for metric_id in REQUIRED_METRIC_IDS[_PROVIDER])


def _units(payload: dict) -> tuple[str, int]:
    currency = payload.get("currency", "USD")
    balance = payload.get("balance", {})
    if not isinstance(balance, dict):
        raise DomainError("Invalid money units.")
    credits = balance.get("credits", {})
    if not isinstance(credits, dict):
        raise DomainError("Invalid money units.")
    exponent = credits.get("exponent", 2)
    # Money is the single source of currency/exponent validation.
    validated = Money(0, currency, exponent)
    return validated.currency, validated.exponent


def _category(
    raw: object, category: GrantCategory, currency: str, exponent: int, now: datetime
) -> tuple[Money | None, tuple[Grant, ...], datetime | None, MsgText | None, bool]:
    if not isinstance(raw, list):
        return None, (), None, msg("console.grants.list_invalid"), True
    grants = []
    uncertain = False
    total = 0
    expiries = []
    for entry in raw:
        if not isinstance(entry, dict):
            return None, (), None, msg("console.grants.grant_invalid"), True
        try:
            granted = Money(entry.get("granted_amount_minor_units"), currency, exponent)
            remaining = Money(entry.get("remaining_amount_minor_units"), currency, exponent)
        except DomainError:
            return None, (), None, msg("console.grants.amount_invalid"), True
        expiry = None
        try:
            expiry = parse_timestamp(entry.get("expires_at"))
        except DomainError:
            uncertain = True
        grant = Grant(
            category,
            granted,
            remaining,
            name=entry.get("name") if isinstance(entry.get("name"), str) else None,
            program_id=entry.get("program_id")
            if isinstance(entry.get("program_id"), str)
            else None,
            expires_at=expiry,
        )
        grants.append(grant)
        if expiry is None or expiry > now:
            total += remaining.minor
            if expiry is not None:
                expiries.append(expiry)
    subscription = any(grant.program_id == "subscription_api_credit" for grant in grants)
    return (
        Money(total, currency, exponent),
        tuple(grants),
        min(expiries, default=None),
        join(
            Joiner.SENTENCES,
            msg("console.grants.expiry_unknown") if uncertain else None,
            msg("console.grants.subscription_credits") if subscription else None,
        ),
        uncertain,
    )


_READ = ProviderRead(_PROVIDER, _SOURCE, msg("common.balance_unavailable"))


class ConsoleProvider:
    """Fetch selected-organization balances; discovery is a separate explicit action."""

    requires_credential = True
    metric_ids = REQUIRED_METRIC_IDS[_PROVIDER]

    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    async def discover_organizations(
        self, credential: ResolvedCredential
    ) -> tuple[OrganizationChoice, ...]:
        credential = _READ.bind(credential)
        if not is_cookie_value(credential.secret):
            raise mismatch()
        payload = await self._transport.get_json(
            _PROVIDER, CONSOLE_ORGANIZATIONS_PATH, credential=credential
        )
        if not isinstance(payload, list):
            raise TransportError(FetchState.SCHEMA_ERROR, "schema_error")
        choices = []
        seen = set()
        for entry in payload:
            if not isinstance(entry, dict) or not isinstance(entry.get("capabilities"), list):
                raise TransportError(FetchState.SCHEMA_ERROR, "schema_error")
            if "api" not in entry["capabilities"]:
                continue
            organization_id = entry.get("uuid")
            if (
                not isinstance(organization_id, str)
                or ORGANIZATION_ID.fullmatch(organization_id) is None
                or organization_id in seen
            ):
                raise TransportError(FetchState.SCHEMA_ERROR, "schema_error")
            seen.add(organization_id)
            label = entry.get("name")
            choices.append(
                OrganizationChoice(
                    organization_id, label if isinstance(label, str) else organization_id
                )
            )
        return tuple(choices)

    async def fetch(
        self, account: Account, credential: ResolvedCredential | None, now: datetime
    ) -> Snapshot:
        now = utc_datetime(now)
        try:
            credential = _READ.bind(credential, account)
            if account.credential_kind != credential.credential_kind or not is_cookie_value(
                credential.secret
            ):
                raise mismatch()
            require_current(credential, now)
            organization_id = account.organization_id
            if (
                credential.organization_id is not None
                and credential.organization_id != organization_id
            ):
                raise mismatch()
            if (
                not isinstance(organization_id, str)
                or ORGANIZATION_ID.fullmatch(organization_id) is None
            ):
                raise TransportError(FetchState.UNCONFIGURED, "organization_selection_required")
            payload = await _READ.get(
                self._transport, f"/api/organizations/{organization_id}/prepaid/credits", credential
            )
        except TransportError as error:
            if error.status == 404:
                error = TransportError(
                    FetchState.PERMISSION_DENIED, "organization_selection_required"
                )
            return _READ.failure(account, now, error)
        try:
            currency, exponent = _units(payload)
        except DomainError:
            return _READ.failure(
                account, now, TransportError(FetchState.SCHEMA_ERROR, "schema_error")
            )
        categories = (
            _category(payload.get("tranches"), GrantCategory.PURCHASED, currency, exponent, now),
            _category(
                payload.get("promo_tranches"), GrantCategory.PROMOTIONAL, currency, exponent, now
            ),
        )
        raw_total = payload.get("amount")
        total = Money(raw_total, currency, exponent) if type(raw_total) is int else None
        total_detail = None
        purchased, promotional = categories[0][0], categories[1][0]
        difference = (
            total.minor - purchased.minor - promotional.minor
            if total is not None and purchased is not None and promotional is not None
            else None
        )
        if difference and safe_money(gap := Money(difference, currency, exponent)):
            # An unrepresentable gap keeps only the balance_mismatch advisory.
            total_detail = msg("console.total_mismatch", difference=gap)
        if total is None:
            total_detail = msg("console.total_invalid")
        metrics = tuple(
            Metric(
                metric_id,
                label,
                MetricState.UNKNOWN if category[0] is None else MetricState.READY,
                _SOURCE,
                balance=category[0],
                expires_at=category[2],
                detail=category[3],
            )
            for metric_id, label, category in zip(
                self.metric_ids[:2], _LABELS[:2], categories, strict=True
            )
        ) + (
            Metric(
                self.metric_ids[2],
                _LABELS[2],
                MetricState.UNKNOWN if total is None else MetricState.READY,
                _SOURCE,
                balance=total,
                detail=total_detail,
            ),
        )
        usable = any(row.balance is not None for row in metrics)
        partial = total is None or any(category[4] for category in categories)
        state = (
            FetchState.SCHEMA_ERROR
            if not usable
            else FetchState.PARTIAL
            if partial
            else FetchState.OK
        )
        return Snapshot(
            account.id,
            metrics,
            tuple(grant for category in categories for grant in category[1]),
            state,
            now,
            fetched_at=now if usable else None,
            diagnostic=Diagnostic("schema_error" if not usable else "partial_data")
            if partial
            else Diagnostic("balance_mismatch")
            if difference
            else None,
            organization_id=organization_id,
        )
