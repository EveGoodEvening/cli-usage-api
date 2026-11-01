import { useCallback, useEffect, useLayoutEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { ApiError, READ_ONLY, apiErrorText, type UsageClient } from "../api";
import { kindLabel, providerName } from "../accountForm";
import { endsSession } from "../hooks";
import { useI18n } from "../i18n";
import { UI, type UiText } from "../i18n/ui";
import { dropIndex, isMoveKey, keyMove, move, positionLabel, reconcilePending, sameOrder } from "../reorder";
import type { AccountConfig, AccountList, Capabilities, Lang, MutationResult, MutationWarning } from "../types";
import { AccountForm } from "./AccountForm";
import { GripIcon } from "./icons";

// zh texts, kept for callers and tests that name them (UI.<lang> has every language).
export const READ_ONLY_BANNER = UI.zh.readOnlyBanner;
export const LOST_SESSION_NOTE = UI.zh.lostSessionNote;
export const DELETE_CONFIRM = UI.zh.deleteConfirm;
export const RECONNECT_NOTE = UI.zh.reconnectNote;
export const OUT_OF_PROCESS_NOTE = UI.zh.outOfProcessNote;

type Done = "doneDisabled" | "doneEnabled" | "doneDeleted" | "doneSaved" | "doneAdded" | "reconnectNote";

/** A panel notice as a descriptor, so its text follows a language switch. */
type Notice =
  | { kind: "done"; done: Done }
  | { kind: "warning"; warning: MutationWarning; done: Done }
  | { kind: "error"; error: ApiError };

function noticeText(notice: Notice, ui: UiText, lang: Lang): string {
  if (notice.kind === "error") return apiErrorText(notice.error, lang);
  if (notice.kind === "warning") return ui.warnings[notice.warning] ?? ui[notice.done];
  return ui[notice.done];
}

function noticeTone(notice: Notice): "info" | "warn" | "error" {
  return notice.kind === "done" ? "info" : notice.kind === "warning" ? "warn" : "error";
}

/** Edge autoscroll zone and step while dragging. */
const EDGE = 48;
const EDGE_STEP = 12;

type FormState = { mode: "create" } | { mode: "edit"; id: string } | null;

interface Drag {
  id: string;
  from: number;
  pointerId: number;
  startY: number;
  scrollY0: number;
  /** Midpoints of the other rows, in client coordinates at drag start. */
  midpoints: number[];
  /** Insertion-line offsets within the list, one per possible target index. */
  lines: number[];
  lastY: number;
  target: number;
}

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
  initial?: AccountList | null;
  initialForm?: FormState;
}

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
  const [list, setList] = useState<AccountConfig[] | null>(initial?.accounts ?? null);
  const [caps, setCaps] = useState<Capabilities>(initial?.capabilities ?? capabilities);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  /** Local optimistic order while a reorder is dragged, in flight or pending. */
  const [order, setOrder] = useState<string[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [rowBusy, setRowBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [announce, setAnnounce] = useState("");
  const [form, setForm] = useState<FormState>(initialForm ?? (startCreate ? { mode: "create" } : null));
  const [formDirty, setFormDirty] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [focusId, setFocusId] = useState<string | null>(null);

  const listRef = useRef<HTMLUListElement>(null);
  const rows = useRef(new Map<string, HTMLLIElement>());
  const grips = useRef(new Map<string, HTMLButtonElement>());
  const dragRef = useRef<Drag | null>(null);
  const orderRef = useRef<string[] | null>(null);
  const inflight = useRef(false);
  const pending = useRef<string[] | null>(null);
  const loadSeq = useRef(0);
  const frame = useRef<number | null>(null);
  const formEscape = useRef<(() => boolean) | null>(null);

  orderRef.current = order;
  dragRef.current = drag;

  const writable = caps.writable;
  const serverIds = (list ?? []).map((a) => a.id);
  const byId = new Map((list ?? []).map((a) => [a.id, a]));
  const ids = order ?? serverIds;
  const accounts = ids.flatMap((id) => {
    const account = byId.get(id);
    return account ? [account] : [];
  });
  /** The ids actually rendered, which drag and keyboard moves permute. */
  const shown = accounts.map((a) => a.id);
  const reorderBusy = saving || order !== null;
  const locked = reorderBusy || rowBusy;

  const adoptCaps = useCallback(
    (next: Capabilities) => {
      setCaps(next);
      onCapabilities(next);
    },
    [onCapabilities],
  );

  const cancelDrag = useCallback(() => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    dragRef.current = null;
    setDrag(null);
  }, []);

  /** Adopt a server list; a local order survives only as a reconciled permutation. */
  const adopt = useCallback(
    (accounts: AccountConfig[], next: Capabilities) => {
      setList(accounts);
      adoptCaps(next);
      const local = orderRef.current;
      if (local === null) return;
      const reconciled = reconcilePending(local, accounts.map((a) => a.id));
      if (reconciled === null) {
        pending.current = null;
        if (dragRef.current) cancelDrag();
        if (!inflight.current) setOrder(null);
      } else {
        if (pending.current) pending.current = reconcilePending(pending.current, accounts.map((a) => a.id));
        setOrder(reconciled);
      }
    },
    [adoptCaps, cancelDrag],
  );

  const load = useCallback(async () => {
    const seq = ++loadSeq.current;
    try {
      const result = await client.accounts();
      if (seq !== loadSeq.current) return;
      setLoadError(null);
      adopt(result.accounts, result.capabilities);
    } catch (caught) {
      if (seq !== loadSeq.current) return;
      const failure = caught instanceof ApiError ? caught : new ApiError("network");
      if (endsSession(failure)) onLogout(failure);
      else setLoadError(failure);
    }
  }, [client, adopt, onLogout]);

  useEffect(() => {
    void load();
  }, [load]);

  /** Shared failure handling for every panel request. */
  const handle = useCallback(
    (failure: ApiError) => {
      if (endsSession(failure)) {
        onLogout(failure);
        return;
      }
      if (failure.code === "read_only") {
        adoptCaps({ ...READ_ONLY });
        setForm(null);
      }
      if (failure.code === "not_found") setForm(null);
      setNotice({ kind: "error", error: failure });
      if (failure.kind === "conflict" || failure.code === "not_found") void load();
    },
    [adoptCaps, load, onLogout],
  );

  const succeeded = useCallback(
    (result: MutationResult, done: Done) => {
      // A load started before this mutation's response returns an older list: drop it.
      loadSeq.current += 1;
      adopt(result.accounts, result.capabilities);
      setNotice(result.warning ? { kind: "warning", warning: result.warning, done } : { kind: "done", done });
      onChanged();
    },
    [adopt, onChanged],
  );

  // ------------------------------------------------------------ reorder queue

  const send = useCallback(
    async (next: string[]) => {
      inflight.current = true;
      setSaving(true);
      try {
        const result = await client.reorderAccounts(next);
        loadSeq.current += 1;
        const queued = pending.current;
        pending.current = null;
        const serverNow = result.accounts.map((a) => a.id);
        setList(result.accounts);
        adoptCaps(result.capabilities);
        const follow = reconcilePending(queued, serverNow);
        if (follow !== null && !sameOrder(follow, serverNow)) {
          // Keep the local order and send the newer one; adopt only when the queue is empty.
          setOrder(follow);
          void send(follow);
          return;
        }
        inflight.current = false;
        setSaving(false);
        setOrder(null);
        onChanged();
      } catch (caught) {
        pending.current = null;
        inflight.current = false;
        setSaving(false);
        setOrder(null);
        cancelDrag();
        setAnnounce(ui.orderNotSaved);
        handle(caught instanceof ApiError ? caught : new ApiError("network"));
      }
    },
    [client, adoptCaps, cancelDrag, handle, onChanged, ui],
  );

  const commitOrder = useCallback(
    (next: string[], movedId: string) => {
      setOrder(next);
      orderRef.current = next;
      const index = next.indexOf(movedId);
      setAnnounce(ui.movedTo(positionLabel(index, next.length, lang)));
      if (inflight.current) pending.current = next;
      else void send(next);
    },
    [send, ui, lang],
  );

  // Keyboard moves keep focus on the moved row's grip.
  useLayoutEffect(() => {
    if (focusId === null) return;
    grips.current.get(focusId)?.focus();
    setFocusId(null);
  }, [focusId]);

  const keyboardMove = (id: string, key: string) => {
    if (!isMoveKey(key) || rowBusy || dragRef.current) return false;
    const next = keyMove(shown, id, key);
    if (next) {
      commitOrder(next, id);
      setFocusId(id);
    }
    return true;
  };

  // ------------------------------------------------------------- pointer drag

  const dragAt = (current: Drag, clientY: number) => {
    const y = clientY + (window.scrollY - current.scrollY0);
    const target = dropIndex(current.midpoints, y);
    const next = { ...current, lastY: clientY, target };
    dragRef.current = next;
    setDrag(next);
  };

  const edgeScroll = () => {
    frame.current = null;
    const current = dragRef.current;
    if (!current) return;
    const step =
      current.lastY < EDGE ? -EDGE_STEP : current.lastY > window.innerHeight - EDGE ? EDGE_STEP : 0;
    if (step === 0) return;
    window.scrollBy(0, step);
    dragAt(current, current.lastY);
    frame.current = requestAnimationFrame(edgeScroll);
  };

  const onGripDown = (event: ReactPointerEvent<HTMLButtonElement>, id: string) => {
    if (!event.isPrimary || event.button !== 0 || rowBusy || !writable) return;
    const listEl = listRef.current;
    if (!listEl) return;
    event.preventDefault();
    event.currentTarget.focus();
    event.currentTarget.setPointerCapture(event.pointerId);
    const listTop = listEl.getBoundingClientRect().top;
    const rects = shown.map((rowId) => rows.current.get(rowId)?.getBoundingClientRect() ?? null);
    const from = shown.indexOf(id);
    const others = rects.filter((_, i) => i !== from);
    const midpoints = others.map((r) => (r ? r.top + r.height / 2 : 0));
    const lines = [
      (others[0]?.top ?? 0) - listTop,
      ...others.map((r) => (r ? r.bottom - listTop : 0)),
    ];
    const next: Drag = {
      id,
      from,
      pointerId: event.pointerId,
      startY: event.clientY,
      scrollY0: window.scrollY,
      midpoints,
      lines,
      lastY: event.clientY,
      target: from,
    };
    dragRef.current = next;
    setDrag(next);
  };

  const onGripMove = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const current = dragRef.current;
    if (!current || current.pointerId !== event.pointerId) return;
    dragAt(current, event.clientY);
    const nearEdge = event.clientY < EDGE || event.clientY > window.innerHeight - EDGE;
    if (nearEdge && frame.current === null) frame.current = requestAnimationFrame(edgeScroll);
  };

  const onGripUp = (event: ReactPointerEvent<HTMLButtonElement>) => {
    const current = dragRef.current;
    if (!current || current.pointerId !== event.pointerId) return;
    cancelDrag();
    if (current.target !== current.from) commitOrder(move(shown, current.from, current.target), current.id);
  };

  const onGripCancel = () => {
    if (!dragRef.current) return;
    cancelDrag();
    setAnnounce(ui.orderNotSaved);
  };

  // ------------------------------------------------------------- row actions

  const run = async (work: () => Promise<void>) => {
    if (locked) return;
    setRowBusy(true);
    try {
      await work();
    } catch (caught) {
      handle(caught instanceof ApiError ? caught : new ApiError("network"));
    } finally {
      setRowBusy(false);
    }
  };

  const toggle = (account: AccountConfig) =>
    run(async () => {
      const result = await client.updateAccount(account.id, account.revision ?? "", { enabled: !account.enabled });
      succeeded(result, account.enabled ? "doneDisabled" : "doneEnabled");
    });

  const reconnect = (account: AccountConfig) =>
    run(async () => {
      await client.reconnectAccount(account.id);
      setNotice({ kind: "done", done: "reconnectNote" });
    });

  const remove = (account: AccountConfig) =>
    run(async () => {
      setConfirmDelete(null);
      const result = await client.removeAccount(account.id, account.revision ?? "");
      succeeded(result, "doneDeleted");
    });

  // ---------------------------------------------------- Escape, innermost first

  const escapeState = useRef({ menuOpen, confirmDelete, form, formDirty, onClose, onGripCancel });
  escapeState.current = { menuOpen, confirmDelete, form, formDirty, onClose, onGripCancel };
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== "Escape" || event.defaultPrevented) return;
      const s = escapeState.current;
      if (s.menuOpen) return;
      event.stopPropagation();
      if (dragRef.current) s.onGripCancel();
      else if (s.confirmDelete !== null) setConfirmDelete(null);
      else if (s.form !== null) {
        // The form's inline confirmation, or a save in flight, takes the key first.
        if (formEscape.current?.()) return;
        // A form (dirty or not) is closed; the view itself stays.
        setForm(null);
        setFormDirty(false);
      } else s.onClose();
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  useEffect(
    () => () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    },
    [],
  );

  // ------------------------------------------------------------------ render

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
          setForm(null);
          setFormDirty(false);
          succeeded(result, editing ? "doneSaved" : "doneAdded");
        }}
        onCancel={() => {
          setForm(null);
          setFormDirty(false);
        }}
        onError={handle}
        onUncertain={() => {
          void load();
          onChanged();
        }}
        escapeRef={formEscape}
        onDirty={setFormDirty}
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
              style={dragging && drag ? { transform: `translateY(${dragOffset(drag)}px)` } : undefined}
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
                          onClick={() => void remove(account)}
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
                      <ActionButton locked={locked} onClick={() => setForm({ mode: "edit", id: account.id })}>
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
      {saving || (order !== null && !drag) ? (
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

/** The dragged row follows the pointer, including any scroll since the drag began. */
function dragOffset(drag: Drag): number {
  return drag.lastY + (window.scrollY - drag.scrollY0) - drag.startY;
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
