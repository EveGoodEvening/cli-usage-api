export const MIN_RETRY_AFTER = 1;
export const MAX_RETRY_AFTER = 3600;

export function clampRetryAfter(seconds: number): number {
  return Math.max(MIN_RETRY_AFTER, Math.min(MAX_RETRY_AFTER, seconds));
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH = "(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)";
const TIME = "(\\d{2}):(\\d{2}):(\\d{2})";
// RFC 9110 §5.6.7: IMF-fixdate, plus the obsolete rfc850-date and asctime-date.
const IMF_FIXDATE = new RegExp(`^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun), (\\d{2}) ${MONTH} (\\d{4}) ${TIME} GMT$`);
const RFC850_DATE = new RegExp(
  `^(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\\d{2})-${MONTH}-(\\d{2}) ${TIME} GMT$`,
);
const ASCTIME_DATE = new RegExp(`^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) ${MONTH} ( \\d|\\d{2}) ${TIME} (\\d{4})$`);

function utcMillis(year: number, month: string, day: number, h: number, m: number, s: number): number | null {
  const monthIndex = MONTHS.indexOf(month);
  if (monthIndex < 0 || h > 23 || m > 59 || s > 60) return null;
  const at = Date.UTC(year, monthIndex, day, h, m, Math.min(s, 59));
  const check = new Date(at);
  // Reject calendar overflow such as 31 Feb rather than letting it roll over.
  if (check.getUTCFullYear() !== year || check.getUTCMonth() !== monthIndex || check.getUTCDate() !== day) return null;
  return at;
}

/** An RFC 9110 HTTP-date as epoch milliseconds (always UTC), or null for any other shape. */
export function parseHttpDate(value: string, now: number = Date.now()): number | null {
  let match = IMF_FIXDATE.exec(value);
  if (match) {
    const [day, month, year, h, m, s] = groups(match);
    return utcMillis(Number(year), month, Number(day), Number(h), Number(m), Number(s));
  }
  match = RFC850_DATE.exec(value);
  if (match) {
    const [day, month, yy, h, m, s] = groups(match);
    // §5.6.7: a two-digit year more than 50 years ahead belongs to the previous century.
    const current = new Date(now).getUTCFullYear();
    let year = current - (current % 100) + Number(yy);
    if (year > current + 50) year -= 100;
    return utcMillis(year, month, Number(day), Number(h), Number(m), Number(s));
  }
  match = ASCTIME_DATE.exec(value);
  if (match) {
    const [month, day, h, m, s, year] = groups(match);
    return utcMillis(Number(year), month, Number(day.trim()), Number(h), Number(m), Number(s));
  }
  return null;
}

type Six = [string, string, string, string, string, string];

/** The six capture groups every HTTP-date pattern defines. */
function groups(match: RegExpExecArray): Six {
  return match.slice(1, 7).map((g) => g ?? "") as Six;
}

/**
 * Seconds to wait from a Retry-After header: either delta-seconds or an
 * HTTP-date (RFC 9110 §10.2.3) in one of the exact §5.6.7 shapes. The result
 * is clamped to 1 s .. 3600 s so a zero/past value cannot cause a hot retry
 * loop and a huge value cannot park the page indefinitely. Anything else,
 * including strings a lenient Date.parse would accept, is ignored (null).
 */
export function parseRetryAfter(value: string | null, now: number = Date.now()): number | null {
  if (value === null) return null;
  const trimmed = value.trim();
  if (trimmed === "") return null;
  if (/^\d+$/.test(trimmed)) return clampRetryAfter(Number(trimmed));
  const at = parseHttpDate(trimmed, now);
  if (at === null) return null;
  return clampRetryAfter(Math.ceil((at - now) / 1000));
}
