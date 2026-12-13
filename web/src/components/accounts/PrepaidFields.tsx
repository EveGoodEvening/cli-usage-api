// Claude's optional extra organization selection uses its own explicit discovery.
import { canKeepCredits, creditsUsesSaved, validReference } from "../../accounts/draft";
import { needsSecret } from "../../accounts/policy";
import type { AccountEditor } from "../../accounts/useAccountForm";
import { useI18n } from "../../i18n";
import { ChoiceList } from "./CredentialControls";

export function PrepaidFields({ editor }: { editor: AccountEditor }) {
  const { ui } = useI18n();
  const { draft, original, runPrepare, prepared, update, errors, preparing, busy } = editor;
  const { kind } = draft;
  const creditsSaved = creditsUsesSaved(draft, original);
  const creditsReady =
    creditsSaved ||
    (needsSecret(kind) ? draft.secret !== "" : draft.reference !== "custom" || validReference(kind, draft.path.trim()));
  return (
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
  );
}
