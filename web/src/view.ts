// Pure view planning for an account group: which rows explain themselves and
// which repeated explanation is shown once for the whole group.

// Every note is a detail rendered in the page language first; the grouping then
// compares those texts, exactly as before i18n.

import type { AccountView, Lang, Metric } from "./types";
import { roundedNote } from "./format";
import { renderText } from "./i18n/render";
import {
  displayedMetrics,
  hoistedDetail,
  metricValue,
  nestedMetricIds,
  orderedMetrics,
  withoutGrokMissing,
} from "./semantics";

export const TOTAL_BALANCE_ID = "claude.platform.total_balance";

export interface RowPlan {
  id: string;
  metric: Metric | null;
  branch: "mid" | "last" | null;
  /** The row note shown on the board, or null. The full detail stays in the expanded facts. */
  detail: string | null;
}

/** Non-currency credit rows: no meter, no reset, never money. */
export function isCreditsRowId(id: string): boolean {
  return id === "codex.subscription.credits";
}

/** The Claude subscription's prepaid credits: a money balance, not a quota window. */
export const CLAUDE_CREDIT_BALANCE_ID = "claude.subscription.credit_balance";

/** Subscription quota rows whose reset is part of their meaning. */
export function isQuotaRowId(id: string): boolean {
  if (isCreditsRowId(id) || isBalanceRowId(id)) return false;
  return id.startsWith("claude.subscription.") || id.startsWith("codex.subscription.");
}

/**
 * Money rows (Console, OpenAI Platform, Claude prepaid credits): a balance,
 * never a percentage quota and never a reset, even when unknown.
 */
export function isBalanceRowId(id: string): boolean {
  if (id === CLAUDE_CREDIT_BALANCE_ID) return true;
  return (id.startsWith("claude.platform.") || id.startsWith("openai.platform.")) && id.endsWith("_balance");
}

/**
 * The once-per-account note for the group subline. It is `hoistedDetail`, plus
 * the offline-demo provenance of a Console snapshot (which `hoistedDetail`
 * declines once a balance is ready) when every metric carries that same note.
 */
export function accountNote(view: AccountView, lang: Lang = "zh"): string | null {
  const hoisted = hoistedDetail(view, lang);
  if (hoisted) return hoisted;
  const metrics = displayedMetrics(view.snapshot);
  if (view.account.provider !== "claude_platform" || metrics.length === 0) return null;
  if (!metrics.every((m) => m.source.kind === "offline_demo")) return null;
  const details = new Set(metrics.map((m) => renderText(m.detail, lang)));
  if (details.size !== 1) return null;
  const [only] = details;
  return only ?? null;
}

export function planRows(view: AccountView, lang: Lang = "zh"): { rows: RowPlan[]; groupNote: string | null } {
  const snapshot = view.snapshot;
  const ordered = orderedMetrics(view);
  const nested = nestedMetricIds(ordered.flatMap((r) => (r.metric ? [r.metric] : [])));
  const nestedOrder = ordered.filter((r) => nested.has(r.id)).map((r) => r.id);
  const hoisted = accountNote(view, lang);
  const provider = view.account.provider;
  const grok = provider === "grok_subscription";
  const mismatch = snapshot?.diagnostic?.code === "balance_mismatch";
  const base = !hoisted && !grok && provider !== "claude_platform";

  const keep = new Set<string>();
  const rows: RowPlan[] = ordered.map(({ id, metric }) => {
    const index = nestedOrder.indexOf(id);
    const branch = index < 0 ? null : index === nestedOrder.length - 1 ? "last" : "mid";
    let detail = renderText(metric?.detail, lang);
    if (detail && mismatch && id === TOTAL_BALANCE_ID) {
      // The exact signed difference stays on the total row.
      keep.add(id);
    } else if (detail && metric) {
      const missing = metricValue(metric).kind === "missing";
      // Grok's 未知 placeholder already says "missing is not zero" (the
      // grok.missing message is dropped structurally); any other note (server
      // period, non-unified caveat) still shows, as in the TUI.
      if (grok && missing) detail = withoutGrokMissing(metric, lang);
      if (!(base || missing) || detail === hoisted) detail = null;
    }
    // Cents rounding of an exact server amount is always stated (data stays exact).
    const value = metric ? metricValue(metric) : null;
    if (value?.kind === "exact" && value.changed) {
      const note = roundedNote(lang);
      detail = detail ? `${detail} · ${note}` : note;
    }
    return { id, metric, branch, detail };
  });

  const counts = new Map<string, number>();
  for (const row of rows) {
    if (row.detail && !keep.has(row.id)) counts.set(row.detail, (counts.get(row.detail) ?? 0) + 1);
  }
  let groupNote: string | null = null;
  for (const [text, n] of counts) {
    if (n >= 2) {
      groupNote = text;
      break;
    }
  }
  if (groupNote !== null) {
    for (const row of rows) {
      if (!keep.has(row.id) && row.detail === groupNote) row.detail = null;
    }
  }
  return { rows, groupNote };
}

/** Every board note an account would show: subline, group note and row notes. */
function accountNotes(view: AccountView, lang: Lang): Set<string> {
  const notes = new Set<string>();
  const hoisted = accountNote(view, lang);
  if (hoisted) notes.add(hoisted);
  const mismatch = view.snapshot?.diagnostic?.code === "balance_mismatch";
  const { rows, groupNote } = planRows(view, lang);
  if (groupNote) notes.add(groupNote);
  for (const row of rows) {
    if (row.detail && !(mismatch && row.id === TOTAL_BALANCE_ID)) notes.add(row.detail);
  }
  return notes;
}

/**
 * Notes repeated by two or more of the shown accounts, with how many accounts
 * carry each. The board states them once; each group then omits them. A
 * balance mismatch difference is account-specific and never shared.
 */
export function sharedNotes(views: AccountView[], lang: Lang = "zh"): Map<string, number> {
  const counts = new Map<string, number>();
  for (const view of views) {
    for (const note of accountNotes(view, lang)) counts.set(note, (counts.get(note) ?? 0) + 1);
  }
  return new Map([...counts].filter(([, n]) => n >= 2));
}
