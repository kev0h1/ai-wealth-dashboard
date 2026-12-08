"use client";

import { useEffect, useLayoutEffect, useState, useCallback, useMemo, useRef } from "react";
import dynamic from "next/dynamic";
import { ChevronRight } from "@/lib/phosphorIcons";
import { api, ApiError, Account, type Connection, AccountEligibility, Transaction, InvestmentAccount, SafeToSpend, CompanionItem, type Overspending, type SyncStatus, type UserProfile } from "@/lib/api";
import { startConsent } from "@/lib/startConsent";
import { bestSpendAccount, type TodayRequestStatus } from "@/lib/spendFromAccount";
import SafeToSpendCard from "@/components/SafeToSpendCard";
import FirstSyncCard from "@/components/FirstSyncCard";
import FirstSyncStatus from "@/components/FirstSyncStatus";
import { hasHomeConnectionEvidence } from "@/lib/homeConnectionState";
import { heroSyncingInfo, pollDelayMs, shouldPollTick } from "@/lib/syncStatusView";
import { useUpcomingUpdates } from "@/lib/useUpcomingUpdates";
import { upcomingFiguresPending, upcomingPendingAccountIds, upcomingUpdates, responseDataVersion } from "@/lib/upcomingUpdates";
import TransactionRow from "@/components/TransactionRow";
import PendingPaymentsGroup from "@/components/PendingPaymentsGroup";
import TeachingSheet from "@/components/TeachingSheet";
import { usePreferences } from "@/components/PreferencesContext";
import { useAuth } from "@/components/AuthProvider";
import { useRouter } from "next/navigation";
import { resolveHomeChartWindow } from "@/lib/serverPeriodWindow";
import HomeInsightSpotlight from "@/components/HomeInsightSpotlight";
import OfferCard from "@/components/OfferCard";
import UpcomingBillsStrip from "@/components/UpcomingBillsStrip";
import { useColours } from "@/components/ColourProvider";
import { isHomeCurrency } from "@/lib/currency";
import FuelSavingsCard from "@/components/FuelSavingsCard";
import GroceryBasketCard from "@/components/GroceryBasketCard";
import { useHomePinnedCards } from "@/lib/useHomePinnedCards";
import { clearHomeCache, getHomeCache, setHomeCache } from "@/lib/homeCache";
import { invalidateMiscategorisedCount } from "@/lib/miscategorisedCount";
import { cachedEndpoint, ENDPOINT, invalidateEndpoint, peekEndpoint } from "@/lib/endpointCache";
import HomeBrief, { HomeBriefClearedRow } from "@/components/HomeBrief";
import HomeGreetingHeader from "@/components/HomeGreetingHeader";
import TrialReminderCard from "@/components/TrialReminderCard";
import { buildGreeting, useClockHour } from "@/lib/greeting";
import { accountsGenuinelyEmpty, briefGate, recentActivityState } from "@/lib/homeLoadGates";
import { readCachedFirstName, writeCachedFirstName } from "@/lib/firstNameCache";
import HomeTransfersCheck from "@/components/HomeTransfersCheck";
import { HomeNotificationPermission } from "@/components/notifications/NotificationPermissionProvider";
import ReconnectStrip, { reconnectProviderLabel } from "@/components/ReconnectStrip";
import ReconfirmPrompt from "@/components/ReconfirmPrompt";
import { invalidateAllAccountData } from "@/lib/accountMutations";
import { resolveAttention } from "@/lib/attention";
import { isPaydayWindowActive, writePaydayDotCache } from "@/lib/paydayWindow";
import { useTutorialReady } from "@/components/TutorialContext";
import { APP_LOCK_UNLOCKED_EVENT } from "@/components/BiometricLock";
import { cachedVerdict, fetchVerdictData } from "@/lib/verdictCache";
import { invalidateVerdictCache } from "@/lib/verdictCache";
import { getAccountsCached } from "@/lib/accountsCache";
import { useHomePinnedAccounts } from "@/lib/homePinnedAccounts";
import { isLegacyBankSource } from "@/lib/legacyBankProvider";
import { useOpenBankingAccess } from "@/lib/openBankingAccess";
import { initialsOf, resolveDisplayName, resolveFullName } from "@/lib/displayName";
// A67: a STATIC import, deliberately, after measuring the alternative.
// Lazy-loading this the way PinnedWidgetCard below is lazy-loaded was tried
// and reverted: it does not remove anything from Home's first load, because
// the chunk BankPickerSheet lands in (53KB, also carrying useLockBodyScroll,
// AGENT_DISCLOSURE and other shared utilities) is a SHARED chunk listed as
// first-load for 113 routes, /accounts among them, and /accounts imports the
// sheet statically for its "Add" menu, a primary action there. Measured
// against two real production builds of this exact tree: static import,
// route / firstLoadUncompressedJsBytes = 1,029,282; `dynamic(..., { ssr:
// false })` = 1,029,439, i.e. 157 bytes LARGER for the dynamic wrapper, with
// the same chunk still in the list. Making this a genuine saving would mean
// lazy-loading it on /accounts too and hoping Turbopack then splits that
// shared chunk, which is a change to another screen's primary action for an
// unproven gain. Not worth it; recorded here so nobody re-tries it blind.
import BankPickerSheet from "@/components/BankPickerSheet";
import FirstAccountCard from "@/components/FirstAccountCard";
import HomeEstateSection from "@/components/HomeEstateSection";
import { useProviderHealth } from "@/lib/useProviderHealth";
import { noticeSheet } from "@/components/ConfirmSheet";
import { hasProjectedOverspending, OverspendingHomeAlert } from "@/components/OverspendingMoments";

const MiscategorisedReviewSheet = dynamic(() => import("@/components/MiscategorisedReviewSheet"));

// Recharts-backed pinned widget (~448KB) is rare on Home (opt-in pin) — keep
// it out of the initial route chunk.
const PinnedWidgetCard = dynamic(
  () => import("@/components/SpendTrends").then((mod) => mod.PinnedWidgetCard),
  {
    ssr: false,
    loading: () => <div className="h-[150px] rounded-2xl glass-card animate-pulse" />,
  }
);
// kept-for-future: import CompanionStack from "@/components/CompanionStack";

// Module-level warm-paint cache now lives in lib/homeCache.ts (getHomeCache/
// setHomeCache/clearHomeCache) so AuthProvider's logout() can clear it
// without importing this whole page component. See that file's doc comment
// for the cache's own reasoning. `pageReady` below starts out true precisely
// when a warm snapshot is present at mount — the hold is for cold loads
// only. Only ever written once a mount has itself completed a full settle
// (see the sync effect near the bottom of the component) so a rapid
// double-navigation during the very first cold load can never seed this
// with empty/default data.

