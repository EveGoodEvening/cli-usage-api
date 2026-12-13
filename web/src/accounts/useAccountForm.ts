// Own the staged draft, discovery lifecycle, save confirmation and conflict recovery.
// JSX only submits actions. It never has to remember which changes invalidate choices.
import { useEffect, useRef, useState, type MutableRefObject } from "react";
import { ApiError, apiErrorText, type UsageClient } from "../api";
import type { AccountConfig, Capabilities, CredentialKind, Lang, MutationResult, PrepareResult, ProviderId } from "../types";
import type { UiText } from "../i18n/ui";
import { defaultInterval, needsSecret } from "./policy";
import {
  creditsSection,
  editDraft,
  formEscape,
  newDraft,
  prepareReferenceError,
  rebaseDraft,
  saveUncertain,
  sourceChanged,
  validateDraft,
  withoutPreparation,
  withSource,
  type Draft,
  type DraftErrors,
} from "./draft";
import { createBody, prepareBody, updateBody } from "./requests";

/** A failed request, rendered at display time so it follows a language switch. */
interface FormError {
  error: ApiError;
  /** The save may still have been committed: the list was reloaded. */
  uncertain: boolean;
  /** No prepare record holds a manual secret, so it must be typed again. */
  reenter: boolean;
}

export function formErrorText(failure: FormError, ui: UiText, lang: Lang): string {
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

export function useAccountForm({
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
  const saveController = useRef<AbortController | null>(null);
  const prepareController = useRef<AbortController | null>(null);
  const base = useRef(original);

  useEffect(() => onDirty(dirty), [dirty, onDirty]);
  // Abort any request in flight when the form goes away; React drops the secrets with the state.
  useEffect(
    () => () => {
      saveController.current?.abort();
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

  const update = (patch: Partial<Pick<Draft, "organizationId" | "credits" | "choiceId" | "persist" | "label" | "interval" | "enabled">>) => {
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
    setDraft(withoutPreparation);
  };
  const updateLogin = (patch: Partial<Pick<Draft, "path" | "reference" | "secret">>) => {
    resetPrepare();
    setDraft((d) => ({ ...d, ...patch }));
    setDirty(true);
    setConfirming(false);
  };
  const changeConsoleKey = (key: string) => {
    resetPrepare();
    setConsoleKey(key);
    setDirty(true);
    setConfirming(false);
  };
  const chooseSource = (source: CredentialKind | "keep" | "none") => {
    abortPrepare();
    setDraft((d) => withSource(d, source, original));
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
    if (saveController.current || prepareController.current) return;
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
    setDraft(withoutPreparation);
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

  async function submit() {
    if (saveController.current || prepareController.current) return;
    const found = validateDraft(draft, original);
    setErrors(found);
    if (Object.keys(found).length) return;
    if (original && sourceChanged(draft, original) && !confirming) {
      setConfirming(true);
      return;
    }
    setConfirming(false);
    const secretKind = draft.source === "set" && needsSecret(draft.kind);
    // Secrets are cleared on submit; a failed manual save asks for the value again.
    setDraft((d) => ({ ...d, secret: "" }));
    setError(null);
    setBusy(true);
    const current = new AbortController();
    saveController.current = current;
    try {
      const result = original
        ? await client.updateAccount(original.id, original.revision ?? "", updateBody(draft, original), current.signal)
        : await client.createAccount(createBody(draft), current.signal);
      if (current.signal.aborted) return;
      setDirty(false);
      onSaved(result);
    } catch (caught) {
      if (!current.signal.aborted) fail(caught, secretKind, true);
    } finally {
      if (saveController.current === current) saveController.current = null;
      setBusy(false);
    }
  }

  const cancel = () => {
    // A save in flight may already be committed; closing would hide its result.
    if (busy) return;
    prepareController.current?.abort();
    saveController.current?.abort();
    setDraft((d) => ({ ...d, secret: "" }));
    setConsoleKey("");
    setDirty(false);
    onCancel();
  };

  return {
    original,
    secureStore,
    draft,
    consoleKey,
    prepared,
    errors,
    error,
    busy,
    preparing,
    confirming,
    dismissConfirmation: () => setConfirming(false),
    update,
    updateLogin,
    changeConsoleKey,
    chooseSource,
    chooseProvider,
    runPrepare,
    submit,
    cancel,
  };
}

export type AccountEditor = ReturnType<typeof useAccountForm>;
