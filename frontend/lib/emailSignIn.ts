import { API_BASE, gatedFetch } from "@/lib/api";

export type SignInFailure = { kind: "invalid" | "limited" | "unavailable" | "unreachable"; retryAfter?: number };
export type EmailChallenge = { kind: "code"; expiresIn: number } | { kind: "password" };
export type EmailRequestResult = EmailChallenge | SignInFailure;
export type EmailVerifyResult = { kind: "ok"; token: string } | SignInFailure;

export interface EmailSignInServices {
  request(email: string, signal: AbortSignal): Promise<EmailRequestResult>;
  verify(email: string, code: string, signal: AbortSignal): Promise<EmailVerifyResult>;
  password(email: string, password: string, signal: AbortSignal): Promise<EmailVerifyResult>;
}

function retryAfter(response: Response): number {
  const value = response.headers.get("Retry-After");
  const seconds = value && /^\d+$/.test(value) ? Number(value) : value ? Math.ceil((Date.parse(value) - Date.now()) / 1000) : 60;
  return Number.isFinite(seconds) ? Math.max(1, Math.min(3600, seconds)) : 60;
}

type Reply = { response: Response; data: { ok?: unknown; method?: unknown; expires_in?: unknown; session_token?: unknown } | null };

async function post(path: string, body: Record<string, string>, signal: AbortSignal): Promise<Reply> {
  // The same fetch boundary as native sign-in, with a bound on a stalled request.
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal.addEventListener("abort", abort, { once: true });
  if (signal.aborted) controller.abort();
  const timeout = setTimeout(abort, 15_000);
  try {
    const response = await gatedFetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
      cache: "no-store",
    });
    const data = response.ok ? await response.json() : null;
    return { response, data: data && typeof data === "object" ? data : null };
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", abort);
  }
}

function failure(response: Response): SignInFailure {
  if (response.status === 429) return { kind: "limited", retryAfter: retryAfter(response) };
  if (response.status === 404) return { kind: "unavailable" };
  return { kind: response.status >= 500 ? "unreachable" : "invalid" };
}

export async function fetchEmailSignInEnabled(signal: AbortSignal): Promise<boolean> {
  try {
    const response = await gatedFetch(`${API_BASE}/auth/email/enabled`, { signal, cache: "no-store" });
    if (!response.ok) return false;
    return (await response.json())?.enabled === true;
  } catch {
    return false;
  }
}

async function verify(path: string, body: Record<string, string>, signal: AbortSignal): Promise<EmailVerifyResult> {
  try {
    const { response, data } = await post(path, body, signal);
    if (!response.ok) return failure(response);
    return data?.ok === true && typeof data.session_token === "string" && data.session_token.length > 0
      ? { kind: "ok", token: data.session_token }
      : { kind: "unreachable" };
  } catch {
    return { kind: "unreachable" };
  }
}

export const emailSignInServices: EmailSignInServices = {
  async request(email, signal) {
    try {
      const { response, data } = await post("/auth/email/request", { email: email.trim().toLowerCase() }, signal);
      if (!response.ok) return failure(response);
      if (data?.ok === true && data.method === "password") return { kind: "password" };
      if (data?.ok === true && data.method === "code" && typeof data.expires_in === "number" && Number.isFinite(data.expires_in) && data.expires_in > 0) {
        return { kind: "code", expiresIn: data.expires_in };
      }
      return { kind: "unreachable" };
    } catch {
      return { kind: "unreachable" };
    }
  },
  verify: (email, code, signal) => verify("/auth/email/verify", { email, code }, signal),
  password: (email, password, signal) => verify("/auth/demo/login", { email, password }, signal),
};
