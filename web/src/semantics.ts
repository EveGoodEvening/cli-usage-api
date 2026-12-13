// Domain meaning shared by every view. Mirrors src/cli_usage_api/tui/dashboard.py where the
// TUI already settled a rule (labels, Grok aggregate naming, nesting, hoisting).

import type { AccountView, Dashboard, FetchState, Lang, Metric, ProviderId, Snapshot } from "./types";
import { exactMoneyCents, overagePercent, parseTime } from "./format";
import { hasKey } from "./i18n/catalog";
import { renderText, tr, withoutKey } from "./i18n/render";
import { UI } from "./i18n/ui";

import {
  diagnosticCodes,
  fetchStates,
  grokMissingKey,
  parseOnlyMetricIds,
  providerIds,
  requiredMetrics,
  staleAfter,
  visibleLabelIds,
} from "./generated/contract";

export const GROK_MISSING_KEY = grokMissingKey;

/**
 * A known metric's dashboard label: the web-only short Console label, else the
 * shared metric label. Null for an id the catalog does not name.
 */
export function knownLabel(id: string, lang: Lang = "zh"): string | null {
  const short = `metric_short.${id}`;
  if (hasKey(short)) return tr(short, lang);
  const key = `metric.${id}`;
  return hasKey(key) ? tr(key, lang) : null;
}

/** The zh dashboard labels by id (a view of the catalog). */
export const METRIC_LABELS: Record<string, string> = Object.fromEntries(
  visibleLabelIds.map((id) => [id, knownLabel(id, "zh") ?? id]),
);

/**
 * Metrics the server parses and publishes (snapshots, debug log, API JSON) that
 * this dashboard deliberately never displays: no row, no details, no raw JSON,
 * no header, hoisting or count effect. A user-requested exception to keeping
 * every provider extra visible (PLAN.md); mirrors app.PARSE_ONLY_METRIC_IDS.
 * The provider still emits them; only this consumer leaves them out.
 */
export const PARSE_ONLY_METRIC_IDS: ReadonlySet<string> = new Set(parseOnlyMetricIds);

/** A snapshot's metrics minus the parse-only ones. */
export function displayedMetrics(snapshot: Snapshot | null | undefined): Metric[] {
  return (snapshot?.metrics ?? []).filter((m) => !PARSE_ONLY_METRIC_IDS.has(m.id));
}

function displayAccount(view: AccountView, serverTime: number | null): AccountView {
  const { snapshot, freshness } = view;
  if (!snapshot || !snapshot.metrics.some((m) => PARSE_ONLY_METRIC_IDS.has(m.id))) return view;

  const metrics = displayedMetrics(snapshot);
  const visible = { ...view, snapshot: { ...snapshot, metrics } };
  // The API reports freshness across *all* rows. Remove a reset warning only
  // when a hidden row alone caused it. Use the server's observation clock.
  const fetched = parseTime(snapshot.fetched_at);
  if (!freshness?.reset_passed || fetched === null || serverTime === null) return visible;
  const passed = (metric: Metric) => {
    const reset = parseTime(metric.reset_at);
    return reset !== null && fetched < reset && reset <= serverTime;
  };
  if (metrics.some(passed) || !snapshot.metrics.some(passed)) return visible;
  const interval = view.account.poll_interval_seconds;
  const age = freshness.age_seconds;
  if (typeof age !== "number" || !Number.isFinite(interval)) return visible;
  const stale = age > Math.max(staleAfter.minimumSeconds, staleAfter.intervals * interval);
  return { ...visible, freshness: { ...freshness, stale, reset_passed: false } };
}

/** The dashboard as the UI consumes it: parse-only metrics removed everywhere. */
export function displayDashboard(dashboard: Dashboard): Dashboard {
  const now = parseTime(dashboard.server_time);
  return { ...dashboard, accounts: dashboard.accounts.map((view) => displayAccount(view, now)) };
}

/** Required rows per provider, in display order (domain.REQUIRED_METRIC_IDS). */
export const REQUIRED_METRICS: Record<ProviderId, string[]> = Object.fromEntries(
  providerIds.map((provider) => [provider, [...requiredMetrics[provider]]]),
) as Record<ProviderId, string[]>;

/** Provider names in zh (UI.<lang>.providerNames has every language). */
export const PROVIDERS: Record<ProviderId, { name: string; short: string; mark: string }> = {
  claude_subscription: { name: UI.zh.providerNames.claude_subscription, short: "Claude", mark: "Cl" },
  claude_platform: { name: UI.zh.providerNames.claude_platform, short: "Platform", mark: "Pl" },
  codex_subscription: { name: UI.zh.providerNames.codex_subscription, short: "Codex", mark: "Cx" },
  grok_subscription: { name: UI.zh.providerNames.grok_subscription, short: "Grok", mark: "Gk" },
  openai_platform: { name: UI.zh.providerNames.openai_platform, short: "OpenAI", mark: "OA" },
};

