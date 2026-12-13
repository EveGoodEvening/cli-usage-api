// Masked inputs, session warnings, explicit choices and storage controls.
import type { Lang, PrepareChoice, PrepareResult } from "../../types";
import { useI18n } from "../../i18n";
import { UI, type DraftErrorKey } from "../../i18n/ui";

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
