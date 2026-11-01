"""Terminal-dashboard-only text in zh and en (``str.format`` templates).

Text that providers, the domain or both dashboards share lives in the message
catalog (``messages.json``); this module holds only what the TUI alone shows. The
zh values are the exact pre-i18n literals, so zh output stays byte-identical.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from cli_usage_api.i18n.catalog import Lang


@dataclass(frozen=True, slots=True, kw_only=True)
class TuiText:
    # Footer/help-panel binding descriptions.
    bind_back: str
    bind_quit: str
    bind_refresh: str
    bind_accounts: str
    bind_clear_selection: str
    bind_help: str
    info_footer: str
    # Preference notices and the language command.
    theme_title: str
    theme_unreadable: str
    theme_unavailable: str
    theme_unsaved: str
    language_title: str
    language_unavailable: str
    language_unsaved: str
    palette_zh_title: str
    palette_en_title: str
    palette_zh_help: str
    palette_en_help: str
    service_title: str
    service_failed: str
    # Dashboard chrome.
    filter_all: str
    banner_demo: str
    banner_live: str
    hint_compact: str
    hint_full: str
    no_accounts: str
    status_counts: str
    status_retry: str
    status_soonest: str
    awaiting_refresh: str
    countdown: str
    # Text summaries (details screen).
    value_unknown: str
    value_blocked: str
    value_not_applicable: str
    value_share: str
    value_quota: str
    value_counts: str
    overage: str
    overage_word: str
    row_disabled: str
    row_pending: str
    flag_last_known: str
    flag_stale: str
    row_reset: str
    row_expiry: str
    row_observed: str
    row_retry: str
    # Account headers.
    clock_fetched: str
    clock_attempted: str
    clock_retry: str
    chip_disabled: str
    chip_pending: str
    chip_last_known: str
    chip_stale: str
    # Metric row cells.
    cell_disabled: str
    cell_no_data: str
    cell_blocked: str
    cell_not_applicable: str
    cell_unknown: str
    cell_no_reset: str
    # A shorter fallback when the full text does not fit (zh: identical, so unchanged).
    cell_no_reset_short: str
    cell_used: str
    cell_left: str
    counts_line: str
    counts_short: str
    reset_dash: str
    reset_passed_full: str
    reset_passed_short: str
    # Details screen.
    details_title: str
    d_provenance: str
    d_contract: str
    d_version: str
    d_reset_utc: str
    d_expiry_utc: str
    d_fetched_utc: str
    d_attempted_utc: str
    d_retry_utc: str
    d_pool: str
    d_exact: str
    d_org: str
    d_grant: str
    # Actions.
    refresh_pending: str
    accounts_title: str
    accounts_empty: str
    help_title: str
    help_body: str


TUI_ZH = TuiText(
    bind_back="返回",
    bind_quit="退出",
    bind_refresh="刷新",
    bind_accounts="账号",
    bind_clear_selection="取消选择",
    bind_help="帮助",
    info_footer="Esc 返回 · ↑↓ / PgUp PgDn 滚动",
    theme_title="主题设置",
    theme_unreadable="无法读取主题设置，已使用 nord；请检查 settings.json 的格式和权限。",
    theme_unavailable="已保存的主题不可用，已使用 nord；可重新选择主题。",
    theme_unsaved="本次主题已应用，但无法确认保存；请检查 settings.json 的格式和权限。",
    language_title="语言设置",
    language_unavailable="已保存的语言不可用，已使用中文；可在命令面板中重新选择。",
    language_unsaved="本次语言已应用，但无法确认保存；请检查 settings.json 的格式和权限。",
    palette_zh_title="语言 / Language: 中文",
    palette_en_title="语言 / Language: English",
    palette_zh_help="切换界面语言为中文",
    palette_en_help="切换界面语言为英文",
    service_title="服务",
    service_failed="后台服务启动失败；仪表盘继续运行。",
    filter_all="全部账号",
    banner_demo="DEMO 离线合成演示 — 不代表真实账号或已验证的 Codex 实时额度",
    banner_live="LIVE 实时用量",
    hint_compact="窗口较小：↑↓ 滚动，Enter 详情；建议放大终端",
    hint_full="Tab 切换 · ↑↓ 选择/滚动 · Enter 详情 · ? 帮助",
    no_accounts="暂无账号 / No accounts — 按 a 打开账号管理并添加连接。",
    status_counts="fresh {fresh} · STALE {stale} · pending {pending}",
    status_retry=" · retry {countdown}",
    status_soonest=" · 最近重置 {label} {when}",
    awaiting_refresh="等待刷新 / awaiting refresh",
    countdown="{days}天 {hh:02}:{mm:02}:{ss:02}",
    value_unknown="— 未知 / no data",
    value_blocked="— 阻塞 / blocked",
    value_not_applicable="— 不适用 / not applicable",
    value_share="已用 {pct}% [{bar}]",
    value_quota="已用 {used}% 剩余 {remaining}%",
    value_counts="已用 {used} / 上限 {limit} / 剩余 {left}",
    overage="超额 +{pct}%",
    overage_word="超额 ",
    row_disabled="\n  — 已禁用 / disabled",
    row_pending="\n  — 暂无数据 / no data · 等待首次观察 / pending",
    flag_last_known=" LAST KNOWN 上次已知",
    flag_stale=" STALE 过期",
    row_reset="  重置 {time} · {countdown}",
    row_expiry="  到期 {time}",
    row_observed="  成功 / fresh {fetched} · 尝试 / attempt {attempted}",
    row_retry="  重试 / retry {time} · {countdown}",
    clock_fetched="成功 ",
    clock_attempted=" · 尝试 {clock}",
    clock_retry="重试 / retry {clock} · ",
    chip_disabled="⏸ 已禁用 / disabled — 不轮询（a 账号管理）",
    chip_pending="… 等待首次观察 / pending",
    chip_last_known="LAST KNOWN 上次已知",
    chip_stale="STALE 过期{count}",
    cell_disabled="— 已禁用 / disabled",
    cell_no_data="— 暂无数据 / no data",
    cell_blocked="✖ 阻塞 / blocked",
    cell_not_applicable="不适用 / not applicable",
    cell_unknown=" 未知 / no data ",
    cell_no_reset="无周期重置",
    cell_no_reset_short="无周期重置",
    cell_used="已用 {value}",
    cell_left="剩余 {value}",
    counts_line="次数 已用 {used} / 上限 {limit} / 剩余 {left}",
    counts_short="{used} / {limit} 次",
    reset_dash="重置 —",
    reset_passed_full="⟳ 等待刷新 / awaiting refresh · STALE",
    reset_passed_short="⟳ awaiting refresh · STALE",
    details_title="用量详情 / Details",
    d_provenance="来源 / provenance: {kind}",
    d_contract="契约: {contract}",
    d_version="版本敏感: {flag}",
    d_reset_utc="重置 UTC: {time}",
    d_expiry_utc="到期 UTC: {time}",
    d_fetched_utc="成功 UTC: {time}",
    d_attempted_utc="尝试 UTC: {time}",
    d_retry_utc="重试 UTC: {time}",
    d_pool="属于共享池 {pool}",
    d_exact="精确金额 / exact: {amount} {currency}",
    d_org="组织: {org}",
    d_grant=(
        "\n赠款 / grant {category}: {name} / {program} / {id}"
        "\n  授予 {granted} · 剩余 {remaining}"
        "\n  到期 {local} · UTC {utc}"
    ),
    refresh_pending="刷新请求已合并 / refresh pending；仍遵守限流重试期限。",
    accounts_title="账号管理",
    accounts_empty="暂无账号。需要注入账号与凭据存储后添加连接；不读取隐式配置。",
    help_title="帮助 / Help",
    help_body=(
        "q / Ctrl-C 退出（包括对话框）\n"
        "r 请求刷新；调度器合并并遵守重试期限\n"
        "a 账号管理（Shift+↑↓ 或拖动调整账号顺序）；DEMO 只读\n"
        "Tab / Shift-Tab 切换控件；↑↓ 选择并滚动；Enter 查看详情\n"
        "Escape 主界面取消选择；弹窗返回\n"
        "\n"
        "已用 / 剩余为数值，条形图仅绘图限制在 100%。\n"
        "STALE / LAST KNOWN 为旧观察，不是当前实时额度。倒计时结束等待刷新，不会清零。\n"
        "余额有币种；赠款到期不等于周期重置。OpenAI Platform 金额按分显示（银行家舍入，舍入时注明）；"
        "Codex credits 余额显示两位小数；金额与 credits 按千位加逗号；API/数据保留精确值。"
        "GrokBuild / GrokChat 消耗同一共享池。\n"
        "Codex 每周用量为七天窗口，不表示日历周；缺失时显示未知。"
        "Codex 5h 用量及其他时长/独立池仅在上游报告时显示，不相加。DEMO 是合成样例，不是实时额度证据。\n"
        "\n"
        "凭据过期请在官方客户端重新登录或在账号管理中替换；本程序不刷新上游令牌。"
    ),
)

TUI_EN = TuiText(
    bind_back="Back",
    bind_quit="Quit",
    bind_refresh="Refresh",
    bind_accounts="Accounts",
    bind_clear_selection="Clear selection",
    bind_help="Help",
    info_footer="Esc back · ↑↓ / PgUp PgDn scroll",
    theme_title="Theme settings",
    theme_unreadable=(
        "Couldn't read theme settings; using nord. Check settings.json format and permissions."
    ),
    theme_unavailable="Saved theme is unavailable; using nord. You can choose a theme again.",
    theme_unsaved=(
        "Theme applied for this session, but saving couldn't be confirmed. "
        "Check settings.json format and permissions."
    ),
    language_title="Language settings",
    language_unavailable=(
        "Saved language is unavailable; using Chinese. Choose again from the command palette."
    ),
    language_unsaved=(
        "Language applied for this session, but saving couldn't be confirmed. "
        "Check settings.json format and permissions."
    ),
    palette_zh_title="语言 / Language: 中文",
    palette_en_title="语言 / Language: English",
    palette_zh_help="Switch the interface to Chinese",
    palette_en_help="Switch the interface to English",
    service_title="Service",
    service_failed="Background service failed to start; the dashboard keeps running.",
    filter_all="All accounts",
    banner_demo="DEMO offline synthetic data — no real accounts or verified live Codex quota",
    banner_live="LIVE usage",
    hint_compact="Small window: ↑↓ scroll, Enter details; enlarge the terminal",
    hint_full="Tab switch · ↑↓ select/scroll · Enter details · ? help",
    no_accounts="No accounts — press a to open account management and add a connection.",
    status_counts="fresh {fresh} · STALE {stale} · pending {pending}",
    status_retry=" · retry {countdown}",
    status_soonest=" · next reset {label} {when}",
    awaiting_refresh="awaiting refresh",
    countdown="{days}d {hh:02}:{mm:02}:{ss:02}",
    value_unknown="— no data",
    value_blocked="— blocked",
    value_not_applicable="— not applicable",
    value_share="Used {pct}% [{bar}]",
    value_quota="Used {used}% left {remaining}%",
    value_counts="Used {used} / limit {limit} / left {left}",
    overage="Over +{pct}%",
    overage_word="Over ",
    row_disabled="\n  — disabled",
    row_pending="\n  — no data · pending",
    flag_last_known=" LAST KNOWN",
    flag_stale=" STALE",
    row_reset="  Resets {time} · {countdown}",
    row_expiry="  Expires {time}",
    row_observed="  Fetched {fetched} · Tried {attempted}",
    row_retry="  Retry {time} · {countdown}",
    clock_fetched="Fetched ",
    clock_attempted=" · Tried {clock}",
    clock_retry="Retry {clock} · ",
    chip_disabled="⏸ disabled — not polled (a: accounts)",
    chip_pending="… pending",
    chip_last_known="LAST KNOWN",
    chip_stale="STALE{count}",
    cell_disabled="— disabled",
    cell_no_data="— no data",
    cell_blocked="✖ blocked",
    cell_not_applicable="not applicable",
    cell_unknown=" no data ",
    cell_no_reset="No periodic reset",
    cell_no_reset_short="No reset",
    cell_used="Used {value}",
    cell_left="Left {value}",
    counts_line="Uses: used {used} / limit {limit} / left {left}",
    counts_short="{used} / {limit} uses",
    reset_dash="Resets —",
    reset_passed_full="⟳ awaiting refresh · STALE",
    reset_passed_short="⟳ awaiting refresh · STALE",
    details_title="Details",
    d_provenance="Provenance: {kind}",
    d_contract="Contract: {contract}",
    d_version="Version-sensitive: {flag}",
    d_reset_utc="Reset UTC: {time}",
    d_expiry_utc="Expiry UTC: {time}",
    d_fetched_utc="Fetched UTC: {time}",
    d_attempted_utc="Tried UTC: {time}",
    d_retry_utc="Retry UTC: {time}",
    d_pool="In shared pool {pool}",
    d_exact="Exact: {amount} {currency}",
    d_org="Organization: {org}",
    d_grant=(
        "\nGrant {category}: {name} / {program} / {id}"
        "\n  Granted {granted} · Remaining {remaining}"
        "\n  Expires {local} · UTC {utc}"
    ),
    refresh_pending="Refresh pending; rate-limit retry times still apply.",
    accounts_title="Accounts",
    accounts_empty=(
        "No accounts. Inject an account and credential store before adding connections; "
        "implicit configuration isn't read."
    ),
    help_title="Help",
    help_body=(
        "q / Ctrl-C quit (including dialogs)\n"
        "r request a refresh; the scheduler coalesces it and honors retry times\n"
        "a accounts (Shift+↑↓ or drag to reorder); read-only in DEMO\n"
        "Tab / Shift-Tab switch controls; ↑↓ select and scroll; Enter details\n"
        "Escape clears the selection on the dashboard; goes back in dialogs\n"
        "\n"
        "Used / Left are numbers; bars are only drawn capped at 100%.\n"
        "STALE / LAST KNOWN are older observations, not current live quota. "
        "A finished countdown awaits a refresh; nothing resets to zero.\n"
        "Balances carry a currency; grant expiry is not a periodic reset. "
        "OpenAI Platform amounts show cents (banker's rounding, noted when rounded); "
        "Codex credits show two decimals; amounts and credits use thousands separators; "
        "the API/data keep exact values. GrokBuild / GrokChat draw on the same shared pool.\n"
        "Codex weekly usage is a seven-day window, not a calendar week; it shows unknown when "
        "missing. Codex 5h usage and other durations/separate pools appear only when upstream "
        "reports them and are not summed. DEMO is a synthetic sample, not evidence of live "
        "quota.\n"
        "\n"
        "When a credential expires, sign in again in the official client or replace it in "
        "account management; this program does not refresh upstream tokens."
    ),
)

TUI: Mapping[Lang, TuiText] = MappingProxyType({"zh": TUI_ZH, "en": TUI_EN})
