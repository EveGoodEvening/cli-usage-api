"""Provider capabilities shared by the hosts and adapters, without importing either."""

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from cli_usage_api.core.identity import CONSOLE_ORGANIZATION_PATTERN
from cli_usage_api.domain import (
    Account,
    DomainError,
    ProviderId,
    ResolvedCredential,
    Snapshot,
    sanitize_text,
)


@runtime_checkable
class Provider(Protocol):
    """Normalize every required row, including explicit unavailable capabilities."""

    @property
    def requires_credential(self) -> bool: ...

    @property
    def metric_ids(self) -> tuple[str, ...]: ...

    async def fetch(
        self, account: Account, credential: ResolvedCredential | None, now: datetime
    ) -> Snapshot: ...


ORGANIZATION_ID = CONSOLE_ORGANIZATION_PATTERN
DISCOVERY_PROVIDERS = frozenset({ProviderId.CLAUDE_PLATFORM, ProviderId.CLAUDE_SUBSCRIPTION})


@dataclass(frozen=True, slots=True)
class OrganizationChoice:
    """An explicit connection-screen choice, never an automatically saved selection."""

    id: str
    label: str

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or ORGANIZATION_ID.fullmatch(self.id) is None:
            raise DomainError("Invalid organization identifier.")
        object.__setattr__(self, "label", sanitize_text(self.label, max_length=120))


OrganizationDiscovery = Callable[[ResolvedCredential], Awaitable[tuple[OrganizationChoice, ...]]]


@runtime_checkable
class OrganizationProvider(Protocol):
    """Optional capability, independent of the regular polling interface."""

    async def discover_organizations(
        self, credential: ResolvedCredential
    ) -> tuple[OrganizationChoice, ...]: ...


def organization_provider(provider: Provider) -> OrganizationProvider:
    if not isinstance(provider, OrganizationProvider):
        raise DomainError("Organization discovery is unavailable.")
    return provider


def discovery_for(
    discovery: OrganizationDiscovery | Mapping[ProviderId, OrganizationDiscovery] | None,
    provider: ProviderId,
) -> OrganizationDiscovery | None:
    """A mapping can serve both Claude providers. A lone callable is Console-only."""
    if isinstance(discovery, Mapping):
        return discovery.get(provider) if provider in DISCOVERY_PROVIDERS else None
    return discovery if provider == ProviderId.CLAUDE_PLATFORM else None
