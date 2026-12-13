"""Executable import boundaries and cross-surface compatibility checks."""

import json
import subprocess
import sys
from typing import get_type_hints

import pytest

from cli_usage_api.core.policy import (
    PARSE_ONLY_METRIC_IDS,
    POLICIES,
    READ_CREDENTIAL_KINDS,
    REQUIRED_METRIC_IDS,
    CredentialKind,
    ProviderId,
    allowed_kinds,
    validate_credential_kind,
)
from cli_usage_api.domain import DomainError
from cli_usage_api.i18n.catalog import CATALOG

ADAPTERS = {"cli_usage_api.providers", "cli_usage_api.transport", "httpx"}
REGISTRY = {"cli_usage_api.providers.base"}
SERVICES = {
    "cli_usage_api.credentials",
    "cli_usage_api.scheduler",
    "cli_usage_api.storage",
    "keyring",
}
UI = {"cli_usage_api.app", "textual"}
HTTP = {"cli_usage_api.api", "starlette", "uvicorn"}


@pytest.mark.parametrize(
    "entry,forbidden",
    [
        ("domain", ADAPTERS | SERVICES | UI | HTTP | {"cli_usage_api.i18n.render"}),
        ("demo", ADAPTERS | SERVICES | UI | HTTP),
        ("login", ADAPTERS | SERVICES | UI | HTTP),
        ("provider_contract", ADAPTERS | SERVICES | UI | HTTP),
        ("providers", SERVICES | UI | HTTP | REGISTRY | {"httpx"}),
        ("providers.claude", SERVICES | UI | HTTP | REGISTRY | {"cli_usage_api.providers.console"}),
        (
            "providers:CodexProvider",
            SERVICES | UI | HTTP | REGISTRY | {"cli_usage_api.providers.claude"},
        ),
        ("tui.account_draft", ADAPTERS | SERVICES | UI | HTTP),
        ("management.validation", ADAPTERS | SERVICES | UI | HTTP),
        ("operations", ADAPTERS | UI | HTTP),
        ("keepalive", ADAPTERS | SERVICES | UI | HTTP),
        ("polling", ADAPTERS | SERVICES | UI | HTTP),
        ("tui.dashboard", ADAPTERS | SERVICES | UI | HTTP),
        ("scheduler", ADAPTERS | UI | HTTP),
        ("app", ADAPTERS | HTTP),
        ("api", ADAPTERS | UI | {"uvicorn"}),
        ("cli", UI | {"uvicorn"}),
    ],
)
def test_entry_points_only_load_their_dependencies(entry, forbidden):
    # A fresh interpreter exposes both import cycles and accidental eager dependencies.
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import importlib, json, sys\n"
                "name, _, attribute = sys.argv[1].partition(':')\n"
                "module = importlib.import_module('cli_usage_api.' + name)\n"
                "if attribute: getattr(module, attribute)\n"
                "print(json.dumps(sorted(set(sys.argv[2:]).intersection(sys.modules))))"
            ),
            entry,
            *sorted(forbidden),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    assert json.loads(result.stdout) == []


def test_existing_imports_refer_to_the_same_types():
    from cli_usage_api import accounts, api, app, cli, domain, operations, scheduler, storage
    from cli_usage_api.core.metrics import Metric
    from cli_usage_api.http_api.hubs import SnapshotHub
    from cli_usage_api.management.validation import OperationError
    from cli_usage_api.observations import freshness
    from cli_usage_api.persistence.accounts import AccountStore
    from cli_usage_api.provider_contract import Provider
    from cli_usage_api.providers import base, console
    from cli_usage_api.tui import account_form, account_manager, widgets

    assert domain.Metric is Metric
    assert domain.ProviderId is ProviderId
    assert base.Provider is Provider
    assert accounts.OrganizationChoice is console.OrganizationChoice
    assert accounts.AccountForm is account_form.AccountForm
    assert accounts.AccountManagerScreen is account_manager.AccountManagerScreen
    assert accounts.ConfirmDialog is widgets.ConfirmDialog
    assert cli.UsageApp is app.UsageApp
    assert api.SnapshotHub is SnapshotHub
    assert operations.OperationError is OperationError
    assert storage.AccountStore is AccountStore
    assert scheduler.freshness is freshness


def test_runtime_annotations_and_lazy_imports_remain_discoverable():
    from cli_usage_api import accounts, api, cli, providers

    for module in (accounts, api, cli, providers):
        for name in module.__all__:
            assert name in dir(module)
            assert hasattr(module, name)
    assert get_type_hints(accounts.AccountForm.__init__)["manager"] is accounts.AccountManagerScreen
    assert get_type_hints(api.EmbeddedServer.__init__)["app"] is api.UsageApi
    assert get_type_hints(api.serve)["app"] is api.UsageApi


def test_provider_inventory_covers_every_provider_and_read_kind():
    assert set(POLICIES) == set(ProviderId)
    for provider in ProviderId:
        choices = allowed_kinds(provider)
        assert len(choices) == len(set(choices))
        assert choices[0] in READ_CREDENTIAL_KINDS[provider]
        assert set(choices) - {CredentialKind.API_KEY} == READ_CREDENTIAL_KINDS[provider]
        for kind in choices:
            validate_credential_kind(provider, kind)
            if kind is CredentialKind.API_KEY:
                with pytest.raises(DomainError):
                    validate_credential_kind(provider, kind, for_read=True)
            else:
                validate_credential_kind(provider, kind, for_read=True)
        rows = REQUIRED_METRIC_IDS[provider]
        assert rows and len(set(rows)) == len(rows)
        assert PARSE_ONLY_METRIC_IDS.isdisjoint(rows)
        assert all(f"metric.{row}" in CATALOG for row in rows)
