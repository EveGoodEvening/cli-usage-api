"""The web's generated i18n mirror, render vectors and mock match the Python sources."""

import importlib.util
import json
from pathlib import Path

import pytest

from cli_usage_api.domain import message_from_dict
from cli_usage_api.i18n import render

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "sync_web_i18n.py"

pytestmark = pytest.mark.skipif(not (ROOT / "web").is_dir(), reason="web/ is not present")


def generator(script: Path = SCRIPT):
    spec = importlib.util.spec_from_file_location(script.stem, script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_generated_files_are_current():
    module = generator()
    files = module.generated()
    assert {str(path) for path in files} == {
        "web/src/i18n/messages.json",
        "web/src/i18n/vectors.json",
        "web/src/mock/demo-dashboard.json",
    }
    for relative, content in files.items():
        assert (ROOT / relative).read_text(encoding="utf-8") == content, relative
    assert module.main(["--check"]) == 0


def test_vectors_decode_and_reproduce():
    vectors = json.loads((ROOT / "web/src/i18n/vectors.json").read_text(encoding="utf-8"))
    langs = {item["lang"] for item in vectors}
    assert langs == {"zh", "en"}
    for item in vectors:
        assert render(message_from_dict(item["text"]), item["lang"]) == item["expected"]
    expected = {item["expected"] for item in vectors}
    # Grouped, signed money; half-even cents; plural and pad2 forms are all exercised.
    for text in (
        "Total − items = 1,234,567.89 USD",
        "Total − items = -0.01 USD",
        "Total − items = 1,234,567 JPY",
        "Used 0.00 USD",
        "Used 0.02 USD",
        "Used 1,234,567.89 USD",
        "1 promo grant expired.",
        "2 promo grants expired.",
        # str(Decimal) exponent forms and the web-safe money bound.
        "Used 1,000.00 USD",
        "已用 150.00 USD",
        "Total − items = 90,071,992,547,409.91 USD",
        "4m 05s",
        "已授予 18.00 USD · 1 笔授予，1 笔已过期，最早 2026-11-27 到期",
    ):
        assert text in expected


def test_mock_is_language_neutral_demo_data():
    mock = json.loads((ROOT / "web/src/mock/demo-dashboard.json").read_text(encoding="utf-8"))
    for dashboard in mock.values():
        assert dashboard["mode"] == "demo"
        for view in dashboard["accounts"]:
            snapshot = view["snapshot"]
            if snapshot is None:
                continue
            assert snapshot["diagnostic"] is None or set(snapshot["diagnostic"]) == {"code"}
            for metric in snapshot["metrics"]:
                assert metric["source"]["kind"] == "offline_demo"
                assert set(metric["label"]) == {"key", "params"}


def test_generated_web_contract_matches_domain_and_form_policy():
    module = generator(ROOT / "scripts" / "sync_web_contract.py")
    assert (ROOT / "web/src/generated/contract.ts").read_text(
        encoding="utf-8"
    ) == module.generated()
    assert module.main(["--check"]) == 0
