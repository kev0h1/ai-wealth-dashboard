import { Suspense } from "react";
import type { Metadata } from "next";
import TrialPlansClient from "./TrialPlansClient";

export const metadata: Metadata = {
  title: "Plan and trial preview | Sorted",
  robots: { index: false, follow: false },
};

export default function Page() {
  return <Suspense fallback={<p className="p-4 text-sm">Loading plan preview…</p>}><TrialPlansClient /></Suspense>;
}
