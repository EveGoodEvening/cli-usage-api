// zh byte identity (spec §10). The zh-*.html files were captured on master before
// i18n, from the same data in the old wire schema (legacy-demo-dashboard.json).
// The new code must render the regenerated key-based mock in zh to exactly the
// same markup. Neither the goldens nor the mock may be edited here: a legitimate
// zh change goes back through the catalog owner.

const env = (globalThis as unknown as { process: { env: Record<string, string | undefined> } }).process.env;
env.TZ = "UTC";

import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ApiError, isDashboard, type UsageClient } from "../api";
import { newDraft } from "../accountForm";
import { signOutNotice } from "../hooks";
import { I18nProvider } from "../i18n";
import fixture from "../mock/demo-dashboard.json";
import type { AccountConfig, Capabilities, Dashboard } from "../types";
import { AccountForm } from "../components/AccountForm";
import { AccountsPanel } from "../components/AccountsPanel";
import { Board } from "../components/Board";
import { DemoBadge, DemoStrip } from "../components/Header";
import { Login } from "../components/Login";
import legacy from "./legacy-demo-dashboard.json";
import accountFormHtml from "./zh-account-form.html?raw";
import accountsPanelHtml from "./zh-accounts-panel.html?raw";
import boardErrorsHtml from "./zh-board-errors.html?raw";
import boardHealthyHtml from "./zh-board-healthy.html?raw";
import headerHtml from "./zh-header.html?raw";
import loginHtml from "./zh-login.html?raw";

const NOW = Date.parse("2026-10-28T12:01:00Z");
const GOLDEN: Record<string, string> = {
  "board-healthy": boardHealthyHtml,
  "board-errors": boardErrorsHtml,
  header: headerHtml,
  login: loginHtml,
  "accounts-panel": accountsPanelHtml,
  "account-form": accountFormHtml,
};

const WRITABLE: Capabilities = { writable: true, secure_store_available: true };
const NO_KEYRING: Capabilities = { writable: true, secure_store_available: false };
const READ: Capabilities = { writable: false, secure_store_available: false };
const REV = "0123456789abcdef0123456789abcdef";

function config(id: string, label: string, patch: Partial<AccountConfig> = {}): AccountConfig {
  return {
    id,
    provider: "codex_subscription",
    label,
    enabled: true,
    poll_interval_seconds: 60,
    effective_poll_interval_seconds: 60,
    credential_kind: "codex_auth_file",
    storage: "external_file",
    reference: "default",
    session_available: null,
    scope_selected: false,
    organization_selected: false,
    revision: REV,
    ...patch,
  };
}

const ACCOUNTS = [
  config("11111111-1111-4111-8111-111111111111", "Codex 主账号"),
  config("22222222-2222-4222-8222-222222222222", "Console", {
    provider: "claude_platform",
    credential_kind: "console_session",
    storage: "session",
    reference: null,
    session_available: false,
    organization_selected: true,
  }),
];
const client = {} as UsageClient;
const noop = () => undefined;
const PROVIDERS = ["claude_subscription", "claude_platform", "codex_subscription", "grok_subscription", "openai_platform"] as const;

/** Dashboard JSON through the API client's validation and normalization, as the page receives it. */
function received(raw: unknown): Dashboard {
  const copy = structuredClone(raw);
  expect(isDashboard(copy)).toBe(true);
  return copy as Dashboard;
}

/** Exactly what the master capture rendered, in `lang` (zh unless stated). */
function capture(data: Record<"healthy" | "errors", unknown>, wrap = (node: ReturnType<typeof createElement>) => node) {
  const html = (node: ReturnType<typeof createElement>) => renderToStaticMarkup(wrap(node));
  const out: Record<string, string> = {};
  for (const scenario of ["healthy", "errors"] as const) {
    const views = received(data[scenario]).accounts;
    out[`board-${scenario}`] = html(createElement(Board, { views, all: views, now: NOW }));
  }
  out.header = html(createElement(DemoBadge)) + "\n" + html(createElement(DemoStrip));
  const login = (notice: ReturnType<typeof signOutNotice>) =>
    html(createElement(Login, { initialBaseUrl: "https://api.example.com", notice, onSignedIn: noop }));
  out.login = login(null) + "\n" + login(signOutNotice(new ApiError("unauthorized", 401)));
  const panel = (capabilities: Capabilities) =>
    html(
      createElement(AccountsPanel, {
        client,
        capabilities,
        onCapabilities: noop,
        onChanged: noop,
        onLogout: noop,
        onClose: noop,
        menuOpen: false,
        initial: { accounts: ACCOUNTS, capabilities },
      }),
    );
  out["accounts-panel"] = panel(WRITABLE) + "\n" + panel(READ);
  const form = (capabilities: Capabilities, provider: (typeof PROVIDERS)[number]) =>
    html(
      createElement(AccountForm, {
        client,
        original: null,
        capabilities,
        onSaved: noop,
        onCancel: noop,
        onError: noop,
        onDirty: noop,
        initialDraft: newDraft(provider, capabilities.secure_store_available),
      }),
    );
  out["account-form"] = PROVIDERS.map((p) => form(WRITABLE, p)).join("\n") + "\n" + form(NO_KEYRING, "claude_platform");
  for (const key of Object.keys(out)) out[key] += "\n";
  return out;
}

describe("zh golden", () => {
  const rendered = capture(fixture as unknown as Record<"healthy" | "errors", unknown>);

  for (const name of Object.keys(GOLDEN)) {
    it(`renders ${name} byte-identical to the pre-i18n capture`, () => {
      expect(rendered[name]).toBe(GOLDEN[name]);
    });
  }

  it("renders the same through an explicit zh provider", () => {
    const wrapped = capture(fixture as unknown as Record<"healthy" | "errors", unknown>, (node) =>
      createElement(I18nProvider, { lang: "zh" }, node),
    );
    for (const name of Object.keys(GOLDEN)) expect(wrapped[name]).toBe(GOLDEN[name]);
  });

  it("renders a legacy-schema dashboard (an older server) to the same board", () => {
    // String labels/details become raw text; {code, message} keeps only its code.
    const old = capture(legacy as unknown as Record<"healthy" | "errors", unknown>);
    expect(old["board-healthy"]).toBe(GOLDEN["board-healthy"]);
    expect(old["board-errors"]).toBe(GOLDEN["board-errors"]);
  });

  it("renders the demo board in English with no Chinese left", () => {
    const en = capture(fixture as unknown as Record<"healthy" | "errors", unknown>, (node) =>
      createElement(I18nProvider, { lang: "en" }, node),
    );
    for (const name of ["board-healthy", "board-errors", "header"]) {
      expect(en[name]).not.toMatch(/[\u3000-\u303f\u4e00-\u9fff\uff00-\uffef]/);
    }
  });
});
