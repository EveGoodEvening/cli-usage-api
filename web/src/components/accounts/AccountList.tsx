// Accessible account summaries, actions and reorder handles.
import { kindLabel, providerName } from "../../accounts/policy";
import type { AccountRecords } from "../../accounts/useAccountRecords";
import { useI18n } from "../../i18n";
import { positionLabel } from "../../reorder";
import type { AccountConfig } from "../../types";
import { GripIcon } from "../icons";

interface AccountListProps {
  records: AccountRecords;
  edit: (id: string) => void;
  confirmDelete: string | null;
  setConfirmDelete: (id: string | null) => void;
}

export function AccountList({ records, edit, confirmDelete, setConfirmDelete }: AccountListProps) {
  const { lang, ui } = useI18n();
  const { accounts, writable, rowBusy, gestures, locked, toggle, reconnect, remove } = records;
  const {
    listRef, rows, grips, drag, offset, keyboardMove, onGripDown, onGripMove, onGripUp, onGripCancel,
  } = gestures;

  const deleteAccount = (account: AccountConfig) => {
    if (locked) return;
    setConfirmDelete(null);
    void remove(account);
  };

  return (
    <ul className="acct-list" ref={listRef} aria-describedby={writable ? "acct-order-help" : undefined}>
      {accounts.map((account, index) => {
        const dragging = drag?.id === account.id;
        const position = positionLabel(index, accounts.length, lang);
        return (
          <li
            key={account.id}
            className={`acct${dragging ? " acct--dragging" : ""}`}
            ref={(el) => {
              if (el) rows.current.set(account.id, el);
              else rows.current.delete(account.id);
            }}
            style={dragging && drag ? { transform: `translateY(${offset}px)` } : undefined}
          >
            {writable ? (
              <button
                type="button"
                className="acct__grip"
                aria-label={ui.moveAria(account.label, position)}
                aria-disabled={rowBusy || undefined}
                ref={(el) => {
                  if (el) grips.current.set(account.id, el);
                  else grips.current.delete(account.id);
                }}
                onKeyDown={(event) => {
                  if (keyboardMove(account.id, event.key)) event.preventDefault();
                }}
                onPointerDown={(event) => onGripDown(event, account.id)}
                onPointerMove={onGripMove}
                onPointerUp={onGripUp}
                onPointerCancel={onGripCancel}
                onLostPointerCapture={onGripCancel}
              >
                <GripIcon />
              </button>
            ) : null}
            <AccountSummary account={account} />
            {writable ? (
              <div className="acct__actions">
                {confirmDelete === account.id ? (
                  <div className="acct__confirm" role="alert">
                    <p>{ui.deleteConfirm}</p>
                    <p>
                      <button
                        type="button"
                        className="text-btn text-btn--danger"
                        aria-disabled={locked || undefined}
                        onClick={() => deleteAccount(account)}
                      >
                        {ui.confirmDelete}
                      </button>
                      <button type="button" className="text-btn" onClick={() => setConfirmDelete(null)}>
                        {ui.cancel}
                      </button>
                    </p>
                  </div>
                ) : (
                  <>
                    <ActionButton locked={locked} onClick={() => edit(account.id)}>
                      {ui.edit}
                    </ActionButton>
                    <ActionButton locked={locked} onClick={() => void toggle(account)}>
                      {account.enabled ? ui.disable : ui.enable}
                    </ActionButton>
                    <ActionButton locked={locked} onClick={() => void reconnect(account)}>
                      {ui.reconnect}
                    </ActionButton>
                    <ActionButton locked={locked} danger onClick={() => setConfirmDelete(account.id)}>
                      {ui.remove}
                    </ActionButton>
                    <details className="acct__more">
                      <summary aria-label={ui.moreActions(account.label)}>{ui.move}</summary>
                      <ActionButton
                        locked={rowBusy || index === 0}
                        onClick={() => keyboardMove(account.id, "ArrowUp")}
                      >
                        {ui.moveUp}
                      </ActionButton>
                      <ActionButton
                        locked={rowBusy || index === accounts.length - 1}
                        onClick={() => keyboardMove(account.id, "ArrowDown")}
                      >
                        {ui.moveDown}
                      </ActionButton>
                    </details>
                  </>
                )}
              </div>
            ) : null}
          </li>
        );
      })}
      {drag && drag.target !== drag.from ? (
        <li className="acct-drop" aria-hidden="true" style={{ top: `${drag.lines[drag.target] ?? 0}px` }} />
      ) : null}
    </ul>
  );
}

function ActionButton({
  locked,
  danger = false,
  onClick,
  children,
}: {
  locked: boolean;
  danger?: boolean;
  onClick: () => void;
  children: string;
}) {
  return (
    <button
      type="button"
      className={danger ? "text-btn text-btn--danger" : "text-btn"}
      aria-disabled={locked || undefined}
      onClick={() => {
        if (!locked) onClick();
      }}
    >
      {children}
    </button>
  );
}

export function AccountSummary({ account }: { account: AccountConfig }) {
  const { lang, ui } = useI18n();
  const kind = account.credential_kind ? kindLabel(account.credential_kind, lang) : null;
  return (
    <div className="acct__main">
      <p className="acct__label">{account.label}</p>
      <p className="acct__meta">
        <span>{providerName(account.provider, lang)}</span>
        <span className="acct__badge" title={kind ?? undefined}>
          {ui.storageLabels[account.storage]}
        </span>
        {account.provider === "claude_subscription" && account.organization_selected ? (
          <span>{ui.readCredits}</span>
        ) : null}
        <span className={account.enabled ? undefined : "is-warn"}>
          {account.enabled ? ui.badgeEnabled : ui.badgeDisabled}
        </span>
        <span>
          {ui.everyBefore}
          <span className="num">{account.effective_poll_interval_seconds}</span>
          {ui.everyAfter}
        </span>
      </p>
      {account.session_available === false ? <p className="acct__lost is-warn">{ui.lostSessionNote}</p> : null}
    </div>
  );
}

export function EmptyAccounts({ writable, onCreate }: { writable: boolean; onCreate: () => void }) {
  const { ui } = useI18n();
  return writable ? (
    <div className="board-empty">
      <p>
        <button type="button" className="button button--inline" onClick={onCreate}>
          {ui.addAccount}
        </button>
      </p>
      <p>{ui.emptyWithAdd}</p>
    </div>
  ) : (
    <div className="board-empty">
      <p>{ui.emptyNoAccounts}</p>
    </div>
  );
}
