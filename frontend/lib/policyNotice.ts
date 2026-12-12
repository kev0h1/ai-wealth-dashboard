import { isNavExemptPath, normaliseNavPath } from "./navExemptRoutes";

export type PolicyDocument = "privacy" | "terms";
export interface PolicyNotice {
  id: string;
  documents: PolicyDocument[];
  version: string;
  effective_date: string;
  summary: string;
  links: { document: PolicyDocument; label: string; url: string }[];
}

export function showsPolicyNotice(pathname: string | null): boolean {
  if (!pathname || isNavExemptPath(pathname)) return false;
  const path = normaliseNavPath(pathname);
  return path !== "/ops" && !path.startsWith("/ops/");
}

const DOCUMENTS = {
  privacy: { label: "Privacy Policy", url: "/privacy" },
  terms: { label: "Terms of Service", url: "/terms" },
};

export function policyDocumentLinks(notice: PolicyNotice, appOrigin = "https://wealth.auriqltd.co.uk") {
  // F45 returns absolute APP_URL links. Resolve relative links against that
  // same API origin too, so a native WebView never opens a bundled document.
  return notice.links.flatMap(link => {
    const document = DOCUMENTS[link.document];
    if (!document || !notice.documents.includes(link.document)) return [];
    try {
      const base = new URL(appOrigin), url = new URL(link.url, base);
      if (url.origin !== base.origin || url.pathname !== document.url || url.search || url.hash || url.username || url.password) return [];
      return [{ document: link.document, label: document.label, url: url.href }];
    } catch { return []; }
  });
}

export function policyEffectiveDate(value: string): Date | null {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
  const date = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value ? date : null;
}

export interface PolicyNoticeState {
  notice: PolicyNotice | null;
  checked: boolean;
  busy: boolean;
  error: string | null;
  message: string;
}
export const EMPTY_POLICY_NOTICE: PolicyNoticeState = { notice: null, checked: false, busy: false, error: null, message: "" };

/** One account/session lifetime, never persisted in browser storage. The server
 * owns acknowledgement across routes, reloads and devices. */
export function createPolicyNoticeController(deps: {
  read: () => Promise<PolicyNotice | null>;
  acknowledge: (id: string) => Promise<{ acknowledged: boolean }>;
  current: () => boolean;
  now?: () => number;
}) {
  let state = EMPTY_POLICY_NOTICE;
  let active = false, epoch = 0, readVersion = 0;
  let lastRead = -Infinity;
  let pendingRead: Promise<void> | null = null;
  const acknowledged = new Set<string>();
  const listeners = new Set<() => void>();
  const now = deps.now ?? Date.now;
  const update = (next: PolicyNoticeState) => { state = next; listeners.forEach(listener => listener()); };
  const current = (generation: number) => active && epoch === generation && deps.current();

  function refresh(force = false): Promise<void> {
    if (!active || !deps.current() || state.busy) return Promise.resolve();
    if (pendingRead) return pendingRead;
    if (!force && now() - lastRead < 60_000) return Promise.resolve();
    lastRead = now();
    const generation = epoch, version = ++readVersion;
    const reading = (async () => {
      try {
        const notice = await Promise.resolve().then(() => current(generation) ? deps.read() : null);
        if (!current(generation) || version !== readVersion || state.busy) return;
        const next = notice && !acknowledged.has(notice.id) ? notice : null;
        update({ notice: next, checked: true, busy: false, error: next?.id === state.notice?.id ? state.error : null, message: next && next.id !== state.notice?.id ? "Policy update available." : state.message });
      } catch {
        // After the first attempt, the app update can use the slot even if
        // policy data is unavailable. The regular refreshes still retry.
        if (current(generation) && version === readVersion && !state.checked) {
          update({ ...state, checked: true });
        }
      } finally {
        if (version === readVersion) pendingRead = null;
      }
    })();
    pendingRead = reading;
    return reading;
  }

  async function dismiss(): Promise<boolean> {
    if (!active || !deps.current() || !state.notice || state.busy) return false;
    const generation = epoch, id = state.notice.id;
    update({ ...state, busy: true, error: null, message: "" });
    try {
      const result = await deps.acknowledge(id);
      if (!current(generation)) return false;
      if (result.acknowledged !== true) throw new Error("Acknowledgement was not saved");
      acknowledged.add(id);
      // Invalidate a GET started before the acknowledgement. It may still
      // contain the old notice even though the POST has now committed.
      readVersion++;
      pendingRead = null;
      update({ ...state, notice: null, busy: false, error: null, message: "Policy update dismissed." });
      void refresh(true);
      return true;
    } catch {
      if (current(generation)) update({ ...state, busy: false, error: "We couldn’t save your dismissal. Select Dismiss to try again.", message: "" });
      return false;
    }
  }

  return {
    subscribe: (listener: () => void) => { listeners.add(listener); return () => { listeners.delete(listener); }; },
    getSnapshot: () => state,
    getServerSnapshot: () => EMPTY_POLICY_NOTICE,
    start: () => { if (active) return refresh(); active = true; epoch++; return refresh(true); },
    stop: () => { active = false; epoch++; readVersion++; pendingRead = null; update(EMPTY_POLICY_NOTICE); },
    refresh,
    dismiss,
  };
}
