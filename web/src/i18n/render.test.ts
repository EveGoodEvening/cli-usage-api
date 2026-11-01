// Python/web parity: every vector was rendered by cli_usage_api.i18n.render and
// must come out byte-identical here (spec §7), including thousands grouping,
// half-even cents, plurals, dates and pad2.
import { describe, expect, it } from "vitest";
import type { Lang, MsgText } from "../types";
import { normalizeText } from "./normalize";
import { msg, raw, renderText, segments, tr, withoutKey } from "./render";
import vectors from "./vectors.json";

interface Vector {
  text: unknown;
  lang: Lang;
  expected: string;
}

describe("render vectors", () => {
  const all = vectors as Vector[];

  it("covers both languages and every joiner", () => {
    expect(all.length).toBeGreaterThan(300);
    expect(new Set(all.map((v) => v.lang))).toEqual(new Set(["zh", "en"]));
    const joins = new Set(all.flatMap((v) => (typeof v.text === "object" && v.text && "join" in v.text ? [v.text.join] : [])));
    expect(joins).toEqual(new Set(["sentences", "space", "semicolon", "middot", "comma"]));
  });

  it("reproduces every Python-rendered vector exactly", () => {
    const failures: string[] = [];
    for (const vector of all) {
      // The vector goes through the API client's normalization first, as wire data does.
      const text = normalizeText(structuredClone(vector.text));
      const got = renderText(text, vector.lang);
      if (got !== vector.expected) failures.push(`${JSON.stringify(vector.text)} [${vector.lang}]: ${got} != ${vector.expected}`);
    }
    expect(failures).toEqual([]);
  });

  it("renders the same without normalization (the vectors are already canonical)", () => {
    for (const vector of all) expect(renderText(vector.text as MsgText, vector.lang)).toBe(vector.expected);
  });
});

describe("render helpers", () => {
  it("groups money and keeps its sign and currency", () => {
    const amount = { minor: -1234567, currency: "USD", exponent: 2 };
    expect(tr("console.total_mismatch", "zh", { difference: amount })).toBe("总额 − 明细合计 = -12,345.67 USD");
    expect(tr("console.total_mismatch", "en", { difference: amount })).toBe("Total − items = -12,345.67 USD");
  });

  it("splits a message into literal and parameter segments", () => {
    const m = msg("console.total_mismatch", { difference: { minor: -1, currency: "USD", exponent: 2 } });
    expect(segments(m, "zh")).toEqual([
      ["总额 − 明细合计 = ", null],
      ["-0.01 USD", "difference"],
    ]);
    expect(segments(m, "en")).toEqual([
      ["Total − items = ", null],
      ["-0.01 USD", "difference"],
    ]);
    // A plural choice merges into the literal text around it.
    expect(segments(msg("openai.grants.valid", { count: 2 }), "en")).toEqual([
      ["2", "count"],
      [" grants", null],
    ]);
    // An empty parameter still yields its own segment.
    expect(segments(msg("grok.plan", { tier: "" }), "en")).toEqual([
      ["Plan: ", null],
      ["", "tier"],
      [".", null],
    ]);
  });

  it("drops one message key and re-joins the rest canonically", () => {
    const missing = msg("grok.missing");
    const period = msg("grok.period.weekly");
    const plan = msg("grok.plan", { tier: "Heavy" });
    expect(withoutKey(missing, "grok.missing")).toBeNull();
    expect(withoutKey({ join: "space", parts: [missing, period] }, "grok.missing")).toEqual(period);
    expect(withoutKey({ join: "space", parts: [missing, period, plan] }, "grok.missing")).toEqual({
      join: "space",
      parts: [period, plan],
    });
    expect(renderText(withoutKey({ join: "space", parts: [missing, period, plan] }, "grok.missing"), "zh")).toBe(
      "周期 weekly。 方案 Heavy。",
    );
  });

  it("renders raw text verbatim in both languages", () => {
    expect(renderText(raw("FICTIONAL · x"), "zh")).toBe("FICTIONAL · x");
    expect(renderText(raw("FICTIONAL · x"), "en")).toBe("FICTIONAL · x");
    expect(renderText(null, "en")).toBeNull();
  });
});
