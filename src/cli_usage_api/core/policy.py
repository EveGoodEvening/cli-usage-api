"""The provider inventory, valid source kinds and cadence. No adapter construction."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from cli_usage_api.core.validation import DomainError, enum_value


class ProviderId(StrEnum):
    CLAUDE_SUBSCRIPTION = "claude_subscription"
    CLAUDE_PLATFORM = "claude_platform"
    CODEX_SUBSCRIPTION = "codex_subscription"
    GROK_SUBSCRIPTION = "grok_subscription"
    OPENAI_PLATFORM = "openai_platform"


class CredentialKind(StrEnum):
    CLAUDE_CODE_FILE = "claude_code_file"
    GROK_AUTH_FILE = "grok_auth_file"
    CODEX_AUTH_FILE = "codex_auth_file"
    CONSOLE_SESSION = "console_session"
    # platform.openai.com dashboard session key (``session.sensitive_id``).
    OPENAI_PLATFORM_SESSION = "openai_platform_session"
    MANUAL_BEARER = "manual_bearer"
    API_KEY = "api_key"


class MetricId(StrEnum):
    CLAUDE_FIVE_HOUR = "claude.subscription.five_hour"
    CLAUDE_WEEKLY = "claude.subscription.weekly"
    CLAUDE_FABLE_WEEKLY = "claude.subscription.fable_weekly"
    CLAUDE_PURCHASED_BALANCE = "claude.platform.purchased_balance"
    CLAUDE_PROMOTIONAL_BALANCE = "claude.platform.promotional_balance"
    CLAUDE_TOTAL_BALANCE = "claude.platform.total_balance"
    CODEX_WEEKLY = "codex.subscription.weekly"
    CODEX_FIVE_HOUR = "codex.subscription.five_hour"
    OPENAI_AVAILABLE_BALANCE = "openai.platform.available_balance"
    # Optional extras, never required rows.
    CLAUDE_EXTRA_USAGE = "claude.subscription.extra_usage"
    # Emitted only when the subscription account has an explicitly selected org.
    CLAUDE_CREDIT_BALANCE = "claude.subscription.credit_balance"
    OPENAI_PAID_AVAILABLE_BALANCE = "openai.platform.paid_available_balance"
    CODEX_CREDITS = "codex.subscription.credits"
    GROK_SHARED_POOL = "grok.subscription.shared_pool"
    GROK_BUILD = "grok.product.build"
    GROK_CHAT = "grok.product.chat"


# Metrics a provider parses and publishes (snapshots, debug log, API JSON) that the
# dashboard deliberately does not display: no row, no details, no header, hoisting
# or stale-count effect. This is a user-requested exception to keeping every
# provider extra visible; see PLAN.md. The provider still emits the metric.
PARSE_ONLY_METRIC_IDS: frozenset[str] = frozenset({MetricId.CLAUDE_EXTRA_USAGE})


# Changing a provider's polling or credentials must not change its supported reads.
# Source order is also the order offered in the editors. The first is the default.
@dataclass(frozen=True, slots=True)
class ProviderPolicy:
    required_metrics: tuple[MetricId, ...]
    read_kinds: tuple[CredentialKind, ...]
    allow_stored_api_key: bool = False
    poll_floor: int | None = None

    @property
    def selectable_kinds(self) -> tuple[CredentialKind, ...]:
        if self.allow_stored_api_key:
            return (*self.read_kinds, CredentialKind.API_KEY)
        return self.read_kinds


POLICIES = MappingProxyType(
    {
        ProviderId.CLAUDE_SUBSCRIPTION: ProviderPolicy(
            (MetricId.CLAUDE_FIVE_HOUR, MetricId.CLAUDE_WEEKLY, MetricId.CLAUDE_FABLE_WEEKLY),
            (CredentialKind.CLAUDE_CODE_FILE, CredentialKind.MANUAL_BEARER),
            allow_stored_api_key=True,
            poll_floor=180,
        ),
        ProviderId.CLAUDE_PLATFORM: ProviderPolicy(
            (
                MetricId.CLAUDE_PURCHASED_BALANCE,
                MetricId.CLAUDE_PROMOTIONAL_BALANCE,
                MetricId.CLAUDE_TOTAL_BALANCE,
            ),
            (CredentialKind.CONSOLE_SESSION,),
            allow_stored_api_key=True,
        ),
        ProviderId.CODEX_SUBSCRIPTION: ProviderPolicy(
            (MetricId.CODEX_WEEKLY,),
            (CredentialKind.CODEX_AUTH_FILE,),
        ),
        ProviderId.GROK_SUBSCRIPTION: ProviderPolicy(
            (MetricId.GROK_SHARED_POOL, MetricId.GROK_BUILD, MetricId.GROK_CHAT),
            (CredentialKind.GROK_AUTH_FILE, CredentialKind.MANUAL_BEARER),
            allow_stored_api_key=True,
        ),
        ProviderId.OPENAI_PLATFORM: ProviderPolicy(
            (MetricId.OPENAI_AVAILABLE_BALANCE,),
            (CredentialKind.OPENAI_PLATFORM_SESSION,),
            poll_floor=300,
        ),
    }
)

REQUIRED_METRIC_IDS = MappingProxyType(
    {p: policy.required_metrics for p, policy in POLICIES.items()}
)
READ_CREDENTIAL_KINDS = MappingProxyType(
    {p: frozenset(policy.read_kinds) for p, policy in POLICIES.items()}
)
POLL_FLOOR_SECONDS = MappingProxyType(
    {p: policy.poll_floor for p, policy in POLICIES.items() if policy.poll_floor is not None}
)
MIN_POLL_INTERVAL_SECONDS = 30
MAX_POLL_INTERVAL_SECONDS = 3600
MAX_ACCOUNT_LABEL = 80
MAX_REFERENCE_LENGTH = 4096
DEFAULT_POLL_INTERVAL_SECONDS = 60


def default_poll_interval_seconds(provider: ProviderId) -> int:
    """The initial interval for a new account: the provider floor, else 60 seconds."""
    return max(DEFAULT_POLL_INTERVAL_SECONDS, POLL_FLOOR_SECONDS.get(provider, 0))


def allowed_kinds(provider: ProviderId) -> tuple[CredentialKind, ...]:
    """Selectable sources, including storage-only kinds where supported."""
    return POLICIES[provider].selectable_kinds


def validate_credential_kind(
    provider: ProviderId, kind: CredentialKind, *, for_read: bool = False
) -> None:
    policy = POLICIES[enum_value(ProviderId, provider)]
    kind = enum_value(CredentialKind, kind)
    if kind not in (policy.read_kinds if for_read else policy.selectable_kinds):
        raise DomainError("Credential kind is not supported by this provider.")


class MetricState(StrEnum):
    READY = "ready"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    BLOCKED = "blocked"


class FetchState(StrEnum):
    OK = "ok"
    PARTIAL = "partial"
    UNCONFIGURED = "unconfigured"
    AUTH_REQUIRED = "auth_required"
    PERMISSION_DENIED = "permission_denied"
    RATE_LIMITED = "rate_limited"
    NETWORK_ERROR = "network_error"
    PROVIDER_ERROR = "provider_error"
    SCHEMA_ERROR = "schema_error"
    UPSTREAM_CONTRACT_MISSING = "upstream_contract_missing"


class SourceKind(StrEnum):
    PRIVATE_HTTP = "private_http"
    OFFLINE_DEMO = "offline_demo"
    UNRESOLVED = "unresolved"


class GrantCategory(StrEnum):
    PURCHASED = "purchased"
    PROMOTIONAL = "promotional"


def supports_prepaid_credits(provider: ProviderId, kind: CredentialKind | None) -> bool:
    """A Claude subscription read source can optionally select a prepaid organization."""
    return provider == ProviderId.CLAUDE_SUBSCRIPTION and kind in READ_CREDENTIAL_KINDS[provider]
