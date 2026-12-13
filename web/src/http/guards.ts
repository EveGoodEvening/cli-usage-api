// Endpoint response guards. Message normalization is intentionally lenient.
import type {
  AccountConfig,
  AccountList,
  AccountView,
  Capabilities,
  Dashboard,
  MutationResult,
  PrepareResult,
  SessionInfo,
} from "../types";
import { normalizeSnapshotText } from "../i18n/normalize";

export function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function isAccountView(value: unknown): value is AccountView {
  if (!isObject(value) || !isObject(value.account)) return false;
  const account = value.account;
  if (typeof account.id !== "string" || typeof account.provider !== "string") return false;
  if (typeof account.label !== "string" || typeof account.enabled !== "boolean") return false;
  const snapshot = value.snapshot;
  if (snapshot !== null) {
    if (!isObject(snapshot)) return false;
    if (!Array.isArray(snapshot.metrics) || !Array.isArray(snapshot.grants)) return false;
    if (typeof snapshot.fetch_state !== "string" || typeof snapshot.attempted_at !== "string") return false;
    if (!snapshot.metrics.every((m) => isObject(m) && typeof m.id === "string" && typeof m.state === "string")) {
      return false;
    }
    // Message text is normalized in place: unusable parts are dropped, never the dashboard.
    normalizeSnapshotText(snapshot);
  }
  return value.freshness === null || isObject(value.freshness);
}

export function isDashboard(value: unknown): value is Dashboard {
  return (
    isObject(value) &&
    (value.mode === "live" || value.mode === "demo") &&
    (value.schema_version === undefined || Number.isSafeInteger(value.schema_version)) &&
    typeof value.server_time === "string" &&
    Array.isArray(value.accounts) &&
    value.accounts.every(isAccountView)
  );
}

export const READ_ONLY: Capabilities = Object.freeze({ writable: false, secure_store_available: false });

export function isCapabilities(value: unknown): value is Capabilities {
  return (
    isObject(value) && typeof value.writable === "boolean" && typeof value.secure_store_available === "boolean"
  );
}

/**
 * Session guard. It also normalizes `capabilities`: an older server that sends
 * none, or a malformed value, is treated as read-only (fail closed).
 */
export function isSession(value: unknown): value is SessionInfo {
  if (
    !(
      isObject(value) &&
      (value.mode === "live" || value.mode === "demo") &&
      typeof value.version === "string" &&
      typeof value.server_time === "string" &&
      (value.auth === "token" || value.auth === "none")
    )
  ) {
    return false;
  }
  if (!isCapabilities(value.capabilities)) value.capabilities = { ...READ_ONLY };
  return true;
}

const STORAGE_CLASSES = new Set(["external_file", "session", "keyring", "none"]);

export function isAccountConfig(value: unknown): value is AccountConfig {
  return (
    isObject(value) &&
    typeof value.id === "string" &&
    typeof value.provider === "string" &&
    typeof value.label === "string" &&
    typeof value.enabled === "boolean" &&
    typeof value.poll_interval_seconds === "number" &&
    typeof value.effective_poll_interval_seconds === "number" &&
    (value.credential_kind === null || typeof value.credential_kind === "string") &&
    typeof value.storage === "string" &&
    STORAGE_CLASSES.has(value.storage) &&
    (value.reference === null || value.reference === "default" || value.reference === "custom") &&
    (value.session_available === null || typeof value.session_available === "boolean") &&
    typeof value.scope_selected === "boolean" &&
    typeof value.organization_selected === "boolean" &&
    (value.revision === null || typeof value.revision === "string")
  );
}

export function isAccountList(value: unknown): value is AccountList {
  return (
    isObject(value) &&
    Array.isArray(value.accounts) &&
    value.accounts.every(isAccountConfig) &&
    isCapabilities(value.capabilities)
  );
}

const WARNINGS = new Set([null, "committed_uncertain", "cleanup_failed", "host_refresh_failed", "credential_expired"]);

export function isMutationResult(value: unknown): value is MutationResult {
  return (
    isObject(value) &&
    (value.account === null || isAccountConfig(value.account)) &&
    Array.isArray(value.accounts) &&
    value.accounts.every(isAccountConfig) &&
    isCapabilities(value.capabilities) &&
    WARNINGS.has(value.warning as string | null)
  );
}

export function isPrepareResult(value: unknown): value is PrepareResult {
  return (
    isObject(value) &&
    typeof value.prepare_id === "string" &&
    typeof value.expires_in === "number" &&
    (value.kind === "grok_scope" ||
      value.kind === "console_organization" ||
      value.kind === "claude_organization") &&
    Array.isArray(value.choices) &&
    value.choices.every(
      (c) =>
        isObject(c) &&
        typeof c.id === "string" &&
        (c.label === null || typeof c.label === "string") &&
        typeof c.legacy === "boolean" &&
        typeof c.current === "boolean",
    )
  );
}

export function isQueued(value: unknown): value is { status: "queued" } {
  return isObject(value) && value.status === "queued";
}
