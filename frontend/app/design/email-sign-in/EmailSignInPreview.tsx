"use client";

import { useState } from "react";
import { useSearchParams } from "next/navigation";
import EmailSignIn from "./EmailSignIn";
import type { EmailSignInServices } from "@/lib/emailSignIn";
import { AGENT_DISCLOSURE, TRADING_NAME_DISCLOSURE } from "@/lib/regulatoryCopy";

export default function EmailSignInPreview() {
  const params = useSearchParams();
  const [open, setOpen] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const dark = params.get("mode") === "dark";
  const state = params.get("state");
  const services: EmailSignInServices = {
    async request(email) {
      if (state === "offline") return { kind: "unreachable" };
      if (state === "limited") return { kind: "limited", retryAfter: 30 };
      if (email === "appreview@auriqltd.co.uk") return { kind: "password" };
      return { kind: "code", expiresIn: state === "expired" ? 1 : 600 };
    },
    async verify() {
      return state === "error" ? { kind: "invalid" } : { kind: "ok", token: "preview-only" };
    },
    async password() {
      return state === "error" ? { kind: "invalid" } : { kind: "ok", token: "preview-only" };
    },
  };
  const secondary = "flex min-h-[52px] w-full items-center justify-center gap-3 rounded-2xl border-2 border-slate-200 bg-white px-4 py-3.5 text-sm font-medium text-slate-700 hover:bg-slate-50 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:border-slate-600 dark:bg-slate-700 dark:text-slate-100 dark:hover:bg-slate-600";

  return (
    <div className={dark ? "dark" : ""}>
      <main className="flex min-h-dvh items-center justify-center bg-[#f0f2f7] px-6 py-8 dark:bg-slate-900">
        <div className="w-full max-w-sm">
          <div className="mb-10 text-center">
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src="/icons/icon-192.png" width={64} height={64} alt="Sorted" className="mx-auto mb-5 h-16 w-16 rounded-2xl" />
            <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-slate-100">Sorted</h1>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">See where your money stands.</p>
          </div>
          <div className="rounded-3xl border border-transparent bg-white p-6 shadow-sm sm:p-8 dark:border-slate-700 dark:bg-slate-800 dark:shadow-none">
            {signedIn ? <p role="status" className="text-sm text-slate-900 dark:text-slate-100">Preview complete. No account was signed in.</p> : open ? (
              <EmailSignIn services={services} persistToken={async () => {}} onBack={() => setOpen(false)} onSignedIn={async () => {
                if (state === "session") return "unreachable";
                setSignedIn(true);
                return "ok";
              }} />
            ) : (
              <>
                <p className="mb-6 text-center text-sm leading-relaxed text-slate-600 dark:text-slate-300">Sign in to access your dashboard.</p>
                <div className="space-y-3">
                  <button type="button" className={secondary}>
                    <svg width="20" height="20" viewBox="0 0 48 48" aria-hidden="true">
                      <path fill="#4285F4" d="M45.1 24.5c0-1.6-.1-3.1-.4-4.5H24v8.5h11.8c-.5 2.7-2 5-4.3 6.5v5.4h7c4.1-3.8 6.6-9.4 6.6-15.9z" />
                      <path fill="#34A853" d="M24 46c5.9 0 10.9-2 14.5-5.3l-7-5.4c-2 1.3-4.5 2.1-7.5 2.1-5.8 0-10.7-3.9-12.4-9.1H4.3v5.6C7.9 41.2 15.4 46 24 46z" />
                      <path fill="#FBBC05" d="M11.6 28.3c-.4-1.3-.7-2.7-.7-4.3s.2-3 .7-4.3v-5.6H4.3C2.8 17.1 2 20.4 2 24s.8 6.9 2.3 9.9l7.3-5.6z" />
                      <path fill="#EA4335" d="M24 10.7c3.2 0 6.1 1.1 8.4 3.3l6.3-6.3C34.9 4.2 29.9 2 24 2 15.4 2 7.9 6.8 4.3 14.1l7.3 5.6c1.7-5.2 6.6-9 12.4-9z" />
                    </svg>
                    Continue with Google
                  </button>
                  <button type="button" className="flex min-h-[52px] w-full items-center justify-center gap-2 rounded-2xl bg-black px-4 py-3.5 text-sm font-medium text-white hover:bg-neutral-900 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500">
                    <svg width="17" height="20" viewBox="0 0 814 1000" aria-hidden="true">
                      <path fill="#fff" d="M788.1 340.9c-5.8 4.5-108.2 62.2-108.2 190.5 0 148.4 130.3 200.9 134.2 202.2-.6 3.2-20.7 71.9-68.7 141.9-42.8 61.6-87.5 123.1-155.5 123.1s-85.5-39.5-164-39.5c-76.5 0-103.7 40.8-165.9 40.8s-105.6-57-155.5-127C46.7 790.7 0 663 0 541.8c0-194.4 126.4-297.5 250.8-297.5 66.1 0 121.2 43.4 162.7 43.4 39.5 0 101.1-46 176.3-46 28.5 0 130.9 2.6 198.3 99.2zm-234-181.5c31.1-36.9 53.1-88.1 53.1-139.3 0-7.1-.6-14.3-1.9-20.1-50.6 1.9-110.8 33.7-147.1 75.8-28.5 32.4-55.1 83.6-55.1 135.5 0 7.8 1.3 15.6 1.9 18.1 3.2.6 8.4 1.3 13.6 1.3 45.4 0 102.5-30.4 135.5-71.3z" />
                    </svg>
                    Continue with Apple
                  </button>
                  <button type="button" className={secondary} onClick={() => setOpen(true)}>Continue with email</button>
                </div>
              </>
            )}
          </div>
          <p className="mt-8 px-4 text-center text-xs leading-relaxed text-slate-600 dark:text-slate-400">{TRADING_NAME_DISCLOSURE} {AGENT_DISCLOSURE}</p>
        </div>
      </main>
    </div>
  );
}
