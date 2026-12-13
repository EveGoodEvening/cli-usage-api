// Consume response bodies under a single request deadline, including split UTF-8.
import { ApiError, KNOWN_ERROR_CODES, statusKind } from "./errors";
import { isObject } from "./guards";
import { clampRetryAfter, parseRetryAfter } from "./retry";

/** Error bodies are read only this far, and only on account-management calls. */
export const MAX_ERROR_BODY_BYTES = 4096;
/** Upper bound on a decoded JSON response body; larger bodies are refused. */
export const MAX_BODY_BYTES = 5 * 1024 * 1024;

function discard(response: Response): void {
  // Do not wait for an untrusted stream to acknowledge cancellation.
  response.body?.cancel().catch(() => undefined);
}

export async function readJsonBody(
  response: Response,
  aborted: Promise<never>,
  limit: number = MAX_BODY_BYTES,
): Promise<unknown> {
  const declared = Number(response.headers.get("Content-Length"));
  if (!response.body || declared > limit) {
    discard(response);
    throw new ApiError("invalid_response", response.status);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let text = "";
  let total = 0;
  let finished = false;
  try {
    for (;;) {
      const { done, value } = await Promise.race([reader.read(), aborted]);
      if (done) break;
      total += value.byteLength;
      if (total > limit) throw new ApiError("invalid_response", response.status);
      text += decoder.decode(value, { stream: true });
    }
    finished = true;
    text += decoder.decode();
  } finally {
    if (!finished) reader.cancel().catch(() => undefined);
  }
  return JSON.parse(text) as unknown;
}

/** Preserve the known HTTP status even when a diagnostic body is invalid or stalls. */
export async function responseError(
  response: Response,
  aborted: Promise<never>,
  errorCodes: boolean,
  caller?: AbortSignal,
): Promise<ApiError> {
  const { status } = response;
  if (status === 401 || status === 429 || !errorCodes) {
    discard(response);
    if (status === 401) return new ApiError("unauthorized", 401);
    if (status === 429) return new ApiError("rate_limited", 429, parseRetryAfter(response.headers.get("Retry-After")));
    return new ApiError(statusKind(status), status);
  }

  let code: string | null = null;
  let delay: number | null = null;
  try {
    const body = await readJsonBody(response, aborted, MAX_ERROR_BODY_BYTES);
    if (isObject(body) && typeof body.error === "string" && KNOWN_ERROR_CODES.has(body.error)) {
      code = body.error;
      const seconds = body.retry_after;
      if (typeof seconds === "number" && Number.isInteger(seconds) && seconds >= 0) {
        delay = clampRetryAfter(seconds);
      }
    }
  } catch (error) {
    if (caller?.aborted) throw error;
  }
  return new ApiError(statusKind(status), status, delay ?? parseRetryAfter(response.headers.get("Retry-After")), code);
}
