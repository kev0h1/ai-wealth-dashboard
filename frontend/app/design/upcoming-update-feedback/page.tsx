import { Suspense } from "react";
import UpcomingUpdateClient from "./UpcomingUpdateClient";

export default function Page() {
  return <Suspense fallback={null}><UpcomingUpdateClient /></Suspense>;
}
