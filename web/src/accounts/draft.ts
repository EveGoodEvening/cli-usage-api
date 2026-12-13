// Editable state, validation and conflict recovery. No I/O.
import type { AccountConfig, CredentialKind, ProviderId } from "../types";
import { accountLimits } from "../generated/contract";
import { UI, type DraftErrorKey } from "../i18n/ui";
import {
  MAX_INTERVAL,
  MAX_LABEL,
  MIN_INTERVAL,
  OPENAI_ORGANIZATION_PATTERN,
  creditsApply,
  defaultInterval,
  defaultKind,
  isFileKind,
  needsPrepare,
  needsSecret,
  referenceBasename,
} from "./policy";

/**
 * Form state. `source` is "keep" (edit only: no source key is sent), "none"
 * (create: no credential; edit: detach) or "set" (a new or re-read source of `kind`).
 * `reference` "current" re-reads the saved Grok login file without naming it.
 */
export interface Draft {
  editing: boolean;
  provider: ProviderId;
  label: string;
  interval: string;
  enabled: boolean;
  source: "keep" | "none" | "set";
  kind: CredentialKind;
  reference: "default" | "custom" | "current";
  path: string;
  /** Manual bearer, API key or OpenAI session. Console keys are cleared on prepare. */
  secret: string;
  persist: boolean | null;
  prepareId: string | null;
  choiceId: string | null;
  /** Whether the prepare record holds a newly entered Console key. */
  preparedSecret: boolean;
  /**
   * Claude subscription prepaid credits: "none" skips the extra read, "keep" keeps
   * the saved organization (same login only), "select" sends the explicit choice
   * (`prepareId`/`choiceId`) from a discovery of this login.
   */
  credits: "none" | "keep" | "select";
  /** OpenAI Platform organization ID; on edit, empty keeps the saved (hidden) one. */
  organizationId: string;
}

export function newDraft(provider: ProviderId, secureStore: boolean): Draft {
  return {
    editing: false,
    provider,
    label: "",
    interval: String(defaultInterval(provider)),
    enabled: true,
    source: "set",
    kind: defaultKind(provider),
    reference: "default",
    path: "",
    secret: "",
    persist: secureStore,
    prepareId: null,
    choiceId: null,
    preparedSecret: false,
    credits: "none",
    organizationId: "",
  };
}

export function editDraft(account: AccountConfig, secureStore: boolean): Draft {
  return {
    ...newDraft(account.provider, secureStore),
    editing: true,
    label: account.label,
    interval: String(account.poll_interval_seconds),
    enabled: account.enabled,
    source: "keep",
    kind: account.credential_kind ?? defaultKind(account.provider),
    credits: account.provider === "claude_subscription" && account.organization_selected ? "keep" : "none",
  };
}

/** The credential kind the saved account will have: the kept one, or the chosen one. */
export function effectiveKind(draft: Draft, original: AccountConfig | null): CredentialKind | null {
  if (draft.source === "none") return null;
  if (draft.source === "keep") return original?.credential_kind ?? null;
  return draft.kind;
}

/** Whether the prepaid-credits section applies to this draft. */
export function creditsSection(draft: Draft, original: AccountConfig | null): boolean {
  return creditsApply(draft.provider, effectiveKind(draft, original));
}

/**
 * "Keep the saved organization" is offered only while the login plausibly stays the
 * same; the server re-checks (a different custom path answers organization_reselect_required).
 */
export function canKeepCredits(draft: Draft, original: AccountConfig | null): boolean {
  if (!original || original.provider !== "claude_subscription" || !original.organization_selected) return false;
  if (draft.source === "keep") return true;
  if (draft.source !== "set" || draft.kind !== original.credential_kind) return false;
  if (needsSecret(draft.kind)) return draft.secret === "";
  return draft.reference === "custom" ? original.reference === "custom" : original.reference === "default";
}

