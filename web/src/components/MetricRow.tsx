import type { ReactNode } from "react";
import type { Lang, Metric } from "../types";
import {
  UNKNOWN,
  creditsText,
  exactMoneyText,
  formatMoney,
  fullLocalZoned,
  parseTime,
  percentText,
  relativeUntil,
  shortLocal,
  timeTitle,
} from "../format";
import { useI18n } from "../i18n";
import { isMessage, segments, tr } from "../i18n/render";
import type { UiText } from "../i18n/ui";
import { detailText, knownLabel, metricLabel, metricValue } from "../semantics";
import { TOTAL_BALANCE_ID, isBalanceRowId, isCreditsRowId, isQuotaRowId } from "../view";
import { Facts, type Fact } from "./Facts";
import { Meter } from "./Meter";

export interface MetricRowProps {
  id: string;
  metric: Metric | null;
  now: number;
  /** Nested under its shared pool; "last" closes the guide line. */
  branch?: "mid" | "last" | null;
  /** Older observation (stale or last known): values are dimmed, never hidden. */
  muted?: boolean;
  /** The board note for this row (planRows), or null. */
  detail?: string | null;
  /** The detail is a balance mismatch difference: it takes the reset cell, not a line. */
  mismatch?: boolean;
  expanded?: boolean;
  onToggle?: () => void;
  /** DOM id of the expanded facts, for aria-controls. */
  factsId?: string;
}

interface Timing {
  /** Desktop/tablet reset cell content. */
  cell: ReactNode;
  /** Phone third-line fragment. */
  phone: ReactNode;
  /** The cell's full time text, kept when another note takes the cell. */
  title?: string;
}

function timing(metric: Metric | null, now: number, quotaLike: boolean, lang: Lang, ui: UiText): Timing {
  const reset = parseTime(metric?.reset_at ?? null);
  const expiry = parseTime(metric?.expires_at ?? null);
  if (metric && reset !== null) {
    const passed = reset <= now;
    const rel = relativeUntil(reset, now, false, lang);
    const title = timeTitle(metric.reset_at, reset, ui.prefixReset, lang);
    return {
      cell: (
        <time className="row__reset" dateTime={metric.reset_at ?? undefined} title={title}>
          <span className="row__reset-when">{ui.resetAt(shortLocal(reset, now, lang))}</span>
          {passed ? (
            <span className="is-warn"> · {rel}</span>
          ) : (
            <span className="row__reset-rel"> · {rel}</span>
          )}
        </time>
      ),
      title,
      phone: passed ? (
        <span className="is-warn">{ui.resetPassedRel(rel)}</span>
      ) : (
        <time dateTime={metric.reset_at ?? undefined} title={title}>
          {ui.relReset(rel)}
        </time>
      ),
    };
  }
  if (metric && expiry !== null) {
    const title = timeTitle(metric.expires_at, expiry, ui.prefixExpiry, lang);
    const when = tr("expiry.at", lang, { when: shortLocal(expiry, now, lang) });
    return {
      cell: (
        <time className="row__reset" dateTime={metric.expires_at ?? undefined} title={title}>
          <span className="row__reset-when">{when}</span>
        </time>
      ),
      phone: (
        <time dateTime={metric.expires_at ?? undefined} title={title}>
          {when}
        </time>
      ),
      title,
    };
  }
  if (quotaLike) {
    const unknown = tr("reset.unknown", lang);
    return {
      cell: (
        <span className="row__reset row__reset--unknown">
          <span className="row__reset-when">{unknown}</span>
        </span>
      ),
      phone: <span>{unknown}</span>,
    };
  }
  return { cell: <span className="row__reset" />, phone: null };
}

/**
 * The lead and the signed amount of a balance mismatch note. A structured
 * console.total_mismatch message is split by its `difference` parameter; legacy
 * plain text (an older server) falls back to its last " = ".
 */
function mismatchParts(detail: string, metric: Metric | null, lang: Lang): [string, string] | null {
  if (metric && isMessage(metric.detail, "console.total_mismatch")) {
    const pieces = segments(metric.detail, lang);
    const at = pieces.findIndex(([, param]) => param === "difference");
    if (at >= 0) {
      const lead = pieces.slice(0, at).map(([text]) => text).join("").trim();
      const tail = pieces.slice(at + 1).map(([text]) => text).join("");
      return [lead, pieces[at]![0] + tail];
    }
  }
  const at = detail.lastIndexOf(" = ");
  return at < 0 ? null : [detail.slice(0, at + 2), detail.slice(at + 3)];
}

/**
 * A balance mismatch difference takes the total row's reset/expiry cell. The
 * signed amount never truncates; only its "总额 − 明细合计 =" lead does.
 */
