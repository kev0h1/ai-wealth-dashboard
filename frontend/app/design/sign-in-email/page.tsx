import { Suspense } from "react";
import type { Metadata } from "next";
import EmailPreview from "./EmailPreview";

export const metadata: Metadata = {
  title: "Sign-in email options | Sorted",
  robots: { index: false, follow: false },
};

export default function Page() {
  return (
    <Suspense fallback={<p className="p-6">Loading the email options…</p>}>
      <EmailPreview />
    </Suspense>
  );
}
