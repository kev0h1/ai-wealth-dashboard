"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { EXAMPLES, fixtureNotice, type Example } from "./fixtures";
import styles from "./preview.module.css";

export default function PolicyNoticePreview() {
  const params = useSearchParams();
  const variant = params.get("variant") === "b" ? "b" : "a";
  const example = EXAMPLES.find(([value]) => value === params.get("state"))?.[0] ?? "both";
  const dark = params.get("mode") === "dark";
  return <Preview key={`${variant}-${example}-${dark}`} variant={variant} example={example} dark={dark} clean={params.get("clean") === "1"} />;
}

function Preview({ variant, example, dark, clean }: { variant: "a" | "b"; example: Example; dark: boolean; clean: boolean }) {
  const [notice, setNotice] = useState(() => fixtureNotice(example));
  const [acknowledged, setAcknowledged] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [failNext, setFailNext] = useState(example === "save-error");
  const [message, setMessage] = useState("");
  const [ready, setReady] = useState(false);
  const contentRef = useRef<HTMLHeadingElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const visible = notice && !acknowledged.includes(notice.id);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.style.colorScheme = dark ? "dark" : "light";
    const frame = requestAnimationFrame(() => setReady(true));
    return () => { cancelAnimationFrame(frame); if (timer.current) clearTimeout(timer.current); };
  }, [dark]);

  const href = (patch: { variant?: string; state?: string; mode?: string }) => `/design/policy-notice?${new URLSearchParams({ variant, state: example, mode: dark ? "dark" : "light", ...patch })}`;
  const dismiss = () => {
    if (!notice || busy) return;
    const id = notice.id;
    setBusy(true);
    setFailed(false);
    // Fixture acknowledgement only. Production will await F45's POST before
    // hiding, so a failed acknowledgement never silently loses the notice.
    timer.current = setTimeout(() => {
      setBusy(false);
      if (failNext) { setFailNext(false); setFailed(true); return; }
      setAcknowledged(previous => [...previous, id]);
      setMessage("Policy update dismissed.");
      contentRef.current?.focus({ preventScroll: true });
    }, 650);
  };
  const reloadExample = (next: boolean) => {
    if (busy) return;
    setNotice(fixtureNotice(example === "none" ? "both" : example, next));
    setFailed(false);
    setMessage("");
  };

  return <main className={styles.page} data-policy-preview data-ready={ready}>
    {!clean && <section className={styles.controls} aria-label="Design preview controls">
      <Link href="/design" className={styles.textLink}>All design previews</Link>
      <h1>Policy change notice</h1>
      <p>F46 design round. Fictional wording and dates, local interactions only.</p>
      <nav className={styles.options} aria-label="Notice variants">
        {([['a', 'A · Quiet card'], ['b', 'B · Flat panel']] as const).map(([value, label]) => <Link key={value} href={href({ variant: value })} className={styles.control} aria-current={variant === value ? "page" : undefined}>{label}</Link>)}
      </nav>
      <p>{variant === "a" ? "A keeps the update in a neutral card, with the document links in a separate row." : "B places the update between two hairlines, with the document links directly beneath the summary."}</p>
      <div className={styles.options} aria-label="Preview examples">
        {EXAMPLES.map(([value, label]) => <Link key={value} href={href({ state: value })} className={styles.control} aria-current={example === value ? "page" : undefined}>{label}</Link>)}
        <Link href={href({ mode: dark ? "light" : "dark" })} className={styles.control}>{dark ? "Light theme" : "Dark theme"}</Link>
      </div>
      <div className={styles.options}>
        <button type="button" className={styles.control} disabled={busy} onClick={() => reloadExample(false)}>Reopen same example</button>
        <button type="button" className={styles.control} disabled={busy} onClick={() => reloadExample(true)}>Show a newer change</button>
      </div>
      <p className={styles.caption}>Dismiss, then reopen the same example: it stays hidden. A newer change appears separately. Refreshing this preview resets the examples. The chosen design will appear above signed-in app content.</p>
    </section>}

    <div className={styles.app}>
      {visible && <section className={`${styles.notice} ${variant === "a" ? styles.card : styles.panel}`} aria-labelledby="policy-title" data-policy-notice>
        <div className={styles.noticeBody} data-notice-body>
          <div className={styles.headingRow}>
            <h2 id="policy-title">{notice.documents.length === 2 ? "Our policies are changing" : notice.documents[0] === "privacy" ? "Our Privacy Policy is changing" : "Our Terms are changing"}</h2>
            <button type="button" className={styles.dismiss} onClick={dismiss} disabled={busy} aria-label="Dismiss policy update">{busy ? "Saving…" : "Dismiss"}</button>
          </div>
          <p className={styles.date}>Effective <time dateTime={notice.effective_date}>{new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(new Date(`${notice.effective_date}T00:00:00Z`))}</time></p>
          <p className={styles.summary}>{notice.summary}</p>
          {failed && <p className={styles.error} role="status">We couldn’t save your dismissal. Select Dismiss to try again.</p>}
        </div>
        <nav className={styles.documents} aria-label="Updated policy documents" data-notice-links>
          {notice.links.map(link => <a key={link.document} href={link.url} target="_blank" rel="noopener noreferrer" className={styles.documentLink}>{link.label}<span className={styles.newTab}> (new tab)</span></a>)}
        </nav>
      </section>}

      <section className={styles.context} aria-label="Example app content">
        <h2 ref={contentRef} tabIndex={-1} data-content-title>Good morning, Alex</h2>
        <p>Your money, at a glance.</p>
        <div className={styles.moneyCard}>
          <p>Left to spend</p>
          <strong>£428<span>.60</span></strong>
          <p>Until 31 December</p>
        </div>
      </section>
      <p role="status" className="sr-only">{message}</p>
    </div>
  </main>;
}
