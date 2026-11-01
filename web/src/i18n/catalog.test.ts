// The shared catalog mirror and the web-only UI catalog: structure, parity and
// completeness per language (spec §11 WEB).
import { describe, expect, it } from "vitest";
import mirrorRaw from "./messages.json?raw";
import {
  CATALOG,
  JOINERS,
  JOINER_NAMES,
  MAX_PARAMS,
  PARAM_TYPES,
  hasKey,
  normalizeLang,
  parseTemplate,
  type Lang,
} from "./catalog";
import { tr } from "./render";
import { ENDONYMS, UI } from "./ui";

const CJK = /[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/;
const LANGS: Lang[] = ["zh", "en"];

// The Python source of truth, when this checkout has it (web/ also builds standalone).
const source = import.meta.glob("../../../src/cli_usage_api/i18n/messages.json", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;

describe("shared catalog mirror", () => {
  // Skipped when web/ is checked out on its own.
  it.skipIf(Object.keys(source).length === 0)("is a byte copy of the Python catalog", () => {
    const files = Object.values(source);
    expect(files).toHaveLength(1);
    expect(mirrorRaw).toBe(files[0]);
  });

  it("has the expected header and exactly the five joiners", () => {
    const data = JSON.parse(mirrorRaw) as Record<string, unknown>;
    expect(Object.keys(data).sort()).toEqual(["format", "joiners", "languages", "messages"]);
    expect(data.format).toBe(1);
    expect(data.languages).toEqual(["zh", "en"]);
    expect(Object.keys(JOINERS).sort()).toEqual([...JOINER_NAMES].sort());
    for (const name of JOINER_NAMES) {
      for (const lang of LANGS) expect(typeof JOINERS[name][lang]).toBe("string");
    }
  });

  it("follows the template grammar and parameter rules in both languages", () => {
    for (const [key, entry] of Object.entries(CATALOG)) {
      expect(key, key).toMatch(/^[a-z0-9_]+(\.[a-z0-9_]+)*$/);
      expect(key.length, key).toBeLessThanOrEqual(96);
      expect(Object.keys(entry).every((k) => k === "params" || k === "zh" || k === "en"), key).toBe(true);
      const params = entry.params ?? {};
      expect(Object.keys(params).length, key).toBeLessThanOrEqual(MAX_PARAMS);
      for (const [name, type] of Object.entries(params)) {
        expect(name, key).toMatch(/^[a-z][a-z0-9_]*$/);
        expect(PARAM_TYPES, key).toContain(type);
        if (type === "raw") expect(key).toBe("raw");
      }
      for (const lang of LANGS) {
        const template = entry[lang];
        expect(typeof template === "string" && template.length > 0, `${key} ${lang}`).toBe(true);
        const names = new Set<string>();
        for (const token of parseTemplate(template)) {
          if (typeof token === "string") continue;
          expect(Object.hasOwn(params, token.name), `${key} ${lang} {${token.name}}`).toBe(true);
          if (token.plural) {
            expect(lang, `${key}: plural only in en`).toBe("en");
            expect(params[token.name], `${key}: plural only on int`).toBe("int");
          }
          names.add(token.name);
        }
        expect([...names].sort(), `${key} ${lang}`).toEqual(Object.keys(params).sort());
      }
    }
  });

  it("rejects stray braces", () => {
    expect(() => parseTemplate("a { b")).toThrow();
    expect(() => parseTemplate("a } b")).toThrow();
    expect(() => parseTemplate("{Bad}")).toThrow();
    expect(parseTemplate("{n} {n|one|other}")).toEqual([
      { name: "n", plural: null },
      " ",
      { name: "n", plural: ["one", "other"] },
    ]);
  });

  it("has no Chinese in English", () => {
    for (const [key, entry] of Object.entries(CATALOG)) expect(entry.en, key).not.toMatch(CJK);
  });

  it("keeps distinct zh notes distinct in en, so note grouping is the same in both languages", () => {
    const byEn = new Map<string, string>();
    for (const [key, entry] of Object.entries(CATALOG)) {
      if (entry.params && Object.keys(entry.params).length) continue;
      const other = byEn.get(entry.en);
      if (other !== undefined) expect(CATALOG[other]!.zh, `${key} vs ${other}`).toBe(entry.zh);
      else byEn.set(entry.en, key);
    }
  });

  it("names every displayed state and diagnostic, with the label conventions in both languages", () => {
    const states = ["ok", "partial", "unconfigured", "auth_required", "permission_denied", "rate_limited",
      "network_error", "provider_error", "schema_error", "upstream_contract_missing"];
    const codes = Object.keys(CATALOG)
      .filter((key) => key.startsWith("diagnostic."))
      .map((key) => key.slice("diagnostic.".length));
    expect(codes).toHaveLength(20);
    const repeats = new Set(["auth_required", "permission_denied", "rate_limited", "network_error", "provider_error",
      "schema_error", "unconfigured"]);
    for (const state of states) expect(hasKey(`state.${state}`), state).toBe(true);
    for (const lang of LANGS) {
      for (const code of codes) {
        const label = `diagnostic_label.${code}`;
        expect(hasKey(label), code).toBe(true);
        if (!hasKey(label)) continue;
        const labelText = tr(label, lang);
        // (a) every message opens with its label;
        expect(tr(`diagnostic.${code}` as Parameters<typeof tr>[0], lang).startsWith(labelText), `${lang} ${code}`).toBe(true);
        for (const state of states) {
          const stateText = tr(`state.${state}` as Parameters<typeof tr>[0], lang);
          // (b)/(c) a label equals a state label exactly for the repeating codes.
          expect(labelText === stateText, `${lang} ${code}/${state}`).toBe(repeats.has(code) && code === state);
        }
      }
    }
  });

  it("only treats own keys as catalog keys", () => {
    expect(hasKey("raw")).toBe(true);
    for (const key of ["constructor", "__proto__", "toString", "", "metric.nope", 1]) expect(hasKey(key)).toBe(false);
    expect(normalizeLang("en")).toBe("en");
    for (const value of ["fr", "EN", null, undefined, 1]) expect(normalizeLang(value)).toBe("zh");
  });
});

/** Every leaf string of a UI catalog, with functions called on sample arguments. */
function leaves(value: unknown, path: string, out: Array<[string, string]> = []): Array<[string, string]> {
  if (typeof value === "string") out.push([path, value]);
  else if (typeof value === "function") {
    const fn = value as (...args: unknown[]) => unknown;
    for (const sample of [1, 2, "X"]) {
      const args = Array.from({ length: Math.max(fn.length, 1) }, () => sample);
      leaves(fn(...args), `${path}()`, out);
    }
  } else if (value && typeof value === "object") {
    for (const [key, item] of Object.entries(value)) leaves(item, `${path}.${key}`, out);
  }
  return out;
}

/** The structure of a UI catalog: keys and value kinds (tsc checks the signatures). */
function shape(value: unknown): unknown {
  if (typeof value === "function") return "function";
  if (value && typeof value === "object") {
    return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, shape(item)]));
  }
  return value === null ? "nullable" : typeof value;
}

describe("UI catalog", () => {
  it("has the same entries and signatures in both languages", () => {
    const zh = shape(UI.zh) as Record<string, unknown>;
    const en = shape(UI.en) as Record<string, unknown>;
    expect(Object.keys(en).sort()).toEqual(Object.keys(zh).sort());
    for (const key of Object.keys(zh)) {
      // The session warnings are zh-only text (en shows the English constant alone).
      if (key === "consoleWarning" || key === "openaiWarning") continue;
      expect(en[key], key).toEqual(zh[key]);
    }
  });

  it("has no Chinese in English except the language names", () => {
    const allowed = new Set(["$.languageHeading"]);
    for (const [path, text] of leaves(UI.en, "$")) {
      if (allowed.has(path)) continue;
      expect(text, path).not.toMatch(CJK);
    }
    expect(ENDONYMS).toEqual({ zh: "中文", en: "English" });
  });

  it("has no empty English text", () => {
    for (const [path, text] of leaves(UI.en, "$")) {
      if (path.endsWith("sentenceGap") || path.includes("statusErrors")) continue;
      expect(text.trim().length, path).toBeGreaterThan(0);
    }
  });
});
