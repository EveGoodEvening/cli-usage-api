"""The shared message catalog: format rules, coverage, invariants and frozen zh text."""

import json
import re
from importlib.resources import files
from pathlib import Path

import pytest

from cli_usage_api.domain import DIAGNOSTIC_CODES, DIAGNOSTIC_MESSAGES, FetchState, MetricId
from cli_usage_api.i18n import DEFAULT_LANGUAGE, LANGUAGES, Joiner, normalize_language
from cli_usage_api.i18n.catalog import (
    CATALOG,
    JOINERS,
    CatalogError,
    _entry,
    parse_template,
    template,
)

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "src" / "cli_usage_api" / "i18n" / "messages.json"
MIRROR = ROOT / "web" / "src" / "i18n" / "messages.json"
CJK = re.compile(r"[　-〿一-鿿＀-￯]")
PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)(\|[^{}|]*\|[^{}|]*)?\}")
# Diagnostic codes whose short label repeats the fetch-state label (web dedupes by code).
REPEATS_STATE = {
    "auth_required",
    "permission_denied",
    "rate_limited",
    "network_error",
    "provider_error",
    "schema_error",
    "unconfigured",
}
# Leaf detail keys: param-free provider/demo/common messages grouped by rendered text.
DETAIL_PREFIXES = ("claude.", "codex.", "grok.", "console.", "openai.", "demo.", "common.")

