import { useState, type FormEvent } from "react";
import { ApiError, MOCK_ENABLED, createClient, type UsageClient } from "../api";
import { isPlausibleToken, normalizeBaseUrl, type Credentials } from "../auth";
import type { SessionInfo } from "../types";
import { DEFAULT_RETRY_AFTER, reasonText, useTick, type NoticeReason, type SignOutNotice } from "../hooks";
import { useI18n } from "../i18n";
import { ENDONYMS } from "../i18n/ui";
import { DemoBadge } from "./Header";

/** A local form check, or the reason connecting failed. */
type LoginError = "bad_url" | "bad_token" | NoticeReason;

const MOCK_BASE = "http://mock.invalid";

export interface SignedIn {
  credentials: Credentials;
  client: UsageClient;
  session: SessionInfo;
  remember: boolean;
}

export function Login({
  initialBaseUrl,
  notice,
  onSignedIn,
}: {
  initialBaseUrl: string;
  notice: SignOutNotice | null;
  onSignedIn: (result: SignedIn) => void;
}) {
  const { lang, ui, setLang } = useI18n();
  const [baseUrl, setBaseUrl] = useState(initialBaseUrl);
  const [token, setToken] = useState("");
  const [remember, setRemember] = useState(false);
  const [scenario, setScenario] = useState<"healthy" | "errors">("healthy");
  const [error, setError] = useState<LoginError | null>(null);
  const [busy, setBusy] = useState(false);
  // While the server rate-limits failed verification, connecting stays disabled.
  const [retryAt, setRetryAt] = useState<number | null>(notice?.retryAt ?? null);
  const now = useTick();
  const waitSeconds = retryAt !== null && retryAt > now ? Math.ceil((retryAt - now) / 1000) : 0;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || (retryAt !== null && Date.now() < retryAt)) return;
    setError(null);
    const normalized = MOCK_ENABLED ? `${MOCK_BASE}/${scenario}` : normalizeBaseUrl(baseUrl);
    if (!normalized) {
      setError("bad_url");
      return;
    }
    const trimmed = token.trim();
    if (!isPlausibleToken(trimmed)) {
      setError("bad_token");
      return;
    }
    setBusy(true);
    try {
      const credentials = { baseUrl: normalized, token: trimmed };
      const client = await createClient(credentials);
      const session = await client.session();
      setToken("");
      onSignedIn({ credentials, client, session, remember });
    } catch (caught) {
      if (caught instanceof ApiError && caught.kind === "rate_limited") {
        setRetryAt(Date.now() + (caught.retryAfter ?? DEFAULT_RETRY_AFTER) * 1000);
      }
      setError(caught instanceof ApiError ? caught : "unreachable");
    } finally {
      setBusy(false);
    }
  }

  const errorText =
    error === "bad_url" ? ui.badUrl : error === "bad_token" ? ui.badToken : error ? reasonText(error, lang) : null;
  const other = lang === "zh" ? "en" : "zh";

  return (
    <div className="login">
      <form className="login__col" onSubmit={submit} noValidate>
        {setLang ? (
          // The dashboard menu does not exist before sign-in: switch here.
          <p className="login__lang">
            <button
              type="button"
              className="text-btn"
              lang={other === "zh" ? "zh-CN" : "en"}
              aria-label={`${ui.languageGroup}: ${ENDONYMS[other]}`}
              onClick={() => setLang(other)}
            >
              {ENDONYMS[other]}
            </button>
          </p>
        ) : null}
        <header className="login__head">
          <h1 className="login__mark">
            CLIUsageAPI
            {MOCK_ENABLED ? <DemoBadge /> : null}
          </h1>
          <p>{ui.intro}</p>
        </header>

        {MOCK_ENABLED ? <p className="rule-note">{ui.devNote}</p> : null}
        {notice ? (
          <div className="rule-note rule-note--error">
            {/* Only the static message is live; the per-second countdown sits outside the alert. */}
            <p role="alert">{reasonText(notice.reason, lang)}</p>
            {waitSeconds > 0 ? <p>{ui.waitReconnect(waitSeconds)}</p> : null}
          </div>
        ) : null}

        {MOCK_ENABLED ? (
          <div className="field">
            <span className="field__label" id="scenario-label">
              {ui.scenario}
            </span>
            <div className="segmented segmented--wide" role="radiogroup" aria-labelledby="scenario-label">
              {(
                [
                  ["healthy", ui.scenarioHealthy],
                  ["errors", ui.scenarioErrors],
                ] as const
              ).map(([value, label]) => (
                <label key={value} className={scenario === value ? "is-on" : undefined}>
                  <input
                    type="radio"
                    name="scenario"
                    value={value}
                    checked={scenario === value}
                    onChange={() => setScenario(value)}
                  />
                  {label}
                </label>
              ))}
            </div>
          </div>
        ) : (
          <label className="field">
            <span className="field__label">{ui.apiAddress}</span>
            <input
              type="url"
              inputMode="url"
              autoComplete="url"
              spellCheck={false}
              placeholder="https://usage.example.com"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              required
            />
          </label>
        )}

        <label className="field">
          <span className="field__label">{ui.apiToken}</span>
          <input
            type="password"
            autoComplete="current-password"
            spellCheck={false}
            placeholder="usk_…"
            value={token}
            onChange={(e) => setToken(e.target.value)}
            required
          />
          <small className="field__help">
            {ui.tokenHelpBefore}
            <code>usage api token create</code>
            {ui.tokenHelpAfter}
          </small>
        </label>

        <label className="check">
          <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
          <span>{ui.remember}</span>
          <small>{remember ? ui.rememberOn : ui.rememberOff}</small>
          <small className="check__note">{ui.rememberNote}</small>
        </label>

        {errorText ? (
          <p className="form-error" role="alert">
            {errorText}
          </p>
        ) : null}

        <button type="submit" className="button" disabled={busy || waitSeconds > 0}>
          {busy ? ui.verifying : waitSeconds > 0 ? ui.wait(waitSeconds) : ui.connect}
        </button>
      </form>
    </div>
  );
}
