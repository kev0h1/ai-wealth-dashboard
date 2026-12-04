"use client";

import { useEffect, useRef, useState } from "react";
import { clearToken, getToken, setTokenAsync } from "@/lib/auth";
import { emailSignInServices, type EmailSignInServices, type SignInFailure } from "@/lib/emailSignIn";

const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 dark:focus-visible:ring-offset-slate-800";
const INPUT = "w-full min-h-12 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-base text-slate-900 placeholder:text-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 dark:border-slate-600 dark:bg-slate-700 dark:text-slate-100 dark:placeholder:text-slate-400";
const PRIMARY = `w-full min-h-12 rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white hover:bg-indigo-700 active:opacity-70 disabled:opacity-60 motion-safe:transition-colors ${FOCUS}`;
const QUIET = `min-h-11 rounded-xl px-2 text-sm font-medium text-slate-600 hover:text-slate-900 active:opacity-70 disabled:opacity-60 dark:text-slate-300 dark:hover:text-slate-100 ${FOCUS}`;

export type SessionOutcome = "ok" | "rejected" | "unreachable";

interface Props {
  onBack: () => void;
  onSignedIn: (signal: AbortSignal) => Promise<SessionOutcome>;
  services?: EmailSignInServices;
  // Tests can supply a local session sink; the app persists through auth.ts.
  persistToken?: (token: string) => Promise<unknown>;
}

