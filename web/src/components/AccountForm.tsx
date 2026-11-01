import { useEffect, useRef, useState, type KeyboardEvent, type MutableRefObject } from "react";
import { ApiError, apiErrorText, type UsageClient } from "../api";
import {
  MAX_LABEL,
  allowedKinds,
  canKeepCredits,
  canKeepReference,
  canReuseSecret,
  creditsSection,
  creditsUsesSaved,
  defaultInterval,
  editDraft,
  formProviders,
  POLL_FLOORS,
  providerName,
  isFileKind,
  needsPrepare,
  needsSecret,
  newDraft,
  prepareBody,
  prepareReferenceError,
  sourceChanged,
  updateBody,
  createBody,
  formEscape,
  rebaseDraft,
  kindLabel,
  saveUncertain,
  validateDraft,
  validReference,
  withKind,
  type Draft,
  type DraftErrors,
} from "../accountForm";
import type {
  AccountConfig,
  Capabilities,
  Lang,
  MutationResult,
  PrepareChoice,
  PrepareResult,
  ProviderId,
} from "../types";
import { useI18n } from "../i18n";
import { UI, type DraftErrorKey, type UiText } from "../i18n/ui";

/** accounts.CONSOLE_SESSION_WARNING, verbatim. */
export const CONSOLE_SESSION_WARNING =
  "High-sensitivity account session: enter only the sessionKey value. " +
  "Do not enter your password, a full Cookie header, or a HAR file.";
export const CONSOLE_SESSION_WARNING_ZH = UI.zh.consoleWarning ?? "";

/** accounts.OPENAI_SESSION_WARNING, verbatim. */
export const OPENAI_SESSION_WARNING =
  "High-sensitivity account session: this is the platform.openai.com dashboard session key. " +
  "It grants full dashboard access to the account (billing, purchases, creating API keys); " +
  "treat it like a password session. Paste only the token value; never your password, a " +
  "full Cookie or Authorization header, or a HAR file. It expires within days and must be " +
  "pasted again (no refresh). It is stored only in the encrypted OS store or kept for this " +
  "session only. This app performs only one read-only GET of the credit balance. " +
  "API keys (sk-...) do not work here.";
export const OPENAI_SESSION_WARNING_ZH = UI.zh.openaiWarning ?? "";

/** The Claude subscription prepaid-credits read: optional, explicit, one extra request (zh). */
export const CREDITS_HELP = UI.zh.creditsHelp;

/** Choice text: Grok scopes and nameless organizations are numbered, never named by id. */
export function choiceLabel(
  kind: PrepareResult["kind"],
  choice: PrepareChoice,
  index: number,
  lang: Lang = "zh",
): string {
  const ui = UI[lang];
  if (kind === "grok_scope") return ui.choiceGrok(index + 1, choice.legacy);
  return choice.label ?? ui.choiceOrg(index + 1);
}

export function ChoiceList({
  prepared,
  value,
  onChange,
  disabled,
}: {
  prepared: PrepareResult;
  value: string | null;
  onChange: (id: string) => void;
  disabled?: boolean;
}) {
  const { lang, ui } = useI18n();
  const grok = prepared.kind === "grok_scope";
  return (
    <fieldset className="field choices">
      <legend className="field__label">{grok ? ui.scopeLegend : ui.orgLegend}</legend>
      <p className="field__help">{grok ? ui.scopeHelp : ui.orgHelp}</p>
      {prepared.choices.map((choice, i) => (
        <label key={choice.id} className="check">
          <input
            type="radio"
            name="prepare-choice"
            value={choice.id}
            checked={value === choice.id}
            onChange={() => onChange(choice.id)}
            disabled={disabled}
          />
          <span>
            {choiceLabel(prepared.kind, choice, i, lang)}
            {choice.current ? ui.current : null}
          </span>
        </label>
      ))}
    </fieldset>
  );
}

