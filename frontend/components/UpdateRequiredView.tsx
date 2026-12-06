"use client";

import PennyMark from "@/components/PennyMark";
import { updateCopy } from "@/lib/appVersion";

/**
 * H168: the "Please update Sorted" screen. Purely presentational: a flat
 * indigo tile (no gradient, that belongs to Penny alone), a heading, one calm
 * sentence and a 44px+ store button. No red: an out-of-date build is not a
 * financial risk. Built from the same pieces as the app-lock screen. If this
 * needs a bolder look it is a design follow-up, not a reason to block H168.
 */
const FOCUS =
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 focus-visible:ring-offset-2 focus-visible:ring-offset-[#f0f2f7] dark:focus-visible:ring-offset-[#0f172a]";

export default function UpdateRequiredView({ platform, storeUrl }: { platform: string | null; storeUrl: string }) {
  const copy = updateCopy(platform, !!storeUrl);
  return (
    <section
      role="dialog"
      aria-modal="true"
      aria-labelledby="update-title"
      className="fixed inset-0 z-[1000] flex flex-col overflow-y-auto bg-[#f0f2f7] px-5 pb-[calc(env(safe-area-inset-bottom,0px)+12px)] pt-[calc(env(safe-area-inset-top,0px)+16px)] text-slate-900 dark:bg-[#0f172a] dark:text-slate-100"
    >
      <div className="mx-auto flex w-full max-w-sm flex-1 flex-col items-center pt-[clamp(32px,12dvh,96px)] text-center">
        <div aria-hidden="true" className="flex size-16 shrink-0 items-center justify-center rounded-2xl bg-indigo-600 text-white">
          <PennyMark size={34} />
        </div>
        <h1 id="update-title" className="mt-6 text-xl font-bold leading-7">
          {copy.title}
        </h1>
        <p className="mt-2 max-w-[300px] text-balance text-sm leading-5 text-slate-600 dark:text-slate-400">{copy.body}</p>
        <div className="mt-8 flex w-full flex-col gap-2">
          {copy.showButton ? (
            <a
              href={storeUrl}
              target="_blank"
              rel="noopener noreferrer"
              className={`flex min-h-12 w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-3 text-sm font-semibold text-white transition-transform duration-150 hover:bg-indigo-700 active:scale-95 motion-reduce:transition-none motion-reduce:active:scale-100 ${FOCUS}`}
            >
              {copy.cta}
            </a>
          ) : (
            <p className="text-sm font-semibold text-slate-700 dark:text-slate-200">{copy.noLink}</p>
          )}
        </div>
      </div>
    </section>
  );
}
