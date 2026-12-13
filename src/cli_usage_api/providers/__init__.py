"""Public adapter imports. Only the registry needs to load all providers."""

from importlib import import_module
from typing import TYPE_CHECKING

from cli_usage_api.provider_contract import Provider

if TYPE_CHECKING:
    from cli_usage_api.providers.base import build_providers
    from cli_usage_api.providers.claude import ClaudeProvider
    from cli_usage_api.providers.codex import CodexProvider
    from cli_usage_api.providers.console import ConsoleProvider
    from cli_usage_api.providers.grok import GrokProvider
    from cli_usage_api.providers.openai_platform import OpenAIPlatformProvider

__all__ = [
    "ClaudeProvider",
    "CodexProvider",
    "ConsoleProvider",
    "GrokProvider",
    "OpenAIPlatformProvider",
    "Provider",
    "build_providers",
]

_EXPORTS = {
    "ClaudeProvider": "claude",
    "CodexProvider": "codex",
    "ConsoleProvider": "console",
    "GrokProvider": "grok",
    "OpenAIPlatformProvider": "openai_platform",
    "build_providers": "base",
}


def __dir__() -> list[str]:
    return sorted(set(globals()).union(__all__, _EXPORTS.values()))


def __getattr__(name: str):
    if name in _EXPORTS:
        return getattr(import_module(f".{_EXPORTS[name]}", __name__), name)
    if name in _EXPORTS.values():
        return import_module(f".{name}", __name__)
    raise AttributeError(name)