FROZEN_ZH = {
    "raw": "{text}",
    "metric_dyn.codex.window": "Codex {span} 用量",
    "metric_dyn.codex.pool": "Codex 独立池 {span} 用量",
    "metric_dyn.codex.named": "Codex {name} {span} 用量",
    "metric_dyn.codex.pool_weekly": "Codex 独立池每周用量",
    "metric_dyn.codex.named_weekly": "Codex {name} 每周用量",
    "metric.claude.subscription.five_hour": "Claude 5h 用量",
    "metric.claude.subscription.weekly": "Claude 每周用量",
    "metric.claude.subscription.fable_weekly": "Claude Fable 每周用量",
    "metric.claude.platform.purchased_balance": "Claude Platform 购买余额",
    "metric.claude.platform.promotional_balance": "Claude Platform 赠送余额",
    "metric.claude.platform.total_balance": "Claude Platform 总余额",
    "metric.codex.subscription.weekly": "Codex 每周用量",
    "metric.codex.subscription.five_hour": "Codex 5h 用量",
    "metric.codex.subscription.credits": "Codex credits 余额",
    "metric.claude.subscription.credit_balance": "Claude credits 余额",
    "metric.openai.platform.available_balance": "OpenAI 可用余额",
    "metric.openai.platform.paid_available_balance": "OpenAI 付费余额",
    "metric.claude.subscription.extra_usage": "Claude 额外用量",
    "metric.grok.subscription.shared_pool": "Grok 共享池",
    "metric.grok.product.build": "GrokBuild",
    "metric.grok.product.chat": "GrokChat",
    "metric_alt.grok_aggregate": "Grok 汇总",
    "metric_short.claude.platform.purchased_balance": "购买余额",
    "metric_short.claude.platform.promotional_balance": "赠送余额",
    "metric_short.claude.platform.total_balance": "总余额",
    "state.ok": "正常",
    "state.partial": "部分数据",
    "state.unconfigured": "未配置",
    "state.auth_required": "需要重新连接",
    "state.permission_denied": "权限不足",
    "state.rate_limited": "限流",
    "state.network_error": "网络错误",
    "state.provider_error": "服务错误",
    "state.schema_error": "数据格式错误",
    "state.upstream_contract_missing": "阻塞：上游契约缺失",
    "diagnostic_label.invalid_config": "配置无效",
    "diagnostic_label.credential_unavailable": "凭据不可用",
    "diagnostic_label.credential_expired": "凭据已过期",
    "diagnostic_label.credential_mismatch": "凭据类型不匹配",
    "diagnostic_label.unsafe_credential_file": "凭据文件不安全",
    "diagnostic_label.credential_selection_required": "需要选择凭据",
    "diagnostic_label.secure_store_unavailable": "安全存储不可用",
    "diagnostic_label.organization_selection_required": "需要选择组织",
    "diagnostic_label.forbidden_request": "请求不在允许范围",
    "diagnostic_label.auth_required": "需要重新连接",
    "diagnostic_label.permission_denied": "权限不足",
    "diagnostic_label.rate_limited": "限流",
    "diagnostic_label.network_error": "网络错误",
    "diagnostic_label.provider_error": "服务错误",
    "diagnostic_label.schema_error": "数据格式错误",
    "diagnostic_label.response_too_large": "响应过大",
    "diagnostic_label.partial_data": "部分数据缺失",
    "diagnostic_label.balance_mismatch": "余额明细与总额不一致",
    "diagnostic_label.unconfigured": "未配置",
    "diagnostic_label.upstream_contract_missing": "上游契约缺失",
    "diagnostic.invalid_config": "配置无效：请修正后再保存。",
    "diagnostic.credential_unavailable": "凭据不可用：请重新连接账号。",
    "diagnostic.credential_expired": "凭据已过期：请在官方应用中重新登录。",
    "diagnostic.credential_mismatch": "凭据类型不匹配：请选择此服务支持的凭据。",
    "diagnostic.unsafe_credential_file": "凭据文件不安全：需为本人所有的私有普通文件。",
    "diagnostic.credential_selection_required": "需要选择凭据：请选择要使用的登录配置。",
    "diagnostic.secure_store_unavailable": "安全存储不可用：请解锁，或改用仅本次会话保存。",
    "diagnostic.organization_selection_required": "需要选择组织：请选择可访问的计费组织。",
    "diagnostic.forbidden_request": "请求不在允许范围。",
    "diagnostic.auth_required": "需要重新连接：请用支持的凭据重新连接。",
    "diagnostic.permission_denied": "权限不足：请检查所选组织和账号权限。",
    "diagnostic.rate_limited": "限流：到重试时间后再刷新。",
    "diagnostic.network_error": "网络错误：请检查网络后重试。",
    "diagnostic.provider_error": "服务错误：请稍后重试。",
    "diagnostic.schema_error": "数据格式错误：响应不符合支持的格式。",
    "diagnostic.response_too_large": "响应过大。",
    "diagnostic.partial_data": "部分数据缺失。",
    "diagnostic.balance_mismatch": "余额明细与总额不一致；差额见总余额详情。",
    "diagnostic.unconfigured": "未配置：连接账号后开始读取。",
    "diagnostic.upstream_contract_missing": "上游契约缺失：暂无可用的读取接口。",
    "common.balance_unavailable": "余额不可用。",
    "common.rate_limited_read": "限流：到重试时间后再读取。",
    "claude.missing": "本次未返回。",
    "claude.fable_conflict": "Fable 窗口数值冲突。",
    "claude.credits.fail.auth_required": "未授权：请重新连接账号。",
    "claude.credits.fail.permission_denied": "无计费权限，或此方案不支持预付 credits。",
    "claude.credits.fail.organization_not_found": "找不到组织：请在账号设置中重新选择。",
    "claude.credits.fail.schema_error": "响应格式无效。",
    "claude.credits.fail.fallback": "读取失败。",
    "claude.credits.amount_invalid": "金额无效。",
    "claude.credits.amount_missing": "未返回金额。",
    "claude.credits.currency_unsupported": "币种缺失或不受支持。",
    "claude.credits.auto_reload_on": "自动充值开。",
    "claude.credits.auto_reload_off": "自动充值关。",
    "claude.credits.expiry_months": "有效期 {months} 个月。",
    "claude.promo.malformed": "促销信息格式无效。",
    "claude.promo.active": "含促销 {amount}（{count} 笔），最早 {date} 到期。",
    "claude.promo.expired": "{count} 笔促销已过期。",
    "claude.promo.invalid": "部分促销条目无效。",
    "claude.extra.malformed": "Extra usage format is invalid; values are unknown.",
    "claude.extra.status_invalid": "Extra usage status is missing or invalid; values are unknown.",
    "claude.extra.unavailable": "Extra usage is currently unavailable.",
    "claude.extra.reason": "Reason: {reason}.",
    "claude.extra.period": "Extra usage spend in the current billing period; the server provides no reset time.",
    "claude.extra.spend_invalid": "Reported spend is invalid; amount unknown.",
    "claude.extra.limit_invalid": "Reported monthly limit is invalid; amount unknown.",
    "claude.extra.no_cap": "No monthly spending cap.",
    "claude.extra.cap_unreported": "Monthly spending cap is not reported; cap is unknown.",
    "claude.extra.currency_unsupported": "Currency is missing or unsupported; amounts are unknown.",
    "claude.extra.utilization_invalid": "Reported cap utilization is invalid; utilization unknown.",
    "codex.missing": "本次未返回",
    "codex.window_conflict": "重复窗口数值冲突",
    "codex.credits.malformed": "credits 格式无效；缺失不代表为零。",
    "codex.credits.count_unknown": "有可用 credits，但数量未知；缺失不代表为零。",
    "grok.missing": "Usage is unavailable in this response; missing does not mean zero.",
    "grok.period.weekly": "周期：每周。",
    "grok.period.monthly": "周期 monthly。",
    "grok.period.other": "周期 period。",
    "grok.pool_unknown": "与共享池关系未知。",
    "grok.period_reset_invalid": "周期重置时间无效。",
    "grok.plan": "方案 {tier}。",
    "grok.pool_share": "占共享池额度。",
    "console.grants.list_invalid": "赠款列表缺失或无效。",
    "console.grants.grant_invalid": "赠款无效。",
    "console.grants.amount_invalid": "赠款金额无效。",
    "console.grants.expiry_unknown": "部分赠款到期时间未知，已计入。",
    "console.grants.subscription_credits": "含订阅赠送的 API credits。",
    "console.total_mismatch": "总额 − 明细合计 = {difference}",
    "console.total_invalid": "总额缺失或无效。",
    "openai.available_missing": "可用余额缺失或无效",
    "openai.fail.credential_unavailable": "无会话密钥：请粘贴新的会话密钥重新连接。",
    "openai.fail.credential_expired": "会话已过期：请粘贴新的会话密钥重新连接。",
    "openai.fail.auth_required": "会话被拒绝：请粘贴新的会话密钥重新连接。",
    "openai.fail.credential_mismatch": "仅支持 platform.openai.com 会话密钥，API key（sk-...）不可用。",
    "openai.fail.permission_denied": "权限不足：需要该组织的计费权限，且组织须为预付费。",
    "openai.granted": "已授予 {amount}",
    "openai.used": "已用 {amount}",
    "openai.grants.list_invalid": "授予列表无效",
    "openai.grants.valid": "{count} 笔授予",
    "openai.grants.expired": "{count} 笔已过期",
    "openai.grants.earliest": "最早 {date} 到期",
    "openai.grants.invalid": "{count} 笔无效",
    "openai.paid_unsupported": "付费余额格式不受支持",
    "demo.synthetic": "Fictional synthetic demonstration; not live account data.",
    "demo.synthetic_missing": "Synthetic missing or malformed field; current value unknown, never zero.",
    "demo.stale": "Synthetic stale LAST KNOWN observation; latest attempt failed.",
    "service.api.stopped": "API {address} 已停止",
    "service.api.running_open": "API {address} 无认证（本机演示）",
    "service.api.running_token": "API {address} 令牌认证",
    "service.api.crashed": "API 服务已意外停止；仪表盘继续运行。重启 usage --api 以恢复。",
    "time.span.d_h": "{d}天{h}小时",
    "time.span.d": "{d}天",
    "time.span.h_m": "{h}小时{m}分",
    "time.span.h": "{h}小时",
    "time.span.m_s": "{m}分{s}秒",
    "time.span.m": "{m}分钟",
    "time.span.s": "{s}秒",
    "time.in": "{span}后",
    "time.ago": "{span}前",
    "time.just_now": "刚刚",
    "time.yesterday": "昨天 {clock}",
    "time.today": "今天 {clock}",
    "time.tomorrow": "明天 {clock}",
    "time.weekday.mon": "周一 {clock}",
    "time.weekday.tue": "周二 {clock}",
    "time.weekday.wed": "周三 {clock}",
    "time.weekday.thu": "周四 {clock}",
    "time.weekday.fri": "周五 {clock}",
    "time.weekday.sat": "周六 {clock}",
    "time.weekday.sun": "周日 {clock}",
    "reset.unknown": "重置 — 未知",
    "expiry.at": "到期 {when}",
    "value.rounded": "已舍入到分",
    "value.unlimited": "不限量 / Unlimited",
}

