import { Suspense } from "react";
import CardBillDateClient from "./CardBillDateClient";

export default function Page() {
  return <Suspense fallback={null}><CardBillDateClient /></Suspense>;
}
