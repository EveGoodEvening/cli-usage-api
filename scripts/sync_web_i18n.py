#!/usr/bin/env python3
"""Write the web's generated i18n/mock files: uv run python scripts/sync_web_i18n.py [--check].

``--check`` writes nothing and exits 1 when any generated file has drifted.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from cli_usage_api.api import account_view
from cli_usage_api.demo import DemoSource
from cli_usage_api.domain import (
    MAX_SAFE_INTEGER,
    SCHEMA_VERSION,
    ExactMoney,
    Joiner,
    Money,
    MsgText,
    Snapshot,
    _encode,
    format_timestamp,
    join,
    msg,
    parse_timestamp,
)
from cli_usage_api.i18n import LANGUAGES, render
from cli_usage_api.i18n.catalog import CATALOG

ROOT = Path(__file__).resolve().parent.parent
SOURCE = Path("src/cli_usage_api/i18n/messages.json")
MESSAGES = Path("web/src/i18n/messages.json")
VECTORS = Path("web/src/i18n/vectors.json")
MOCK = Path("web/src/mock/demo-dashboard.json")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=1) + "\n"


def _dashboard(scenario: str) -> dict[str, Any]:
    snapshots: dict[str, Snapshot] = {}

    def publish(snapshot: Snapshot) -> None:
        snapshots[snapshot.account_id] = snapshot

    source = DemoSource(scenario=scenario, publish=publish)
    asyncio.run(source.start())
    now = source.clock.now()
    hub = SimpleNamespace(snapshots=snapshots)
    return {
        "mode": "demo",
        "schema_version": SCHEMA_VERSION,
        "server_time": format_timestamp(now),
        "accounts": [account_view(hub, account, now) for account in source.accounts],
    }


def mock_dashboard() -> str:
    return _dump({"healthy": _dashboard("healthy"), "errors": _dashboard("errors")})


_SAMPLES: dict[str, Any] = {
    "int": 2,
    "pad2": 5,
    "text": "Spark",
    "raw": "Synthetic raw text",
    "money": Money(123456789, "USD", 2),
    "cents": ExactMoney("1234567.891", "USD"),
    "date": parse_timestamp("2026-11-15T08:30:00Z"),
}


def _joined(joiner: Joiner, *parts: MsgText) -> MsgText:
    result = join(joiner, *parts)
    if result is None:
        raise ValueError("A vector join needs parts.")
    return result


def _texts() -> list[MsgText]:
    texts: list[MsgText] = []
    for key, entry in sorted(CATALOG.items()):
        texts.append(msg(key, **{name: _SAMPLES[kind] for name, kind in entry.params.items()}))
        if "int" in entry.params.values():
            # Plural forms: the singular choice at exactly 1.
            texts.append(
                msg(key, **{n: 1 if k == "int" else _SAMPLES[k] for n, k in entry.params.items()})
            )
    one, two = msg("codex.missing"), msg("codex.window_conflict")
    texts.extend(_joined(joiner, one, two) for joiner in Joiner)
    # Nested joins: middot over a comma group (OpenAI notes).
    texts.append(
        _joined(
            Joiner.MIDDOT,
            msg("openai.granted", amount=ExactMoney("18", "USD")),
            join(
                Joiner.COMMA,
                msg("openai.grants.valid", count=1),
                msg("openai.grants.expired", count=1),
                msg("openai.grants.earliest", date=parse_timestamp("2026-11-27T12:00:00Z")),
            ),
        )
    )
    for money in (Money(-1, "USD", 2), Money(-123456, "EUR", 2), Money(1234567, "JPY", 0)):
        texts.append(msg("console.total_mismatch", difference=money))
    for amount in ("0.005", "0.015", "0.025", "-0.005", "1234567.891", "4.8999999999999995"):
        texts.append(msg("openai.used", amount=ExactMoney(amount, "USD")))
    # str(Decimal) exponent forms, as decoded JSON numbers like 1e3 or 0.0000000 encode.
    for amount in ("1E+3", "1.5E+2", "1E-5", "0E-7", "-2.5E-3"):
        texts.append(msg("openai.used", amount=ExactMoney(amount, "USD")))
    # Bounds: the largest web-safe money; astral text at the code-point limit.
    texts.append(msg("console.total_mismatch", difference=Money(MAX_SAFE_INTEGER, "USD", 2)))
    texts.append(msg("console.total_mismatch", difference=Money(-MAX_SAFE_INTEGER, "USD", 2)))
    texts.append(msg("grok.plan", tier="\U0001f680" * 120))
    texts.append(msg("raw", text="\U0001f680" * 1024))
    texts.extend(msg("time.span.m_s", m=4, s=seconds) for seconds in (0, 5, 59))
    texts.append(msg("grok.plan", tier=""))
    texts.append(msg("raw", text="[bracketed] text"))
    texts.append(msg("service.api.running_token", address="[::1]:8787"))
    return texts


def render_vectors() -> str:
    vectors = [
        {"text": _encode(text), "lang": lang, "expected": render(text, lang)}
        for text in _texts()
        for lang in LANGUAGES
    ]
    return _dump(vectors)


def catalog_mirror() -> str:
    return (ROOT / SOURCE).read_text(encoding="utf-8")


def generated() -> dict[Path, str]:
    """Every generated file's repository-relative path and exact content."""
    return {
        MESSAGES: catalog_mirror(),
        VECTORS: render_vectors(),
        MOCK: mock_dashboard(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report drift; write nothing")
    args = parser.parse_args(argv)
    drift = []
    for relative, content in generated().items():
        path = ROOT / relative
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        if current == content:
            continue
        drift.append(relative)
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
    for relative in drift:
        print(("drift: " if args.check else "wrote: ") + str(relative))
    return 1 if args.check and drift else 0


if __name__ == "__main__":
    sys.exit(main())
