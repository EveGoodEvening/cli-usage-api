// Own the server account list and apply only responses from the current revision.
// Form/confirmation visibility belongs to the panel, pointer mechanics to useAccountDrag.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, READ_ONLY, type UsageClient } from "../api";
import { endsSession } from "../hooks";
import { useI18n } from "../i18n";
import { positionLabel } from "../reorder";
import type { AccountConfig, AccountList, Capabilities, MutationResult, MutationWarning } from "../types";
import { OrderQueue } from "./orderQueue";
import { useAccountDrag } from "./useAccountDrag";

type Done = "doneDisabled" | "doneEnabled" | "doneDeleted" | "doneSaved" | "doneAdded" | "reconnectNote";

/** A panel notice as a descriptor, so its text follows a language switch. */
export type Notice =
  | { kind: "done"; done: Done }
  | { kind: "warning"; warning: MutationWarning; done: Done }
  | { kind: "error"; error: ApiError };

interface RecordsOptions {
  client: UsageClient;
  initial: AccountList | null;
  capabilities: Capabilities;
  onCapabilities: (capabilities: Capabilities) => void;
  onChanged: () => void;
  onLogout: (reason?: ApiError) => void;
  closeForm: () => void;
}

export function useAccountRecords({
  client, initial, capabilities, onCapabilities, onChanged, onLogout, closeForm,
}: RecordsOptions) {
  const { lang, ui } = useI18n();
  const [list, setList] = useState<AccountConfig[] | null>(initial?.accounts ?? null);
  const [caps, setCaps] = useState<Capabilities>(initial?.capabilities ?? capabilities);
  const [loadError, setLoadError] = useState<ApiError | null>(null);
  const [queue] = useState(() => new OrderQueue());
  const [order, setOrder] = useState<string[] | null>(null);
  const [rowBusy, setRowBusy] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [announce, setAnnounce] = useState("");
  const loadSeq = useRef(0);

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
  const locked = order !== null || rowBusy;
  const gestures = useAccountDrag({
    shown, rowBusy, writable, commitOrder,
    onCancelled: () => setAnnounce(ui.orderNotSaved),
  });
  const { cancelDrag } = gestures;

  const adoptCaps = useCallback(
    (next: Capabilities) => {
      setCaps(next);
      onCapabilities(next);
    },
    [onCapabilities],
  );

  const adopt = useCallback(
    (accounts: AccountConfig[], next: Capabilities) => {
      setList(accounts);
      adoptCaps(next);
      if (!queue.rebase(accounts.map((a) => a.id))) cancelDrag();
      setOrder(queue.displayed);
    },
    [adoptCaps, cancelDrag, queue],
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
        closeForm();
      }
      if (failure.code === "not_found") closeForm();
      setNotice({ kind: "error", error: failure });
      if (failure.kind === "conflict" || failure.code === "not_found") void load();
    },
    [adoptCaps, closeForm, load, onLogout],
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

  /** One writer drains the newest pending permutation. A failure abandons the queue. */
  async function send(first: string[]) {
    let next: string[] | null = first;
    try {
      while (next !== null) {
        const result: MutationResult = await client.reorderAccounts(next);
        loadSeq.current += 1;
        setList(result.accounts);
        adoptCaps(result.capabilities);
        next = queue.accepted(result.accounts.map((account) => account.id));
        setOrder(queue.displayed);
      }
      onChanged();
    } catch (caught) {
      queue.reset();
      setOrder(null);
      cancelDrag();
      setAnnounce(ui.orderNotSaved);
      handle(caught instanceof ApiError ? caught : new ApiError("network"));
    }
  }

  function commitOrder(next: string[], movedId: string) {
    const start = queue.stage(next);
    setOrder(next);
    setAnnounce(ui.movedTo(positionLabel(next.indexOf(movedId), next.length, lang)));
    if (start) void send(next);
  }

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
      const result = await client.removeAccount(account.id, account.revision ?? "");
      succeeded(result, "doneDeleted");
    });

  return {
    accounts,
    byId,
    caps,
    list,
    loadError,
    notice,
    announce,
    writable,
    locked,
    rowBusy,
    saving: order !== null,
    gestures,
    load,
    handle,
    succeeded,
    toggle,
    remove,
    reconnect,
  };
}

export type AccountRecords = ReturnType<typeof useAccountRecords>;
