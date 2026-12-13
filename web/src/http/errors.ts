// Display only known status and error codes, never server-supplied prose.
import type { Lang } from "../types";
import { UI } from "../i18n/ui";

export type ApiErrorKind =
  | "unauthorized"
  | "rate_limited"
  | "forbidden"
  | "not_found"
  | "conflict"
  | "invalid"
  | "expired"
  | "unavailable"
  | "too_large"
  | "server"
  | "timeout"
  | "network"
  | "http"
  | "invalid_response";

/** Server error codes the page may name (API v1 §1.8, plus not_found). */
export const KNOWN_ERROR_CODES: ReadonlySet<string> = new Set([
  "invalid_request",
  "read_only",
  "forbidden_origin",
  "not_found",
  "method_not_allowed",
  "request_timeout",
  "conflict",
  "discovery_busy",
  "prepare_expired",
  "payload_too_large",
  "unsupported_media_type",
  "invalid_label",
  "invalid_poll_interval",
  "invalid_kind",
  "invalid_reference",
  "invalid_secret",
  "secret_required",
  "persist_required",
  "selection_required",
  "invalid_choice",
  "no_choices",
  "organization_required",
  "invalid_organization",
  "organization_reselect_required",
  "credential_unavailable",
  "too_many_accounts",
  "precondition_required",
  "discovery_failed",
  "secure_store_unavailable",
  "config_unavailable",
  "save_failed",
  "credential_cleanup_failed",
  "internal_error",
]);

/**
 * Fixed zh display text per server code (UI.<lang>.errorCodes has every language).
 * Server-supplied text is never rendered.
 */
export const ERROR_CODE_MESSAGES: Readonly<Record<string, string>> = UI.zh.errorCodes;

export class ApiError extends Error {
  readonly kind: ApiErrorKind;
  readonly status: number | null;
  /** Seconds to wait: Retry-After on 429, or retry_after on 409 discovery_busy. */
  readonly retryAfter: number | null;
  /** A whitelisted server error code, or null. */
  readonly code: string | null;

  constructor(
    kind: ApiErrorKind,
    status: number | null = null,
    retryAfter: number | null = null,
    code: string | null = null,
  ) {
    super((code !== null ? ERROR_CODE_MESSAGES[code] : undefined) ?? API_ERROR_MESSAGES[kind]);
    this.name = "ApiError";
    this.kind = kind;
    this.status = status;
    this.retryAfter = retryAfter;
    this.code = code;
  }
}

/** zh text per error kind (UI.<lang>.apiErrors has every language). */
export const API_ERROR_MESSAGES: Record<ApiErrorKind, string> = UI.zh.apiErrors;

/**
 * An error's display text in `lang`: its whitelisted server code, else its kind.
 * `ApiError.message` stays zh (Error semantics); display sites call this.
 */
export function apiErrorText(error: ApiError, lang: Lang = "zh"): string {
  const ui = UI[lang];
  const byCode = error.code !== null ? (ui.errorCodes as Record<string, string>)[error.code] : undefined;
  return byCode ?? ui.apiErrors[error.kind];
}

/** The ApiError kind for a non-2xx status other than 401/429. */
export function statusKind(status: number): ApiErrorKind {
  switch (status) {
    case 403:
      return "forbidden";
    case 404:
      return "not_found";
    case 409:
      return "conflict";
    case 400:
    case 422:
    case 428:
      return "invalid";
    case 410:
      return "expired";
    case 413:
      return "too_large";
    case 503:
      return "unavailable";
    default:
      return status >= 500 ? "server" : "http";
  }
}
