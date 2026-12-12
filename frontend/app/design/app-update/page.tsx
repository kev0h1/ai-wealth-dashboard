import type { Metadata } from "next";
import { Suspense } from "react";
import AppUpdatePreview from "./AppUpdatePreview";

export const metadata: Metadata = {
  title: "App update prompt | Sorted",
  robots: { index: false, follow: false },
};

export default function Page() {
  return (
    <Suspense>
      <AppUpdatePreview />
    </Suspense>
  );
}
