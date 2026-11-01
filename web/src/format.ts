// Pure presentation helpers. Values are shown as the API reports them: decimals
// stay strings, money stays integer minor units, unknown is "—". The only
// display rounding is half-even to two places for Codex credits and OpenAI
// exact money (user decision, PLAN.md); the data itself is never rounded.
// Displayed amounts group integer digits with commas (domain.group_thousands).

import type { ExactMoney, Lang, Money } from "./types";
import { plain, type MessageKey } from "./i18n/catalog";
import { UI } from "./i18n/ui";

export const UNKNOWN = "—";

// ---------------------------------------------------------------------------
// Exact decimals (Python str(Decimal) output)

const MAX_DECIMAL_TEXT = 4096;
const MAX_EXPONENT = 1000;
const DECIMAL_RE = /^(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/;

/** Scaled integer: value = units / 10^scale. */
export interface Exact {
  units: bigint;
  scale: number;
}

/** Parse a nonnegative decimal string exactly; null when unsupported. */
export function parseDecimal(value: string | null | undefined): Exact | null {
  if (typeof value !== "string" || value.length === 0 || value.length > MAX_DECIMAL_TEXT) {
    return null;
  }
  const match = DECIMAL_RE.exec(value);
  if (!match) return null;
  const whole = match[1] ?? "0";
  const frac = match[2] ?? "";
  const exp = match[3] === undefined ? 0 : Number(match[3]);
  if (!Number.isSafeInteger(exp) || Math.abs(exp) > MAX_EXPONENT) return null;
  let units = BigInt(whole + frac);
  let scale = frac.length - exp;
  if (scale < 0) {
    units *= 10n ** BigInt(-scale);
    scale = 0;
  }
  return { units, scale };
}

function align(a: Exact, b: Exact): [bigint, bigint, number] {
  const scale = Math.max(a.scale, b.scale);
  return [
    a.units * 10n ** BigInt(scale - a.scale),
    b.units * 10n ** BigInt(scale - b.scale),
    scale,
  ];
}

export function compareDecimal(a: Exact, b: Exact): number {
  const [x, y] = align(a, b);
  return x === y ? 0 : x < y ? -1 : 1;
}

export function formatExact(value: Exact): string {
  const negative = value.units < 0n;
  const digits = (negative ? -value.units : value.units)
    .toString()
    .padStart(value.scale + 1, "0");
  const body =
    value.scale > 0
      ? `${digits.slice(0, -value.scale)}.${digits.slice(-value.scale)}`
      : digits;
  return negative ? `-${body}` : body;
}

const HUNDRED: Exact = { units: 100n, scale: 0 };

/** Exact "used - 100" for an overage, e.g. "110.25" -> "10.25"; null if not over. */
export function overagePercent(used: string | null): string | null {
  const parsed = parseDecimal(used);
  if (!parsed || compareDecimal(parsed, HUNDRED) <= 0) return null;
  const [x, y, scale] = align(parsed, HUNDRED);
  return formatExact({ units: x - y, scale });
}

/**
 * Comma-group the integer digits of plain fixed-point text, like the server's
 * domain.group_thousands: "-1234567.891" -> "-1,234,567.891". Sign and decimals
 * are kept as written. Display only: API JSON stays ungrouped.
 */
export function groupThousands(text: string): string {
  const sign = text.startsWith("-") ? "-" : "";
  const body = text.slice(sign.length);
  const dot = body.indexOf(".");
  const whole = dot < 0 ? body : body.slice(0, dot);
  const rest = dot < 0 ? "" : body.slice(dot);
  const head = whole.length % 3 || 3;
  const groups = [whole.slice(0, head)];
  for (let i = head; i < whole.length; i += 3) groups.push(whole.slice(i, i + 3));
  return sign + groups.join(",") + rest;
}

const SIGNED_DECIMAL_RE = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/;

/**
 * A credit amount (Python str(Decimal), possibly negative or in exponent form)
 * as plain fixed-point text, like Python's format(value, "f"): never rounded,
 * never in exponent notation, never converted to money. "—" when unsupported.
 */
export function fixedPointText(value: string | null | undefined): string {
  if (typeof value !== "string") return UNKNOWN;
  const match = SIGNED_DECIMAL_RE.exec(value);
  if (!match) return UNKNOWN;
  const parsed = parseDecimal(value.slice(match[1]!.length));
  if (!parsed) return UNKNOWN;
  const text = formatExact(parsed);
  return match[1] ? `-${text}` : text;
}

/** A rounded display amount and whether rounding changed the exact value. */
export interface Rounded {
  text: string;
  changed: boolean;
}

/**
 * An exact decimal (Python str(Decimal), possibly negative or in exponent form)
 * rounded half-even to two places, always with two decimals, like the server's
 * domain.format_two_decimals: "137.5" -> "137.50", "2.675" -> "2.68",
 * "0.125" -> "0.12". The sign is kept as written ("-0.001" -> "-0.00"), as
 * Python's Decimal.quantize does. Display only: the data stays exact. Null when
 * unsupported, never zero.
 */
export function roundTwoDecimals(value: string | null | undefined): Rounded | null {
  if (typeof value !== "string") return null;
  const match = SIGNED_DECIMAL_RE.exec(value);
  if (!match) return null;
  const parsed = parseDecimal(value.slice(match[1]!.length));
  if (!parsed) return null;
  let units: bigint;
  let changed = false;
  if (parsed.scale <= 2) {
    units = parsed.units * 10n ** BigInt(2 - parsed.scale);
  } else {
    const divisor = 10n ** BigInt(parsed.scale - 2);
    units = parsed.units / divisor;
    const remainder = parsed.units % divisor;
    changed = remainder !== 0n;
    const twice = remainder * 2n;
    if (twice > divisor || (twice === divisor && units % 2n === 1n)) units += 1n;
  }
  const text = groupThousands(formatExact({ units, scale: 2 }));
  return { text: match[1] ? `-${text}` : text, changed };
}

/** "<amount rounded half-even to 2 dp> credits"; an unparseable amount is "—", never zero. */
export function creditsText(value: string | null | undefined): string {
  const rounded = roundTwoDecimals(value);
  return rounded ? `${rounded.text} credits` : UNKNOWN;
}

/** Note shown whenever cents rounding changed an exact server amount (catalog value.rounded). */
export function roundedNote(lang: Lang = "zh"): string {
  return plain("value.rounded", lang);
}

/**
 * An exact money amount at cents, e.g. {amount: "3.0700000000000003",
 * currency: "USD"} -> "3.07 USD", changed. Null when the amount or currency is
 * unsupported.
 */
export function exactMoneyCents(money: ExactMoney | null | undefined): Rounded | null {
  if (!money || typeof money.currency !== "string" || !/^[A-Z]{3}$/.test(money.currency)) return null;
  const rounded = roundTwoDecimals(money.amount);
  return rounded ? { text: `${rounded.text} ${money.currency}`, changed: rounded.changed } : null;
}

/** The exact server amount in plain fixed point with its currency, or "—". */
export function exactMoneyText(money: ExactMoney | null | undefined): string {
  if (!money || typeof money.currency !== "string" || !/^[A-Z]{3}$/.test(money.currency)) return UNKNOWN;
  const text = fixedPointText(money.amount);
  return text === UNKNOWN ? UNKNOWN : `${groupThousands(text)} ${money.currency}`;
}

/** Display a percentage string verbatim with a % sign; never rounded or truncated. */
export function percentText(value: string | null | undefined): string {
  return parseDecimal(value) ? `${value}%` : UNKNOWN;
}

/** Width for drawing only (0..100). The numeric text is always shown separately. */
export function barFill(value: string | null | undefined): number {
  const parsed = parseDecimal(value);
  if (!parsed) return 0;
  if (compareDecimal(parsed, HUNDRED) >= 0) return 100;
  const n = Number(formatExact(parsed));
  return Number.isFinite(n) ? Math.max(0, Math.min(100, n)) : 0;
}

export type Severity = "ok" | "warn" | "error";

/** Mirrors the TUI: >=90 or over 100 is error, >=70 warning. */
export function severity(used: string | null | undefined): Severity {
  const parsed = parseDecimal(used);
  if (!parsed) return "ok";
  if (compareDecimal(parsed, { units: 90n, scale: 0 }) >= 0) return "error";
  if (compareDecimal(parsed, { units: 70n, scale: 0 }) >= 0) return "warn";
  return "ok";
}

// ---------------------------------------------------------------------------
// Money

function validMoney(money: Money | null | undefined): money is Money {
  return (
    !!money &&
    Number.isSafeInteger(money.minor) &&
    Number.isInteger(money.exponent) &&
    money.exponent >= 0 &&
    money.exponent <= 4 &&
    /^[A-Z]{3}$/.test(money.currency)
  );
}

/** Same output as domain.Money.format(): "-12.50 USD". */
export function formatMoney(money: Money | null | undefined): string {
  if (!validMoney(money)) return UNKNOWN;
  const digits = Math.abs(money.minor)
    .toString()
    .padStart(money.exponent + 1, "0");
  const body = money.exponent
    ? `${digits.slice(0, -money.exponent)}.${digits.slice(-money.exponent)}`
    : digits;
  return `${groupThousands(`${money.minor < 0 ? "-" : ""}${body}`)} ${money.currency}`;
}

/** Amount without the currency, for large display; the currency is shown beside it. */
export function formatMoneyAmount(money: Money | null | undefined): string {
  const text = formatMoney(money);
  return text === UNKNOWN ? text : text.slice(0, -4);
}

// ---------------------------------------------------------------------------
// Time

export function parseTime(value: string | null | undefined): number | null {
  if (typeof value !== "string") return null;
  const ms = Date.parse(value);
  return Number.isFinite(ms) ? ms : null;
}

/** Duration in the TUI's compact vocabulary: "2天3小时", "5小时12分", "4分钟", "9秒" (en "2d 3h", "4m 05s"). */
export function span(
  totalSeconds: number,
  opts: { precise?: boolean; coarse?: boolean } = {},
  lang: Lang = "zh",
): string {
  let seconds = Math.max(0, Math.floor(totalSeconds));
  const days = Math.floor(seconds / 86400);
  seconds -= days * 86400;
  const hours = Math.floor(seconds / 3600);
  seconds -= hours * 3600;
  const minutes = Math.floor(seconds / 60);
  seconds -= minutes * 60;
  if (days) {
    return hours && !opts.coarse
      ? plain("time.span.d_h", lang, { d: days, h: hours })
      : plain("time.span.d", lang, { d: days });
  }
  if (hours) {
    return minutes && !opts.coarse
      ? plain("time.span.h_m", lang, { h: hours, m: minutes })
      : plain("time.span.h", lang, { h: hours });
  }
  if (minutes) {
    return opts.precise && seconds
      ? plain("time.span.m_s", lang, { m: minutes, s: seconds })
      : plain("time.span.m", lang, { m: minutes });
  }
  return plain("time.span.s", lang, { s: seconds });
}

export const AWAITING_REFRESH = UI.zh.awaitingRefresh;

/** Countdown to a deadline; a passed deadline waits for data, it never resets anything. */
export function relativeUntil(target: number, now: number, precise = false, lang: Lang = "zh"): string {
  const seconds = Math.floor((target - now) / 1000);
  if (seconds <= 0) return UI[lang].awaitingRefresh;
  return plain("time.in", lang, { span: span(seconds, { precise }, lang) });
}

/** Age of an observation: "刚刚" under a minute. */
export function relativeAge(since: number, now: number, lang: Lang = "zh"): string {
  const seconds = Math.max(0, Math.floor((now - since) / 1000));
  return seconds < 60 ? plain("time.just_now", lang) : plain("time.ago", lang, { span: span(seconds, {}, lang) });
}

/** Weekday keys by Date.getDay() (Sunday first). */
const WEEKDAYS: MessageKey[] = [
  "time.weekday.sun",
  "time.weekday.mon",
  "time.weekday.tue",
  "time.weekday.wed",
  "time.weekday.thu",
  "time.weekday.fri",
  "time.weekday.sat",
];
const NEARBY: MessageKey[] = ["time.yesterday", "time.today", "time.tomorrow"];

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

/** "今天 14:00", "明天 09:30", "周五 12:00", "11-03 12:00", "2027-01-02 12:00" (local). */
export function shortLocal(ms: number, now: number, lang: Lang = "zh"): string {
  const d = new Date(ms);
  const current = new Date(now);
  if (Number.isNaN(d.getTime())) return UNKNOWN;
  const startOf = (x: Date) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
  const days = Math.round((startOf(d) - startOf(current)) / 86400000);
  const clock = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (days >= -1 && days <= 1) return plain(NEARBY[days + 1]!, lang, { clock });
  if (days > 1 && days < 7) return plain(WEEKDAYS[d.getDay()]!, lang, { clock });
  const md = `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  return d.getFullYear() === current.getFullYear()
    ? `${md} ${clock}`
    : `${d.getFullYear()}-${md} ${clock}`;
}

/** Full local timestamp with seconds, e.g. "2026-10-28 20:00:00". */
export function fullLocal(ms: number | null): string {
  if (ms === null) return UNKNOWN;
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return UNKNOWN;
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(
    d.getMinutes(),
  )}:${pad(d.getSeconds())}`;
}

/** UTC ISO text as received, or "—". */
export function utcText(value: string | null | undefined): string {
  return typeof value === "string" && value ? value : UNKNOWN;
}

// ---------------------------------------------------------------------------
// Time zone presentation. Values stay UTC on the wire; only display is local.

/** The browser's IANA zone name, e.g. "Asia/Shanghai"; null when unavailable. */
export function browserZone(): string | null {
  try {
    const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return typeof zone === "string" && zone ? zone : null;
  } catch {
    return null;
  }
}

/** Local UTC offset at that instant (DST-correct), e.g. "UTC+08:00", "UTC-04:00". */
export function utcOffset(ms: number): string {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "UTC";
  const minutes = -d.getTimezoneOffset();
  const sign = minutes < 0 ? "-" : "+";
  const abs = Math.abs(minutes);
  return `UTC${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`;
}

/** Full local timestamp with its offset, e.g. "2026-10-28 22:00:00 UTC+08:00". */
export function fullLocalZoned(ms: number | null): string {
  const text = fullLocal(ms);
  return text === UNKNOWN || ms === null ? UNKNOWN : `${text} ${utcOffset(ms)}`;
}

/** Hover text for a time: local time with zone and offset, then the raw UTC value. */
export function timeTitle(raw: string | null | undefined, ms: number | null, prefix = "", lang: Lang = "zh"): string {
  if (ms === null || Number.isNaN(new Date(ms).getTime())) return `${prefix}${UNKNOWN}`;
  const utc = typeof raw === "string" && raw ? raw : new Date(ms).toISOString();
  return UI[lang].timeTitle(prefix, fullLocal(ms), browserZone(), utcOffset(ms), utc);
}