# Today's (pre-i18n) zh literals from their old homes, pinned independently.
DIAGNOSTIC_ZH = {
    "invalid_config": "配置无效：请修正后再保存。",
    "credential_unavailable": "凭据不可用：请重新连接账号。",
    "credential_expired": "凭据已过期：请在官方应用中重新登录。",
    "credential_mismatch": "凭据类型不匹配：请选择此服务支持的凭据。",
    "unsafe_credential_file": "凭据文件不安全：需为本人所有的私有普通文件。",
    "credential_selection_required": "需要选择凭据：请选择要使用的登录配置。",
    "secure_store_unavailable": "安全存储不可用：请解锁，或改用仅本次会话保存。",
    "organization_selection_required": "需要选择组织：请选择可访问的计费组织。",
    "forbidden_request": "请求不在允许范围。",
    "auth_required": "需要重新连接：请用支持的凭据重新连接。",
    "permission_denied": "权限不足：请检查所选组织和账号权限。",
    "rate_limited": "限流：到重试时间后再刷新。",
    "network_error": "网络错误：请检查网络后重试。",
    "provider_error": "服务错误：请稍后重试。",
    "schema_error": "数据格式错误：响应不符合支持的格式。",
    "response_too_large": "响应过大。",
    "partial_data": "部分数据缺失。",
    "balance_mismatch": "余额明细与总额不一致；差额见总余额详情。",
    "unconfigured": "未配置：连接账号后开始读取。",
    "upstream_contract_missing": "上游契约缺失：暂无可用的读取接口。",
}
TUI_METRIC_LABELS = {
    "claude.subscription.five_hour": "Claude 5h 用量",
    "claude.subscription.weekly": "Claude 每周用量",
    "claude.subscription.fable_weekly": "Claude Fable 每周用量",
    "claude.platform.purchased_balance": "Claude Platform 购买余额",
    "claude.platform.promotional_balance": "Claude Platform 赠送余额",
    "claude.platform.total_balance": "Claude Platform 总余额",
    "codex.subscription.weekly": "Codex 每周用量",
    "codex.subscription.five_hour": "Codex 5h 用量",
    "codex.subscription.credits": "Codex credits 余额",
    "claude.subscription.credit_balance": "Claude credits 余额",
    "openai.platform.available_balance": "OpenAI 可用余额",
    "openai.platform.paid_available_balance": "OpenAI 付费余额",
    "claude.subscription.extra_usage": "Claude 额外用量",
    "grok.subscription.shared_pool": "Grok 共享池",
    "grok.product.build": "GrokBuild",
    "grok.product.chat": "GrokChat",
}
TUI_STATE_LABELS = {
    "ok": "正常",
    "partial": "部分数据",
    "unconfigured": "未配置",
    "auth_required": "需要重新连接",
    "permission_denied": "权限不足",
    "rate_limited": "限流",
    "network_error": "网络错误",
    "provider_error": "服务错误",
    "schema_error": "数据格式错误",
    "upstream_contract_missing": "阻塞：上游契约缺失",
}
WEB_DIAGNOSTIC_LABELS = {
    "credential_unavailable": "凭据不可用",
    "credential_expired": "凭据已过期",
    "credential_mismatch": "凭据类型不匹配",
    "unsafe_credential_file": "凭据文件不安全",
    "credential_selection_required": "需要选择凭据",
    "secure_store_unavailable": "安全存储不可用",
    "organization_selection_required": "需要选择组织",
    "forbidden_request": "请求不在允许范围",
    "auth_required": "需要重新连接",
    "permission_denied": "权限不足",
    "rate_limited": "限流",
    "network_error": "网络错误",
    "provider_error": "服务错误",
    "schema_error": "数据格式错误",
    "response_too_large": "响应过大",
    "partial_data": "部分数据缺失",
    "balance_mismatch": "余额明细与总额不一致",
    "unconfigured": "未配置",
    "upstream_contract_missing": "上游契约缺失",
    "invalid_config": "配置无效",
}
WEB_CONSOLE_SHORT_LABELS = {
    "claude.platform.purchased_balance": "购买余额",
    "claude.platform.promotional_balance": "赠送余额",
    "claude.platform.total_balance": "总余额",
}


