"use client";

import { useId, useRef, type CSSProperties, type ReactNode } from "react";
import { policyDocumentLinks, policyEffectiveDate, type PolicyNoticeState } from "@/lib/policyNotice";
import styles from "./PolicyNotice.module.css";

export function PolicyNoticeCard({ state, onDismiss, appOrigin = "https://wealth.auriqltd.co.uk" }: { state: PolicyNoticeState; onDismiss: () => void; appOrigin?: string }) {
  const titleId = useId();
  const { notice, busy, error } = state;
  if (!notice) return null;
  const date = policyEffectiveDate(notice.effective_date);
  const changed = date && notice.effective_date <= new Date().toISOString().slice(0, 10);
  const subject = notice.documents.length === 2 ? "Our policies" : notice.documents[0] === "privacy" ? "Our Privacy Policy" : "Our Terms";
  const plural = notice.documents.length === 2 || notice.documents[0] === "terms";
  const title = !date ? "Policy update" : changed ? `${subject} ${plural ? "have" : "has"} changed` : `${subject} ${plural ? "are" : "is"} changing`;
  return <section className={styles.card} aria-labelledby={titleId} aria-busy={busy} data-policy-notice>
    <div className={styles.body} data-notice-body>
      <div className={styles.headingRow}>
        <h2 id={titleId}>{title}</h2>
        <button type="button" className={styles.dismiss} onClick={onDismiss} disabled={busy} aria-label="Dismiss policy update">{busy ? "Saving…" : "Dismiss"}</button>
      </div>
      <p className={styles.date}>{date ? <>Effective <time dateTime={notice.effective_date}>{new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }).format(date)}</time></> : "Effective date not available"}</p>
      <p className={styles.summary}>{notice.summary}</p>
      {error && <p className={styles.error} role="status">{error}</p>}
    </div>
    <nav className={styles.documents} aria-label="Updated policy documents" data-notice-links>
      {policyDocumentLinks(notice, appOrigin).map(link => <a key={link.document} href={link.url} target="_blank" rel="noopener noreferrer" className={styles.documentLink}>{link.label}<span className={styles.newTab}> (new tab)</span></a>)}
    </nav>
  </section>;
}

export function PolicyNoticeContent({ state, onDismiss, children, locked = false, appOrigin, appUpdate }: {
  state: PolicyNoticeState;
  onDismiss: () => Promise<boolean>;
  children: ReactNode;
  locked?: boolean;
  appOrigin?: string;
  appUpdate?: ReactNode;
}) {
  const statusRef = useRef<HTMLParagraphElement>(null);
  const visible = !locked && state.notice;
  const update = !locked && !visible ? appUpdate : null;
  // The visible top notice consumes the app's one safe-top inset. Only page content uses
  // this offset; sheets, navigation and the lock retain their own real inset.
  return <div style={visible || update ? { "--page-safe-top": "0px" } as CSSProperties : undefined}>
    {visible && <div className={styles.slot}><PolicyNoticeCard state={state} appOrigin={appOrigin} onDismiss={() => { void onDismiss().then(saved => { if (saved) statusRef.current?.focus({ preventScroll: true }); }); }} /></div>}
    <p ref={statusRef} role="status" tabIndex={-1} className="sr-only">{state.message}</p>
    {update}
    {children}
  </div>;
}
