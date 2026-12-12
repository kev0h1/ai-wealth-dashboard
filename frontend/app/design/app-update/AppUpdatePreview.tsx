"use client";

import { useRef, useState } from "react";
import { useSearchParams } from "next/navigation";
import LockScreenView from "@/components/LockScreenView";
import MoneyText from "@/components/MoneyText";
import PennyMark from "@/components/PennyMark";
import UpdateRequiredView from "@/components/UpdateRequiredView";
import PhosphorNavIcon from "@/components/navigation/PhosphorNavIcon";
import { BOTTOM_NAV_TABS } from "@/lib/navigation/bottomNav";
import { ArrowDown, ArrowUpRight, ChevronDown, Landmark, Moon, ShieldCheck, Sun, X } from "@/lib/phosphorIcons";
import {
  changePreviewState, createPreviewState, dismissPreviewUpdate, STORE_DETAILS,
  type PreviewPlatform, type PreviewScenario,
} from "./previewState";
import styles from "./app-update.module.css";

const SCENARIOS = [
  { value: "available", label: "Update available" },
  { value: "next-release", label: "Newer version" },
  { value: "current", label: "Up to date" },
  { value: "locked", label: "App locked" },
  { value: "required", label: "Update required" },
  { value: "offline", label: "Check unavailable" },
] as const satisfies readonly { value: PreviewScenario; label: string }[];

const ESTIMATE = "£312";
const WORKING = [
  ["Cash available now", "£842"],
  ["Payments before payday", "−£340"],
  ["Set-asides", "−£90"],
  ["Buffer", "−£100"],
] as const;

function UpdateNotice({ variant, platform, onDismiss }: {
  variant: "a" | "b";
  platform: PreviewPlatform;
  onDismiss: () => void;
}) {
  const { label, url } = STORE_DETAILS[platform];
  const compact = variant === "a";

  return (
    <section
      className={compact ? styles.banner : styles.noticeCard}
      aria-labelledby="app-update-title"
      data-update-notice={variant}
    >
      <div className={styles.noticeMessage} data-divider-content>
        <span className={styles.downloadIcon} aria-hidden="true"><ArrowDown size={20} /></span>
        <div>
          <p id="app-update-title" className={styles.noticeTitle}>Update available</p>
          {!compact && <p className={styles.noticeBody}>Update when you’re ready.</p>}
        </div>
      </div>
      <div className={styles.noticeActions}>
        <a
          href={url}
          target="_blank"
          rel="noopener noreferrer"
          aria-label={`Open ${label} in a new tab`}
          className={styles.storeLink}
          translate="no"
        >
          {!compact && "Open "}{label}
          <ArrowUpRight size={14} aria-hidden="true" />
        </a>
        <button type="button" className={styles.dismiss} onClick={onDismiss} aria-label="Dismiss update">
          {compact ? <X size={18} aria-hidden="true" /> : "Dismiss"}
        </button>
      </div>
    </section>
  );
}

function AppNavigation() {
  return (
    <div className={styles.appNavigation} aria-hidden="true" data-example-navigation>
      <div className={styles.brand} translate="no"><PennyMark size={24} /> Sorted</div>
      <div className={styles.appTabs}>
        {BOTTOM_NAV_TABS.map(({ id, label, slot }) => (
          <div
            key={id}
            className={styles.appTab}
            data-current={id === "home" ? true : undefined}
            style={{ gridColumnStart: slot + 1 }}
          >
            <PhosphorNavIcon tab={id} appearance="ink" selected={id === "home"} />
            <span>{label}</span>
          </div>
        ))}
        <div className={styles.pennyTab}>
          <PennyMark size={24} />
          <span>Ask Penny</span>
        </div>
      </div>
    </div>
  );
}

function HomeEstimate() {
  return (
    <section className={styles.estimate} aria-labelledby="preview-estimate">
      <div className={styles.estimateTop}>
        <h3 id="preview-estimate">Estimated left to spend</h3>
        <span className={styles.verdict}><ShieldCheck size={16} aria-hidden="true" /> Looks on track</span>
      </div>
      <MoneyText text={ESTIMATE} className={styles.amount} unmasked />
      <p>Cash left until 30 November, after bills, set-asides and your buffer.</p>
      <p className={styles.estimateBasis}>Based on your connected current accounts and the bills Sorted knows about.</p>
    </section>
  );
}