/**
 * Secret inputs stay out of browser password managers: a "new-password" hint
 * (browsers ignore autocomplete="off" on password fields), the common manager
 * opt-outs, and a form that never fires a native submit with a filled password.
 */
export const SECRET_INPUT_PROPS = {
  type: "password",
  autoComplete: "new-password",
  spellCheck: false,
  autoCapitalize: "off",
  "data-1p-ignore": "true",
  "data-lpignore": "true",
  "data-bwignore": "true",
  "data-form-type": "other",
} as const;

export function StorageChoice({
  persist,
  secureStore,
  onChange,
  error,
}: {
  persist: boolean | null;
  secureStore: boolean;
  onChange: (persist: boolean) => void;
  error?: DraftErrorKey | undefined;
}) {
  const { ui } = useI18n();
  return (
    <fieldset className="field">
      <legend className="field__label">{ui.persistLegend}</legend>
      <label className="check">
        <input
          type="radio"
          name="persist"
          checked={persist === true}
          disabled={!secureStore}
          onChange={() => onChange(true)}
        />
        <span>{ui.persistKeyring}</span>
        {secureStore ? <small>{ui.keyringAvailable}</small> : <small>{ui.keyringUnavailable}</small>}
      </label>
      <label className="check">
        <input type="radio" name="persist" checked={persist === false} onChange={() => onChange(false)} />
        <span>{ui.persistSession}</span>
      </label>
      {error ? <p className="form-error">{ui.draftErrors[error]}</p> : null}
    </fieldset>
  );
}

/**
 * A high-sensitivity session warning, always before its secret input. zh shows
 * the zh text and the verbatim English constant (lang="en"); en shows the
 * English constant alone.
 */
function SessionWarning({ local, english }: { local: string | null; english: string }) {
  return (
    <div className="rule-note rule-note--warn">
      {local ? <p>{local}</p> : null}
      <p lang="en">{english}</p>
    </div>
  );
}

export function OpenAIWarning() {
  const { ui } = useI18n();
  return <SessionWarning local={ui.openaiWarning} english={OPENAI_SESSION_WARNING} />;
}

export function ConsoleWarning() {
  const { ui } = useI18n();
  return <SessionWarning local={ui.consoleWarning} english={CONSOLE_SESSION_WARNING} />;
}

/** zh text per mutation warning (UI.<lang>.warnings has every language). */
export const WARNING_MESSAGES: Record<string, string> = UI.zh.warnings;

/** A failed request, rendered at display time so it follows a language switch. */
interface FormError {
  error: ApiError;
  /** The save may still have been committed: the list was reloaded. */
  uncertain: boolean;
  /** No prepare record holds a manual secret, so it must be typed again. */
  reenter: boolean;
}

function formErrorText(failure: FormError, ui: UiText, lang: Lang): string {
  const { error } = failure;
  if (error.code === "discovery_busy" && error.retryAfter !== null) return ui.tooFrequent(error.retryAfter);
  const parts = [apiErrorText(error, lang)];
  if (failure.uncertain) parts.push(ui.saveUncertain);
  if (failure.reenter) parts.push(ui.reenter);
  return parts.join(ui.sentenceGap);
}

export interface AccountFormProps {
  client: UsageClient;
  /** null creates a new account. */
  original: AccountConfig | null;
  capabilities: Capabilities;
  onSaved: (result: MutationResult) => void;
  onCancel: () => void;
  /** Session end, read-only, conflict and not-found are handled by the panel. */
  onError: (error: ApiError) => void;
  onDirty: (dirty: boolean) => void;
  /** Seed state (tests and re-renders); never carries a secret from storage. */
  initialDraft?: Draft;
  initialPrepared?: PrepareResult | null;
  /** A save failed in a way the server may still have committed: reload the list. */
  onUncertain?: () => void;
  /**
   * Set to the form's Escape handler; it returns true when the form consumed the
   * key (a save in flight, or an open inline confirmation), so the panel keeps it open.
   */
  escapeRef?: MutableRefObject<(() => boolean) | null>;
}

