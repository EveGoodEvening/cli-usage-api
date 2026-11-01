"""Language-neutral messages: validation, canonical joins and zh/en rendering."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from cli_usage_api.domain import (
    Diagnostic,
    DomainError,
    ExactMoney,
    Joiner,
    Metric,
    MetricId,
    MetricState,
    Money,
    Msg,
    MsgJoin,
    Snapshot,
    SourceKind,
    SourceRef,
    _encode,
    _text_from_dict,
    join,
    metric_label_msg,
    msg,
    raw,
)
from cli_usage_api.i18n import label_text, render, segments, t, without_key
from cli_usage_api.i18n.catalog import CATALOG

DATE = datetime(2026, 11, 15, 23, 30, tzinfo=UTC)
A, B, C = msg("codex.missing"), msg("codex.window_conflict"), msg("claude.missing")


def test_param_formatters():
    assert t("time.span.m_s", "zh", m=4, s=5) == "4分05秒"
    assert t("time.span.m_s", "en", m=4, s=5) == "4m 05s"
    assert t("claude.credits.expiry_months", "zh", months=1234) == "有效期 1234 个月。"
    assert t("console.total_mismatch", "zh", difference=Money(-123456789, "USD", 2)) == (
        "总额 − 明细合计 = -1,234,567.89 USD"
    )
    assert t("console.total_mismatch", "en", difference=Money(1234567, "JPY", 0)) == (
        "Total − items = 1,234,567 JPY"
    )
    for amount, expected in (
        ("0.005", "0.00 USD"),
        ("0.015", "0.02 USD"),
        ("1234567.891", "1,234,567.89 USD"),
    ):
        assert t("openai.used", "en", amount=ExactMoney(amount, "USD")) == f"Used {expected}"
    assert t("openai.grants.earliest", "zh", date=DATE) == "最早 2026-11-15 到期"
    # Dates are UTC-normalized before the day is taken.
    later = DATE.astimezone(timezone(timedelta(hours=9)))
    assert t("openai.grants.earliest", "en", date=later) == "earliest expires 2026-11-15"
    assert t("grok.plan", "en", tier="") == "Plan: ."


def test_plural_forms_are_english_only():
    assert t("claude.promo.expired", "en", count=1) == "1 promo grant expired."
    assert t("claude.promo.expired", "en", count=2) == "2 promo grants expired."
    assert t("claude.promo.expired", "en", count=0) == "0 promo grants expired."
    assert t("claude.promo.expired", "zh", count=1) == "1 笔促销已过期。"
    assert t("openai.grants.valid", "en", count=1) == "1 grant"


@pytest.mark.parametrize(
    ("joiner", "zh", "en"),
    [
        (Joiner.SENTENCES, "本次未返回重复窗口数值冲突", "Not returned this time Conflicting"),
        (Joiner.SPACE, "本次未返回 重复窗口数值冲突", "Not returned this time Conflicting"),
        (Joiner.SEMICOLON, "本次未返回; 重复窗口数值冲突", "Not returned this time; Conflicting"),
        (Joiner.MIDDOT, "本次未返回 · 重复窗口数值冲突", "Not returned this time · Conflicting"),
        (Joiner.COMMA, "本次未返回，重复窗口数值冲突", "Not returned this time, Conflicting"),
    ],
)
def test_joiners(joiner, zh, en):
    text = join(joiner, A, B)
    assert render(text, "zh") == zh
    assert render(text, "en").startswith(en)


def test_nested_joins_render_and_round_trip():
    grants = join(
        Joiner.COMMA, msg("openai.grants.valid", count=2), msg("openai.grants.invalid", count=1)
    )
    text = join(Joiner.MIDDOT, msg("openai.granted", amount=ExactMoney("18", "USD")), grants)
    assert render(text, "zh") == "已授予 18.00 USD · 2 笔授予，1 笔无效"
    assert render(text, "en") == "Granted 18.00 USD · 2 grants, 1 invalid"
    assert _text_from_dict(_encode(text)) == text
    assert hash(_text_from_dict(_encode(text))) == hash(text)


def test_join_normalization():
    assert join(Joiner.SPACE) is None
    assert join(Joiner.SPACE, None, None) is None
    assert join(Joiner.SPACE, None, A) == A
    inner = join(Joiner.SPACE, A, B)
    # Same-joiner children are spliced; different joiners nest.
    assert join(Joiner.SPACE, inner, C) == MsgJoin(Joiner.SPACE, (A, B, C))
    assert join(Joiner.SEMICOLON, inner, C) == MsgJoin(Joiner.SEMICOLON, (inner, C))


def test_without_key_drops_top_level_messages_and_rejoins():
    text = join(Joiner.SPACE, msg("grok.missing"), msg("grok.period.weekly"))
    assert without_key(text, "grok.missing") == msg("grok.period.weekly")
    assert without_key(msg("grok.missing"), "grok.missing") is None
    assert without_key(A, "grok.missing") == A
    assert without_key(None, "grok.missing") is None
    three = join(Joiner.SPACE, msg("grok.missing"), A, B)
    assert without_key(three, "grok.missing") == MsgJoin(Joiner.SPACE, (A, B))
    # Equivalent to the old string surgery on the rendered zh text.
    old = render(text, "zh").replace(render(msg("grok.missing"), "zh"), "").strip()
    assert render(without_key(text, "grok.missing"), "zh") == old


def test_segments_mark_parameters():
    m = msg("console.total_mismatch", difference=Money(-1, "USD", 2))
    assert segments(m, "zh") == (("总额 − 明细合计 = ", None), ("-0.01 USD", "difference"))
    assert segments(m, "en") == (("Total − items = ", None), ("-0.01 USD", "difference"))
    promo = msg("claude.promo.expired", count=1)
    # Plural choices merge into the surrounding literal text.
    assert segments(promo, "en") == (("1", "count"), (" promo grant expired.", None))
    assert segments(msg("grok.plan", tier=""), "en") == (
        ("Plan: ", None),
        ("", "tier"),
        (".", None),
    )


def test_labels():
    assert metric_label_msg(MetricId.CLAUDE_FIVE_HOUR) == msg(
        "metric.claude.subscription.five_hour"
    )
    assert metric_label_msg("codex.subscription.window.300") == raw("codex.subscription.window.300")
    assert label_text(MetricId.CLAUDE_WEEKLY, "en") == "Claude weekly usage"
    assert label_text(MetricId.CLAUDE_WEEKLY, "zh") == "Claude 每周用量"
    assert label_text("codex.subscription.window.300", "en") is None
    assert t("reset.unknown", "en") == "Resets — unknown"


@pytest.mark.parametrize(
    "build",
    [
        lambda: msg("synthetic.unknown"),
        lambda: msg("claude.promo.expired"),
        lambda: msg("claude.promo.expired", count=1, extra=2),
        lambda: msg("claude.promo.expired", count="1"),
        lambda: msg("claude.promo.expired", count=True),
        lambda: msg("claude.promo.expired", count=-1),
        lambda: msg("claude.promo.expired", count=2**53),
        lambda: msg("time.span.m_s", m=1, s=100),
        lambda: msg("console.total_mismatch", difference=ExactMoney("1", "USD")),
        lambda: msg("openai.used", amount=Money(1, "USD", 2)),
        lambda: msg("openai.grants.earliest", date=datetime(2026, 1, 1)),
        lambda: msg("openai.grants.earliest", date="2026-01-01T00:00:00Z"),
        lambda: msg("grok.plan", tier=3),
        lambda: Msg("claude.missing", (("x", 1),)),
        lambda: Msg("claude.missing", [("a", 1)]),
        lambda: MsgJoin(Joiner.SPACE, (A,)),
        lambda: MsgJoin(Joiner.SPACE, (A,) * 17),
        lambda: MsgJoin("bogus", (A, B)),
        lambda: MsgJoin(Joiner.SPACE, (A, "text")),
        lambda: MsgJoin(Joiner.SPACE, (MsgJoin(Joiner.SPACE, (A, B)), C)),
    ],
)
def test_invalid_messages_are_rejected(build):
    with pytest.raises(DomainError):
        build()


def test_join_depth_is_bounded():
    joiners = (Joiner.SPACE, Joiner.COMMA, Joiner.MIDDOT, Joiner.SEMICOLON)
    text = A
    for joiner in joiners[:3]:
        text = MsgJoin(joiner, (text, B))
    assert render(text, "zh")
    with pytest.raises(DomainError):
        MsgJoin(joiners[3], (text, B))
    encoded = {"join": "semicolon", "parts": [_encode(text), _encode(B)]}
    with pytest.raises(DomainError):
        _text_from_dict(encoded)


def test_text_params_are_sanitized_and_bounded():
    assert msg("grok.plan", tier="\x1b[31mPro\x00 ").get("tier") == "Pro"
    assert len(msg("grok.plan", tier="x" * 500).get("tier")) == 120
    # Brackets stay for text (an IPv6 address), but raw text drops markup delimiters.
    assert msg("service.api.stopped", address="[::1]:1").get("address") == "[::1]:1"
    assert raw("[b]x").get("text") == "bx"
    assert len(raw("y" * 5000).get("text")) == 1024


def test_money_params_are_bounded_to_web_safe_integers():
    # The web decodes JSON numbers as doubles; ``int`` params share this bound.
    edge = 2**53 - 1
    for minor in (edge, -edge):
        assert msg("console.total_mismatch", difference=Money(minor, "USD", 2))
    for minor in (edge + 1, -edge - 1):
        with pytest.raises(DomainError):
            msg("console.total_mismatch", difference=Money(minor, "USD", 2))
    with pytest.raises(DomainError):
        _text_from_dict(
            {
                "key": "console.total_mismatch",
                "params": {"difference": {"minor": edge + 1, "currency": "USD", "exponent": 2}},
            }
        )


@pytest.mark.parametrize(
    "payload",
    [
        {"key": "claude.missing"},
        {"key": "claude.missing", "params": {}, "extra": 1},
        {"key": "synthetic.unknown", "params": {}},
        {"key": "claude.promo.expired", "params": {}},
        {"key": "claude.promo.expired", "params": {"count": 1, "x": 2}},
        {"key": "claude.promo.expired", "params": {"count": "1"}},
        {"key": "console.total_mismatch", "params": {"difference": "1 USD"}},
        {"key": "openai.used", "params": {"amount": {"amount": "x", "currency": "USD"}}},
        {"key": "openai.grants.earliest", "params": {"date": "2026-01-01"}},
        {"join": "space", "parts": [{"key": "claude.missing", "params": {}}]},
        {"join": "bogus", "parts": []},
        {"join": "space", "parts": [{"key": "claude.missing", "params": {}}] * 17},
        "plain text",
    ],
)
def test_wire_text_is_strictly_decoded(payload):
    with pytest.raises(DomainError):
        _text_from_dict(payload)


def test_metric_text_fields_and_wire_shape():
    source = SourceRef(SourceKind.OFFLINE_DEMO, "synthetic")
    metric = Metric(
        MetricId.CLAUDE_WEEKLY,
        metric_label_msg(MetricId.CLAUDE_WEEKLY),
        MetricState.UNKNOWN,
        source,
        detail=join(Joiner.SPACE, msg("demo.stale"), msg("demo.synthetic")),
    )
    data = _encode(metric)
    assert data["label"] == {"key": "metric.claude.subscription.weekly", "params": {}}
    assert data["detail"] == {
        "join": "space",
        "parts": [{"key": "demo.stale", "params": {}}, {"key": "demo.synthetic", "params": {}}],
    }
    # A plain str label is a convenience (sanitized raw text); a str detail is refused.
    assert Metric("x.y", "[a]b\x1b", MetricState.UNKNOWN, source).label == raw("ab")
    with pytest.raises(DomainError):
        Metric("x.y", "x", MetricState.UNKNOWN, source, detail="prose")
    with pytest.raises(DomainError):
        Metric("x.y", join(Joiner.SPACE, A, B), MetricState.UNKNOWN, source)
    snapshot = Snapshot(
        "00000000-0000-4000-8000-000000000001",
        (metric,),
        (),
        "partial",
        datetime(2026, 1, 1, tzinfo=UTC),
    )
    assert Snapshot.from_dict(snapshot.to_dict()) == snapshot


def test_legacy_diagnostic_and_string_text_are_rejected_on_decode():
    snapshot = Snapshot(
        "00000000-0000-4000-8000-000000000001",
        (Metric(MetricId.CLAUDE_WEEKLY, "x", MetricState.UNKNOWN, SourceRef("unresolved", "c")),),
        (),
        "partial",
        datetime(2026, 1, 1, tzinfo=UTC),
        diagnostic=Diagnostic("partial_data"),
    )
    data = snapshot.to_dict()
    assert data["diagnostic"] == {"code": "partial_data"}
    legacy = {**data, "diagnostic": {"code": "partial_data", "message": "部分数据缺失。"}}
    with pytest.raises(DomainError):
        Snapshot.from_dict(legacy)
    for field, value in (("label", "Claude"), ("detail", "prose")):
        metrics = [{**data["metrics"][0], field: value}]
        with pytest.raises(DomainError):
            Snapshot.from_dict({**data, "metrics": metrics})


# Maximal values for each parameter type that providers/services can emit.
_MAXIMAL = {
    "int": 2**53 - 1,
    "pad2": 99,
    "text": "W" * 120,
    "raw": "W" * 1024,
    "money": Money(-(2**53 - 1), "USD", 4),
    "cents": ExactMoney("-" + "9" * 40, "USD"),
    "date": datetime(9999, 12, 31, 23, 59, 59, tzinfo=UTC),
}


def test_rendered_length_of_every_message_is_bounded():
    for key, entry in CATALOG.items():
        m = msg(key, **{name: _MAXIMAL[kind] for name, kind in entry.params.items()})
        for lang in ("zh", "en"):
            assert len(render(m, lang)) <= 1024, (key, lang)
