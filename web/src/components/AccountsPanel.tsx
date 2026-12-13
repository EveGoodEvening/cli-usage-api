// Accounts view and Escape priority. The editor and list own their own interactions.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, apiErrorText, type UsageClient } from "../api";
import { useAccountRecords, type Notice } from "../accounts/useAccountRecords";
import { useI18n } from "../i18n";
import { UI, type UiText } from "../i18n/ui";
import type { AccountList as AccountListData, Capabilities, Lang } from "../types";
import { AccountForm } from "./AccountForm";
import { AccountList, EmptyAccounts } from "./accounts/AccountList";

export { AccountSummary, EmptyAccounts } from "./accounts/AccountList";

// zh texts, kept for callers and tests that name them (UI.<lang> has every language).
export const READ_ONLY_BANNER = UI.zh.readOnlyBanner;
export const LOST_SESSION_NOTE = UI.zh.lostSessionNote;
export const DELETE_CONFIRM = UI.zh.deleteConfirm;
export const RECONNECT_NOTE = UI.zh.reconnectNote;
export const OUT_OF_PROCESS_NOTE = UI.zh.outOfProcessNote;

function noticeText(notice: Notice, ui: UiText, lang: Lang): string {
  if (notice.kind === "error") return apiErrorText(notice.error, lang);
  if (notice.kind === "warning") return ui.warnings[notice.warning] ?? ui[notice.done];
  return ui[notice.done];
}

function noticeTone(notice: Notice): "info" | "warn" | "error" {
  return notice.kind === "done" ? "info" : notice.kind === "warning" ? "warn" : "error";
}

type FormState = { mode: "create" } | { mode: "edit"; id: string } | null;

export interface AccountsPanelProps {
  client: UsageClient;
  capabilities: Capabilities;
  onCapabilities: (capabilities: Capabilities) => void;
  /** Called after any successful mutation, so the dashboard reloads. */
  onChanged: () => void;
  onLogout: (reason?: ApiError) => void;
  /** Return to the board. */
  onClose: () => void;
  /** Escape is left to the menu while it is open. */
  menuOpen: boolean;
  /** Open the create form immediately (the board's empty-state CTA). */
  startCreate?: boolean;
  /** Seed state (tests); the panel still loads on open. */
  initial?: AccountListData | null;
  initialForm?: FormState;
}

// Escape closes a draft regardless of dirty state. Other editor hosts may use this hook.
function ignoreDirty() {}

export function AccountsPanel({
  client,
  capabilities,
  onCapabilities,
  onChanged,
  onLogout,
  onClose,
  menuOpen,
  startCreate = false,
  initial = null,
  initialForm = null,
}: AccountsPanelProps) {
  const { lang, ui } = useI18n();
  const [form, setForm] = useState<FormState>(initialForm ?? (startCreate ? { mode: "create" } : null));
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const formEscape = useRef<(() => boolean) | null>(null);
  const closeForm = useCallback(() => setForm(null), []);
  const records = useAccountRecords({
    client, initial, capabilities, onCapabilities, onChanged, onLogout, closeForm,
  });
  const {
    accounts, list, byId, caps, writable, loadError, locked, saving, notice,
    announce, gestures, load, handle, succeeded,
  } = records;

  // Escape goes to the innermost active interaction, including a save in flight.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented || menuOpen) return;
      event.stopPropagation();
      if (gestures.active()) gestures.onGripCancel();
      else if (confirmDelete !== null) setConfirmDelete(null);
      else if (form !== null) {
        if (!formEscape.current?.()) closeForm();
      } else onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [menuOpen, confirmDelete, form, gestures, onClose, closeForm]);

  const editing = form?.mode === "edit" ? (byId.get(form.id) ?? null) : null;
  const formOpen = writable && form !== null && (form.mode === "create" || editing !== null);

  let content;
  if (formOpen) {
    content = (
      <AccountForm
        key={form?.mode === "edit" ? form.id : "create"}
        client={client}
        original={editing}
        capabilities={caps}
        onSaved={(result) => {
          closeForm();
          succeeded(result, editing ? "doneSaved" : "doneAdded");
        }}
        onCancel={closeForm}
        onError={handle}
        onUncertain={() => {
          void load();
          onChanged();
        }}
        escapeRef={formEscape}
        onDirty={ignoreDirty}
      />
    );
  } else if (list === null) {
    content = loadError ? (
      <div className="board-empty">
        <p>
          {apiErrorText(loadError, lang)}
          <button type="button" className="text-btn" onClick={() => void load()}>
            {ui.retry}
          </button>
        </p>
      </div>
    ) : (
      <div className="board-empty">
        <p>{ui.loading}</p>
      </div>
    );
  } else if (accounts.length === 0) {
    content = <EmptyAccounts writable={writable} onCreate={() => setForm({ mode: "create" })} />;
  } else {
    content = (
      <AccountList
        records={records}
        edit={(id) => setForm({ mode: "edit", id })}
        confirmDelete={confirmDelete}
        setConfirmDelete={setConfirmDelete}
      />
    );
  }

  return (
    <section className="accounts" aria-labelledby="accounts-title">
      <header className="accounts__head">
        <h1 className="accounts__title" id="accounts-title">
          {ui.panelTitle}
        </h1>
        <span className="header__spacer" />
        {writable && !formOpen && list !== null && list.length > 0 ? (
          <button
            type="button"
            className="text-btn"
            aria-disabled={locked || undefined}
            onClick={() => {
              if (!locked) setForm({ mode: "create" });
            }}
          >
            {ui.addAccount}
          </button>
        ) : null}
        <button type="button" className="text-btn" onClick={onClose}>
          {ui.backToDashboard}
        </button>
      </header>
      {!writable ? <p className="rule-note accounts__banner">{ui.readOnlyBanner}</p> : null}
      {writable && !formOpen ? (
        <p className="accounts__help" id="acct-order-help">
          {ui.reorderHelp}
          {ui.sentenceGap}
          {ui.outOfProcessNote}
        </p>
      ) : null}
      {saving ? (
        <p className="accounts__saving" role="status">
          {ui.savingOrder}
        </p>
      ) : null}
      {notice ? (
        <p
          className={`accounts__notice${noticeTone(notice) === "info" ? "" : ` is-${noticeTone(notice)}`}`}
          role="status"
        >
          {noticeText(notice, ui, lang)}
        </p>
      ) : null}
      <p className="visually-hidden" aria-live="polite">
        {announce}
      </p>
      {content}
    </section>
  );
}
