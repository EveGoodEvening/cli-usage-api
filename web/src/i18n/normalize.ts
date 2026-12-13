// Lenient normalization of API message text (spec §4). The dashboard is never
// rejected for its text: an invalid or unknown part is dropped, an invalid label
// becomes raw(metric id) and an invalid detail becomes null. A key that is not in
// the catalog therefore never reaches the renderer.
//
// Legacy server tolerance (new web, old server): a string label or detail becomes
// raw text, rendered verbatim in both languages (no Grok surgery), and a
// diagnostic's {code, message} keeps only its code. Servers that send messages
// declare dashboard `schema_version: 2`; an old web with such a server is
// unsupported: deploy the web together with or after the server.

import { messageLimits } from "../generated/contract";
import type { Msg, MsgText, ParamValue } from "../types";
import { exactMoneyCents, parseTime } from "../format";
import { JOINER_NAMES, MAX_PARAMS, hasKey, paramsOf, type Joiner, type ParamType } from "./catalog";

export const MAX_JOIN_PARTS = messageLimits.parts;
/** A join may nest joins this deep (domain.MAX_JOIN_DEPTH: text depth <= 3). */
export const MAX_JOIN_DEPTH = messageLimits.depth;
export const MAX_TEXT_NODES = 32;
const MAX_TEXT = messageLimits.text;
const MAX_RAW = messageLimits.raw;

function isPlainObject(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return false;
  const proto = Object.getPrototypeOf(value) as unknown;
  return proto === Object.prototype || proto === null;
}

function exactKeys(value: Record<string, unknown>, keys: readonly string[]): boolean {
  const own = Object.keys(value);
  return own.length === keys.length && keys.every((key) => Object.hasOwn(value, key));
}

/** At most `max` code points, like Python's len() (sanitize_text's max_length). */
function withinCodePoints(value: unknown, max: number): value is string {
  if (typeof value !== "string") return false;
  if (value.length <= max) return true;
  // A code point is one or two UTF-16 units; skip counting very long strings.
  return value.length <= max * 2 && Array.from(value).length <= max;
}

function isCount(value: unknown, max = Number.MAX_SAFE_INTEGER): value is number {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 && value <= max;
}

function validParam(type: ParamType, value: unknown): value is ParamValue {
  switch (type) {
    case "int":
      return isCount(value);
    case "pad2":
      return isCount(value, 99);
    case "text":
      return withinCodePoints(value, MAX_TEXT);
    case "raw":
      return withinCodePoints(value, MAX_RAW);
    case "money":
      return (
        isPlainObject(value) &&
        exactKeys(value, ["minor", "currency", "exponent"]) &&
        typeof value.minor === "number" &&
        Number.isSafeInteger(value.minor) &&
        typeof value.currency === "string" &&
        /^[A-Z]{3}$/.test(value.currency) &&
        typeof value.exponent === "number" &&
        Number.isInteger(value.exponent) &&
        value.exponent >= 0 &&
        value.exponent <= 4
      );
    case "cents":
      return (
        isPlainObject(value) &&
        exactKeys(value, ["amount", "currency"]) &&
        typeof value.amount === "string" &&
        value.amount.length <= 64 &&
        // Python str(Decimal) may use exponent form ("1E+3", "0E-7"), as the renderer accepts.
        exactMoneyCents({ amount: value.amount, currency: value.currency as string }) !== null
      );
    case "date":
      return typeof value === "string" && parseTime(value) !== null;
  }
}

function normalizeMsg(value: Record<string, unknown>): Msg | null {
  if (!exactKeys(value, ["key", "params"]) || !hasKey(value.key) || !isPlainObject(value.params)) return null;
  const schema = paramsOf(value.key);
  const names = Object.keys(value.params);
  if (names.length > MAX_PARAMS || names.length !== Object.keys(schema).length) return null;
  const params: Record<string, ParamValue> = {};
  for (const name of names) {
    const type = schema[name];
    const item = value.params[name];
    if (type === undefined || !Object.hasOwn(schema, name) || !validParam(type, item)) return null;
    params[name] = item;
  }
  return { key: value.key, params };
}

function normalizeNode(value: unknown, depth: number, budget: { nodes: number }): MsgText | null {
  budget.nodes += 1;
  if (budget.nodes > MAX_TEXT_NODES || !isPlainObject(value)) return null;
  if (Object.hasOwn(value, "key")) return normalizeMsg(value);
  if (!exactKeys(value, ["join", "parts"]) || depth >= MAX_JOIN_DEPTH) return null;
  if (!JOINER_NAMES.includes(value.join as Joiner) || !Array.isArray(value.parts)) return null;
  if (value.parts.length < 1 || value.parts.length > MAX_JOIN_PARTS) return null;
  const parts: MsgText[] = [];
  for (const part of value.parts) {
    const normalized = normalizeNode(part, depth + 1, budget);
    if (normalized) parts.push(normalized);
  }
  if (parts.length === 0) return null;
  if (parts.length === 1) return parts[0] ?? null;
  return { join: value.join as Joiner, parts };
}

/** Legacy plain text, verbatim in every language. */
export function legacyText(text: string): Msg {
  return { key: "raw", params: { text: Array.from(text).slice(0, MAX_RAW).join("") } };
}

/** A message or join from the wire, or null when nothing usable remains. */
export function normalizeText(value: unknown): MsgText | null {
  if (typeof value === "string") return value ? legacyText(value) : null;
  return normalizeNode(value, 0, { nodes: 0 });
}

/** A metric label: a single message; anything else is the metric id, verbatim. */
export function normalizeLabel(value: unknown, id: string): Msg {
  if (typeof value === "string") return legacyText(value);
  const text = isPlainObject(value) ? normalizeNode(value, 0, { nodes: 0 }) : null;
  return text && "key" in text ? text : legacyText(id);
}

/** Normalize a snapshot's message text in place (metrics already checked for id/state). */
export function normalizeSnapshotText(snapshot: Record<string, unknown>): void {
  for (const metric of snapshot.metrics as Array<Record<string, unknown>>) {
    metric.label = normalizeLabel(metric.label, metric.id as string);
    metric.detail = metric.detail === null || metric.detail === undefined ? null : normalizeText(metric.detail);
  }
  const diagnostic = snapshot.diagnostic;
  snapshot.diagnostic =
    isPlainObject(diagnostic) && typeof diagnostic.code === "string" ? { code: diagnostic.code } : null;
}