export const PROVIDER_ORDER: ProviderId[] = [...providerIds];

export function providerInfo(provider: string, lang: Lang = "zh") {
  const known = Object.hasOwn(PROVIDERS, provider) && PROVIDERS[provider as ProviderId];
  if (!known) return { name: provider, short: provider, mark: provider.slice(0, 2) };
  return { ...known, name: UI[lang].providerNames[provider as ProviderId] };
}

/** zh fetch-state labels (a view of the catalog). */
export const STATE_LABELS: Record<FetchState, string> = Object.fromEntries(
  fetchStates.map((state) => [state, stateLabel(state)]),
) as Record<FetchState, string>;

export function stateLabel(state: string, lang: Lang = "zh"): string {
  const key = `state.${state}`;
  return hasKey(key) ? tr(key, lang) : state;
}

/** zh credential labels; UI.<lang>.credentialLabels has every language. */
export const CREDENTIAL_LABELS: Record<string, string> = { ...UI.zh.credentialLabels };

export function credentialLabel(kind: string, lang: Lang = "zh"): string {
  return (UI[lang].credentialLabels as Record<string, string>)[kind] ?? kind;
}

/** Diagnostic fetch-state codes whose label is the fetch state's own label. */
export const REPEATS_STATE: ReadonlySet<string> = new Set([
  "auth_required",
  "permission_denied",
  "rate_limited",
  "network_error",
  "provider_error",
  "schema_error",
  "unconfigured",
]);

/** zh diagnostic labels (a view of the catalog). */
export const DIAGNOSTIC_LABELS: Record<string, string> = Object.fromEntries(
  diagnosticCodes.map((code) => [code, diagnosticLabel(code)]),
);

export function diagnosticLabel(code: string, lang: Lang = "zh"): string {
  const key = `diagnostic_label.${code}`;
  return hasKey(key) ? tr(key, lang) : code;
}

/** The diagnostic's sentence (diagnostic.<code>); an unknown code reads as its label. */
export function diagnosticMessage(code: string, lang: Lang = "zh"): string {
  const key = `diagnostic.${code}`;
  return hasKey(key) ? tr(key, lang) : diagnosticLabel(code, lang);
}

/** An aggregate without proven pool semantics is not labelled a shared pool. */
export function metricLabel(metric: Metric, lang: Lang = "zh"): string {
  if (metric.id === "grok.subscription.shared_pool" && metric.share_percent !== null) {
    return tr("metric_alt.grok_aggregate", lang);
  }
  return knownLabel(metric.id, lang) ?? renderText(metric.label, lang) ?? metric.id;
}

/** A metric's full explanation in `lang` (the expanded facts), or null. */
export function detailText(metric: Metric | null | undefined, lang: Lang = "zh"): string | null {
  return renderText(metric?.detail, lang);
}

/** Grok rows drop the generic missing message: the 未知 placeholder already says it. */
export function withoutGrokMissing(metric: Metric, lang: Lang = "zh"): string | null {
  return renderText(withoutKey(metric.detail, GROK_MISSING_KEY), lang);
}

export type MetricValue =
  | { kind: "missing"; text: string }
  | { kind: "balance" }
  /** Exact money shown rounded half-even to cents; `changed` when rounding altered it. */
  | { kind: "exact"; text: string; changed: boolean; negative: boolean }
  | { kind: "share"; used: string }
  | { kind: "credits"; amount: string }
  | { kind: "unlimited" }
  | { kind: "quota"; used: string | null; remaining: string | null; overage: string | null; counts: boolean };

function missingText(state: string, lang: Lang): string {
  const words: Record<string, string> = UI[lang].missing;
  return words[state] ?? UI[lang].missing.unknown;
}

/** What a row can honestly show. Absent values are never turned into zero. */
export function metricValue(metric: Metric, lang: Lang = "zh"): MetricValue {
  if (metric.state !== "ready") {
    return { kind: "missing", text: missingText(metric.state, lang) };
  }
  if (metric.balance) return { kind: "balance" };
  if (metric.exact_balance) {
    const cents = exactMoneyCents(metric.exact_balance);
    if (cents) return { kind: "exact", ...cents, negative: cents.text.startsWith("-") };
    return { kind: "missing", text: missingText("unknown", lang) };
  }
  if (metric.share_percent !== null) return { kind: "share", used: metric.share_percent };
  // Credits are a non-currency balance: shown as "<n> credits", never as money.
  if (metric.credits != null) return { kind: "credits", amount: metric.credits };
  const quota = metric.quota;
  if (quota) {
    const counts =
      quota.used_count !== null || quota.limit_count !== null || quota.remaining_count !== null;
    if (quota.used_percent !== null || quota.remaining_percent !== null || counts) {
      return {
        kind: "quota",
        used: quota.used_percent,
        remaining: quota.remaining_percent,
        overage: overagePercent(quota.used_percent),
        counts,
      };
    }
  }
  // A positive "no cap" report is a value, not an empty placeholder.
  if (metric.unlimited === true && metric.spent == null) return { kind: "unlimited" };
  return { kind: "missing", text: missingText("unknown", lang) };
}

