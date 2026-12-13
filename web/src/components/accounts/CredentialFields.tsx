// Fields for a particular login source. Discovery and submission live in the editor.
import { canKeepReference, canReuseSecret, creditsSection, fileReference } from "../../accounts/draft";
import { isFileKind, kindLabel, needsPrepare, needsSecret } from "../../accounts/policy";
import type { AccountEditor } from "../../accounts/useAccountForm";
import { useI18n } from "../../i18n";
import { ChoiceList, ConsoleWarning, OpenAIWarning, SECRET_INPUT_PROPS, StorageChoice } from "./CredentialControls";
import { PrepaidFields } from "./PrepaidFields";

function LoginFile({ editor }: { editor: AccountEditor }) {
  const { ui } = useI18n();
  const { draft, errors, original, updateLogin } = editor;
  const { kind } = draft;
  const reference = fileReference(draft, original);
  return (
    <fieldset className="field">
      <legend className="field__label">{ui.loginFile}</legend>
      {canKeepReference(kind, original) ? (
        <label className="check">
          <input
            type="radio"
            name="reference"
            checked={reference === "current"}
            onChange={() => updateLogin({ reference: "current" })}
          />
          <span>{ui.currentLoginFile(original?.reference === "custom")}</span>
        </label>
      ) : null}
      <label className="check">
        <input
          type="radio"
          name="reference"
          checked={reference === "default"}
          onChange={() => updateLogin({ reference: "default" })}
        />
        <span>{ui.defaultLocation}</span>
        <small className="mono">{(ui.defaultPathHelp as Partial<Record<string, string>>)[kind]}</small>
      </label>
      <label className="check">
        <input
          type="radio"
          name="reference"
          checked={reference === "custom"}
          onChange={() => updateLogin({ reference: "custom" })}
        />
        <span>{ui.absPath}</span>
      </label>
      {reference === "custom" ? (
        <input
          type="text"
          aria-label={ui.absPath}
          autoComplete="off"
          spellCheck={false}
          placeholder="/…/auth.json"
          value={draft.path}
          onChange={(e) => updateLogin({ path: e.target.value })}
        />
      ) : null}
      {original?.reference === "custom" && original.credential_kind === kind ? (
        <small className="field__help">{ui.currentCustom}</small>
      ) : null}
      <small className="field__help">{ui.fileHelp}</small>
      <small className="field__help">{ui.keepaliveHelp}</small>
      {errors.reference ? <p className="form-error">{ui.draftErrors[errors.reference]}</p> : null}
    </fieldset>
  );
}

function OpenAIOrganization({ editor }: { editor: AccountEditor }) {
  const { ui } = useI18n();
  const { draft, original, update, errors } = editor;
  return (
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
  );
}

function ManualSecret({ editor }: { editor: AccountEditor }) {
  const { lang, ui } = useI18n();
  const { draft, original, errors, updateLogin } = editor;
  const { kind } = draft;
  const sameSecretKind = original?.credential_kind === kind && needsSecret(kind);
  return (
    <label className="field">
      <span className="field__label">{kindLabel(kind, lang)}</span>
      <input
        {...SECRET_INPUT_PROPS}
        value={draft.secret}
        placeholder={sameSecretKind ? ui.keepSecretPlaceholder : undefined}
        onChange={(e) => updateLogin({ secret: e.target.value })}
      />
      {kind === "api_key" ? (
        <small className="field__help">{ui.apiKeyHelp}</small>
      ) : null}
      {errors.secret ? <p className="form-error">{ui.draftErrors[errors.secret]}</p> : null}
    </label>
  );
}

function DiscoveryFields({ editor }: { editor: AccountEditor }) {
  const { ui } = useI18n();
  const { draft, original, consoleKey, changeConsoleKey, update, runPrepare, preparing, busy, prepared, errors } = editor;
  const { kind } = draft;
  const reuseKey = canReuseSecret(kind, original);
  return (
    <>
      {kind === "console_session" ? (
        <div className="field">
          <ConsoleWarning />
          <label className="field">
            <span className="field__label">sessionKey</span>
            <input
              {...SECRET_INPUT_PROPS}
              value={consoleKey}
              onChange={(e) => changeConsoleKey(e.target.value)}
            />
            {reuseKey ? <small className="field__help">{ui.reuseKeyHelp}</small> : null}
          </label>
        </div>
      ) : null}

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
    </>
  );
}

export function CredentialFields({ editor }: { editor: AccountEditor }) {
  const { draft, original, consoleKey, update, secureStore, errors } = editor;
  const { kind } = draft;
  const set = draft.source === "set";
  const showPersist =
    set && (needsSecret(kind) || (kind === "console_session" && (consoleKey !== "" || draft.preparedSecret)));

  return (
    <>
      {set && isFileKind(kind) ? <LoginFile editor={editor} /> : null}
      {set && needsPrepare(kind) ? <DiscoveryFields editor={editor} /> : null}
      {draft.provider === "openai_platform" ? <OpenAIOrganization editor={editor} /> : null}
      {set && kind === "openai_platform_session" ? <OpenAIWarning /> : null}
      {set && needsSecret(kind) ? <ManualSecret editor={editor} /> : null}
      {creditsSection(draft, original) ? <PrepaidFields editor={editor} /> : null}
      {showPersist ? (
        <StorageChoice
          persist={draft.persist}
          secureStore={secureStore}
          onChange={(persist) => update({ persist })}
          error={errors.persist}
        />
      ) : null}
    </>
  );
}