/** Whether a Claude credits discovery runs on the saved login (no secret or path sent). */
export function creditsUsesSaved(draft: Draft, original: AccountConfig | null): boolean {
  if (!original || original.credential_kind === null) return false;
  if (draft.source === "keep") return true;
  return needsSecret(draft.kind) && draft.kind === original.credential_kind && draft.secret === "";
}

/** A prepared choice is valid only for the exact login that produced it. */
export function withoutPreparation(draft: Draft): Draft {
  return { ...draft, prepareId: null, choiceId: null, preparedSecret: false };
}

/** A different provider or kind resets everything that belonged to the old one. */
export function withKind(draft: Draft, kind: CredentialKind, original: AccountConfig | null): Draft {
  const next = withoutPreparation({
    ...draft,
    kind,
    reference: canKeepReference(kind, original) ? "current" : "default",
    path: "",
    secret: "",
  });
  // A discovery choice belongs to the old login; "keep" survives only an unchanged one.
  const keep = draft.credits === "keep" && canKeepCredits({ ...next, source: "set" }, original);
  return { ...next, credits: keep ? "keep" : "none" };
}

/** Switching back to a saved login must also restore its organization choice. */
export function withSource(
  draft: Draft,
  source: CredentialKind | "keep" | "none",
  original: AccountConfig | null,
): Draft {
  if (source !== "keep" && source !== "none") {
    return { ...withKind(draft, source, original), source: "set" };
  }
  const saved = source === "keep" && original?.provider === "claude_subscription" && original.organization_selected;
  return withoutPreparation({
    ...draft,
    source,
    kind: original?.credential_kind ?? defaultKind(draft.provider),
    path: "",
    reference: "default",
    secret: "",
    credits: saved ? "keep" : "none",
  });
}

/** Grok can re-read its saved login file without the page ever learning the path. */
export function canKeepReference(kind: CredentialKind, original: AccountConfig | null): boolean {
  return kind === "grok_auth_file" && original?.credential_kind === "grok_auth_file";
}

/** A concurrent detach can remove the saved file while the editor is open. */
export function fileReference(draft: Draft, original: AccountConfig | null): Draft["reference"] {
  if (draft.reference === "current" && !canKeepReference(draft.kind, original)) return "default";
  return draft.reference;
}

/** Console can rediscover organizations with its saved key (edit only). */
export function canReuseSecret(kind: CredentialKind, original: AccountConfig | null): boolean {
  return kind === "console_session" && original?.credential_kind === "console_session";
}

export function validReference(kind: CredentialKind, path: string): boolean {
  if (!path.startsWith("/") || path.length > accountLimits.reference) return false;
  for (const char of path) {
    const code = char.charCodeAt(0);
    if (code < 32 || code === 127) return false;
  }
  if (path.includes("//") || path.includes("/../") || path.includes("/./")) return false;
  return path.endsWith(`/${referenceBasename(kind)}`);
}

export type DraftField =
  | "label"
  | "interval"
  | "reference"
  | "choice"
  | "secret"
  | "persist"
  | "organization"
  | "credits";
/** Error keys, rendered at display time (UI.<lang>.draftErrors), so they follow a language switch. */
export type DraftErrors = Partial<Record<DraftField, DraftErrorKey>>;

function secretRequired(draft: Draft, original: AccountConfig | null): boolean {
  return needsSecret(draft.kind) && original?.credential_kind !== draft.kind;
}