def raw_catalog() -> dict:
    return json.loads(SOURCE.read_text(encoding="utf-8"))


def test_catalog_is_packaged_and_resolvable():
    assert files("cli_usage_api").joinpath("i18n/messages.json").is_file()
    assert raw_catalog()["format"] == 1
    assert LANGUAGES == ("zh", "en") and DEFAULT_LANGUAGE == "zh"


def test_format_rules_hold_for_every_entry():
    data = raw_catalog()
    assert data["languages"] == ["zh", "en"]
    assert set(data["joiners"]) == {item.value for item in Joiner}
    assert set(JOINERS) == set(Joiner)
    for key, entry in data["messages"].items():
        assert re.fullmatch(r"[a-z0-9_]+(\.[a-z0-9_]+)*", key) and len(key) <= 96
        assert set(entry) <= {"params", "zh", "en"}
        params = entry.get("params", {})
        assert len(params) <= 8
        for lang in LANGUAGES:
            text = entry[lang]
            assert isinstance(text, str) and text
            names = set()
            for match in PLACEHOLDER.finditer(text):
                names.add(match[1])
                if match[2]:
                    assert lang == "en" and params[match[1]] == "int", key
            assert names == set(params), (key, lang)
            # Nothing but placeholders uses braces.
            assert "{" not in PLACEHOLDER.sub("", text) and "}" not in PLACEHOLDER.sub("", text)
        assert ("raw" in params.values()) == (key == "raw")
        assert set(CATALOG[key].params.items()) == set(params.items())