function mismatchCell(detail: string, metric: Metric | null, time: Timing, lang: Lang): ReactNode {
  // The flex gap stands in for the space before the amount: a trailing space
  // inside the nowrap lead would collapse at its line end.
  const parts = mismatchParts(detail, metric, lang);
  const title = time.title ? `${detail} · ${time.title}` : detail;
  return (
    <span className="row__reset row__reset--mismatch" title={title}>
      {parts === null ? (
        <span className="row__reset-what">{detail}</span>
      ) : (
        <>
          <span className="row__reset-what">{parts[0]}</span>
          <span className="num">{parts[1]}</span>
        </>
      )}
    </span>
  );
}

function sourceText(metric: Metric, ui: UiText): string {
  const kind = metric.source.kind === "offline_demo" ? ui.offlineDemo : metric.source.kind;
  return ui.source(kind, metric.source.contract, metric.source.version_sensitive);
}

function rowFacts(metric: Metric, lang: Lang, ui: UiText): Fact[] {
  const value = metricValue(metric, lang);
  const unlimitedText = tr("value.unlimited", lang);
  const q = metric.quota;
  const reset = parseTime(metric.reset_at);
  const expiry = parseTime(metric.expires_at);
  const items: Fact[] = [];
  if (value.kind === "share") {
    items.push({ label: ui.factUsed, value: percentText(value.used) });
  } else if (value.kind === "credits" || value.kind === "unlimited" || (isCreditsRowId(metric.id) && !q)) {
    // A positive unlimited report is a value, not an unknown amount: never "—" beside it.
    const credits =
      metric.credits != null ? creditsText(metric.credits) : metric.unlimited === true ? unlimitedText : UNKNOWN;
    items.push({ label: ui.factCredits, value: credits });
  } else if (value.kind === "exact") {
    // The row shows cents; the exact server amount stays inspectable here.
    items.push({ label: ui.factBalance, value: value.text });
    items.push({ label: ui.factExact, value: <span className="mono">{exactMoneyText(metric.exact_balance)}</span> });
  } else if (value.kind === "balance" || (isBalanceRowId(metric.id) && !q)) {
    items.push({ label: ui.factBalance, value: value.kind === "balance" ? formatMoney(metric.balance) : UNKNOWN });
  } else {
    items.push({
      label: ui.factUsedLeft,
      value: `${percentText(q?.used_percent)} / ${percentText(q?.remaining_percent)}`,
    });
  }
  if (metric.unlimited === true && !items.some((f) => f.value === unlimitedText)) {
    items.push({ label: ui.factLimit, value: unlimitedText });
  }
  if (q && (q.used_count !== null || q.limit_count !== null || q.remaining_count !== null)) {
    items.push({
      label: ui.factCount,
      value: ui.countsValue(
        String(q.used_count ?? UNKNOWN),
        String(q.limit_count ?? UNKNOWN),
        String(q.remaining_count ?? UNKNOWN),
      ),
    });
  }
  items.push({ label: ui.factReset, value: fullLocalZoned(reset) });
  items.push({ label: ui.factResetUtc, value: <span className="mono">{metric.reset_at ?? UNKNOWN}</span> });
  items.push({ label: ui.factExpiry, value: fullLocalZoned(expiry) });
  items.push({ label: ui.factExpiryUtc, value: <span className="mono">{metric.expires_at ?? UNKNOWN}</span> });
  if (metric.shared_pool_id) {
    items.push({ label: ui.factPool, value: <span className="mono">{metric.shared_pool_id}</span> });
  }
  items.push({ label: ui.factSource, value: sourceText(metric, ui) });
  items.push({ label: ui.factMetricId, value: <span className="mono">{metric.id}</span> });
  const note = detailText(metric, lang);
  if (note) items.push({ label: ui.factNote, value: note, wide: true });
  return items;
}

/** A figure: tabular numerals, never truncated. */
function Fig({ text, className }: { text: string; className?: string }) {
  return <b className={`fig${className ? ` ${className}` : ""}`}>{text}</b>;
}