export function validateDraft(draft: Draft, original: AccountConfig | null = null): DraftErrors {
  const errors: DraftErrors = {};
  const label = draft.label.trim();
  if (!label) errors.label = "label_empty";
  else if ([...label].length > MAX_LABEL) errors.label = "label_long";
  const interval = draft.interval.trim();
  const seconds = Number(interval);
  if (!/^\d+$/.test(interval) || seconds < MIN_INTERVAL || seconds > MAX_INTERVAL) {
    errors.interval = "interval";
  }
  if (draft.provider === "openai_platform") {
    const organization = draft.organizationId.trim();
    if (organization === "" ? !draft.editing : !OPENAI_ORGANIZATION_PATTERN.test(organization)) {
      errors.organization = "organization";
    }
  }
  if (creditsSection(draft, original)) {
    if (draft.credits === "select" && (draft.prepareId === null || draft.choiceId === null)) {
      errors.credits = "credits_choose";
    } else if (draft.credits === "keep" && !canKeepCredits(draft, original)) {
      errors.credits = "credits_changed";
    }
  }
  if (draft.source !== "set") return errors;
  if (isFileKind(draft.kind) && !needsPrepare(draft.kind) && draft.reference === "custom") {
    if (!validReference(draft.kind, draft.path.trim())) {
      errors.reference = draft.kind === "claude_code_file" ? "reference_credentials" : "reference_auth";
    }
  }
  if (needsPrepare(draft.kind) && (draft.prepareId === null || draft.choiceId === null)) {
    errors.choice = "choice";
  }
  if (needsSecret(draft.kind)) {
    if (draft.secret === "" && secretRequired(draft, original)) errors.secret = "secret";
    else if (draft.kind === "openai_platform_session" && /^\s*sk-/i.test(draft.secret)) {
      errors.secret = "secret_api_key";
    }
  }
  if (secretStored(draft) && draft.persist === null) errors.persist = "persist";
  return errors;
}

/** Whether saving will store a new secret (and so needs a storage choice). */
export function secretStored(draft: Draft): boolean {
  if (draft.source !== "set") return false;
  if (needsSecret(draft.kind)) return draft.secret !== "";
  return draft.kind === "console_session" && draft.preparedSecret;
}

/** The prepare-reference validation, before 读取登录范围 is allowed. */
export function prepareReferenceError(draft: Draft): DraftErrorKey | null {
  if (draft.kind !== "grok_auth_file" || draft.reference !== "custom") return null;
  return validReference(draft.kind, draft.path.trim()) ? null : "reference_auth";
}

/** An edit that replaces or removes an existing credential reference needs confirmation. */
export function sourceChanged(draft: Draft, original: AccountConfig | null): boolean {
  return original !== null && original.credential_kind !== null && draft.source !== "keep";
}

/**
 * Rebase an open edit onto a reloaded account (after a revision conflict).
 * `before` and `after` are `editDraft` of the old and the reloaded account: a field
 * the user left untouched follows the server, so a retry cannot silently revert
 * another client's change. Prepare results are bound to the old revision and dropped.
 */
export function rebaseDraft(draft: Draft, before: Draft, after: Draft): Draft {
  const merge = <K extends keyof Draft>(key: K): Draft[K] => draft[key] === before[key] ? after[key] : draft[key];
  // Selecting a source is one edit, even when its kind matches the old account.
  // Changing the kind alone could reinterpret a typed secret or lose a custom path.
  const kind = draft.source === "set" ? draft.kind : after.kind;
  const credits = draft.credits === "select" ? after.credits : merge("credits");
  return withoutPreparation({
    ...draft,
    label: merge("label"),
    interval: merge("interval"),
    enabled: merge("enabled"),
    kind,
    reference: draft.reference === "current" && kind !== after.kind ? "default" : draft.reference,
    credits: kind === after.kind ? credits : "none",
  });
}

/** Escape inside an open form, innermost first: a save in flight, then the inline confirm. */
export type FormEscape = "ignore" | "dismiss_confirm" | "close";

export function formEscape(state: { busy: boolean; confirming: boolean }): FormEscape {
  // A save may already be committed on the server: closing would hide its result.
  if (state.busy) return "ignore";
  if (state.confirming) return "dismiss_confirm";
  return "close";
}

/** A failed save whose request may still have been committed by the server. */
export function saveUncertain(kind: string): boolean {
  return kind === "timeout" || kind === "network" || kind === "invalid_response";
}

/** zh text (UI.<lang>.saveUncertain has every language). */
export const SAVE_UNCERTAIN_NOTE = UI.zh.saveUncertain;
