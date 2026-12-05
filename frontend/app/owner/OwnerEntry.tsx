"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

// Reached only when AuthProvider has let the request through: a signed-in
// owner (or any visitor when the web product is on). Either way, go home.
export default function OwnerEntry() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/");
  }, [router]);
  return <div className="min-h-dvh bg-[#f0f2f7] dark:bg-[#0f172a]" />;
}
