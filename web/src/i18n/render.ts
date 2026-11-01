// Render language-neutral messages in zh or en. Mirrors cli_usage_api/i18n/render.py
// exactly; the Python-generated vectors (vectors.json) prove both produce the same
// text per language, including thousands grouping of money.

import type { ExactMoney, Money, Msg, MsgJoin, MsgText, ParamValue } from "../types";
import { exactMoneyCents, formatMoney } from "../format";
import { JOINERS, hasKey, pieces, type Lang, type MessageKey, type ParamType, type Piece } from "./catalog";

/** One parameter value in its catalog type (render.py `_format`). */
export function formatParam(type: ParamType, value: unknown): string {
  switch (type) {
    case "pad2":
      return String(value).padStart(2, "0");
    case "money":
      return formatMoney(value as Money);
    case "cents":
      return exactMoneyCents(value as ExactMoney)?.text ?? "—";
    case "date":
      return String(value).slice(0, 10);
    default:
      return String(value);
  }
}

export function isJoin(text: MsgText): text is MsgJoin {
  return "join" in text;
}

/** The rendered pieces of one message: [text, param name or null for literal text]. */
export function segments(m: Msg, lang: Lang): Piece[] {
  if (!hasKey(m.key)) return [[m.key, null]];
  return pieces(m.key, lang, m.params, formatParam);
}

export function renderText(text: MsgText | null | undefined, lang: Lang): string | null {
  if (!text) return null;
  if (isJoin(text)) return text.parts.map((part) => renderText(part, lang) ?? "").join(JOINERS[text.join][lang]);
  return segments(text, lang)
    .map(([piece]) => piece)
    .join("");
}

export function msg(key: MessageKey, params: Record<string, ParamValue> = {}): Msg {
  return { key, params };
}

/** Verbatim text in every language (a legacy string, or an unknown metric id). */
export function raw(text: string): Msg {
  return { key: "raw", params: { text } };
}

/** A catalog message rendered in `lang`. */
export function tr(key: MessageKey, lang: Lang, params: Record<string, ParamValue> = {}): string {
  return renderText(msg(key, params), lang) ?? "";
}

/** Drop top-level messages with `key`; the remaining parts are re-joined canonically. */
export function withoutKey(text: MsgText | null | undefined, key: string): MsgText | null {
  if (!text) return null;
  if (!isJoin(text)) return text.key === key ? null : text;
  const parts = text.parts.filter((part) => isJoin(part) || part.key !== key);
  if (parts.length === 0) return null;
  if (parts.length === 1) return parts[0] ?? null;
  return { join: text.join, parts };
}

/** The catalog label of a known metric id, else null. */
export function labelText(metricId: string, lang: Lang): string | null {
  const key = `metric.${metricId}`;
  return hasKey(key) ? tr(key, lang) : null;
}

/** Whether `text` is the single message `key` (structure, never prose). */
export function isMessage(text: MsgText | null | undefined, key: string): text is Msg {
  return !!text && !isJoin(text) && text.key === key;
}
