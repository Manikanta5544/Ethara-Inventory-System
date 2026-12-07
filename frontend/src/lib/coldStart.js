/**
 * Cold-start handling for a backend on free hosting.
 *
 * A free Render service sleeps after 15 idle minutes and takes about a minute to
 * wake. While it wakes, requests fail with a network error (the platform's
 * "starting" page has no CORS headers) or a 502/503/504. Retrying idempotent
 * reads with backoff turns that into a slow first load instead of an error page.
 */

// Waits between attempts: 5 tries over roughly 2 minutes with a 20 s request timeout.
export const RETRY_DELAYS_MS = [3000, 6000, 10000, 15000];

const GATEWAY_STATUSES = new Set([502, 503, 504]);

/** True when a failed request looks like "the server is starting", not "the server said no". */
export function isTransientFailure(error) {
  if (!error || error.name === "CanceledError" || error.code === "ERR_CANCELED") return false;
  const method = (error.config?.method ?? "").toLowerCase();
  if (method !== "get") return false; // never replay writes
  if (!error.response) return true; // network error or timeout
  return GATEWAY_STATUSES.has(error.response.status);
}

/** Delay before retry number `attempt` (0-based), or null when retries are exhausted. */
export function retryDelay(attempt) {
  return attempt < RETRY_DELAYS_MS.length ? RETRY_DELAYS_MS[attempt] : null;
}

export const SERVER_UNREACHABLE_MESSAGE =
  "Cannot reach the server. The demo runs on free hosting that sleeps when idle, so it may still be starting. Please try again in a minute.";