@pytest.mark.parametrize(
    "entry",
    [
        {"zh": "x"},
        {"zh": "", "en": "x"},
        {"zh": "x", "en": "x", "fr": "x"},
        {"zh": "{n}", "en": "x", "params": {"n": "int"}},
        {"zh": "{n}", "en": "{n}"},
        {"zh": "{n}", "en": "{n}", "params": {"n": "float"}},
        {"zh": "{n|a|b}", "en": "{n}", "params": {"n": "int"}},
        {"zh": "{s}", "en": "{s|a|b}", "params": {"s": "text"}},
        {"zh": "{n} }", "en": "{n}", "params": {"n": "int"}},
        {"zh": "{N}", "en": "{N}", "params": {"N": "int"}},
        {"zh": "{t}", "en": "{t}", "params": {"t": "raw"}},
        {"zh": "x", "en": "x", "params": {f"p{i}": "int" for i in range(9)}},
    ],
)
def test_loader_rejects_malformed_entries(entry):
    with pytest.raises(CatalogError):
        _entry("synthetic.key", entry)


def test_loader_rejects_bad_keys_and_stray_braces():
    for key in ("Upper", "a..b", ".a", "a" * 97, "a-b"):
        with pytest.raises(CatalogError):
            _entry(key, {"zh": "x", "en": "x"})
    for text in ("{", "}", "a{b", "{1}", "{a|b}"):
        with pytest.raises(CatalogError):
            parse_template(text)
    assert parse_template("a {n|x|y} b") == ("a ", ("n", ("x", "y")), " b")


