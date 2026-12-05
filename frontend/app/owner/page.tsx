import type { Metadata } from "next";
import OwnerEntry from "./OwnerEntry";

// A206: unlinked sign-in path for the account owner. While the web product
// is off, components/AuthProvider.tsx shows the normal sign-in screen here
// for a signed-out visitor; this page itself only renders once the owner is
// signed in, and sends them into the app. Kept out of search indexes.
export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

export default function Page() {
  return <OwnerEntry />;
}