// Full-page loading skeleton — shown only while `pageReady` is false (a
// cold load still settling; see HomePage below). Mirrors the real
// layout's shape section-for-section so the reveal itself causes no
// shift: greeting, hero, the three "Your money" strips, "Your estate"
// rows and Recent Transactions rows, in the same positions and
// approximate heights as the loaded page. The hero reuses
// SafeToSpendCard's own `loading` skeleton (already used lower down in
// this file); the estate and recent-transactions rows are the exact
// skeleton markup already used further down in this file for those
// sections, relocated rather than reinvented; the three strip
// placeholders use the min-height values each of those files already
// documents for their own loading skeleton (166 / 64 / 128px).
function HomeSkeleton({ firstName, nameResolved, displayName }: { firstName?: string; nameResolved: boolean; displayName?: string }) {
  const hour = useClockHour();
  const greeting = buildGreeting(hour, firstName, nameResolved);
  return (
    <div
      className="lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:gap-6 lg:p-6 lg:max-w-7xl lg:mx-auto"
      aria-hidden="true"
      inert
    >
      {/* Left column */}
      <div>
        <div className="px-4 pt-5 lg:px-0 lg:pt-0">
          <HomeGreetingHeader greeting={greeting.text} avatarInitials={initialsOf(displayName) ?? null} namePending={greeting.namePending} />
        </div>

        <div className="px-4 lg:px-0 mt-5">
          <SafeToSpendCard data={null} loading />
        </div>

        <div className="mt-5">
          <div className="px-4 lg:px-0 mb-2">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
              Your money
            </p>
          </div>
          <div className="space-y-3">
            <div className="px-4 lg:px-0">
              <div className="w-full min-h-[166px] glass-card rounded-2xl animate-pulse" />
            </div>
            <div className="px-4 lg:px-0">
              <div className="h-16 rounded-2xl glass-card animate-pulse" />
            </div>
            <div className="px-4 lg:px-0">
              <div className="h-32 rounded-2xl glass-card animate-pulse" />
            </div>
          </div>
        </div>

        <div className="px-4 lg:px-0 mt-5">
          <div className="flex items-center justify-between mb-2">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">Your estate</p>
          </div>
          <div className="glass-card rounded-2xl overflow-hidden divide-y divide-slate-100 dark:divide-white/5">
            {[1, 2, 3].map((i) => (
              <div key={i} className="h-[60px] px-4 py-2.5 flex items-center gap-3">
                <div className="w-9 h-9 rounded-xl bg-slate-100 dark:bg-slate-700 animate-pulse flex-shrink-0" />
                <div className="flex-1 space-y-1.5">
                  <div className="h-3.5 w-28 bg-slate-100 dark:bg-slate-700 rounded animate-pulse" />
                  <div className="h-2.5 w-20 bg-slate-100 dark:bg-slate-700 rounded animate-pulse" />
                </div>
                <div className="h-3.5 w-14 bg-slate-100 dark:bg-slate-700 rounded animate-pulse" />
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* Right column */}
      <div>
        <div className="px-4 pb-5 lg:px-0 mt-5 lg:mt-0">
          <div className="flex items-center justify-between mb-2">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500 lg:pt-0">Recent Transactions</p>
          </div>
          <div className="glass-card rounded-2xl overflow-hidden">
            <div className="p-4 space-y-3">
              {[1, 2, 3, 4, 5].map((i) => (
                <div key={i} className="flex items-center gap-3">
                  <div className="w-2.5 h-2.5 rounded-full bg-slate-200 dark:bg-slate-700 animate-pulse" />
                  <div className="flex-1 space-y-1">
                    <div className="h-3.5 w-36 bg-slate-200 dark:bg-slate-700 rounded animate-pulse" />
                    <div className="h-2.5 w-20 bg-slate-100 dark:bg-slate-700 rounded animate-pulse" />
                  </div>
                  <div className="h-3.5 w-14 bg-slate-200 dark:bg-slate-700 rounded animate-pulse" />
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}


export default function HomePage() {
  const router = useRouter();
  const { user } = useAuth();
  // D7: the session name alone is not reliable (empty, or an Apple relay
  // address's local part on a repeat sign-in — see lib/displayName.ts) —
  // read the profile's own full_name fresh here and prefer it, so the
  // greeting is right immediately after onboarding without waiting on a
  // session refresh. Read once per mount; onboarding itself already runs
  // before Home ever renders (AuthProvider renders it instead of the app
  // shell), so there is no "just finished onboarding this render" case to
  // race here.
  const [profileFullName, setProfileFullName] = useState<string | undefined>(undefined);
  // G488: false until the profile request has answered (or failed). Until then
  // the greeting shows a name placeholder rather than a guess.
  const [profileResolved, setProfileResolved] = useState(false);
  const [profileLoaded, setProfileLoaded] = useState(false);
  // The first name remembered from the last launch, read after mount so the
  // server render and the hydrating render agree. Replaced by the live answer.
  const [cachedFirstName, setCachedFirstName] = useState<string | undefined>(undefined);
  useEffect(() => {
    const apply = (p: UserProfile) => { setProfileFullName(p.full_name || undefined); setProfileLoaded(true); setProfileResolved(true); };
    cachedEndpoint(ENDPOINT.profile.key, () => api.getProfile(), { ttlMs: ENDPOINT.profile.ttlMs, onUpdate: apply }).then(apply).catch(() => setProfileResolved(true));
  }, []);
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- localStorage is only readable after mount
    setCachedFirstName(readCachedFirstName(typeof window === "undefined" ? null : window.localStorage, user?.email));
  }, [user?.email]);
  // A182: bank connections, for the 90-day reconfirmation prompt and the
  // plain reason on the reconnect strip.
  const [bankConnections, setBankConnections] = useState<Connection[]>([]);
  const nameSources = { fullName: profileFullName, sessionName: user?.name, email: user?.email };
  const displayName = resolveFullName(nameSources) ?? undefined;
  const resolvedFirstName = resolveDisplayName(nameSources) ?? undefined;
  // G488: before the profile answers, the remembered name wins over the session
  // name (which can differ from the profile's); after, the live answer is the
  // only source, so a genuinely nameless profile greets with no name at all.
  const firstName = profileLoaded ? resolvedFirstName : (cachedFirstName ?? resolvedFirstName);
  const nameResolved = profileResolved || firstName !== undefined;
  useEffect(() => {
    if (!profileLoaded) return;
    writeCachedFirstName(typeof window === "undefined" ? null : window.localStorage, user?.email, resolvedFirstName ?? null);
  }, [profileLoaded, resolvedFirstName, user?.email]);
  const { hideNetWorth, preferencesReady, payPeriodConfig, homePinnedWidget } = usePreferences();
  const { colours } = useColours();
  // Read once per render so every initializer/guard below sees the same
  // snapshot — see lib/homeCache.ts for what this cache is and why it's
  // there.
  // G488: a snapshot whose accounts request never completed (the 5s reveal
  // valve cached it mid-load) would read as "no accounts" on the next mount,
  // so only a snapshot with a settled accounts answer counts as warm.
  const rawHomeCache = getHomeCache();
  const homeCache = rawHomeCache && rawHomeCache.accountsStatus === "ready" ? rawHomeCache : null;
  const [accounts, setAccounts] = useState<Account[]>(homeCache?.accounts ?? []);
  const [investmentAccounts, setInvestmentAccounts] = useState<InvestmentAccount[]>(homeCache?.investmentAccounts ?? []);
  // Fed only by the lazy 90-day bulk fetch below, gated on homePinnedWidget —
  // the sole remaining consumer is the pinned chart widget via homeTxns.
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  // Recent Transactions' own small fetch, via the same GET /transactions/search
  // the /transactions hub uses (server-sorted across every source) — replaces
  // reading off the 90-day bulk fetch so the section paints without waiting
  // on it, and correction lands through TeachingSheet like everywhere else.
  const [recentTxns, setRecentTxns] = useState<Transaction[]>(homeCache?.recentTxns ?? []);
  const [recentPendingTxns, setRecentPendingTxns] = useState<Transaction[]>(homeCache?.recentPendingTxns ?? []);
  const [recentPendingTotal, setRecentPendingTotal] = useState(homeCache?.recentPendingTotal ?? 0);
  const [recentActivityError, setRecentActivityError] = useState<string | null>(homeCache?.recentActivityError ?? null);
  // Bumped once per loadData call (mount and every handleSync) — re-couples
  // the lazy bulk-fetch effect below to loadData without pulling the fetch
  // itself back into loadData's own body. See that effect's comment.
  const [bulkNonce, setBulkNonce] = useState(0);
  const [safeToSpend, setSafeToSpend] = useState<SafeToSpend | null>(homeCache?.safeToSpend ?? null);
  const upcomingState = useUpcomingUpdates();
  // Version floors travel with the two Home figures rather than with the
  // journal globally. A newer Planning receipt must not make an unrelated
  // warm Home snapshot look settled.
  const safeVersionRef = useRef<number | undefined>(responseDataVersion(homeCache?.safeToSpend));
  const todayVersionRef = useRef<number | undefined>(undefined);
  const [todayVersion, setTodayVersion] = useState<number | undefined>(undefined);
  // Cold-load-only initial value: `true` unless a warm `homeCache` snapshot
  // already exists (see that module-level cache's own doc comment), in
  // which case there is nothing to hold for and every gate below starts
  // pre-cleared.
  const [loading, setLoading] = useState(!homeCache);
  // Per-fetch skeleton gates: the Safe-to-Spend tile and the transactions
  // list each clear as soon as their OWN request settles — nothing waits on
  // the heavy 90-day transactions call (which no longer feeds this list at all).
  const [stsLoading, setStsLoading] = useState(!homeCache);
  const [stsError, setStsError] = useState(false);
  const [txLoading, setTxLoading] = useState(!homeCache);
  const [loadError, setLoadError] = useState(false);
  const [syncing, setSyncing] = useState(false);
  // G210: the server's first-sync state (idle / syncing / stalled / failed).
  // null until the first answer. Unknown status is not proof that the user
  // has no bank, especially while the accounts snapshot is still empty.
  const [syncStatus, setSyncStatus] = useState<SyncStatus | null>(null);
  const [syncStatusError, setSyncStatusError] = useState(false);
  const [firstSyncSettling, setFirstSyncSettling] = useState<SyncStatus | null>(null);
  const [syncRetrying, setSyncRetrying] = useState(false);
  const [syncError, setSyncError] = useState(false);
  // A retry inside a minute can be rate-limited. Keep that neutral feedback
  // beside the Safe-to-Spend recovery control rather than the removed header
  // sync action.
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  const refreshNoteTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  // G214: a sync retry that failed stays marked on the hero (the 6s
  // `syncError` flag above only drives the brief's own line), and the figure
  // time we dim to is captured when the refresh starts, before it moves.
  const [refreshFailed, setRefreshFailed] = useState(false);
  const [refreshAsOf, setRefreshAsOf] = useState<string | null>(null);
  const [selectedTx, setSelectedTx] = useState<Transaction | null>(null);
  // This sheet belongs to Home while it is open. It must not depend on the
  // transfer banner remaining visible: the final saved choice can make that
  // banner disappear before the person closes the sheet.
  const [transferReviewOpen, setTransferReviewOpen] = useState(false);
  const [transferReviewAccounts, setTransferReviewAccounts] = useState<Account[] | null>(null);
  // Shared store (lib/homePinnedAccounts.ts) — replaces this page's own
  // dedicated api.getPreferences() re-fetch (see that file's doc comment
  // for why a plain `usePreferences().rawPrefs` read isn't enough: it only
  // seeds once and never picks up a pin toggled by AccountsPage in the same
  // tab). Written-through by AccountsPage.togglePin, so a pin toggled there
  // shows up here without this page fetching anything itself.
  const pinnedIds = useHomePinnedAccounts();
  const { pinned: pinnedCards } = useHomePinnedCards();
  const [companionItems, setCompanionItems] = useState<CompanionItem[]>(homeCache?.companionItems ?? []);
  // Overspending is deliberately not seeded from Home's warm cache. The
  // server's current/fresh display gate is a moment-in-time decision, so a
  // Home revisit waits for the present /today response rather than reviving
  // a prior heads-up from memory.
  const [overspending, setOverspending] = useState<Overspending | null>(null);
  const [headsUpGrantedPeriod, setHeadsUpGrantedPeriod] = useState<string | null>(null);
  const headsUpClaimedPeriod = useRef<string | null>(null);
  const visibleOverspendingPeriod = useRef<string | null>(null);
  useLayoutEffect(() => {
    visibleOverspendingPeriod.current = overspending?.period.end ?? null;
  }, [overspending?.period.end]);
  // G110 — per-account headroom snapshot from the same GET /today response,
  // joined against `accounts` (above) by lib/spendFromAccount.ts to name
  // the best account to spend from under the Safe-to-Spend hero.
  const [accountEligibility, setAccountEligibility] = useState<Record<string, AccountEligibility> | undefined>(homeCache?.accountEligibility);
  // G148 — whether that GET /today actually arrived. The request's failure
  // is deliberately swallowed below (the spend-from rail is a supporting
  // figure, not a blocking failure, and an error toast for it would be
  // louder than the thing it is reporting), which is exactly why the
  // OUTCOME has to be recorded: without this, "the request failed" and "the
  // request succeeded with no account_eligibility on it" both arrived at
  // SafeToSpendCard as `undefined` and both rendered as nothing at all.
  const [todayStatus, setTodayStatus] = useState<TodayRequestStatus>(homeCache?.todayStatus ?? "loading");
  const [availabilityFresh, setAvailabilityFresh] = useState(false);
  // G488: true once GET /today has answered (or failed) at least once on this
  // mount or in the warm snapshot. Penny's line waits for it, and does not go
  // back to a skeleton on a later refresh.
  const [todaySettled, setTodaySettled] = useState(homeCache != null && homeCache.todayStatus !== "loading");
  // G148 re-review — what happened to the GET /accounts this mount issued.
  // NOT derived from the page-level `loading` flag: that initialises to
  // `!homeCache`, so a warm remount starts with it already false, before
  // this mount has requested anything, and the cached snapshot may hold an
  // empty `accounts` left by a cold load whose accounts request FAILED.
  // Reading "the list is settled" off that flag therefore asserted "no
  // current account has room" about a user who has bank accounts and whose
  // fetch merely broke. Owned by the mount and cached with its own outcome,
  // exactly like todayStatus above.
  const [accountsStatus, setAccountsStatus] = useState<TodayRequestStatus>(homeCache?.accountsStatus ?? "loading");
  // Fed by HomeBrief's onClearedChange (see BriefBodyProps.onClearedChange
  // in HomeBrief.tsx) — HomeBriefClearedRow is mounted here, below
  // SafeToSpendCard, as HomeBrief's own sibling rather than its child, so
  // the "cleared" row's derived state has to travel up via this callback
  // instead of just being rendered in place.
  const [clearedAdvice, setClearedAdvice] = useState<{ count: number; type: CompanionItem["type"] } | null>(null);
  // G115: the same dismissed-filtered item set that renders MoveCard reports
  // whether a cover move is actually visible above Safe to Spend. This keeps
  // the reconciliation sentence accurate after "Hide on Home" as well as on
  // first paint.
  const [coverMoveVisible, setCoverMoveVisible] = useState(false);
  const [coverMoveReserves, setCoverMoveReserves] = useState<Record<string, number>>({});
  const [coverMoveDestinations, setCoverMoveDestinations] = useState<Record<string, string[]>>({});
  const onCoverMoveVisibleChange = useCallback((visible: boolean, reserves: Record<string, number> = {}, destinations: Record<string, string[]> = {}) => {
    setCoverMoveVisible(visible);
    setCoverMoveReserves(reserves);
    setCoverMoveDestinations(destinations);
  }, []);
  // A manual sync can overlap the mount fetch. Only the most recently started
  // request may commit values, so an older calculation can never overwrite a
  // newer post-sync verdict.
  const loadRequestRef = useRef(0);
  const upcomingRefreshRef = useRef(0);
  const homeMountedRef = useRef(true);
  useEffect(() => {
    homeMountedRef.current = true;
    return () => { homeMountedRef.current = false; };
  }, []);

  const acceptSafeToSpend = useCallback((value: SafeToSpend, epoch = upcomingUpdates.snapshot().epoch) => {
    if (!upcomingUpdates.accepts("safe-to-spend", value, epoch)) return false;
    const version = responseDataVersion(value);
    if ((version === undefined && safeVersionRef.current !== undefined) || (version !== undefined && safeVersionRef.current !== undefined && version < safeVersionRef.current)) return false;
    if (version !== undefined) safeVersionRef.current = version;
    setSafeToSpend(value);
    return true;
  }, []);

  const acceptToday = useCallback((value: Awaited<ReturnType<typeof api.getToday>>, epoch = upcomingUpdates.snapshot().epoch) => {
    if (!upcomingUpdates.accepts("today", value, epoch)) return false;
    const version = responseDataVersion(value);
    if ((version === undefined && todayVersionRef.current !== undefined) || (version !== undefined && todayVersionRef.current !== undefined && version < todayVersionRef.current)) return false;
    if (version !== undefined) {
      todayVersionRef.current = version;
      setTodayVersion(version);
    }
    setCompanionItems(value.items);
    setAccountEligibility(value.account_eligibility ?? undefined);
    setOverspending(value.overspending ?? null);
    setTodayStatus("ready");
    setTodaySettled(true);
    setAvailabilityFresh(true);
    return true;
  }, []);

  // ── Full-page loading hold ───────────────────────────────────────────
  // The owner's call: hold the whole page until Home has settled, then
  // reveal the finished layout in one go, rather than letting each section
  // insert itself independently and shove the content the user is already
  // reading down the page. `pageReady` gates a single top-level
  // skeleton-vs-real-tree swap in the JSX below; nothing inside the real
  // tree's own conditional rendering changes, since it's mounted (fetching
  // normally, so the three self-fetching strips below can report in) but
  // hidden the whole time it isn't shown, and revealed with a plain
  // display toggle — no transition, no stagger, no fade (see req: no
  // visibility-gating animation on the reveal).
  const [pageReady, setPageReady] = useState(!!homeCache);
  // Readiness inputs this page cannot see on its own: UpcomingBillsStrip and
  // HomeInsightSpotlight each run their own fetch. Each calls the onReady
  // prop wired below exactly once, in a `finally`, on both success and
  // failure, and never again on a later revalidation (retry, resync,
  // dismiss-and-reload) — see each file's own onReady wiring.
  // (G169: ThisMonthStrip — Home's "Last month" strip — was the third of
  // these three self-fetching children; removed as a duplicate of the
  // month-closed card, and `monthReady` removed with it rather than left
  // wired to a callback nothing calls again, which would have held
  // `allSettled` below hostage to the 5000ms release valve on every cold
  // load.)
  const [transfersReady, setTransfersReady] = useState(!!homeCache);
  const onTransfersReady = useCallback(() => setTransfersReady(true), []);
  const [billsReady, setBillsReady] = useState(!!homeCache);
  const [spotlightReady, setSpotlightReady] = useState(!!homeCache);
  const onBillsReady = useCallback(() => setBillsReady(true), []);
  const onSpotlightReady = useCallback(() => setSpotlightReady(true), []);
  // Guards `reveal` below to a single call per mount — a warm mount starts
  // this (and `pageReady`) already true, so the readiness effect and the
  // timeout effect underneath both become instant no-ops for it.
  const revealedRef = useRef(!!homeCache);
  const reveal = useCallback(() => {
    if (revealedRef.current) return;
    revealedRef.current = true;
    setPageReady(true);
  }, []);
  // Every readiness input, ANDed together: HomePage's own primary fetches
  // (`loading` — accounts/investments/companion-items/recent-txns, see
  // loadData below — plus `stsLoading` and `txLoading`, which clear
  // independently of `loading` for their own tiles) and the transfer check and two other
  // self-fetching children's onReady signals (G169 removed the third,
  // ThisMonthStrip/`monthReady`, along with the strip itself). If any one
  // of these never resolves (several of the underlying fetches already
  // swallow errors with `.catch(() => {})`), this effect simply never
  // fires — that's what the timeout effect below exists to cover.
  useEffect(() => {
    if (revealedRef.current) return;
    const allSettled = !loading && !stsLoading && !txLoading && billsReady && spotlightReady && transfersReady;
    if (allSettled) reveal();
  }, [loading, stsLoading, txLoading, billsReady, spotlightReady, transfersReady, reveal]);
  // Non-negotiable release valve: whatever hasn't arrived within 5000ms of
  // this mount is shown as-is (its own section falls back to its existing
  // inner skeleton/empty state) rather than leaving the user stuck on the
  // full-page skeleton indefinitely. No-op on a warm mount (revealedRef
  // already true).
  useEffect(() => {
    if (revealedRef.current) return;
    const t = setTimeout(reveal, 5000);
    return () => clearTimeout(t);
  }, [reveal]);
  // Keeps the module-level warm-paint cache current for the next mount —
  // only once this mount has itself completed a settle (guarded on
  // `revealedRef.current`), so a rapid double back-navigation during the
  // very first cold load can never seed the cache with empty/default data.
  useEffect(() => {
    if (!revealedRef.current || accountsStatus !== "ready") return;
    setHomeCache({ accounts, investmentAccounts, safeToSpend, companionItems, accountEligibility, todayStatus, accountsStatus, recentTxns, recentPendingTxns, recentPendingTotal, recentActivityError });
  }, [accounts, investmentAccounts, safeToSpend, companionItems, accountEligibility, todayStatus, accountsStatus, recentTxns, recentPendingTxns, recentPendingTotal, recentActivityError]);

  // G425: `allowCache` is passed ONLY by the mount effect. Every other caller
  // (pull-to-refresh, the sync button and its polls, retries, app-unlock, the
  // review sheet's onChanged) omits it and so always refetches. With it, a
  // payload younger than its TTL is reused with no request, and an older one
  // paints immediately then revalidates in the background, replacing the view
  // only when it changed (lib/endpointCache.ts).
  const loadData = useCallback(async (opts?: { allowCache?: boolean }) => {
    const allowCache = opts?.allowCache === true;
    const force = !allowCache;
    const requestId = ++loadRequestRef.current;
    // A cached payload must render immediately: do not reset the status flags
    // to "loading" when we are about to serve the same data from the cache.
    const warmToday = allowCache && peekEndpoint(ENDPOINT.today.key) !== undefined;
    const warmAccounts = allowCache && getHomeCache()?.accountsStatus === "ready";
    setLoadError(false);
    setStsError(false);
    // G148: a retry or a manual sync is a fresh attempt, so the spend-from
    // rail goes back to its quiet in-flight state rather than keeping a
    // stale "we could not check" line on screen. Any eligibility already
    // held is untouched, so a warm rail does not blink out while refreshing.
    if (!warmToday) {
      setTodayStatus("loading");
      setAvailabilityFresh(false);
    }
    if (!warmAccounts) setAccountsStatus("loading");
    try {
      // Fire the fast calls all in parallel and set each state as its own
      // promise resolves. The Safe-to-Spend tile and brief never wait for
      // siblings, and Recent Transactions gets its own small search-endpoint
      // request here instead of reading off the heavy 90-day bulk fetch
      // (that one is now lazy — see the homePinnedWidget effect below).
      const live = (fn: () => void) => { if (requestId === loadRequestRef.current) fn(); };
      const accsP = getAccountsCached(force);
      const invP = cachedEndpoint(ENDPOINT.investmentAccounts.key, () => api.getInvestmentAccounts(), { force, ttlMs: ENDPOINT.investmentAccounts.ttlMs, onUpdate: (v) => live(() => setInvestmentAccounts(v)) });
      const safeP = cachedEndpoint(ENDPOINT.safeToSpend.key, () => api.safeToSpend(), { force, ttlMs: ENDPOINT.safeToSpend.ttlMs, onUpdate: (v) => live(() => acceptSafeToSpend(v)) });
      const todayP = cachedEndpoint(ENDPOINT.today.key, () => api.getToday(), { force, ttlMs: ENDPOINT.today.ttlMs, onUpdate: (v) => live(() => acceptToday(v)) });
      // Awaited with the rest below so the page never settles (and
      // isFreshUser is never computed) against a stale "idle".
      const syncP = cachedEndpoint(ENDPOINT.syncStatus.key, () => api.getSyncStatus(), { force: true })
        .then((v) => live(() => { setSyncStatus(v); setSyncStatusError(false); }))
        .catch(() => live(() => setSyncStatusError(true)));
      // Over-fetch to 12 rather than 6: the micro-pot-shuffle filter below
      // (round-ups, penny transfers) can drop rows, and asking the server
      // for exactly 6 could leave fewer than 6 on screen after filtering.
      const recentTxP = cachedEndpoint(ENDPOINT.recentTransactions.key, () => api.transactionsSearch({ page: 1, page_size: 12, activity_order: true }), {
        force,
        ttlMs: ENDPOINT.recentTransactions.ttlMs,
        onUpdate: (r) => live(() => {
          setRecentTxns(r.items);
          setRecentPendingTxns(r.pending_items ?? []);
          setRecentPendingTotal(r.pending_total ?? 0);
          setRecentActivityError(null);
        }),
      });
      // This is where the old code kicked off the 90-day bulk fetch
      // directly. It's lazy now (see the homePinnedWidget effect below), but
      // every loadData call — mount and every sync retry — still needs to
      // trigger a refresh of it when the widget is pinned, so bump the nonce
      // that effect is keyed on instead of awaiting the fetch here.
      // G425: an explicit refresh also re-reads the transfers count.
      if (force) invalidateMiscategorisedCount();
      setBulkNonce((n) => n + 1);

      invP.then((v) => {
        if (requestId === loadRequestRef.current) setInvestmentAccounts(v);
      }).catch(() => {});
      safeP
        .then((v) => {
          if (requestId === loadRequestRef.current) {
            if (acceptSafeToSpend(v)) setStsError(false);
          }
        })
        .catch(() => {
          if (requestId === loadRequestRef.current) setStsError(true);
        })
        .finally(() => {
          if (requestId === loadRequestRef.current) setStsLoading(false);
        });
      todayP
        .then((v) => {
          // account_eligibility may genuinely be undefined (payload older
          // than G110): acceptToday records "ready" alongside it, see
          // `todayStatus` above and lib/spendFromAccount.ts.
          if (requestId === loadRequestRef.current) acceptToday(v);
        })
        .catch(() => {
          // Still swallowed on purpose: Home has its own load-error path
          // for the things that must block, and the brief/rail are not
          // among them. G148 only makes the failure VISIBLE where it
          // matters, as a distinct spend-from state rather than as a toast.
          if (requestId === loadRequestRef.current) { setTodayStatus("failed"); setTodaySettled(true); }
        });
      recentTxP
        .then((r) => {
          if (requestId !== loadRequestRef.current) return;
          setRecentTxns(r.items);
          setRecentPendingTxns(r.pending_items ?? []);
          setRecentPendingTotal(r.pending_total ?? 0);
          setRecentActivityError(null);
        })
        .catch(() => {
          if (requestId !== loadRequestRef.current) return;
          setRecentTxns([]);
          setRecentPendingTxns([]);
          setRecentPendingTotal(0);
          setRecentActivityError("Recent activity could not be loaded.");
        })
        .finally(() => { if (requestId === loadRequestRef.current) setTxLoading(false); });
      // Write-through for BottomNav's Penny dot (see lib/paydayWindow.ts) —
      // Home already fetches both of these for its own brief, so once they
      // resolve, hand the same boolean to the nav's cache instead of letting
      // its hook fire a redundant copy of the same two requests.
      Promise.all([todayP, safeP])
        .then(([today, sts]) => {
          if (requestId !== loadRequestRef.current) return;
          const hasLivePlan = today.items.some((i) => i.type === "payday_plan");
          writePaydayDotCache(isPaydayWindowActive({
            hasLivePlan,
            daysUntilPayday: sts.status === "ok" ? sts.days_until_payday : null,
          }));
        })
        .catch(() => {});

      let loadedAccounts: Account[] = [];
      try {
        loadedAccounts = await accsP;
        if (requestId !== loadRequestRef.current) return;
        setAccounts(loadedAccounts);
        setAccountsStatus("ready");
      } catch {
        if (requestId !== loadRequestRef.current) return;
        // Recorded as well as surfaced: `loadError` hides this whole card on
        // THIS mount, but it is a fresh `useState` false on the next one,
        // whereas the cached snapshot's empty `accounts` survives. Without
        // the status travelling with it, that next mount reads the empty
        // list as a settled answer.
        setAccountsStatus("failed");
        setLoadError(true);
        return;
      }

      // Let the remaining fast calls settle, then clear the page-level
      // skeletons. recentTxP and safeP each clear their own skeleton
      // (txLoading, stsLoading) independently as they settle, above.
      await Promise.allSettled([invP, safeP, todayP, recentTxP, syncP]);
      if (requestId !== loadRequestRef.current) return;
      setLoading(false);
    } catch {}
    finally {
      if (requestId !== loadRequestRef.current) return;
      setLoading(false);
      setStsLoading(false);
      // Belt-and-braces: if an early exit lands us here before recentTxP was
      // ever created, its own .finally above never
      // runs and this skeleton would otherwise be stuck on forever.
      setTxLoading(false);
    }
  }, [acceptSafeToSpend, acceptToday]);

  // G146 review fix 3 (2026-09-28): handleTxUpdated below used to call the
  // whole loadData() to pick up a correction — 5 requests (accounts,
  // investments, safeToSpend, today, recentTxns) fired for a write that
  // touches none of the first three. This refetches ONLY GET /today, the
  // one call a category correction can actually move: companionItems (the
  // Home brief) and accountEligibility both come off it. Deliberately
  // does NOT set `todayStatus("loading")` first the way loadData()'s own
  // today branch does on mount/retry/sync (loadData DOES set loading
  // states — todayStatus and accountsStatus both go to "loading" at its
  // top; an earlier version of this comment claimed otherwise, which was
  // wrong) — that reset exists so a RETRY after a failure visibly goes
  // back to "checking" instead of leaving a stale "we could not check"
  // line on screen, which does not apply here: this is a routine
  // background refresh after an unrelated write succeeded, not a retry,
  // so it should be invisible unless it actually changes something.
  // Reuses loadRequestRef, the same "last request wins" guard loadData's
  // own today branch uses, so a loadData() or another refetchToday() call
  // landing after this one makes this one's response a no-op instead of a
  // stale overwrite.
  const refetchToday = useCallback(() => {
    const requestId = ++loadRequestRef.current;
    setAvailabilityFresh(false);
    // G425: an explicit refresh, always a network read (and it refreshes the cache).
    cachedEndpoint(ENDPOINT.today.key, () => api.getToday(), { force: true })
      .then((v) => {
        if (requestId !== loadRequestRef.current) return;
        acceptToday(v);
      })
      .catch(() => {
        if (requestId === loadRequestRef.current) setTodayStatus("failed");
      });
  }, [acceptToday]);

  // A page can mount from its warm cache while an editor elsewhere has already
  // accepted a newer financial snapshot.  Seed only forward from that shared
  // snapshot; it is never a reason to replace a newer displayed figure.
  useEffect(() => {
    const safe = upcomingUpdates.latest<SafeToSpend>("safe-to-spend");
    if (safe) acceptSafeToSpend(safe, upcomingState.epoch);
    const today = upcomingUpdates.latest<Awaited<ReturnType<typeof api.getToday>>>("today");
    if (today) acceptToday(today, upcomingState.epoch);
  }, [upcomingState.revision, upcomingState.epoch, acceptSafeToSpend, acceptToday]);

  const retryUpcomingFigures = useCallback(() => {
    const epoch = upcomingUpdates.snapshot().epoch;
    const request = ++upcomingRefreshRef.current;
    void Promise.all([api.safeToSpend(), api.getToday()])
      .then(([safe, today]) => {
        if (!homeMountedRef.current || request !== upcomingRefreshRef.current || epoch !== upcomingUpdates.snapshot().epoch) return;
        if (acceptSafeToSpend(safe, epoch)) setStsError(false);
        acceptToday(today, epoch);
      })
      .catch(() => { if (homeMountedRef.current && request === upcomingRefreshRef.current) setStsError(true); });
  }, [acceptSafeToSpend, acceptToday]);

  const upcomingRevisionRef = useRef(upcomingState.revision);
  useEffect(() => {
    if (upcomingRevisionRef.current === upcomingState.revision) return;
    upcomingRevisionRef.current = upcomingState.revision;
    const epoch = upcomingState.epoch;
    const request = ++upcomingRefreshRef.current;
    let cancelled = false;
    void (async () => {
      try {
        // A begin may be followed by several acknowledgements.  Revalidate
        // once the journal has no sending operation, never while a write can
        // still move the version floor.
        if (!await upcomingUpdates.waitForWrites(epoch) || cancelled || !homeMountedRef.current || request !== upcomingRefreshRef.current) return;
        const [safe, today] = await Promise.all([api.safeToSpend(), api.getToday()]);
        if (cancelled || !homeMountedRef.current || request !== upcomingRefreshRef.current || epoch !== upcomingUpdates.snapshot().epoch) return;
        if (acceptSafeToSpend(safe, epoch)) setStsError(false);
        acceptToday(today, epoch);
      } catch {
        // Keep the last verified figures.  SafeToSpendCard already has the
        // approved warm-error treatment with a retry, rather than a skeleton.
        if (!cancelled && homeMountedRef.current && request === upcomingRefreshRef.current) setStsError(true);
      }
    })();
    return () => { cancelled = true; };
  }, [upcomingState.revision, upcomingState.epoch, acceptSafeToSpend, acceptToday]);

  // The server atomically decides whether this device gets the one Home
  // heads-up. The ref makes React strict-mode's development effect replay a
  // no-op locally, while a successful grant remains visible for this mount
  // even if a revalidation subsequently reports `heads_up_seen`.
  const acknowledgeOverspending = useCallback(async () => {
    if (!overspending) throw new Error("No current overspending reading");
    await api.recordOverspendingOneOff(overspending.period.end);
    setHeadsUpGrantedPeriod(null);
    invalidateVerdictCache();
    invalidateEndpoint(ENDPOINT.today.key);
    clearHomeCache();
    refetchToday();
  }, [overspending, refetchToday]);

  useEffect(() => { void loadData({ allowCache: true }); }, [loadData]);

  // A121: the app-lock request gate (lib/api.ts) refuses any of the fetches
  // above while the biometric lock is engaged. Nothing here currently
  // refetches on a background/foreground cycle by itself (this data simply
  // survives backgrounding, since BiometricLock never unmounts `{children}`)
  // — but a call that DID happen to fire while locked (this effect re-running
  // for an unrelated reason, a manual sync mid-lock) would otherwise be
  // refused and never retried. Reload once biometric unlock actually
  // succeeds, so Home is never left showing stale or failed data past that
  // point.
  useEffect(() => {
    function onUnlocked() {
      loadData();
    }
    window.addEventListener(APP_LOCK_UNLOCKED_EVENT, onUnlocked);
    return () => window.removeEventListener(APP_LOCK_UNLOCKED_EVENT, onUnlocked);
  }, [loadData]);

  // Tour readiness: `loading` only clears once accsP (estate section) and
  // safeP (hero) have both settled (see loadData above), so it already
  // covers both anchors below — no need to also gate on stsLoading/txLoading.
  // Also gated on `pageReady`: the anchored elements live in the real tree,
  // which stays display:none until the page-level hold releases (see
  // `pageReady` above), so they aren't actually painted before then even
  // once `loading` itself has cleared.
  useTutorialReady("home", pageReady && !loading);

  // Spend's verdict is the page's critical-path request and can take longer
  // than the route bundle itself on a cold visit. Home is the usual entry
  // point, so warm that existing 90-second cache only after Home has painted
  // and the browser is idle. The shared in-flight cache deduplicates this if
  // the user opens Spend while the warm-up is still running.
  useEffect(() => {
    if (!pageReady || !user?.email) return;

    router.prefetch("/spend");
    let cancelled = false;
    const warmSpend = () => {
      if (!cancelled) void fetchVerdictData(0).catch(() => {});
    };

    const idleApi = window as unknown as {
      requestIdleCallback?: (callback: IdleRequestCallback, options?: IdleRequestOptions) => number;
      cancelIdleCallback?: (handle: number) => void;
    };
    if (typeof idleApi.requestIdleCallback === "function") {
      const idleId = idleApi.requestIdleCallback(warmSpend, { timeout: 2500 });
      return () => {
        cancelled = true;
        idleApi.cancelIdleCallback?.(idleId);
      };
    }

    const timerId = window.setTimeout(warmSpend, 1200);
    return () => {
      cancelled = true;
      window.clearTimeout(timerId);
    };
  }, [pageReady, router, user?.email]);

  // The 90-day bulk fetch (transactions state) now feeds only the opt-in
  // pinned chart widget below, via homeTxns — Recent Transactions has its
  // own small fetch above. Deferred to its own effect, keyed on
  // homePinnedWidget, so the common case (nothing pinned) never pays for a
  // 90-day fetch across every account. homePinnedWidget comes from
  // usePreferences() and can arrive after first paint (it fetches
  // /preferences once, async), so this effect re-fires whenever the value
  // changes rather than running once on mount — it no-ops while unset.
  // bulkNonce is what re-couples this fetch to loadData/handleSync: it's
  // bumped once per loadData call, so a sync retry still refreshes the
  // pinned widget's data exactly as it did before this fetch was pulled out
  // of loadData's own body — while an unpinned widget still costs nothing,
  // since the guard below returns before the fetch (or any nonce bump from
  // this effect itself) can happen.
  useEffect(() => {
    if (!homePinnedWidget) return;
    let cancelled = false;
    api.allTransactions(90)
      .then((v) => { if (!cancelled) setTransactions(v); })
      .catch(() => {});
    return () => { cancelled = true; };
  }, [homePinnedWidget, bulkNonce]);

  const [stickyHeaderVisible, setStickyHeaderVisible] = useState(false);
  const greetingRef = useRef<HTMLDivElement>(null);
  const syncErrorTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  async function handleSync() {
    setRefreshAsOf(safeToSpend && safeToSpend.status === "ok" ? safeToSpend.last_synced ?? null : null);
    setRefreshFailed(false);
    setSyncing(true);
    setSyncError(false);
    if (syncErrorTimerRef.current) clearTimeout(syncErrorTimerRef.current);
    try {
      await api.syncAll();
      // A sync can change account balances/status and pull in new
      // transactions, which can move the verdict/money-shape/signals
      // figures too, not just the transactions and accounts caches this
      // used to clear alone (G138: that narrower pair was the same class
      // of gap that left a deleted account's transaction on Spend until a
      // hard refresh) — otherwise loadData()'s accsP could still serve the
      // pre-sync snapshot for up to the rest of its 60s TTL, and a Spend
      // visit straight after a sync could still read the pre-sync verdict.
      invalidateAllAccountData();
      await loadData();
    } catch (e) {
      if (e instanceof ApiError && e.status === 429) {
        setRefreshNote("Refreshed less than a minute ago");
        if (refreshNoteTimerRef.current) clearTimeout(refreshNoteTimerRef.current);
        refreshNoteTimerRef.current = setTimeout(() => setRefreshNote(null), 4000);
      } else {
        setRefreshFailed(true);
        setSyncError(true);
        syncErrorTimerRef.current = setTimeout(() => setSyncError(false), 6000);
      }
    } finally {
      setSyncing(false);
    }
  }

  useEffect(() => {
    return () => {
      if (syncErrorTimerRef.current) clearTimeout(syncErrorTimerRef.current);
      if (refreshNoteTimerRef.current) clearTimeout(refreshNoteTimerRef.current);
    };
  }, []);

  // G210/G214: one poll for every sync Home can show. While the server says a
  // sync is running or stalled, ask every 3s (15s once stalled); paused while
  // the tab is hidden and never overlapping a request still in flight. When
  // it turns idle the data has landed: drop every account-derived cache and
  // reload Home once. Failed does not poll (nothing is running); Try again
  // restarts it.
  const syncPollDelay = pollDelayMs(syncStatus?.state);
  const syncInFlightRef = useRef(false);
  const syncStatusRef = useRef<SyncStatus | null>(null);
  syncStatusRef.current = syncStatus;
  useEffect(() => {
    if (syncPollDelay == null) return;
    let cancelled = false;
    const id = setInterval(async () => {
      if (!shouldPollTick({ visible: document.visibilityState === "visible", inFlight: syncInFlightRef.current, cancelled })) return;
      syncInFlightRef.current = true;
      try {
        const next = await api.getSyncStatus();
        if (cancelled) return;
        if (next.state === "idle") {
          cancelled = true;
          if (syncStatusRef.current?.first_sync) setFirstSyncSettling(syncStatusRef.current);
          invalidateAllAccountData();
          await loadData();
          setFirstSyncSettling(null);
        }
        setSyncStatus(next);
      } catch {} finally {
        syncInFlightRef.current = false;
      }
    }, syncPollDelay);
    return () => { cancelled = true; clearInterval(id); };
  }, [syncPollDelay, loadData]);

  // G214: coming back to the tab re-asks once, so a background sync that
  // started (or finished) while Home was hidden shows without waiting for the
  // next interval.
  useEffect(() => {
    const onVisible = async () => {
      if (document.visibilityState !== "visible" || syncInFlightRef.current) return;
      syncInFlightRef.current = true;
      try {
        const next = await api.getSyncStatus();
        const wasRunning = syncStatusRef.current != null && syncStatusRef.current.state !== "idle";
        if (wasRunning && next.state === "idle") {
          if (syncStatusRef.current?.first_sync) setFirstSyncSettling(syncStatusRef.current);
          invalidateAllAccountData();
          await loadData();
          setFirstSyncSettling(null);
        }
        setSyncStatus(next);
      } catch {} finally {
        syncInFlightRef.current = false;
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, [loadData]);

  async function handleSyncRetry() {
    setSyncRetrying(true);
    setRefreshFailed(false);
    try {
      await api.syncAccounts();
    } catch {}
    try {
      const next = await api.getSyncStatus();
      if (next.state === "idle") {
        if (syncStatusRef.current?.first_sync) setFirstSyncSettling(syncStatusRef.current);
        invalidateAllAccountData();
        await loadData();
        setFirstSyncSettling(null);
      }
      setSyncStatus(next);
    } catch {}
    setSyncRetrying(false);
  }

  useEffect(() => {
    if (typeof window === "undefined") return;
    const el = greetingRef.current;
    if (!el) return;
    const obs = new IntersectionObserver(
      ([entry]) => setStickyHeaderVisible(!entry.isIntersecting),
      { threshold: 0, rootMargin: "0px" }
    );
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  function handleTxUpdated(updated: Pick<Transaction, "id" | "category">, additionalIds?: string[]) {
    const patch = (prev: Transaction[]) =>
      prev.map((t) => {
        if (t.id === updated.id) return { ...t, category: updated.category };
        if (additionalIds?.includes(t.id)) return { ...t, category: updated.category };
        return t;
      });
    // `transactions` still feeds the pinned chart widget below; `recentTxns`
    // is what this screen's own Recent Transactions row actually renders —
    // both need the correction so it's visible immediately, wherever it's read.
    if (updated.category !== undefined) {
      setTransactions(patch);
      setRecentTxns(patch);
    }
    // G146: TeachingSheet.tsx's notifyUpdated already cleared lib/
    // homeCache.ts's module-scope snapshot before calling this (the shared
    // invalidator in lib/cacheInvalidation.ts), so the NEXT mount of this
    // page reads a cold cache and refetches — but this mount is already
    // live and its own `companionItems`/`accountEligibility` state (the
    // Home brief) is not one of the two lists patched above, so it would
    // otherwise keep painting the pre-correction cards until the user
    // navigates away and back. `refetchToday()` (declared above, next to
    // loadData) is the narrow fix (2026-09-28 review): it refetches only
    // GET /today, not the full loadData() this used to call, which also
    // re-requested accounts/investments/safeToSpend for no reason a
    // category correction ever changes those.
    refetchToday();
  }

  const openTransferReview = useCallback(() => {
    setTransferReviewOpen(true);
    // Home usually already has this list from loadData. Refresh it in the
    // background for a direct early tap; a failed refresh still leaves the
    // sheet usable with Home's current account labels instead of stranding
    // the user on an intermediate loading page.
    void getAccountsCached()
      .then(setTransferReviewAccounts)
      .catch(() => setTransferReviewAccounts(accounts));
  }, [accounts]);

  // Spending totals are home-currency only; the recent list still shows
  // foreign-currency transactions with their own symbol
  const homeTxns = useMemo(
    () => transactions.filter(t => isHomeCurrency(t.currency)),
    [transactions]
  );

  // Micro pot-shuffles (round-ups, penny transfers) aren't "activity" worth
  // a slot on the home screen — this is why recentTxns over-fetches 12
  // above, so 6 real rows usually survive this filter.
  const recent = recentTxns
    .filter(t => !(t.category === "Transfer" && t.amount < 1))
    .slice(0, 6);

  // Top picks: the user's pins, then autofill with the biggest balances.
  // Expired connections no longer jump this queue: the reconnect strip at
  // the top of Home already owns that action and account rows only carry a
  // small status dot.
  const topPickAccounts = useMemo(() => {
    const picks: Account[] = [];
    const seen = new Set<string>();
    const add = (a?: Account) => { if (a && !seen.has(a.id)) { seen.add(a.id); picks.push(a); } };
    pinnedIds.forEach(id => add(accounts.find(a => a.id === id)));
    const isSavings = (a: Account) => (a.subtype ?? "").toLowerCase().includes("saving");
    const isCredit  = (a: Account) => a.type.toLowerCase().includes("credit") || (a.subtype ?? "").toLowerCase().includes("credit");
    const current = accounts.filter(a => !isSavings(a) && !isCredit(a)).sort((x, y) => y.balance - x.balance);
    const savings = accounts.filter(isSavings).sort((x, y) => y.balance - x.balance);
    for (const a of [...current, ...savings]) { if (picks.length >= 3) break; add(a); }
    return picks.slice(0, 3);
  }, [accounts, pinnedIds]);

  // G106 (2026-09-18): the single investment slot below must honour a pin
  // the same way topPickAccounts does for bank accounts — `home_pinned_accounts`
  // is one flat list of ids shared across every account kind (AccountsPage's
  // "Pin to Home" control on an investment row writes to it via the same
  // togglePin as a bank row), but the slot used to render unconditionally
  // via `investmentAccounts.slice(0, 1)`, so pinning an ISA never changed
  // what Home showed: the array's first entry (typically the SIPP) always
  // won. A pinned investment now wins the slot; with no pin, or a pin that
  // doesn't resolve to an investment the user still holds, this falls back
  // to the previous behaviour (the first entry) so nothing regresses for a
  // user who has never pinned an investment.
  const topPickInvestment = useMemo(
    () => investmentAccounts.find((inv) => pinnedIds.includes(inv.id)) ?? investmentAccounts[0],
    [investmentAccounts, pinnedIds],
  );

  // G110 — surfaced, not computed: joins the per-account headroom snapshot
  // (accountEligibility, off the same GET /today the companion brief
  // already uses) against the account list already fetched above.
  const spendFrom = useMemo(
    // G148: `todayStatus` travels with the snapshot so SafeToSpendCard can
    // tell an in-flight request from a failed one from a successful one that
    // carried no eligibility at all. All three used to arrive here as
    // `undefined` and render as nothing.
    //
    // `accountsStatus` is the separate signal for what happened to the
    // account list itself. An empty list means three different things (not
    // back, failed, genuinely empty) and only the last one licenses the
    // "no current account has room" claim, so the status travels rather
    // than a boolean derived from a page-level loading flag.
    () => bestSpendAccount(accountEligibility, accounts, todayStatus, accountsStatus),
    [accountEligibility, accounts, todayStatus, accountsStatus],
  );

  // Fetched only when something needs it: the prompt gate is on (the flag rides
  // on the existing /sync/status payload, absent when off) or a bank has
  // expired and may carry a plain reason. Otherwise Home makes no extra request.
  const needsConnections = Boolean(syncStatus?.reconfirm_prompt_enabled) || accounts.some((a) => a.status === "expired");
  useEffect(() => {
    if (!needsConnections) return;
    let cancelled = false;
    api.connections().then((c) => { if (!cancelled) setBankConnections(c); }).catch(() => {});
    return () => { cancelled = true; };
  }, [needsConnections]);

  const expiredProviders = useMemo(() => {
    const grouped = new Map<string, { provider: string; provider_id?: string; source?: string; account_count: number; reason?: string | null }>();
    for (const a of accounts) {
      if (a.status !== "expired") continue;
      const source = (a as Account & { source?: string }).source;
      const key = `${source ?? "bank"}:${a.provider_id ?? a.provider}`;
      const existing = grouped.get(key);
      const reason = bankConnections.find((c) => c.connection_id === a.connection_id)?.failure_reason ?? null;
      if (existing) {
        existing.account_count += 1;
        if (!existing.reason && reason) existing.reason = reason;
      } else grouped.set(key, { provider: a.provider, provider_id: a.provider_id, source, account_count: 1, reason });
    }
    return [...grouped.values()];
  }, [accounts, bankConnections]);
  const providerHealth = useProviderHealth(expiredProviders.length > 0);
  // G457: the same list the reconnect banner renders, named the same way.
  const reconnectNames = useMemo(() => expiredProviders.map(reconnectProviderLabel), [expiredProviders]);

  // A67: reconnect REPAIRS one named connection, so it must go back to the
  // provider that owns that consent — sending an expired TrueLayer account
  // to Finexer would create a second, duplicate connection rather than
  // revive the dead one. `isLegacyBankSource` resolves a missing `source` to
  // the legacy provider, which is the backend's own convention (see that
  // function's doc comment for the evidence); it is always false in a
  // production build, so this reduces to "always Finexer" there.
  //
  // What A67 actually fixed here was NOT this branch, which was already
  // right. It was the zero-argument `handleReconnect()` behind the
  // fresh-user "Connect a bank": with no account to reason about it fell
  // through the same else and started a TrueLayer consent for a brand new
  // user. That call site no longer exists — the fresh-user card opens the
  // Finexer bank picker instead, so a provider is always chosen.
  async function handleReconnect(providerId?: string, source?: string) {
    const legacy = isLegacyBankSource(source);
    // A67: a Finexer connect link needs a provider. `finexerConnectLink(undefined)`
    // reaches `create_consent(provider=None)`, which POSTs /consents with
    // only `customer` and `return_url` — a shape nothing in this codebase
    // verifies Finexer accepts, and which `test_finexer_link.py` only
    // proves we can PASS, because it mocks `create_consent` itself. A null
    // provider is reachable, not hypothetical: `truelayer_sync.py:347/401`
    // write `acc.get("provider", {}).get("provider_id")` and
    // `finexer_sync.py:623` writes a nullable `provider_code`, so an
    // upstream payload that omits it stores None, and `ReconnectProvider`
    // types `provider_id` optional all the way through. No live account on
    // UAT is in that state today, but "no live example yet" is not a
    // guarantee. So rather than document the hole, close it: fall back to
    // the bank picker and let the user name their bank. The legacy branch
    // needs no such guard, `/auth/truelayer/link` with no provider is a
    // supported shape that shows TrueLayer's own chooser.
    if (!legacy && !providerId) {
      setShowBankPicker(true);
      return;
    }
    // A191: the shared launcher, so the consent opens in the in-app browser on
    // native (a bank that hands off to its own app, like Chase, can then
    // complete). The return is handled app-wide by DeepLinkHandler.
    const result = await startConsent({ providerId, legacy });
    if (!result.ok && !result.busy) {
      void noticeSheet({ title: "Couldn’t start reconnection", body: result.message });
    }
  }

  // ── Fresh-user (no connected data) detection ────────────────────────────
  // Same condition the "Your estate" empty state already used
  // (accounts.length === 0), extended to also require zero investment
  // accounts, a settled load, AND no load error — this is the "nothing
  // connected yet" state that leads with onboarding instead of empty
  // account/Safe-to-Spend shells. Without the !loadError guard, a real
  // user whose /accounts fetch simply failed would see the "Connect your
  // first bank" hero and a blanked brief instead of the load-error retry UI.
  const hasConnectionEvidence = hasHomeConnectionEvidence({ status: syncStatus, bankConnectionCount: bankConnections.length, recentCount: recentTxns.length, pendingCount: recentPendingTotal });
  const hasNoAccounts = accountsGenuinelyEmpty({ loading, loadError, accountsStatus, accountCount: accounts.length, investmentCount: investmentAccounts.length, hasConnectionEvidence });
  // G210: a first bank sync that is running, stuck or failed. While it is,
  // "no accounts yet" is not a fresh user, it is a user whose data is on its
  // way, so Home shows the sync ledger instead of the connect hero.
  const visibleSyncStatus = firstSyncSettling ?? syncStatus;
  const syncState = visibleSyncStatus?.state ?? "idle";
  const firstSyncActive = syncState === "syncing" || syncState === "stalled" || syncState === "failed";
  // Only a genuine first sync (nothing has ever synced) replaces the verdict.
  // An established user adding a second bank sees the ledger ABOVE a normal
  // verdict, never instead of it.
  const verdictWithheld =
    (visibleSyncStatus?.first_sync === true && firstSyncActive) || syncStatus === null;
  const isFreshUser = hasNoAccounts && syncStatus !== null && !firstSyncActive;

  useEffect(() => {
    if (!pageReady || loading || stsLoading || todayStatus !== "ready" || !preferencesReady || verdictWithheld || !hasProjectedOverspending(overspending) || overspending.heads_up_seen) return;
    const periodEnd = overspending.period.end;
    function claimWhenVisible() {
      if (document.visibilityState !== "visible" || headsUpGrantedPeriod === periodEnd || headsUpClaimedPeriod.current === periodEnd) return;
      headsUpClaimedPeriod.current = periodEnd;
      void api.claimOverspendingHeadsUp(periodEnd).then((result) => {
        if (result.shown && result.period_end === periodEnd && headsUpClaimedPeriod.current === periodEnd && visibleOverspendingPeriod.current === periodEnd) setHeadsUpGrantedPeriod(periodEnd);
      }).catch(() => {
        if (headsUpClaimedPeriod.current === periodEnd) headsUpClaimedPeriod.current = null;
      });
    }
    claimWhenVisible();
    document.addEventListener("visibilitychange", claimWhenVisible);
    return () => document.removeEventListener("visibilitychange", claimWhenVisible);
  }, [headsUpGrantedPeriod, loading, overspending, pageReady, preferencesReady, stsLoading, todayStatus, verdictWithheld]);

  // User-pinned insight cards render once accounts exist and loading is done,
  // load error or not (unchanged from before G221 moved them into Your money).
  const showPinnedCards =
    !hasNoAccounts && !loading &&
    (pinnedCards.includes("fuel") || pinnedCards.includes("groceries") || Boolean(homePinnedWidget && homeTxns.length > 0));
  // G214 (approved B): every other sync marks the hero's last known figure.
  // A genuine first sync has no figure yet and keeps FirstSyncCard instead.
  const bankHeroSync = heroSyncingInfo({
    status: syncStatus,
    refreshing: syncing,
    refreshFailed,
    asOf: syncing || refreshFailed
      ? refreshAsOf
      : safeToSpend && safeToSpend.status === "ok" ? safeToSpend.last_synced ?? null : null,
  });
  const upcomingPending = upcomingFiguresPending(
    upcomingState,
    safeToSpend,
    todayVersion === undefined ? undefined : { data_version: todayVersion },
  );
  const updatingAccountIds = upcomingPendingAccountIds(
    upcomingState, accounts.map(account => account.id),
    todayVersion === undefined ? undefined : { data_version: todayVersion },
  );
  // An acknowledged forecast edit is a quiet background refresh, using the
  // existing hero treatment. It deliberately has no start time, so it never
  // turns into a bank-sync stall or invents a new status label.
  const heroSync = bankHeroSync ?? (upcomingPending
    ? { kind: "background" as const, asOf: safeToSpend?.status === "ok" ? safeToSpend.last_synced ?? null : null }
    : undefined);
  // A67: does this plan include connecting a bank at all? Resolved off to
  // the side, never blocking the page — see lib/openBankingAccess.ts for why
  // the pending state shows Upload Statement rather than Connect.
  const canConnectBank = useOpenBankingAccess();
  // A67: the fresh-user card opens the same Finexer picker Accounts uses, so
  // a provider is always chosen before a consent is created.
  const [showBankPicker, setShowBankPicker] = useState(false);
  // Undefined while accounts are still loading (so PaydayPlanSection's
  // hasAccounts guard doesn't prematurely suppress a real user's entry row
  // before their accounts have arrived) — settles to a real boolean once
  // `loading` clears.
  // G488: Penny's line needs both Left to spend and the companion items (and
  // the sync status that decides whether a verdict is withheld). Until all have
  // answered it is a skeleton, never "Nothing needs you today". A failed read is
  // an error with a retry, not an all-clear.
  const recentState = recentActivityState({ txLoading, accountsLoading: loading, error: recentActivityError, pendingCount: recentPendingTxns.length, recentCount: recent.length });
  const briefState = briefGate({ loading, stsLoading, todaySettled, syncStatusKnown: syncStatus !== null, syncStatusError, loadError, stsError, todayStatus });
  const briefLoading = briefState === "loading";
  const briefFailed = briefState === "failed";
  const hasAccountsForBrief = loading ? undefined : accounts.length > 0 || investmentAccounts.length > 0;

  // ── Attention glow — at most one card glows per screen; priority resolved
  // centrally so no component can independently decide to glow (lib/attention.ts).
  // No fallback rung: Safe-to-Spend no longer glows on its own tight/short
  // verdict (removed 2026-08-18, see lib/attention.ts doctrine comment).
  // "reconnect" was removed from the resolver entirely (2026-08-28, see
  // lib/attention.ts) — the expired-provider banner's own amber icon chip is
  // its attention voice now. "payday" was removed the same way (2026-08-29,
  // owner: no glow/ring on the payday plan card) — the card's own Penny
  // branding and hero figure are its attention voice. Sync error is now the
  // only rung; when it's clear, nothing on Home glows.
  const attn = resolveAttention({ syncError });

  // Reauth banner — rendered inside HomeBrief, directly under the greeting
  // row (2026-08-28, phone review, second time): a dead connection means
  // every figure below it (Safe-to-Spend, the month strip, the payday plan
  // card) may be stale, so it must outrank all of them, including the
  // payday plan card that lives INSIDE HomeBrief. Passing it as a sibling
  // after the <HomeBrief> div (the previous fix) still left it below that
  // card, since the greeting and the payday plan both render inside
  // HomeBrief itself — only HomeBrief's own `banner` slot sits above both.
  //
  // Shape: Variant C, "quiet strip, progressive disclosure" (chosen by the
  // owner 2026-08-28 from the three coded directions at /design/reconnect,
  // see app/design/reconnect/ReconnectClient.tsx), replacing the interim
  // glass-card-per-provider format above. A status dot is the amber
  // signifier now, not an icon chip — the quietest cue the app has — and
  // N>1 collapses behind a native disclosure instead of stacking one full
  // card per provider. No glow (see lib/attention.ts): the status dot is
  // this banner's own attention voice, so "reconnect" was removed from the
  // attention resolver outright rather than gated here.
  const reauthBanner = expiredProviders.length > 0 && (
    <ReconnectStrip
      providers={expiredProviders.map(p => ({ ...p, health_status: p.provider_id ? providerHealth[p.provider_id] : undefined }))}
      onReconnect={(provider) => handleReconnect(provider.provider_id, provider.source)}
    />
  );

  return (
    <div className="relative isolate min-h-dvh pb-[calc(9rem+env(safe-area-inset-bottom,0px))] lg:pb-8" style={{ paddingTop: "var(--page-safe-top, env(safe-area-inset-top, 0px))" }} aria-busy={!pageReady}>
      {/* Sticky desktop header — appears when greeting scrolls out of view */}
      {stickyHeaderVisible && (
        <div className="hidden lg:flex fixed top-0 z-40 items-center gap-3 px-6 h-14 bg-white/85 dark:bg-slate-900/85 backdrop-blur-md border-b border-slate-100 dark:border-slate-800 fade-in"
          style={{ left: "16rem", right: 0 }}>
          <p className="text-sm font-semibold text-slate-900 dark:text-slate-100">
            {firstName ? `Hi, ${firstName}` : "Welcome back"}
          </p>
        </div>
      )}
      {/* Full-page skeleton — cold loads only, see `pageReady` above. The
          real tree below stays mounted the whole time (so the three
          self-fetching strips can report their onReady in) but hidden via
          a plain display toggle, never unmounted, so nothing here ever
          double-fetches and the reveal is instant with no transition. */}
      {!pageReady && <><p className="sr-only" role="status">Loading your overview</p><HomeSkeleton firstName={firstName} nameResolved={nameResolved} displayName={displayName} /></>}

      {/* Desktop 2-col grid wrapper */}
      <div
        className="lg:grid lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] lg:gap-6 lg:p-6 lg:max-w-7xl lg:mx-auto"
        style={pageReady ? undefined : { display: "none" }}
      >

        {/* ── Left column: brief, KPIs, accounts, donut ── */}
        <div>

          {/* ── THE BRIEF ── */}
          <div className="px-4 pt-5 lg:px-0 lg:pt-0" ref={greetingRef}>
            <HomeBrief
              items={hasNoAccounts || verdictWithheld ? [] : companionItems}
              firstName={firstName}
              nameResolved={nameResolved}
              displayName={displayName}
              safeToSpend={verdictWithheld ? null : safeToSpend}
              reconnectNames={reconnectNames}
              loading={briefLoading}
              loadFailed={briefFailed}
              syncError={syncError}
              hideNetWorth={hideNetWorth || !preferencesReady}
              onRefresh={loadData}
              attnTarget={attn}
              dismissible
              hasAccounts={hasAccountsForBrief}
              onClearedChange={setClearedAdvice}
              onCoverMoveVisibleChange={onCoverMoveVisibleChange}
              banner={<div className="space-y-3">
                {reauthBanner}
                <TrialReminderCard />
                {headsUpGrantedPeriod === overspending?.period.end && todayStatus === "ready" && preferencesReady && !verdictWithheld && hasProjectedOverspending(overspending) && (
                  <OverspendingHomeAlert
                    overspending={overspending}
                    onOneOff={acknowledgeOverspending}
                  />
                )}
                <ReconfirmPrompt
                  connections={bankConnections}
                  bankNameFor={(c) => accounts.find((a) => a.connection_id === c.connection_id)?.provider}
                />
                <HomeTransfersCheck refreshKey={bulkNonce} enabled={!hasNoAccounts} onReady={onTransfersReady} onReview={openTransferReview} />
                <HomeNotificationPermission />
              </div>}
            />
          </div>

          {/* ── Fresh user (nothing connected yet): lead with onboarding ──
              Directly under the greeting/brief. This is the single instance
              of the "Connect your first bank" hero — the "Your estate"
              section below is suppressed entirely in this state so it never
              duplicates. */}
          {isFreshUser && (
            <div className="px-4 lg:px-0 mt-5">
              <FirstAccountCard
                canConnect={canConnectBank}
                onConnect={() => setShowBankPicker(true)}
                onUploadStatement={() => router.push("/accounts?add=statement")}
                onOtherWays={() => router.push("/accounts")}
                tutorialId="tutorial-home-fresh"
                ctaTutorialId="tutorial-home-fresh-cta"
              />
            </div>
          )}

          {!loading && syncStatus === null && (
            <div className="px-4 lg:px-0 mt-5">
              <FirstSyncStatus error={syncStatusError} onRetry={() => { void loadData(); }} />
            </div>
          )}

          {/* G210: first sync running / stuck / failed. With no accounts yet it
              replaces the connect hero; with accounts, a syncing or stalled sync
              takes the verdict slot (below), and a failed one sits above it. */}
          {!loading && firstSyncActive && visibleSyncStatus?.first_sync === true && (
            <div className="px-4 lg:px-0 mt-5" data-tutorial-id={hasNoAccounts ? "tutorial-home-fresh" : undefined}>
              <FirstSyncCard
                state={syncState as "syncing" | "stalled" | "failed"}
                connections={visibleSyncStatus?.connections ?? []}
                retrying={syncRetrying}
                onRetry={handleSyncRetry}
                onConnect={() => setShowBankPicker(true)}
              />
            </div>
          )}

          {/* Load error fallback */}
          {loadError && !verdictWithheld && (
            <div className="px-4 lg:px-0 mt-5">
              <div className="bg-white dark:bg-slate-800 rounded-2xl shadow-sm p-5 text-center">
                <p className="text-sm font-medium text-slate-600 dark:text-slate-300 mb-3">
                  Couldn&apos;t load your data, check your connection.
                </p>
                <button
                  onClick={() => { setLoading(true); setStsLoading(true); setTxLoading(true); setLoadError(false); setStsError(false); loadData(); }}
                  className="w-full bg-indigo-600 hover:bg-indigo-700 active:scale-95 transition-[transform,background-color] text-white text-sm font-semibold rounded-xl py-2.5 px-4"
                >
                  Try again
                </button>
              </div>
            </div>
          )}

          {/* ── WHERE YOU STAND ── suppressed for a fresh user: no accounts
              means no real Safe-to-Spend data, and it must never render a
              "£0" shell — the onboarding hero above is the whole story. */}
          {!loadError && !hasNoAccounts && (
            <div data-tutorial-id="tutorial-safe-to-spend" className="rise-in px-4 lg:px-0 mt-5" style={{ "--rise-index": 1 } as React.CSSProperties}>
              {/* Verdict card */}
              {refreshNote && (
                <p role="status" className="mb-2 text-xs font-medium text-slate-500 dark:text-slate-400">{refreshNote}</p>
              )}
              {!verdictWithheld && (stsLoading || safeToSpend != null || stsError) && (
                <SafeToSpendCard
                  data={safeToSpend}
                  loading={stsLoading}
                  error={stsError}
                  onRetry={() => {
                    setStsError(false);
                    if (upcomingPending) retryUpcomingFigures();
                    else { setStsLoading(true); loadData(); }
                  }}
                  spendFrom={spendFrom}
                  coverMoveVisible={coverMoveVisible}
                  coverMoveReserves={coverMoveReserves}
                  coverMoveDestinations={coverMoveDestinations}
                  syncing={heroSync ?? undefined}
                  onSyncRetry={() => { void (refreshFailed ? handleSync() : handleSyncRetry()); }}
                />
              )}

              {/* Cleared-advice pointer — see HomeBriefClearedRow's doc
                  comment in components/HomeBrief.tsx for why this state
                  exists. Mounted here, below the verdict, rather than inside
                  HomeBrief above it: Home's top slot answers "am I okay",
                  and a routing pointer to Penny isn't that answer. Renders
                  nothing when there's nothing cleared to point at. */}
              {!loading && (
                <HomeBriefClearedRow cleared={clearedAdvice} router={router} />
              )}

            </div>
          )}

          {/* ── YOUR MONEY ── suppressed for a fresh user (bills/spend
              strips have nothing to show without connected accounts). */}
          {!hasNoAccounts && (!loadError || showPinnedCards) && (
            <div className="rise-in mt-5" style={{ "--rise-index": 2 } as React.CSSProperties}>
              {!loadError && (
                <div className="px-4 lg:px-0 mb-2">
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
                    Your money
                  </p>
                </div>
              )}
              <div className="space-y-3">
                {!loadError && <UpcomingBillsStrip onReady={onBillsReady} />}
                {!loadError && <HomeInsightSpotlight onReady={onSpotlightReady} />}
                {/* B20: admin-sent offer, if any is unread. Self-fetching,
                    renders nothing when there's nothing to show — same
                    convention as the strips above. */}
                {!loadError && <OfferCard />}
                {/* User-pinned insight cards (fuel prices, grocery baskets, chart widget) join this group (G221). Not gated by loadError: they rendered on a load error before the move. */}
                {showPinnedCards && (
                  <div className="space-y-3 px-4 lg:px-0">
                    {pinnedCards.includes("fuel") && <FuelSavingsCard />}
                    {pinnedCards.includes("groceries") && <GroceryBasketCard />}
                    {homePinnedWidget && homeTxns.length > 0 && (() => {
                      // G329: the server's period (Safe to Spend payload, else the
                      // cached Spend verdict); the client config is fallback only.
                      const { start: ps, end: pe } = resolveHomeChartWindow({
                        safeToSpendPeriod: safeToSpend?.status === "ok" ? safeToSpend.period : null,
                        verdictPeriod: cachedVerdict(0)?.period,
                        fallback: { config: payPeriodConfig, now: new Date() },
                      });
                      return (
                        <PinnedWidgetCard
                          id={homePinnedWidget}
                          transactions={homeTxns}
                          periodStart={ps}
                          periodEnd={pe}
                          payPeriodConfig={payPeriodConfig}
                          colours={colours}
                          onOpen={() => router.push("/spend?view=trends")}
                        />
                      );
                    })()}
                  </div>
                )}
              </div>
            </div>
          )}

          {/* ── Below zones: demoted supporting content ── */}

          {/* Accounts — pinned/expired top picks in a grid, rest behind
              "+N more". Suppressed entirely for a fresh user: the single
              "Connect your first bank" hero already rendered at the top of
              the page owns that job, so this section (which would otherwise
              render its own copy of the same empty state) is skipped rather
              than duplicated. */}
          {!hasNoAccounts && (
            <HomeEstateSection
              className="rise-in px-4 lg:px-0 mt-5"
              style={{ "--rise-index": 3 } as React.CSSProperties}
              loading={loading}
              accountCount={accounts.length}
              topPickAccounts={topPickAccounts}
              topPickInvestment={topPickInvestment}
              totalAccountCount={accounts.length + investmentAccounts.length}
              pinnedIds={pinnedIds}
              availabilitySnapshot={{
                status: bankHeroSync ? (bankHeroSync.failed || bankHeroSync.stalled ? "failed" : "loading")
                  : accountsStatus !== "ready" ? accountsStatus
                  : availabilityFresh ? todayStatus : todayStatus === "failed" ? "failed" : "loading",
                positions: accountEligibility,
                updatingAccountIds: bankHeroSync ? [] : updatingAccountIds,
              }}
              onOpenAccount={(id) => router.push(`/accounts?id=${id}`)}
              onOpenInvestments={() => router.push("/accounts?tab=Investments")}
              onViewAll={() => router.push("/accounts")}
              emptyState={hasConnectionEvidence ? null :
                <FirstAccountCard
                  canConnect={canConnectBank}
                  onConnect={() => setShowBankPicker(true)}
                  onUploadStatement={() => router.push("/accounts?add=statement")}
                  onOtherWays={() => router.push("/accounts")}
                />
              }
            />
          )}

        </div>

        {/* ── Right column: recent transactions ── */}
        <div className="rise-in" style={{ "--rise-index": 4 } as React.CSSProperties}>
          <div className="px-4 pb-5 lg:px-0 mt-5 lg:mt-0" data-tutorial-id="tutorial-recent-transactions">
            <div className="flex items-center justify-between mb-2">
              <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500 lg:pt-0">Recent Transactions</p>
              <button
                onClick={() => router.push("/transactions")}
                className="text-xs font-semibold text-indigo-500 dark:text-indigo-400 flex items-center gap-1 hover:opacity-80 active:opacity-70 transition-opacity focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 rounded"
              >
                See all <ChevronRight size={13} aria-hidden="true" />
              </button>
            </div>
            <div className="space-y-6 lg:max-h-[calc(100vh-120px)] lg:overflow-y-auto">
              {recentState === "loading" ? (
                <div role="status" aria-label="Loading recent activity" className="glass-card rounded-2xl p-4 space-y-3">
                  {[1, 2, 3, 4, 5].map((i) => (
                    <div key={i} className="flex items-center gap-3" aria-hidden="true">
                      <div className="w-9 h-9 rounded-xl bg-slate-200 dark:bg-slate-700 animate-pulse motion-reduce:animate-none" />
                      <div className="flex-1 space-y-1">
                        <div className="h-3.5 w-36 bg-slate-200 dark:bg-slate-700 rounded animate-pulse motion-reduce:animate-none" />
                        <div className="h-2.5 w-20 bg-slate-100 dark:bg-slate-700 rounded animate-pulse motion-reduce:animate-none" />
                      </div>
                      <div className="h-3.5 w-14 bg-slate-200 dark:bg-slate-700 rounded animate-pulse motion-reduce:animate-none" />
                    </div>
                  ))}
                </div>
              ) : recentState === "error" ? (
                <div className="glass-card rounded-2xl p-4">
                  <p role="status" className="text-sm text-slate-600 dark:text-slate-300">{recentActivityError}</p>
                  <button type="button" onClick={() => { setTxLoading(true); void loadData(); }} className="mt-2 min-h-11 rounded-xl px-3 text-sm font-semibold text-indigo-700 hover:bg-indigo-50 active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-500 dark:text-indigo-300 dark:hover:bg-slate-700">Try again</button>
                </div>
              ) : recentState === "empty" ? (
                <div className="glass-card rounded-2xl py-8 text-center">
                  <p className="text-sm text-slate-600 dark:text-slate-400">No transactions yet</p>
                </div>
              ) : (
                <>
                  <PendingPaymentsGroup
                    items={recentPendingTxns.slice(0, 3)}
                    total={recentPendingTotal}
                    moreHref={recentPendingTotal > 3 ? "/transactions" : undefined}
                  />
                  {recent.length > 0 && <div className="glass-card rounded-2xl overflow-hidden divide-y divide-slate-50 dark:divide-slate-700">
                    {recent.map((tx) => (
                      <TransactionRow key={tx.id} transaction={tx} showActivityDate onClick={() => setSelectedTx(tx)} />
                    ))}
                  </div>}
                </>
              )}
            </div>
          </div>
        </div>
      </div>

      {selectedTx && (
        <TeachingSheet
          transaction={selectedTx}
          onClose={() => setSelectedTx(null)}
          onUpdated={handleTxUpdated}
          account={accounts.find(a => a.id === selectedTx.account_id)}
        />
      )}

      {transferReviewOpen && (
        <MiscategorisedReviewSheet
          accounts={transferReviewAccounts ?? accounts}
          onClose={() => setTransferReviewOpen(false)}
          // G387: the sheet saves each choice as it is made but asks Home to
          // refresh only once, after its close-time recompute has completed.
          // Deliberately no onUpdated: that callback fires per choice.
          onChanged={() => { void loadData(); }}
        />
      )}

      {/* A67: the fresh-user "Connect a bank" opens this rather than
          requesting a connect link with no bank chosen. The sheet sends the
          browser to the consent URL itself, so there is nothing to do on
          close beyond dismissing it. Same component and same provider the
          Accounts empty state uses. */}
      {showBankPicker && (
        <BankPickerSheet provider="finexer" onClose={() => setShowBankPicker(false)} />
      )}
    </div>
  );
}