def test_english_has_no_cjk():
    for key, entry in CATALOG.items():
        assert not CJK.search(entry.templates["en"]), key
    for joiner in Joiner:
        assert not CJK.search(JOINERS[joiner]["en"])


def test_coverage_of_metrics_states_and_diagnostics():
    metric_keys = {key for key in CATALOG if key.startswith("metric.")}
    assert metric_keys == {f"metric.{item.value}" for item in MetricId}
    assert len(metric_keys) == 16
    assert {key for key in CATALOG if key.startswith("state.")} == {
        f"state.{item.value}" for item in FetchState
    }
    assert len(DIAGNOSTIC_CODES) == 20
    for prefix in ("diagnostic.", "diagnostic_label."):
        assert {key for key in CATALOG if key.startswith(prefix)} == {
            prefix + code for code in DIAGNOSTIC_CODES
        }


@pytest.mark.parametrize("lang", LANGUAGES)
def test_diagnostic_label_invariants(lang):
    for code in DIAGNOSTIC_CODES:
        # (a) The message starts with its short label.
        assert template(f"diagnostic.{code}", lang).startswith(
            template(f"diagnostic_label.{code}", lang)
        ), code
    for code in DIAGNOSTIC_CODES:
        for state in FetchState:
            same = template(f"diagnostic_label.{code}", lang) == template(f"state.{state}", lang)
            # (b) exactly the repeated codes equal their own state label; (c) no other pair.
            assert same == (code in REPEATS_STATE and code == state.value), (code, state)


def test_param_free_detail_keys_group_identically_in_both_languages():
    leaves = [
        key
        for key, entry in CATALOG.items()
        if key.startswith(DETAIL_PREFIXES) and not entry.params
    ]
    zh = {template(key, "zh"): key for key in leaves}
    en = {template(key, "en"): key for key in leaves}
    assert len(zh) == len(en) == len(leaves)


def test_zh_text_is_frozen():
    assert {key: template(key, "zh") for key in CATALOG} == FROZEN_ZH
    assert dict(DIAGNOSTIC_MESSAGES) == DIAGNOSTIC_ZH
    for code, text in DIAGNOSTIC_ZH.items():
        assert template(f"diagnostic.{code}", "zh") == text
    for metric_id, text in TUI_METRIC_LABELS.items():
        assert template(f"metric.{metric_id}", "zh") == text
    for state, text in TUI_STATE_LABELS.items():
        assert template(f"state.{state}", "zh") == text
    assert template("value.rounded", "zh") == "已舍入到分"
    for code, text in WEB_DIAGNOSTIC_LABELS.items():
        assert template(f"diagnostic_label.{code}", "zh") == text
    for metric_id, text in WEB_CONSOLE_SHORT_LABELS.items():
        assert template(f"metric_short.{metric_id}", "zh") == text


def test_web_mirror_is_a_byte_copy():
    if not MIRROR.parent.parent.is_dir():
        pytest.skip("web/ is not present")
    assert MIRROR.read_bytes() == SOURCE.read_bytes()


def test_normalize_language():
    assert normalize_language("zh") == "zh"
    assert normalize_language("en") == "en"
    for value in ("fr", "EN", "", None, 1, ["en"], "zh-CN"):
        assert normalize_language(value) == "zh"
