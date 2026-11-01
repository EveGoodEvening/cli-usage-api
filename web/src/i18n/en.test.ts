// English rendering of the dashboard, the toggles and the account form. Language
// comes from React context, so a switch re-renders already received data.
import { createElement, type ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ApiError, type UsageClient } from "../api";
import { newDraft } from "../accountForm";
import { signOutNotice } from "../hooks";
import fixture from "../mock/demo-dashboard.json";
import type { AccountView, Dashboard, Lang, Metric, SessionInfo } from "../types";
import { AccountForm, CONSOLE_SESSION_WARNING, OPENAI_SESSION_WARNING } from "../components/AccountForm";
import { AccountsPanel } from "../components/AccountsPanel";
import { Board } from "../components/Board";
import { Login } from "../components/Login";
import { MenuPopover } from "../components/MenuPopover";
import { MetricRow } from "../components/MetricRow";
import { I18nProvider } from ".";
import { msg, raw } from "./render";

const NOW = Date.parse("2026-10-28T12:01:00Z");
const CJK = /[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/;
const healthy = fixture.healthy as unknown as Dashboard;
const errors = fixture.errors as unknown as Dashboard;
const noop = () => undefined;

function inLang(lang: Lang, node: ReactElement, setLang: ((lang: Lang) => void) | null = null): string {
  return renderToStaticMarkup(createElement(I18nProvider, { lang, setLang }, node));
}

function text(html: string): string {
  return html.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");
}

function metric(id: string, overrides: Partial<Metric>): Metric {
  return {
    id,
    label: raw(id),
    state: "ready",
    source: { kind: "private_http", contract: "c", version_sensitive: false },
    quota: null,
    balance: null,
    reset_at: null,
    expires_at: null,
    shared_pool_id: null,
    detail: null,
    share_percent: null,
    ...overrides,
  };
}

function single(provider: AccountView["account"]["provider"], metrics: Metric[]): AccountView {
  return {
    account: { id: "x", provider, label: "X", enabled: true, credential_kind: null, poll_interval_seconds: 60 },
    snapshot: {
      account_id: "x",
      metrics,
      grants: [],
      fetch_state: "ok",
      attempted_at: "2026-10-28T12:00:00Z",
      fetched_at: "2026-10-28T12:00:00Z",
      retry_at: null,
      diagnostic: null,
      organization_id: null,
    },
    freshness: null,
  };
}

const board = (lang: Lang, views: AccountView[]) => inLang(lang, createElement(Board, { views, all: views, now: NOW }));

describe("English board", () => {
  it("re-renders the same received snapshots in either language", () => {
    const zh = text(board("zh", healthy.accounts));
    const en = text(board("en", healthy.accounts));
    expect(zh).toContain("Claude 5h 用量");
    expect(en).toContain("Claude 5h usage");
    expect(en).toContain("Claude weekly usage");
    expect(en).toContain("Grok shared pool");
    expect(en).toContain(" used");
    expect(en).toContain("Left ");
    expect(en).toContain("Resets ");
    expect(en).toContain("Over +10.25%");
    expect(en).toContain("Codex credits balance");
    expect(en).toContain("137.50 credits");
    expect(en).toContain("Fictional synthetic demonstration; not live account data.");
    expect(en).toContain("Claude subscription");
    // Account labels are user data: never translated.
    expect(en).toContain("FICTIONAL DEMO · Claude");
    expect(en).not.toMatch(CJK);
  });

  it("names diagnostics, states and freshness in English", () => {
    const en = text(board("en", errors.accounts));
    expect(en).toContain("Reconnect needed");
    expect(en).toContain("Some data missing.");
    expect(en).toContain("Fetched ");
    expect(en).toContain("Tried ");
    expect(en).toMatch(/Grants (—|≥\d+)/);
    expect(en).not.toMatch(CJK);
  });

  it("labels a non-unified Grok aggregate and an unknown reset in English", () => {
    const grok = single("grok_subscription", [metric("grok.subscription.shared_pool", { share_percent: "40" })]);
    expect(text(board("en", [grok]))).toContain("Grok aggregate");
    const claude = single("claude_subscription", [
      metric("claude.subscription.weekly", {
        quota: { used_percent: "20", remaining_percent: "80", used_count: null, limit_count: null, remaining_count: null },
      }),
    ]);
    expect(text(board("en", [claude]))).toContain("Resets — unknown");
  });

  it("splits the balance mismatch by its structured amount, never ellipsizing it", () => {
    const view = single("claude_platform", [
      metric("claude.platform.total_balance", {
        balance: { minor: 1451, currency: "USD", exponent: 2 },
        detail: msg("console.total_mismatch", { difference: { minor: -1, currency: "USD", exponent: 2 } }),
      }),
    ]);
    view.snapshot!.diagnostic = { code: "balance_mismatch" };
    const en = board("en", [view]);
    expect(en).toContain(
      '<span class="row__reset-what">Total − items =</span><span class="num">-0.01 USD</span>',
    );
    expect(en).toContain("Balance items don&#x27;t match the total");
    const zh = board("zh", [view]);
    expect(zh).toContain('<span class="row__reset-what">总额 − 明细合计 =</span><span class="num">-0.01 USD</span>');
  });

  it("groups thousands in money exactly like the server", () => {
    const view = single("claude_platform", [
      metric("claude.platform.total_balance", { balance: { minor: 123456789, currency: "USD", exponent: 2 } }),
    ]);
    expect(text(board("en", [view]))).toContain("1,234,567.89 USD");
  });

  it("shows expanded facts in English", () => {
    const m = metric("claude.subscription.weekly", {
      quota: { used_percent: "40", remaining_percent: "60", used_count: 3, limit_count: 10, remaining_count: 7 },
      reset_at: "2026-10-28T14:00:00Z",
      detail: msg("claude.missing"),
    });
    const html = inLang("en", createElement(MetricRow, { id: m.id, metric: m, now: NOW, expanded: true }));
    const facts = text(html);
    for (const word of ["Used / Left", "Uses", "Used 3 / limit 10 / left 7", "Reset UTC", "Source", "Metric ID",
      "Note Not returned this time."]) {
      expect(facts).toContain(word);
    }
    expect(facts).toContain("Uses: used 3 / limit 10 / left 7");
    expect(facts).not.toMatch(CJK);
  });
});

describe("language toggles", () => {
  const session: SessionInfo = { mode: "demo", version: "mock", server_time: "2026-10-28T12:00:00Z", auth: "token" };
  const menu = (lang: Lang, setLang: ((lang: Lang) => void) | null) =>
    inLang(
      lang,
      createElement(MenuPopover, {
        anchor: { current: null },
        onClose: noop,
        baseUrl: "https://api.example.com",
        session,
        mode: "demo",
        remembered: false,
        now: NOW,
        theme: "system",
        onTheme: noop,
        dashboard: null,
        onLogout: noop,
      }),
      setLang,
    );

  it("offers both languages in the menu, with the current one selected", () => {
    const html = menu("en", noop);
    expect(html).toContain('<h2 class="kicker">语言 / Language</h2>');
    expect(html).toContain('aria-label="Interface language"');
    expect(html).toMatch(/<label class="is-on" lang="en"><input type="radio" name="language" checked="" value="en"/);
    expect(html).toMatch(/<label lang="zh-CN"><input type="radio" name="language" value="zh"/);
    expect(html).toContain("中文");
    expect(html).toContain("Sign out and clear token");
    expect(text(html)).toContain("Demo (synthetic data)");
    const zh = menu("zh", noop);
    expect(zh).toContain('aria-label="界面语言"');
    expect(zh).toMatch(/<label class="is-on" lang="zh-CN"><input type="radio" name="language" checked="" value="zh"/);
  });

  it("offers the other language on the sign-in page", () => {
    const login = (lang: Lang) =>
      inLang(
        lang,
        createElement(Login, {
          initialBaseUrl: "https://api.example.com",
          notice: signOutNotice(new ApiError("rate_limited", 429, 30), Date.now()),
          onSignedIn: noop,
        }),
        noop,
      );
    const zh = login("zh");
    expect(zh).toMatch(/<p class="login__lang"><button type="button" class="text-btn" lang="en"[^>]*>English<\/button><\/p>/);
    const en = login("en");
    expect(en).toMatch(/<button type="button" class="text-btn" lang="zh-CN"[^>]*>中文<\/button>/);
    expect(text(en)).toContain("Token verification failed too many times");
    expect(text(en)).toMatch(/You can reconnect in (29|30) s\./);
    expect(text(en)).toMatch(/Wait (29|30) s/);
    expect(text(en)).toContain("Run usage api token create on the server · sent only to this address");
  });

  it("offers no toggle where no language setter exists (static renders)", () => {
    expect(menu("zh", null)).not.toContain('name="language"');
    const login = inLang("zh", createElement(Login, { initialBaseUrl: "", notice: null, onSignedIn: noop }));
    expect(login).not.toContain("login__lang");
  });
});

describe("English account management", () => {
  const client = {} as UsageClient;
  const form = (lang: Lang, provider: Parameters<typeof newDraft>[0]) =>
    inLang(
      lang,
      createElement(AccountForm, {
        client,
        original: null,
        capabilities: { writable: true, secure_store_available: true },
        onSaved: noop,
        onCancel: noop,
        onError: noop,
        onDirty: noop,
        initialDraft: newDraft(provider, true),
      }),
    );

  it("shows only the English session warnings, still before the secret input", () => {
    for (const [provider, warning] of [
      ["claude_platform", CONSOLE_SESSION_WARNING],
      ["openai_platform", OPENAI_SESSION_WARNING],
    ] as const) {
      const html = form("en", provider);
      const at = html.indexOf(warning);
      expect(at).toBeGreaterThan(-1);
      expect(html.indexOf('type="password"')).toBeGreaterThan(at);
      expect(html).toContain(`<div class="rule-note rule-note--warn"><p lang="en">${warning}</p></div>`);
      expect(html).not.toMatch(CJK);
    }
  });

  it("renders the panel and every form in English", () => {
    for (const provider of ["claude_subscription", "claude_platform", "codex_subscription", "grok_subscription", "openai_platform"] as const) {
      expect(form("en", provider), provider).not.toMatch(CJK);
    }
    expect(text(form("en", "openai_platform"))).toContain("30–3600; OpenAI Platform refreshes at most every 300 s");
    const accounts = [
      {
        id: "1",
        provider: "codex_subscription" as const,
        label: "Work",
        enabled: true,
        poll_interval_seconds: 60,
        effective_poll_interval_seconds: 60,
        credential_kind: "codex_auth_file" as const,
        storage: "external_file" as const,
        reference: "default" as const,
        session_available: false,
        scope_selected: false,
        organization_selected: false,
        revision: "r",
      },
    ];
    const capabilities = { writable: true, secure_store_available: true };
    const panel = inLang(
      "en",
      createElement(AccountsPanel, {
        client,
        capabilities,
        onCapabilities: noop,
        onChanged: noop,
        onLogout: noop,
        onClose: noop,
        menuOpen: false,
        initial: { accounts, capabilities },
      }),
    );
    expect(panel).toContain('aria-label="Move Work, 1 of 1"');
    expect(text(panel)).toContain("Every 60 s");
    expect(text(panel)).toContain("External login file");
    expect(text(panel)).toContain("this order. Changes made on the server");
    expect(panel).not.toMatch(CJK);
  });
});
