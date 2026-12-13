// Typed client for the usage API: dashboard reads and, when the server allows
// it, account management. Bearer auth only; the token and any credential secret
// are never logged and never placed in a URL, and no cookies are sent. Secrets
// travel only in JSON request bodies.

import type {
  AccountList,
  AccountView,
  CreateAccountBody,
  Dashboard,
  MutationResult,
  PrepareBody,
  PrepareResult,
  SessionInfo,
  UpdateAccountBody,
} from "./types";
import type { Credentials } from "./auth";
import {
  isAccountList,
  isAccountView,
  isDashboard,
  isMutationResult,
  isPrepareResult,
  isQueued,
  isSession,
} from "./http/guards";
import { PREPARE_TIMEOUT_MS, requester } from "./http/request";

export * from "./http/errors";
export {
  READ_ONLY,
  isAccountConfig,
  isAccountList,
  isCapabilities,
  isDashboard,
  isMutationResult,
  isPrepareResult,
  isSession,
} from "./http/guards";
export { MAX_BODY_BYTES, MAX_ERROR_BODY_BYTES } from "./http/body";
export { REQUEST_TIMEOUT_MS, PREPARE_TIMEOUT_MS, type RequestOptions } from "./http/request";
export { MAX_RETRY_AFTER, MIN_RETRY_AFTER, parseHttpDate, parseRetryAfter } from "./http/retry";

export interface UsageClient {
  readonly baseUrl: string;
  session(signal?: AbortSignal): Promise<SessionInfo>;
  dashboard(signal?: AbortSignal): Promise<Dashboard>;
  account(id: string, signal?: AbortSignal): Promise<AccountView>;
  accounts(signal?: AbortSignal): Promise<AccountList>;
  createAccount(body: CreateAccountBody, signal?: AbortSignal): Promise<MutationResult>;
  updateAccount(id: string, revision: string, body: UpdateAccountBody, signal?: AbortSignal): Promise<MutationResult>;
  removeAccount(id: string, revision: string, signal?: AbortSignal): Promise<MutationResult>;
  reorderAccounts(ids: readonly string[], signal?: AbortSignal): Promise<MutationResult>;
  reconnectAccount(id: string, signal?: AbortSignal): Promise<{ status: "queued" }>;
  prepare(body: PrepareBody, signal?: AbortSignal): Promise<PrepareResult>;
}

export function createHttpClient(credentials: Credentials, fetchImpl: typeof fetch = fetch.bind(globalThis)): UsageClient {
  const { baseUrl } = credentials;
  const request = requester(credentials, fetchImpl);
  const accountPath = (id: string) => `/api/v1/accounts/${encodeURIComponent(id)}`;
  const write = { errorCodes: true, guard: isMutationResult } as const;

  return {
    baseUrl,
    session: (signal) => request("GET", "/api/v1/session", { guard: isSession, signal }),
    dashboard: (signal) => request("GET", "/api/v1/dashboard", { guard: isDashboard, signal }),
    account: (id, signal) => request("GET", accountPath(id), { guard: isAccountView, signal }),
    accounts: (signal) => request("GET", "/api/v1/accounts", { guard: isAccountList, errorCodes: true, signal }),
    createAccount: (body, signal) => request("POST", "/api/v1/accounts", { ...write, body, signal }),
    updateAccount: (id, revision, body, signal) =>
      request("PATCH", accountPath(id), { ...write, body, ifMatch: revision, signal }),
    removeAccount: (id, revision, signal) =>
      request("DELETE", accountPath(id), { ...write, ifMatch: revision, signal }),
    reorderAccounts: (ids, signal) =>
      request("PUT", "/api/v1/accounts/order", { ...write, body: { ids: [...ids] }, signal }),
    reconnectAccount: (id, signal) =>
      request("POST", `${accountPath(id)}/reconnect`, { guard: isQueued, errorCodes: true, signal }),
    prepare: (body, signal) =>
      request("POST", "/api/v1/accounts/prepare", {
        guard: isPrepareResult,
        errorCodes: true,
        body,
        signal,
        timeoutMs: PREPARE_TIMEOUT_MS,
      }),
  };
}

/** Production uses HTTP; VITE_MOCK=1 builds swap in the bundled DEMO fixture. */
export async function createClient(credentials: Credentials): Promise<UsageClient> {
  if (import.meta.env.VITE_MOCK === "1") {
    const { createMockClient } = await import("./mock/client");
    return createMockClient(credentials);
  }
  return createHttpClient(credentials);
}

export const MOCK_ENABLED = import.meta.env.VITE_MOCK === "1";
