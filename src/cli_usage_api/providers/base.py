"""Provider contract and explicit, side-effect-free adapter construction."""

from collections.abc import Mapping

from cli_usage_api.credentials import CredentialResolver
from cli_usage_api.domain import Account, ProviderId, ResolvedCredential, Snapshot
from cli_usage_api.provider_contract import Provider
from cli_usage_api.providers.claude import ClaudeProvider
from cli_usage_api.providers.codex import CodexProvider
from cli_usage_api.providers.console import ConsoleProvider
from cli_usage_api.providers.grok import GrokProvider
from cli_usage_api.providers.openai_platform import OpenAIPlatformProvider
from cli_usage_api.transport import Transport

__all__ = [
    "Account",
    "ClaudeProvider",
    "CodexProvider",
    "ConsoleProvider",
    "CredentialResolver",
    "GrokProvider",
    "OpenAIPlatformProvider",
    "Provider",
    "ProviderId",
    "ResolvedCredential",
    "Snapshot",
    "Transport",
    "build_providers",
]


def build_providers(
    transport: Transport, resolver: CredentialResolver
) -> Mapping[ProviderId, Provider]:
    """Wire adapters only; the scheduler resolves credentials per live fetch.

    The resolver is intentionally not accessed or retained here; the scheduler
    captures each account's current credential immediately before fetching.
    """
    return {
        ProviderId.CLAUDE_SUBSCRIPTION: ClaudeProvider(transport),
        ProviderId.CLAUDE_PLATFORM: ConsoleProvider(transport),
        ProviderId.CODEX_SUBSCRIPTION: CodexProvider(transport),
        ProviderId.GROK_SUBSCRIPTION: GrokProvider(transport),
        ProviderId.OPENAI_PLATFORM: OpenAIPlatformProvider(transport),
    }