/** Failures the panel must see: it logs out, flips to read-only, or reloads. */
function panelFailure(failure: ApiError): boolean {
  if (failure.kind === "unauthorized" || failure.kind === "rate_limited") return true;
  if (failure.code === "read_only" || failure.code === "not_found") return true;
  return failure.kind === "conflict" && failure.code !== "discovery_busy";
}

export function AccountForm({
  client,
  original,
  capabilities,
  onSaved,
  onCancel,
  onError,
  onDirty,
  initialDraft,
  initialPrepared = null,
  onUncertain,
  escapeRef,
}: AccountFormProps) {
  const { lang, ui } = useI18n();
  const secureStore = capabilities.secure_store_available;
  const [draft, setDraft] = useState<Draft>(
    () => initialDraft ?? (original ? editDraft(original, secureStore) : newDraft("claude_subscription", secureStore)),
  );
  const [consoleKey, setConsoleKey] = useState("");
  const [prepared, setPrepared] = useState<PrepareResult | null>(initialPrepared);
  const [errors, setErrors] = useState<DraftErrors>({});
  const [error, setError] = useState<FormError | null>(null);
  const [busy, setBusy] = useState(false);
  const [preparing, setPreparing] = useState(false);
  const [confirming, setConfirming] = useState(false);
  const [dirty, setDirty] = useState(false);
  const controller = useRef<AbortController | null>(null);
  const prepareController = useRef<AbortController | null>(null);
  const base = useRef(original);

  useEffect(() => onDirty(dirty), [dirty, onDirty]);
  // Abort any request in flight when the form goes away; React drops the secrets with the state.
  useEffect(
    () => () => {
      controller.current?.abort();
      prepareController.current?.abort();
    },
    [],
  );

  // A reload after a conflict brings a new revision: untouched fields follow the
  // server and prepare results (bound to the old revision) are dropped.
  useEffect(() => {
    const previous = base.current;
    base.current = original;
    if (!original || !previous || previous.revision === original.revision) return;
    setDraft((d) => rebaseDraft(d, editDraft(previous, secureStore), editDraft(original, secureStore)));
    prepareController.current?.abort();
    prepareController.current = null;
    setPreparing(false);
    setPrepared(null);
    setConfirming(false);
  }, [original, secureStore]);

  useEffect(() => {
    if (!escapeRef) return;
    escapeRef.current = () => {
      const action = formEscape({ busy, confirming });
      if (action === "dismiss_confirm") setConfirming(false);
      return action !== "close";
    };
    return () => {
      escapeRef.current = null;
    };
  }, [escapeRef, busy, confirming]);

  const update = (patch: Partial<Draft>) => {
    setDraft((d) => ({ ...d, ...patch }));
    setDirty(true);
    setConfirming(false);
  };
  /** A prepare still in flight read the old inputs: its late result must not apply. */
  const abortPrepare = () => {
    prepareController.current?.abort();
    prepareController.current = null;
    setPreparing(false);
  };
  /** A change to what the prepare read covers invalidates its choices. */
  const resetPrepare = () => {
    abortPrepare();
    setPrepared(null);
    setDraft((d) => ({ ...d, prepareId: null, choiceId: null, preparedSecret: false }));
  };
  const chooseKind = (kind: Draft["kind"]) => {
    abortPrepare();
    setDraft((d) => ({ ...withKind(d, kind, original), source: "set" }));
    setConsoleKey("");
    setPrepared(null);
    setDirty(true);
    setConfirming(false);
  };
  const chooseProvider = (provider: ProviderId) => {
    abortPrepare();
    setDraft((d) => ({
      ...newDraft(provider, secureStore),
      label: d.label,
      // An untouched default follows the provider's own default (its polling floor).
      interval: d.interval.trim() === String(defaultInterval(d.provider)) ? String(defaultInterval(provider)) : d.interval,
      enabled: d.enabled,
    }));
    setConsoleKey("");
    setPrepared(null);
    setDirty(true);
  };

  const fail = (caught: unknown, secretKind: boolean, saving = false) => {
    const failure = caught instanceof ApiError ? caught : new ApiError("network");
    if (panelFailure(failure)) onError(failure);
    if (failure.code === "prepare_expired") resetPrepare();
    const uncertain = saving && saveUncertain(failure.kind);
    // The commit runs to completion on the server even when the response is lost.
    if (uncertain) onUncertain?.();
    setError({ error: failure, uncertain, reenter: failure.code === "secure_store_unavailable" && secretKind });
  };

  async function runPrepare() {
    if (preparing || busy) return;
    const referenceError = prepareReferenceError(draft);
    if (referenceError) {
      setErrors({ reference: referenceError });
      return;
    }
    const key = draft.kind === "console_session" && !creditsSection(draft, original) ? consoleKey : "";
    const body = prepareBody(draft, original, key);
    if (!body) return;
    // The key leaves page state as soon as it is sent.
    setConsoleKey("");
    setPrepared(null);
    setDraft((d) => ({ ...d, prepareId: null, choiceId: null, preparedSecret: false }));
    setError(null);
    setErrors({});
    setPreparing(true);
    const current = new AbortController();
    prepareController.current = current;
    try {
      const result = await client.prepare(body, current.signal);
      if (current.signal.aborted) return;
      setPrepared(result);
      setDraft((d) => ({ ...d, prepareId: result.prepare_id, choiceId: null, preparedSecret: key !== "" }));
      setDirty(true);
    } catch (caught) {
      if (!current.signal.aborted) fail(caught, false);
    } finally {
      if (prepareController.current === current) {
        prepareController.current = null;
        setPreparing(false);
      }
    }
  }

  /** Enter in a text field saves without a native submit (see SECRET_INPUT_PROPS). */
  const onFormKey = (event: KeyboardEvent<HTMLFormElement>) => {
    const target = event.target as HTMLInputElement;
    if (event.key !== "Enter" || target.tagName !== "INPUT") return;
    if (target.type !== "text" && target.type !== "password") return;
    event.preventDefault();
    void submit();
  };

  async function submit() {
    if (busy || preparing) return;
    const found = validateDraft(draft, original);
    setErrors(found);
    if (Object.keys(found).length) return;
    if (original && sourceChanged(draft, original) && !confirming) {
      setConfirming(true);
      return;
    }
    setConfirming(false);
    const secretKind = draft.source === "set" && needsSecret(draft.kind);
    const request = original ? updateBody(draft, original) : createBody(draft);
    // Secrets are cleared on submit; a failed manual save asks for the value again.
    setDraft((d) => ({ ...d, secret: "" }));
    setError(null);
    setBusy(true);
    const current = new AbortController();
    controller.current = current;
    try {
      const result = original
        ? await client.updateAccount(original.id, original.revision ?? "", request, current.signal)
        : await client.createAccount(request as ReturnType<typeof createBody>, current.signal);
      if (current.signal.aborted) return;
      setDirty(false);
      onSaved(result);
    } catch (caught) {
      if (!current.signal.aborted) fail(caught, secretKind, true);
    } finally {
      if (controller.current === current) controller.current = null;
      setBusy(false);
    }
  }

  const cancel = () => {
    // A save in flight may already be committed; closing would hide its result.
    if (busy) return;
    prepareController.current?.abort();
    controller.current?.abort();
    setDraft((d) => ({ ...d, secret: "" }));
    setConsoleKey("");
    setDirty(false);
    onCancel();
  };

  const kinds = allowedKinds(draft.provider);
  const set = draft.source === "set";
  const kind = draft.kind;
  const showPersist =
    set && (needsSecret(kind) || (kind === "console_session" && (consoleKey !== "" || draft.preparedSecret)));
  const sameSecretKind = original?.credential_kind === kind && needsSecret(kind);
  const reuseKey = canReuseSecret(kind, original);
  const credits = creditsSection(draft, original);
  const creditsSaved = creditsUsesSaved(draft, original);
  const creditsReady =
    creditsSaved ||
    (needsSecret(kind) ? draft.secret !== "" : draft.reference !== "custom" || validReference(kind, draft.path.trim()));
  const floor = POLL_FLOORS[draft.provider];

  return (
    <section className="acct-form" aria-labelledby="acct-form-title">
      <h2 className="acct-form__title" id="acct-form-title">
        {original ? ui.editTitle(original.label) : ui.addAccount}
      </h2>
      <form
        className="acct-form__body"
        onSubmit={(event) => event.preventDefault()}
        onKeyDown={onFormKey}
        noValidate
        autoComplete="off"
      >
        {original ? (
          <p className="field">
            <span className="field__label">{ui.service}</span>
            <span>{providerName(draft.provider, lang)}</span>
          </p>
        ) : (
          <fieldset className="field">
            <legend className="field__label">{ui.service}</legend>
            <div className="choice-grid">
              {formProviders().map((provider) => (
                <label key={provider} className="check">
                  <input
                    type="radio"
                    name="provider"
                    checked={draft.provider === provider}
                    onChange={() => chooseProvider(provider)}
                  />
                  <span>{providerName(provider, lang)}</span>
                </label>
              ))}
            </div>
          </fieldset>
        )}

        <fieldset className="field">
          <legend className="field__label">{ui.credentialSource}</legend>
          {original ? (
            <>
              <label className="check">
                <input
                  type="radio"
                  name="source"
                  checked={draft.source === "keep"}
                  onChange={() => update({ source: "keep" })}
                />
                <span>{ui.keepCurrent(ui.storageLabels[original.storage])}</span>
              </label>
              {kinds.map((k) => (
                <label key={k} className="check">
                  <input type="radio" name="source" checked={set && kind === k} onChange={() => chooseKind(k)} />
                  <span>{ui.switchTo(kindLabel(k, lang))}</span>
                </label>
              ))}
              <label className="check">
                <input
                  type="radio"
                  name="source"
                  checked={draft.source === "none"}
                  onChange={() => update({ source: "none" })}
                />
                <span>{ui.disconnect}</span>
              </label>
            </>
          ) : (
            <>
              {kinds.map((k) => (
                <label key={k} className="check">
                  <input type="radio" name="source" checked={set && kind === k} onChange={() => chooseKind(k)} />
                  <span>{kindLabel(k, lang)}</span>
                </label>
              ))}
              <label className="check">
                <input
                  type="radio"
                  name="source"
                  checked={draft.source === "none"}
                  onChange={() => update({ source: "none" })}
                />
                <span>{ui.noCredential}</span>
              </label>
            </>
          )}
        </fieldset>

        {set && isFileKind(kind) ? (
          <fieldset className="field">
            <legend className="field__label">{ui.loginFile}</legend>
            {canKeepReference(kind, original) ? (
              <label className="check">
                <input
                  type="radio"
                  name="reference"
                  checked={draft.reference === "current"}
                  onChange={() => {
                    update({ reference: "current" });
                    resetPrepare();
                  }}
                />
                <span>{ui.currentLoginFile(original?.reference === "custom")}</span>
              </label>
            ) : null}
            <label className="check">
              <input
                type="radio"
                name="reference"
                checked={draft.reference === "default"}
                onChange={() => {
                  update({ reference: "default" });
                  resetPrepare();
                }}
              />
              <span>{ui.defaultLocation}</span>
              <small className="mono">{(ui.defaultPathHelp as Partial<Record<string, string>>)[kind]}</small>
            </label>
            <label className="check">
              <input
                type="radio"
                name="reference"
                checked={draft.reference === "custom"}
                onChange={() => {
                  update({ reference: "custom" });
                  resetPrepare();
                }}
              />
              <span>{ui.absPath}</span>
            </label>
            {draft.reference === "custom" ? (
              <input
                type="text"
                aria-label={ui.absPath}
                autoComplete="off"
                spellCheck={false}
                placeholder="/…/auth.json"
                value={draft.path}
                onChange={(e) => {
                  update({ path: e.target.value });
                  resetPrepare();
                }}
              />
            ) : null}
            {original?.reference === "custom" && original.credential_kind === kind ? (
              <small className="field__help">{ui.currentCustom}</small>
            ) : null}
            <small className="field__help">{ui.fileHelp}</small>
            <small className="field__help">{ui.keepaliveHelp}</small>
            {errors.reference ? <p className="form-error">{ui.draftErrors[errors.reference]}</p> : null}
          </fieldset>
        ) : null}

        {set && kind === "console_session" ? (
          <div className="field">
            <ConsoleWarning />
            <label className="field">
              <span className="field__label">sessionKey</span>
              <input
                {...SECRET_INPUT_PROPS}
                value={consoleKey}
                onChange={(e) => {
                  setConsoleKey(e.target.value);
                  setDirty(true);
                  // Also abandons a discovery still running for the previous key.
                  resetPrepare();
                }}
              />
              {reuseKey ? <small className="field__help">{ui.reuseKeyHelp}</small> : null}
            </label>
          </div>
        ) : null}

        {set && needsPrepare(kind) ? (
          <div className="field">
            <button
              type="button"
              className="button button--quiet"
              onClick={runPrepare}
              disabled={preparing || busy || (kind === "console_session" && consoleKey === "" && !reuseKey)}
            >
              {preparing
                ? ui.loading
                : kind === "grok_auth_file"
                  ? ui.readScopes
                  : consoleKey === "" && reuseKey
                    ? ui.rediscoverSaved
                    : ui.discoverOrgs}
            </button>
            {prepared ? (
              <ChoiceList
                prepared={prepared}
                value={draft.choiceId}
                onChange={(id) => update({ choiceId: id })}
                disabled={busy}
              />
            ) : null}
            {errors.choice ? <p className="form-error">{ui.draftErrors[errors.choice]}</p> : null}
          </div>
        ) : null}

        {draft.provider === "openai_platform" ? (
          <label className="field">
            <span className="field__label">{ui.openaiOrgId}</span>
            <input
              type="text"
              autoComplete="off"
              spellCheck={false}
              autoCapitalize="off"
              placeholder={original ? ui.orgKeepPlaceholder : "org-…"}
              value={draft.organizationId}
              onChange={(e) => update({ organizationId: e.target.value })}
            />
            <small className="field__help">{ui.openaiOrgHelp}</small>
            {errors.organization ? <p className="form-error">{ui.draftErrors[errors.organization]}</p> : null}
          </label>
        ) : null}

        {set && kind === "openai_platform_session" ? <OpenAIWarning /> : null}

        {set && needsSecret(kind) ? (
          <label className="field">
            <span className="field__label">{kindLabel(kind, lang)}</span>
            <input
              {...SECRET_INPUT_PROPS}
              value={draft.secret}
              placeholder={sameSecretKind ? ui.keepSecretPlaceholder : undefined}
              onChange={(e) => {
                update({ secret: e.target.value });
                // A credits discovery read the previous bearer: its choice no longer applies.
                if (credits) resetPrepare();
              }}
            />
            {kind === "api_key" ? (
              <small className="field__help">{ui.apiKeyHelp}</small>
            ) : null}
            {errors.secret ? <p className="form-error">{ui.draftErrors[errors.secret]}</p> : null}
          </label>
        ) : null}

        {credits ? (
          <fieldset className="field">
            <legend className="field__label">{ui.creditsLegend}</legend>
            <p className="field__help">{ui.creditsHelp}</p>
            <label className="check">
              <input
                type="radio"
                name="credits"
                checked={draft.credits === "none"}
                onChange={() => update({ credits: "none", choiceId: null })}
              />
              <span>{ui.dontReadCredits}</span>
            </label>
            {canKeepCredits(draft, original) ? (
              <label className="check">
                <input
                  type="radio"
                  name="credits"
                  checked={draft.credits === "keep"}
                  onChange={() => update({ credits: "keep", choiceId: null })}
                />
                <span>{ui.keepSavedOrg}</span>
              </label>
            ) : null}
            <button
              type="button"
              className="button button--quiet"
              onClick={runPrepare}
              disabled={preparing || busy || !creditsReady}
            >
              {preparing ? ui.loading : creditsSaved ? ui.discoverWithSavedLogin : ui.discoverOrgs}
            </button>
            {needsSecret(kind) && !creditsSaved ? (
              <small className="field__help">{ui.discoveryTokenHelp}</small>
            ) : null}
            {prepared && prepared.kind === "claude_organization" ? (
              <ChoiceList
                prepared={prepared}
                value={draft.credits === "select" ? draft.choiceId : null}
                onChange={(id) => update({ credits: "select", choiceId: id })}
                disabled={busy}
              />
            ) : null}
            {errors.credits ? <p className="form-error">{ui.draftErrors[errors.credits]}</p> : null}
          </fieldset>
        ) : null}

        {showPersist ? (
          <StorageChoice
            persist={draft.persist}
            secureStore={secureStore}
            onChange={(persist) => update({ persist })}
            error={errors.persist}
          />
        ) : null}

        <fieldset className="field">
          <legend className="field__label">{ui.basics}</legend>
          <label className="field">
            <span className="field__label">{ui.name}</span>
            <input
              type="text"
              autoComplete="off"
              maxLength={MAX_LABEL}
              required
              value={draft.label}
              onChange={(e) => update({ label: e.target.value })}
            />
            {errors.label ? <p className="form-error">{ui.draftErrors[errors.label]}</p> : null}
          </label>
          <label className="field">
            <span className="field__label">{ui.interval}</span>
            <input
              type="text"
              inputMode="numeric"
              autoComplete="off"
              value={draft.interval}
              onChange={(e) => update({ interval: e.target.value })}
            />
            <small className="field__help">{ui.intervalHelp(providerName(draft.provider, lang), floor)}</small>
            {errors.interval ? <p className="form-error">{ui.draftErrors[errors.interval]}</p> : null}
          </label>
          <label className="check">
            <input type="checkbox" checked={draft.enabled} onChange={(e) => update({ enabled: e.target.checked })} />
            <span>{ui.enable}</span>
          </label>
        </fieldset>

        {confirming ? (
          <div className="rule-note rule-note--warn" role="alert">
            <p>{ui.replaceConfirm}</p>
            <p className="acct-form__confirm">
              <button type="button" className="text-btn text-btn--danger" disabled={busy} onClick={() => void submit()}>
                {ui.confirm}
              </button>
              <button type="button" className="text-btn" onClick={() => setConfirming(false)}>
                {ui.cancel}
              </button>
            </p>
          </div>
        ) : null}

        {error ? (
          <p className="form-error" role="alert">
            {formErrorText(error, ui, lang)}
          </p>
        ) : null}

        <div className="acct-form__actions">
          <button
            type="button"
            className="button"
            disabled={busy || preparing || confirming}
            onClick={() => void submit()}
          >
            {busy ? ui.saving : original ? ui.save : ui.addAccount}
          </button>
          <button type="button" className="button button--quiet" onClick={cancel} disabled={busy}>
            {ui.cancel}
          </button>
        </div>
      </form>
    </section>
  );
}
