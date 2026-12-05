import { Suspense } from "react";
import PolicyNoticePreview from "./PolicyNoticePreview";

export default function Page() {
  return <Suspense fallback={null}><PolicyNoticePreview /></Suspense>;
}
