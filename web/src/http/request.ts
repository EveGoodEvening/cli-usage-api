// Authenticated browser transport. One deadline covers headers and the full body.
import type { Credentials } from "../auth";
import { readJsonBody, responseError } from "./body";
import { ApiError, type ApiErrorKind } from "./errors";

export const REQUEST_TIMEOUT_MS = 10_000;
/** Organization discovery (Console, Claude profile) may take up to 30 s on the server. */
export const PREPARE_TIMEOUT_MS = 40_000;

export interface RequestOptions<T> {
  guard: (value: unknown) => value is T;
  /** Serialized as JSON; Content-Type is sent only when a body is present. */
  body?: unknown;
  /** Revision for If-Match, sent quoted. */
  ifMatch?: string;
  signal?: AbortSignal;
  timeoutMs?: number;
  /** Read a bounded error body for its code (account-management calls only). */
  errorCodes?: boolean;
}

function deadline(outer: AbortSignal | undefined, timeoutMs: number) {
  const controller = new AbortController();
  let timedOut = false;
  // One deadline covers the whole exchange: headers *and* body. Clearing it
  // once headers arrive would let a stalled body hang polling forever.
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, timeoutMs);
  const forward = () => controller.abort();
  if (outer?.aborted) controller.abort();
  outer?.addEventListener("abort", forward, { once: true });
  const aborted = new Promise<never>((_, reject) => {
    const fail = () => reject(new DOMException("Aborted", "AbortError"));
    if (controller.signal.aborted) fail();
    else controller.signal.addEventListener("abort", fail, { once: true });
  });
  // Never an unhandled rejection when the race below has already settled.
  aborted.catch(() => undefined);
  const failure = (error: unknown, fallback: ApiErrorKind, status: number | null = null): unknown => {
    if (outer?.aborted) return error;
    return new ApiError(timedOut ? "timeout" : fallback, timedOut ? null : status);
  };
  return {
    signal: controller.signal,
    aborted,
    failure,
    close() {
      clearTimeout(timer);
      outer?.removeEventListener("abort", forward);
    },
  };
}

export function requester({ baseUrl, token }: Credentials, fetchImpl: typeof fetch) {
  return async function request<T>(method: string, path: string, options: RequestOptions<T>): Promise<T> {
    const { guard, signal } = options;
    const pending = deadline(signal, options.timeoutMs ?? REQUEST_TIMEOUT_MS);
    const headers: Record<string, string> = { Authorization: `Bearer ${token}`, Accept: "application/json" };
    const hasBody = options.body !== undefined;
    if (hasBody) headers["Content-Type"] = "application/json";
    if (options.ifMatch !== undefined) headers["If-Match"] = `"${options.ifMatch}"`;
    try {
      let response: Response;
      try {
        response = await Promise.race([
          fetchImpl(baseUrl + path, {
            method,
            headers,
            ...(hasBody ? { body: JSON.stringify(options.body) } : {}),
            signal: pending.signal,
            cache: "no-store",
            credentials: "omit",
            redirect: "error",
            referrerPolicy: "no-referrer",
            mode: "cors",
          }),
          pending.aborted,
        ]);
      } catch (error) {
        throw pending.failure(error, "network");
      }
      if (!response.ok) throw await responseError(response, pending.aborted, !!options.errorCodes, signal);
      let body: unknown;
      try {
        body = await readJsonBody(response, pending.aborted);
      } catch (error) {
        throw pending.failure(error, "invalid_response", response.status);
      }
      if (!guard(body)) throw new ApiError("invalid_response", response.status);
      return body;
    } finally {
      pending.close();
    }
  };
}