export function MetricRow({
  id,
  metric,
  now,
  branch = null,
  muted = false,
  detail = null,
  mismatch = false,
  expanded = false,
  onToggle,
  factsId,
}: MetricRowProps) {
  const { lang, ui } = useI18n();
  const label = metric ? metricLabel(metric, lang) : (knownLabel(id, lang) ?? id);
  const value = metric ? metricValue(metric, lang) : ({ kind: "missing", text: ui.missing.unknown } as const);
  const money = isBalanceRowId(id) && value.kind !== "share" && !metric?.quota;
  // Credits and "unlimited" are figures, not utilization: no meter, no reset.
  const credits =
    value.kind === "credits" || value.kind === "unlimited" || (isCreditsRowId(id) && !metric?.quota);
  const classes = ["row", `row--${value.kind}`];
  if (money) classes.push("row--money");
  if (credits) classes.push("row--figure");
  if (branch) classes.push("row--nested", `row--${branch}`);
  if (muted) classes.push("row--muted");
  if (id === TOTAL_BALANCE_ID && money) classes.push("row--total");

  let meter: ReactNode = null;
  let used: ReactNode;
  let rest: ReactNode = null;
  let sub: ReactNode[] = [];
  let counts: ReactNode = null;
  let time: Timing;

  if (value.kind === "missing" || !metric) {
    // A balance has no meter, known or not: an empty track would read as a quota.
    if (!money && !credits) meter = <Meter value={null} label={label} />;
    used = (
      <>
        <Fig text={UNKNOWN} className="fig--unknown" />
        <span className="unit"> {value.kind === "missing" ? value.text : ui.missing.unknown}</span>
      </>
    );
    time = timing(metric, now, isQuotaRowId(id), lang, ui);
    if (time.phone) sub = [time.phone];
  } else if (value.kind === "balance") {
    const negative = !!metric.balance && metric.balance.minor < 0;
    used = <Fig text={formatMoney(metric.balance)} className={negative ? "is-error" : undefined} />;
    time = timing(metric, now, false, lang, ui);
    if (time.phone) sub = [time.phone];
  } else if (value.kind === "exact") {
    used = <Fig text={value.text} className={value.negative ? "is-error" : undefined} />;
    time = timing(metric, now, false, lang, ui);
    if (time.phone) sub = [time.phone];
  } else if (value.kind === "credits") {
    const text = creditsText(value.amount);
    const negative = text !== UNKNOWN && value.amount.startsWith("-");
    used = <Fig text={text} className={negative ? "is-error" : text === UNKNOWN ? "fig--unknown" : undefined} />;
    time = timing(metric, now, false, lang, ui);
    if (time.phone) sub = [time.phone];
  } else if (value.kind === "unlimited") {
    used = <Fig text={ui.unlimitedShort} />;
    time = timing(metric, now, false, lang, ui);
    if (time.phone) sub = [time.phone];
  } else if (value.kind === "share") {
    // A product/pool share draws bar + 已用 only: no remaining, no reset.
    // Its raw reset stays in the expanded facts, as in the TUI details.
    meter = <Meter value={value.used} tone="share" muted={muted} label={label} />;
    used = (
      <>
        <Fig text={percentText(value.used)} />
        <span className="unit">{ui.usedUnit}</span>
      </>
    );
    time = { cell: <span className="row__reset" />, phone: null };
  } else {
    const q = metric.quota;
    meter = <Meter value={value.used} muted={muted} label={label} />;
    used = (
      <>
        <Fig text={percentText(value.used)} className={value.overage ? "is-error" : undefined} />
        <span className="unit">{ui.usedUnit}</span>
      </>
    );
    const remaining = (
      <span className="row__rem">
        {ui.leftWord}
        <span className="num">{percentText(value.remaining)}</span>
      </span>
    );
    const over = value.overage ? (
      <span className="row__over">
        <span className="row__over-word">{ui.overWord}</span>+{value.overage}%
      </span>
    ) : null;
    rest = (
      <>
        {remaining}
        {over}
      </>
    );
    time = timing(metric, now, true, lang, ui);
    sub = [remaining, time.phone];
    if (over) sub.push(over);
    if (value.counts && q) {
      counts = (
        <span className="row__counts">
          {ui.countsUsed}
          <span className="num">{q.used_count ?? UNKNOWN}</span>
          {ui.countsLimit}
          <span className="num">{q.limit_count ?? UNKNOWN}</span>
          {ui.countsLeft}
          <span className="num">{q.remaining_count ?? UNKNOWN}</span>
        </span>
      );
    }
  }
  const diff = mismatch && detail ? detail : null;
  if (diff) {
    time = { ...time, cell: mismatchCell(diff, metric, time, lang) };
    sub.push(<span className="is-warn">{diff}</span>);
  }
  sub = sub.filter(Boolean);

  return (
    <li className={classes.join(" ")}>
      <button
        type="button"
        className="row__hit"
        aria-expanded={expanded}
        aria-controls={expanded && factsId ? factsId : undefined}
        onClick={onToggle}
      >
        <span className="row__label" title={label}>
          {label}
        </span>
        <span className="row__meter">{meter}</span>
        <span className="row__used">{used}</span>
        <span className="row__rest">{rest}</span>
        {time.cell}
        {sub.length ? (
          <span className="row__sub">
            {sub.map((part, i) => (
              <span key={i}>
                {i ? " · " : null}
                {part}
              </span>
            ))}
          </span>
        ) : null}
        {counts}
      </button>
      {detail && !diff && !expanded ? <p className="row__detail">{detail}</p> : null}
      {expanded && metric ? <Facts className="row__facts" id={factsId} items={rowFacts(metric, lang, ui)} /> : null}
      {expanded && !metric ? (
        <Facts
          className="row__facts"
          id={factsId}
          items={[
            { label: ui.factMetricId, value: <span className="mono">{id}</span> },
            { label: ui.factNote, value: ui.absentNote, wide: true },
          ]}
        />
      ) : null}
    </li>
  );
}