/** Product rows that belong under a quota row of the same pool (TUI _nesting). */
export function nestedMetricIds(metrics: Metric[]): Set<string> {
  const pools = new Set<string>();
  const nested = new Set<string>();
  for (const metric of metrics) {
    if (metric.quota) {
      pools.add(metric.id);
      if (metric.shared_pool_id) pools.add(metric.shared_pool_id);
    } else if (metric.shared_pool_id && pools.has(metric.shared_pool_id)) {
      nested.add(metric.id);
    }
  }
  return nested;
}

/** Rows to show: required ids first (unknown if absent), then provider extras. */
export function orderedMetrics(view: AccountView): Array<{ id: string; metric: Metric | null }> {
  const metrics = displayedMetrics(view.snapshot);
  const byId = new Map(metrics.map((m) => [m.id, m]));
  const provider = view.account.provider;
  const required = Object.hasOwn(REQUIRED_METRICS, provider) ? REQUIRED_METRICS[provider] : [];
  const rows = required.map((id) => ({ id, metric: byId.get(id) ?? null }));
  for (const metric of metrics) {
    if (!required.includes(metric.id)) rows.push({ id: metric.id, metric });
  }
  return rows;
}

/**
 * One shared explanation for every metric is shown once, at the account level.
 * Details are compared as rendered in `lang`; a catalog test keeps distinct zh
 * texts distinct in en, so the grouping is the same in both languages.
 */
export function hoistedDetail(view: AccountView, lang: Lang = "zh"): string | null {
  const snapshot = view.snapshot;
  const metrics = displayedMetrics(snapshot);
  if (metrics.length === 0) return null;
  if (
    view.account.provider === "claude_platform" &&
    metrics.some((m) => m.state === "ready" && m.balance)
  ) {
    return null;
  }
  const details = new Set(metrics.map((m) => renderText(m.detail, lang)));
  if (details.size !== 1) return null;
  const [only] = details;
  return only ?? null;
}

/** Grant count honesty: an incomplete Console fetch is "≥N" or "—", never 0. */
export function grantCountLabel(snapshot: Snapshot | null): string {
  if (!snapshot) return "—";
  const n = snapshot.grants.length;
  if (snapshot.fetch_state === "ok") return String(n);
  return n > 0 ? `≥${n}` : "—";
}

export type Health = "ok" | "warn" | "error" | "idle";

export function accountHealth(view: AccountView): Health {
  if (!view.account.enabled) return "idle";
  const snapshot = view.snapshot;
  if (!snapshot) return "idle";
  if (snapshot.fetch_state === "ok") {
    return view.freshness?.stale || snapshot.diagnostic ? "warn" : "ok";
  }
  if (snapshot.fetch_state === "partial" || view.freshness?.last_known) return "warn";
  return "error";
}

export function healthText(view: AccountView, lang: Lang = "zh"): string {
  const ui = UI[lang];
  if (!view.account.enabled) return ui.healthDisabled;
  const snapshot = view.snapshot;
  if (!snapshot) return ui.healthPending;
  const parts = [stateLabel(snapshot.fetch_state, lang)];
  if (view.freshness?.last_known) parts.push(ui.healthLastKnown);
  else if (view.freshness?.stale) parts.push(ui.healthStale);
  return parts.join(ui.healthJoin);
}

export interface Tightest {
  view: AccountView;
  metric: Metric;
  used: string;
}

/** Highest reported used percentage among ready quota rows (not product shares). */
export function tightestQuota(views: AccountView[]): Tightest | null {
  let best: Tightest | null = null;
  let bestValue = -1;
  for (const view of views) {
    for (const metric of displayedMetrics(view.snapshot)) {
      const used = metric.state === "ready" ? metric.quota?.used_percent : null;
      if (!used) continue;
      const n = Number(used);
      if (Number.isFinite(n) && n > bestValue) {
        bestValue = n;
        best = { view, metric, used };
      }
    }
  }
  return best;
}

export interface NextReset {
  view: AccountView;
  metric: Metric;
  at: number;
}

export function nextReset(views: AccountView[], now: number): NextReset | null {
  let best: NextReset | null = null;
  for (const view of views) {
    for (const metric of displayedMetrics(view.snapshot)) {
      const at = metric.state === "ready" ? parseTime(metric.reset_at) : null;
      if (at === null || at <= now) continue;
      if (!best || at < best.at) best = { view, metric, at };
    }
  }
  return best;
}
