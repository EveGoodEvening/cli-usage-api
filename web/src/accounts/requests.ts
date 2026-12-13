// Build minimal requests. A missing source keeps the credential, null detaches it.
// A saved Console key is represented only by a bound prepare result and choice.
import type {
  AccountConfig,
  CreateAccountBody,
  CredentialKind,
  PrepareBody,
  SourceBody,
  UpdateAccountBody,
} from "../types";
import { creditsApply, isFileKind, needsPrepare } from "./policy";
import { creditsSection, creditsUsesSaved, effectiveKind, fileReference, type Draft } from "./draft";

function creditsChanged(draft: Draft, original: AccountConfig): boolean {
  const saved = original.provider === "claude_subscription" && original.organization_selected;
  if (draft.credits === "select") return true;
  return saved ? draft.credits === "none" : false;
}

/** The prepaid-credits part of a Claude subscription source; nothing when none was or will be set. */
function creditsFields(draft: Draft, original: AccountConfig | null): Partial<SourceBody> {
  if (draft.credits === "select") return { prepare_id: draft.prepareId ?? "", choice_id: draft.choiceId ?? "" };
  if (draft.credits === "keep") return { organization: "keep" };
  const saved = original?.provider === "claude_subscription" && original.organization_selected;
  return saved ? { organization: "none" } : {};
}

/** The source to send: undefined means "keep" (no key), null means none/detach. */
export function sourceBody(draft: Draft, original: AccountConfig | null = null): SourceBody | null | undefined {
  if (draft.source === "keep") {
    // A kept login whose prepaid-credits organization changes is resubmitted
    // without its secret or path: the server keeps the saved reference.
    const kind = original?.credential_kind ?? null;
    if (!original || !creditsApply(original.provider, kind) || !creditsChanged(draft, original)) return undefined;
    return { credential_kind: kind as CredentialKind, ...creditsFields(draft, original) };
  }
  if (draft.source === "none") return null;
  const kind = draft.kind;
  const credits = creditsApply(draft.provider, kind) ? creditsFields(draft, original) : {};
  if (needsPrepare(kind)) {
    const body: SourceBody = {
      credential_kind: kind,
      prepare_id: draft.prepareId ?? "",
      choice_id: draft.choiceId ?? "",
    };
    if (kind === "console_session" && draft.preparedSecret) body.persist = draft.persist ?? false;
    return body;
  }
  if (isFileKind(kind)) {
    return {
      credential_kind: kind,
      reference: draft.reference === "custom" ? draft.path.trim() : "default",
      ...credits,
    };
  }
  if (draft.secret === "") return { credential_kind: kind, ...credits };
  return { credential_kind: kind, secret: draft.secret, persist: draft.persist ?? false, ...credits };
}

export function createBody(draft: Draft): CreateAccountBody {
  const body: CreateAccountBody = {
    provider: draft.provider,
    label: draft.label.trim(),
    poll_interval_seconds: Number(draft.interval.trim()),
    enabled: draft.enabled,
    source: sourceBody(draft) ?? null,
  };
  if (draft.provider === "openai_platform") body.organization_id = draft.organizationId.trim();
  return body;
}

/** Only the fields that differ; `{}` is a valid, revision-checked no-op. */
export function updateBody(draft: Draft, original: AccountConfig): UpdateAccountBody {
  const body: UpdateAccountBody = {};
  const label = draft.label.trim();
  if (label !== original.label) body.label = label;
  const seconds = Number(draft.interval.trim());
  if (seconds !== original.poll_interval_seconds) body.poll_interval_seconds = seconds;
  if (draft.enabled !== original.enabled) body.enabled = draft.enabled;
  const source = sourceBody(draft, original);
  if (source !== undefined) body.source = source;
  const organization = draft.organizationId.trim();
  if (original.provider === "openai_platform" && organization !== "") body.organization_id = organization;
  return body;
}

export function prepareBody(draft: Draft, original: AccountConfig | null, secret: string): PrepareBody | null {
  if (creditsSection(draft, original)) return creditsPrepareBody(draft, original);
  if (!needsPrepare(draft.kind)) return null;
  const body: PrepareBody = {
    account_id: original?.id ?? null,
    revision: original?.revision ?? null,
    provider: draft.provider,
    credential_kind: draft.kind,
  };
  if (draft.kind === "grok_auth_file") {
    const reference = fileReference(draft, original);
    if (reference === "custom") body.reference = draft.path.trim();
    else if (reference === "default") body.reference = "default";
  } else if (secret !== "") {
    body.secret = secret;
  }
  return body;
}

/**
 * The Claude profile read for the prepaid-credits organization. It names the login
 * the save will use: the saved one (no path or secret), a file reference, or the
 * typed bearer, which the save must then resend unchanged.
 */
function creditsPrepareBody(draft: Draft, original: AccountConfig | null): PrepareBody {
  const kind = effectiveKind(draft, original) as "claude_code_file" | "manual_bearer";
  const body: PrepareBody = {
    account_id: original?.id ?? null,
    revision: original?.revision ?? null,
    provider: draft.provider,
    credential_kind: kind,
  };
  if (creditsUsesSaved(draft, original)) return body;
  if (kind === "claude_code_file") body.reference = draft.reference === "custom" ? draft.path.trim() : "default";
  else body.secret = draft.secret;
  return body;
}
