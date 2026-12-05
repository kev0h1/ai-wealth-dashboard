// A206: the one place the owner's dedicated sign-in path is defined. The
// public "Sorted is an app" page (components/AppOnlyPage.tsx) deliberately
// does not link here; the owner types the path. It is used by the route
// (app/owner/page.tsx), the AuthProvider gate (components/AuthProvider.tsx)
// and docs/ops/ENV.md. Change it here and update the docs; nowhere else.
export const OWNER_SIGNIN_PATH = "/owner";

export function isOwnerSignInPath(pathname: string | null | undefined): boolean {
  if (!pathname) return false;
  const p = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  return p === OWNER_SIGNIN_PATH;
}