export default function EmailSignIn({ onBack, onSignedIn, services = emailSignInServices, persistToken = setTokenAsync }: Props) {
  const [step, setStep] = useState<"email" | "code" | "password" | "session">("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [invalid, setInvalid] = useState(false);
  const [expiresAt, setExpiresAt] = useState(0);
  const [retryAt, setRetryAt] = useState(0);
  const [resendAt, setResendAt] = useState(0);
  const [now, setNow] = useState(Date.now);
  const request = useRef<AbortController | null>(null);
  const busyRef = useRef(false);
  const field = useRef<HTMLInputElement | null>(null);
  const heading = useRef<HTMLHeadingElement | null>(null);
  const tokenRef = useRef<string | null>(null);

  useEffect(() => {
    if (step === "session") heading.current?.focus();
    else field.current?.focus();
  }, [step]);

  useEffect(() => {
    const tick = () => setNow(Date.now());
    const timer = setInterval(tick, 1000);
    window.addEventListener("focus", tick);
    document.addEventListener("visibilitychange", tick);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", tick);
      document.removeEventListener("visibilitychange", tick);
      request.current?.abort();
    };
  }, []);

  const expired = step === "code" && expiresAt <= now;
  const wait = Math.max(0, Math.ceil((retryAt - now) / 1000));
  const resendWait = Math.max(0, Math.ceil((Math.max(resendAt, retryAt) - now) / 1000));
  const remaining = Math.max(0, Math.ceil((expiresAt - now) / 1000));

  function abandon(changeEmail: boolean) {
    request.current?.abort();
    request.current = null;
    if (tokenRef.current && getToken() === tokenRef.current) clearToken();
    tokenRef.current = null;
    busyRef.current = false;
    setBusy(false);
    setCode("");
    setPassword("");
    setMessage(null);
    setNotice(null);
    setInvalid(false);
    if (changeEmail) setStep("email");
    else onBack();
  }

  function showFailure(result: SignInFailure, requesting = false) {
    setInvalid(result.kind === "invalid");
    if (result.kind === "limited") {
      setRetryAt(Date.now() + (result.retryAfter ?? 60) * 1000);
      setMessage("Too many attempts. Please wait before trying again.");
    } else if (result.kind === "unavailable") {
      setMessage("Email sign-in is not available right now. Choose another sign-in option.");
    } else if (result.kind === "unreachable") {
      setMessage("We couldn't reach Sorted. Check your connection and try again.");
    } else if (requesting) {
      setMessage("Enter a valid email address and try again.");
    } else {
      setMessage(step === "password" ? "Those details didn't work. Please try again." : "That code didn't work. Try again or send a new code.");
      field.current?.focus();
    }
  }

  async function perform(action: (controller: AbortController) => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setMessage(null);
    setNotice(null);
    setInvalid(false);
    try {
      await action(controller);
    } catch {
      if (!controller.signal.aborted) showFailure({ kind: "unreachable" });
    } finally {
      if (request.current === controller) {
        busyRef.current = false;
        setBusy(false);
        request.current = null;
      }
    }
  }

  function send(resend = false) {
    if (wait > 0 || (resend && resendWait > 0)) return;
    if (!field.current?.validity.valid && step === "email") {
      setMessage("Enter a valid email address.");
      setInvalid(true);
      field.current?.focus();
      return;
    }
    const address = email.trim().toLowerCase();
    void perform(async (controller) => {
      const result = await services.request(address, controller.signal);
      if (controller.signal.aborted) return;
      if (result.kind !== "code" && result.kind !== "password") return showFailure(result, true);
      setEmail(address);
      setCode("");
      setPassword("");
      setStep(result.kind);
      const time = Date.now();
      setNow(time);
      setRetryAt(0);
      setResendAt(time + 30_000);
      if (result.kind === "code") {
        setExpiresAt(time + result.expiresIn * 1000);
        if (resend) setNotice("A new code has been requested. Use the latest email.");
        requestAnimationFrame(() => field.current?.focus());
      }
    });
  }

  async function establish(controller: AbortController) {
    const outcome = await onSignedIn(controller.signal);
    if (controller.signal.aborted) return;
    if (outcome === "unreachable") {
      setStep("session");
      setMessage("You're signed in, but we couldn't load your account. Try again.");
    } else if (outcome === "rejected") {
      if (tokenRef.current && getToken() === tokenRef.current) clearToken();
      tokenRef.current = null;
      setStep("email");
      setMessage("We couldn't complete sign-in. Please try again.");
    }
  }

  function submit() {
    if (wait > 0 && step !== "session") return;
    if (step === "email") return send();
    if (step === "session") return void perform(establish);
    if (step === "code" && (expired || !/^[0-9]{6}$/.test(code))) {
      setMessage(expired ? "This code has expired. Send a new code to carry on." : "Enter the 6-digit code from your email.");
      setInvalid(true);
      field.current?.focus();
      return;
    }
    if (step === "password" && !password) {
      setMessage("Enter your password.");
      setInvalid(true);
      field.current?.focus();
      return;
    }
    void perform(async (controller) => {
      const result = step === "password"
        ? await services.password(email, password, controller.signal)
        : await services.verify(email, code, controller.signal);
      if (controller.signal.aborted) return;
      if (result.kind !== "ok") return showFailure(result);
      tokenRef.current = result.token;
      await persistToken(result.token);
      if (controller.signal.aborted) return;
      setPassword("");
      setCode("");
      setStep("session");
      await establish(controller);
    });
  }

  return (
    <div data-email-sign-in>
      <h2 ref={heading} tabIndex={-1} className="text-xl font-bold tracking-tight text-slate-900 outline-none dark:text-slate-100">
        {step === "email" ? "Continue with email" : step === "password" ? "Enter your password" : step === "session" ? "Load your account" : "Check your email"}
      </h2>
      <p id="email-sign-in-help" className="mt-2 text-sm leading-relaxed text-slate-600 dark:text-slate-300">
        {step === "email" ? "We'll email you a code to sign in." : step === "password" ? "Use the password for this demo account." : step === "session" ? "Your sign-in is saved. You can try loading Sorted again." : "If that email can sign in, we have sent a code. Check your junk folder too."}
      </p>
      {step !== "email" && (
        <div data-email-identity className="my-5 flex items-center gap-2 border-y border-slate-100 py-3 dark:border-slate-700">
          <p className="min-w-0 flex-1 break-all text-sm font-medium text-slate-900 dark:text-slate-100">{email}</p>
          <button type="button" className={`${QUIET} shrink-0`} onClick={() => abandon(true)} aria-label="Change email">Change</button>
        </div>
      )}
      <form className="mt-5" noValidate aria-busy={busy} onSubmit={(event) => { event.preventDefault(); submit(); }}>
        {step === "email" && (
          <div>
            <label htmlFor="signin-email" className="mb-2 block text-sm font-medium text-slate-700 dark:text-slate-200">Email address</label>
            <input ref={field} id="signin-email" name="email" type="email" inputMode="email" autoComplete="email" autoCapitalize="none" autoCorrect="off" spellCheck={false} required maxLength={254}
              value={email} onChange={(event) => { setEmail(event.target.value); setInvalid(false); }} className={INPUT} aria-invalid={invalid} aria-describedby={message ? "email-sign-in-message" : "email-sign-in-help"} />
          </div>
        )}
        {step === "code" && (
          <div>
            <label htmlFor="signin-code" className="mb-2 block text-sm font-medium text-slate-700 dark:text-slate-200">6-digit code</label>
            <input ref={field} id="signin-code" name="code" type="text" inputMode="numeric" autoComplete="one-time-code" autoCapitalize="none" spellCheck={false} pattern="[0-9]{6}" required
              value={code} onChange={(event) => { setCode(event.target.value.replace(/[^0-9]/g, "").slice(0, 6)); setInvalid(false); }} className={`${INPUT} tracking-[0.3em]`} aria-invalid={invalid} aria-describedby="email-code-expiry email-sign-in-message" />
            <p id="email-code-expiry" className="mt-2 text-xs leading-relaxed text-slate-600 dark:text-slate-300" aria-live="off">
              {expired ? "This code has expired. Send a new code to carry on." : `Expires in ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, "0")}.`}
            </p>
            {expired && <span role="status" className="sr-only">Your code has expired. Send a new code to carry on.</span>}
          </div>
        )}
        {step === "password" && (
          <div>
            <input type="text" name="username" autoComplete="username" value={email} readOnly hidden />
            <label htmlFor="signin-password" className="mb-2 block text-sm font-medium text-slate-700 dark:text-slate-200">Password</label>
            <input ref={field} id="signin-password" name="password" type="password" autoComplete="current-password" required value={password}
              onChange={(event) => { setPassword(event.target.value); setInvalid(false); }} className={INPUT} aria-invalid={invalid} aria-describedby="email-sign-in-message" />
          </div>
        )}
        <div id="email-sign-in-message" role="alert" className={message ? "mt-4 text-sm leading-relaxed text-slate-700 dark:text-slate-200" : ""}>{message}</div>
        {notice && <p role="status" className="mt-4 text-sm leading-relaxed text-slate-700 dark:text-slate-200">{notice}</p>}
        <button type="submit" disabled={busy || (step !== "session" && wait > 0) || expired} className={`${PRIMARY} mt-5`}>
          {busy ? step === "email" ? "Requesting code…" : "Signing in…" : step === "email" ? "Continue" : step === "session" ? "Try again" : "Sign in"}
        </button>
        {wait > 0 && <p className="mt-2 text-xs text-slate-600 dark:text-slate-300" aria-live="off">Try again in {wait} seconds.</p>}
      </form>
      {step === "code" && (
        <div className="mt-3 text-center">
          <button type="button" disabled={busy || resendWait > 0} onClick={() => send(true)} className={QUIET}>
            {resendWait > 0 ? `Send a new code in ${resendWait}s` : "Send a new code"}
          </button>
        </div>
      )}
      <div className="mt-3 text-center">
        <button type="button" className={QUIET} onClick={() => abandon(false)}>Back to sign-in options</button>
      </div>
    </div>
  );
}
