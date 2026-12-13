// General account metadata and the provider/source selector.
import {
  MAX_LABEL,
  POLL_FLOORS,
  allowedKinds,
  formProviders,
  kindLabel,
  providerName,
} from "../../accounts/policy";
import type { AccountEditor } from "../../accounts/useAccountForm";
import { useI18n } from "../../i18n";

export function ProviderFields({ editor }: { editor: AccountEditor }) {
  const { lang, ui } = useI18n();
  const { draft, original, chooseProvider } = editor;
  return (
    original ? (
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
    )
  );
}

export function SourceFields({ editor }: { editor: AccountEditor }) {
  const { lang, ui } = useI18n();
  const { draft, original, chooseSource } = editor;
  return (
    <fieldset className="field">
      <legend className="field__label">{ui.credentialSource}</legend>
      {original ? (
        <label className="check">
          <input
            type="radio"
            name="source"
            checked={draft.source === "keep"}
            onChange={() => chooseSource("keep")}
          />
          <span>{ui.keepCurrent(ui.storageLabels[original.storage])}</span>
        </label>
      ) : null}
      {allowedKinds(draft.provider).map((kind) => (
        <label key={kind} className="check">
          <input
            type="radio"
            name="source"
            checked={draft.source === "set" && draft.kind === kind}
            onChange={() => chooseSource(kind)}
          />
          <span>{original ? ui.switchTo(kindLabel(kind, lang)) : kindLabel(kind, lang)}</span>
        </label>
      ))}
      <label className="check">
        <input
          type="radio"
          name="source"
          checked={draft.source === "none"}
          onChange={() => chooseSource("none")}
        />
        <span>{original ? ui.disconnect : ui.noCredential}</span>
      </label>
    </fieldset>
  );
}

export function BasicFields({ editor }: { editor: AccountEditor }) {
  const { lang, ui } = useI18n();
  const { draft, update, errors } = editor;
  const floor = POLL_FLOORS[draft.provider];
  return (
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
  );
}
