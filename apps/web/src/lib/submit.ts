import type { components } from "./api-types";

type ErrorBody = components["schemas"]["ErrorBody"];
export type SubmitResult<T> = { ok: true; data: T } | { ok: false; error: ErrorBody };

// The last request without a usable answer. The API may have processed it.
let unanswered: { path: string; body: string; key: string } | undefined;

/**
 * Sends a change from the browser. The session cookie is attached by the browser.
 *
 * Browsers can send a request again by themselves after a broken connection. The key lets the
 * API recognise that, and also the same request when the user tries again.
 *
 * If the API is still working on the first request, this waits for its result. Asking again
 * with the same key never starts the same work twice.
 */
export async function submit<T = undefined>(path: string, body?: unknown): Promise<SubmitResult<T>> {
  // A little longer than the API's own limit of two minutes.
  for (let waits = 0; ; waits++) {
    const result = await send<T>(path, body);
    if (result.ok || result.error.code !== "in_progress" || waits === 65) return result;
    await new Promise((resolve) => setTimeout(resolve, 2_000));
  }
}

/** For a failure of the system, the ID that finds it in the technical logs. */
function withReference(response: Response, error: ErrorBody): ErrorBody {
  if (response.status < 500 || !error.request_id) return error;
  return { ...error, message: `${error.message} (Reference: ${error.request_id})` };
}

/** Reads something for the browser only. It changes nothing. */
export async function load<T>(path: string): Promise<SubmitResult<T>> {
  try {
    const response = await fetch(path, { cache: "no-store" });
    const answer: unknown = await response.json();
    if (response.ok) return { ok: true, data: answer as T };
    return { ok: false, error: withReference(response, (answer as { error: ErrorBody }).error) };
  } catch {
    const message = "The service could not be reached. Try again.";
    return { ok: false, error: { code: "unreachable", message, request_id: "", fields: [] } };
  }
}

async function send<T>(path: string, body: unknown): Promise<SubmitResult<T>> {
  const text = body === undefined || body instanceof FormData ? undefined : JSON.stringify(body);
  const repeated = text !== undefined && unanswered?.path === path && unanswered.body === text;
  const key = repeated && unanswered ? unanswered.key : crypto.randomUUID();
  const headers = new Headers({ "Idempotency-Key": key });
  // The browser adds the right type, with its boundary, to a form that has a file.
  if (!(body instanceof FormData)) headers.set("Content-Type", "application/json");
  try {
    const response = await fetch(path, {
      method: "POST",
      headers,
      body: body instanceof FormData ? body : text,
    });
    const answer: unknown = response.status === 204 ? undefined : await response.json();
    if (response.ok) {
      unanswered = undefined;
      return { ok: true, data: answer as T };
    }
    const { error } = answer as { error: ErrorBody };
    const working = error.code === "in_progress" && text !== undefined;
    unanswered = working ? { path, body: text, key } : undefined;
    return { ok: false, error: withReference(response, error) };
  } catch {
    if (text !== undefined) unanswered = { path, body: text, key };
    const message = "The service could not be reached. Try again.";
    return { ok: false, error: { code: "unreachable", message, request_id: "", fields: [] } };
  }
}
