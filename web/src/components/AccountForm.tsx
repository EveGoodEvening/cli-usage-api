import type { KeyboardEvent } from "react";
import { formErrorText, useAccountForm, type AccountFormProps } from "../accounts/useAccountForm";
import { useI18n } from "../i18n";
import { BasicFields, ProviderFields, SourceFields } from "./accounts/AccountFields";
import { CredentialFields } from "./accounts/CredentialFields";

export * from "./accounts/CredentialControls";
export type { AccountFormProps } from "../accounts/useAccountForm";

export function AccountForm(props: AccountFormProps) {
  const { ui, lang } = useI18n();
  const editor = useAccountForm(props);
  const { original, busy, preparing, confirming, dismissConfirmation, error, submit, cancel } = editor;

  /** Enter in a text field saves without a native submit (see SECRET_INPUT_PROPS). */
  const onFormKey = (event: KeyboardEvent<HTMLFormElement>) => {
    const target = event.target as HTMLInputElement;
    if (event.key !== "Enter" || target.tagName !== "INPUT") return;
    if (target.type !== "text" && target.type !== "password") return;
    event.preventDefault();
    void submit();
  };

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
        <ProviderFields editor={editor} />
        <SourceFields editor={editor} />
        <CredentialFields editor={editor} />
        <BasicFields editor={editor} />

        {confirming ? (
          <div className="rule-note rule-note--warn" role="alert">
            <p>{ui.replaceConfirm}</p>
            <p className="acct-form__confirm">
              <button type="button" className="text-btn text-btn--danger" disabled={busy} onClick={() => void submit()}>
                {ui.confirm}
              </button>
              <button type="button" className="text-btn" onClick={dismissConfirmation}>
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
