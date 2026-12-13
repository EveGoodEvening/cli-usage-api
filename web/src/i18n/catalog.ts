// The shared zh/en message catalog (web/src/i18n/messages.json, a byte copy of
// src/cli_usage_api/i18n/messages.json written by scripts/sync_web_i18n.py) and
// its template grammar, mirroring cli_usage_api/i18n/catalog.py:
//   {name}            a formatted parameter;
//   {name|one|other}  `one` when the int parameter equals 1, else `other` (en only).
// Any other brace is an error. No locale-dependent formatting is used anywhere.

import type { Joiner, Lang } from "../types";
import messages from "./messages.json";
import { defaultLanguage, joiners, languages, messageLimits } from "../generated/contract";

export type { Joiner, Lang };
export const LANGS: readonly Lang[] = languages;
export const DEFAULT_LANG: Lang = defaultLanguage;

export const JOINER_NAMES: readonly Joiner[] = joiners;

export type ParamType = "int" | "pad2" | "text" | "raw" | "money" | "cents" | "date";
export const PARAM_TYPES: readonly ParamType[] = ["int", "pad2", "text", "raw", "money", "cents", "date"];

/** Every catalog key: a typo in a client-side key is a type error. */
export type MessageKey = keyof typeof messages.messages;

export interface Entry {
  params?: Record<string, ParamType>;
  zh: string;
  en: string;
}

export const CATALOG: Readonly<Record<string, Entry>> = messages.messages as unknown as Record<string, Entry>;
export const JOINERS: Readonly<Record<Joiner, Record<Lang, string>>> = messages.joiners;

export const MAX_PARAMS = messageLimits.params;

export function normalizeLang(value: unknown): Lang {
  return value === "zh" || value === "en" ? value : DEFAULT_LANG;
}

/** Own keys only: "constructor" or "__proto__" are never catalog keys. */
export function hasKey(key: unknown): key is MessageKey {
  return typeof key === "string" && Object.hasOwn(CATALOG, key);
}

export function paramsOf(key: MessageKey): Readonly<Record<string, ParamType>> {
  return CATALOG[key]?.params ?? {};
}

/** A parsed template token: literal text, or a placeholder with optional plural forms. */
export type Token = string | { name: string; plural: [string, string] | null };

const PLACEHOLDER = /\{([a-z][a-z0-9_]*)(?:\|([^{}|]*)\|([^{}|]*))?\}/g;

export class TemplateError extends Error {}

/** Split a template into literal text and placeholders; stray braces are errors. */
export function parseTemplate(template: string): Token[] {
  const tokens: Token[] = [];
  let position = 0;
  for (const match of template.matchAll(PLACEHOLDER)) {
    const literal = template.slice(position, match.index);
    if (/[{}]/.test(literal)) throw new TemplateError("Stray brace in template.");
    if (literal) tokens.push(literal);
    const name = match[1] ?? "";
    const plural: [string, string] | null = match[2] === undefined ? null : [match[2], match[3] ?? ""];
    tokens.push({ name, plural });
    position = (match.index ?? 0) + match[0].length;
  }
  const tail = template.slice(position);
  if (/[{}]/.test(tail)) throw new TemplateError("Stray brace in template.");
  if (tail) tokens.push(tail);
  return tokens;
}

const parsed = new Map<string, Token[]>();

/** The parsed template of `key` in `lang` (cached). */
export function tokens(key: MessageKey, lang: Lang): Token[] {
  const id = `${lang}\u0000${key}`;
  let found = parsed.get(id);
  if (!found) {
    found = parseTemplate(CATALOG[key]![lang]);
    parsed.set(id, found);
  }
  return found;
}

export type Piece = [text: string, param: string | null];

/**
 * The rendered pieces of one message, like render.segments(): plural choices and
 * literal text merge into one literal piece, empty literals are dropped, and a
 * parameter piece is always emitted (even when its text is empty).
 */
export function pieces(
  key: MessageKey,
  lang: Lang,
  values: Readonly<Record<string, unknown>>,
  format: (type: ParamType, value: unknown) => string,
): Piece[] {
  const schema = paramsOf(key);
  const out: Piece[] = [];
  for (const token of tokens(key, lang)) {
    let piece: Piece;
    if (typeof token === "string") piece = [token, null];
    else if (token.plural === null) piece = [format(schema[token.name] ?? "text", values[token.name]), token.name];
    else piece = [values[token.name] === 1 ? token.plural[0] : token.plural[1], null];
    const last = out[out.length - 1];
    if (piece[1] === null && last && last[1] === null) last[0] += piece[0];
    else if (piece[0] || piece[1] !== null) out.push(piece);
  }
  return out;
}

/** Primitive parameters only (int, pad2, text): the display vocabulary used by format.ts. */
export function plain(key: MessageKey, lang: Lang, values: Readonly<Record<string, number | string>> = {}): string {
  return pieces(key, lang, values, (type, value) =>
    type === "pad2" ? String(value).padStart(2, "0") : String(value),
  )
    .map(([text]) => text)
    .join("");
}