export default function AppUpdatePreview() {
  const params = useSearchParams();
  const variant = params.get("variant") === "b" ? "b" : "a";
  const mode = params.get("mode") === "dark" ? "dark" : "light";
  const [preview, setPreview] = useState(() => createPreviewState(
    params.get("platform") === "android" ? "android" : "ios",
    SCENARIOS.find(({ value }) => value === params.get("state"))?.value ?? "available",
  ));
  const app = useRef<HTMLElement>(null);
  const greeting = useRef<HTMLHeadingElement>(null);
  const evidence = useRef<HTMLElement>(null);
  const { platform, scenario, visibleVersion } = preview;

  function href(changes: Record<string, string> = {}) {
    return `?${new URLSearchParams({ variant, mode, platform, state: scenario, ...changes })}`;
  }

  function selectScenario(nextPlatform: PreviewPlatform, nextScenario: PreviewScenario) {
    setPreview(current => changePreviewState(current, nextPlatform, nextScenario));
    window.history.replaceState(null, "", href({ platform: nextPlatform, state: nextScenario }));
  }

  function dismiss() {
    setPreview(dismissPreviewUpdate);
    (variant === "a" ? greeting.current : evidence.current)?.focus({ preventScroll: true });
  }

  const notice = visibleVersion
    ? <UpdateNotice variant={variant} platform={platform} onDismiss={dismiss} />
    : null;
  const otherMode = mode === "dark" ? "light" : "dark";
  const store = STORE_DETAILS[platform];
  const gated = scenario === "locked" || scenario === "required";

  return (
    <main className={styles.page} data-mode={mode}>
      <a className={styles.skipLink} href="#app-update-example">Skip to app preview</a>
      <header className={styles.reviewBar}>
        <div className={styles.reviewInner}>
          <h1>App update prompt</h1>
          <button
            type="button"
            className={styles.theme}
            onClick={() => window.history.replaceState(null, "", href({ mode: otherMode }))}
            aria-label={`Switch to ${otherMode} theme`}
          >
            {mode === "dark" ? <Sun size={20} aria-hidden="true" /> : <Moon size={20} aria-hidden="true" />}
          </button>
          <nav className={styles.variants} aria-label="Update prompt designs">
            <a href={href({ variant: "a" })} aria-current={variant === "a" ? "page" : undefined}>A · Top banner</a>
            <a href={href({ variant: "b" })} aria-current={variant === "b" ? "page" : undefined}>B · After the estimate</a>
          </nav>
          <details className={styles.controls}>
            <summary><span>Preview controls</span><ChevronDown size={16} aria-hidden="true" /></summary>
            <div className={styles.controlPanel}>
              <label>
                Device
                <select value={platform} onChange={event => selectScenario(event.target.value as PreviewPlatform, scenario)}>
                  <option value="ios">iPhone</option>
                  <option value="android">Android</option>
                </select>
              </label>
              <label>
                App state
                <select value={scenario} onChange={event => selectScenario(platform, event.target.value as PreviewScenario)}>
                  {SCENARIOS.map(({ value, label }) => <option value={value} key={value}>{label}</option>)}
                </select>
              </label>
              <div className={styles.controlActions}>
                <button type="button" onClick={() => selectScenario(platform, scenario)}>Check again</button>
                <button type="button" onClick={() => setPreview(createPreviewState(platform, scenario))}>Restart preview</button>
              </div>
              <p className={styles.controlStatus} role="status">
                {visibleVersion
                  ? `Showing version ${visibleVersion}.`
                  : scenario === "available" || scenario === "next-release"
                    ? "This version has already been shown."
                    : null}
              </p>
            </div>
          </details>
        </div>
      </header>

      <article
        id="app-update-example"
        ref={app}
        tabIndex={-1}
        className={gated ? styles.gateFrame : styles.appFrame}
        aria-label="App preview with example data"
      >
        {scenario === "locked" ? (
          <LockScreenView
            platform={platform}
            biometry={platform === "ios" ? "faceId" : "fingerprint"}
            state="idle"
            onUnlock={() => {
              selectScenario(platform, "available");
              app.current?.focus({ preventScroll: true });
            }}
            onSignOut={() => {}}
          />
        ) : scenario === "required" ? (
          <UpdateRequiredView platform={platform} storeUrl={store.url} />
        ) : (
          <>
            <div className={styles.home}>
              {variant === "a" && notice}
              <header className={styles.homeHeader}>
                <div>
                  <h2 tabIndex={-1} ref={greeting}>Good morning, <span>Alex</span></h2>
                  <p>17 November · 13 days to payday</p>
                </div>
                <div className={styles.homeIdentity} aria-hidden="true">
                  <span className={styles.initials}>AM</span>
                  <span><Landmark size={21} /></span>
                </div>
              </header>
              <HomeEstimate />
              {variant === "b" && notice}
              <details className={styles.working} data-estimate-details>
                <summary ref={evidence}>
                  <span>How we got <MoneyText text={ESTIMATE} unmasked /></span>
                  <ChevronDown size={18} aria-hidden="true" />
                </summary>
                <dl>
                  {WORKING.map(([label, amount]) => (
                    <div key={label}><dt>{label}</dt><dd><MoneyText text={amount} unmasked /></dd></div>
                  ))}
                  <div className={styles.total}><dt>Left to spend</dt><dd><MoneyText text={ESTIMATE} unmasked /></dd></div>
                </dl>
              </details>
            </div>
            <AppNavigation />
          </>
        )}
      </article>
    </main>
  );
}
