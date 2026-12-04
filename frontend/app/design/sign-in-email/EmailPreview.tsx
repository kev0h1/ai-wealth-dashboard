"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { emailDocument, emailFragment, OPTIONS, PLAIN_TEXT, SUBJECT, type Theme, type Variant, type View } from "./email-template";
import styles from "./email.module.css";

export default function EmailPreview() {
  const params = useSearchParams();
  const root = useRef<HTMLElement>(null);
  const variant: Variant = params.get("variant") === "b" ? "b" : "a";
  const theme: Theme = params.get("mode") === "dark" ? "dark" : "light";
  const state = params.get("state");
  const view: View = state === "images-off" || state === "plain" ? state : "email";
  const option = OPTIONS[variant];

  useEffect(() => {
    const html = document.documentElement;
    const previousDark = html.classList.contains("dark");
    const previousScheme = html.style.colorScheme;
    const meta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
    const previousColour = meta?.content;
    const frame = requestAnimationFrame(() => {
      html.classList.toggle("dark", theme === "dark");
      html.style.colorScheme = theme;
      if (meta) meta.content = theme === "dark" ? "#0f172a" : "#f0f2f7";
      root.current?.setAttribute("data-a201-ready", "true");
    });
    return () => {
      cancelAnimationFrame(frame);
      html.classList.toggle("dark", previousDark);
      html.style.colorScheme = previousScheme;
      if (meta && previousColour) meta.content = previousColour;
    };
  }, [theme]);

  function href(update: Record<string, string>) {
    return `?${new URLSearchParams({ variant, mode: theme, state: view, ...update })}`;
  }

  function download(kind: "html" | "text") {
    const url = URL.createObjectURL(new Blob([kind === "html" ? emailDocument(variant) : PLAIN_TEXT], {
      type: kind === "html" ? "text/html;charset=utf-8" : "text/plain;charset=utf-8",
    }));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = kind === "html" ? `sorted-sign-in-${variant}.html` : "sorted-sign-in.txt";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return (
    <main ref={root} data-a201-ready="false" className={`${styles.page} ${theme === "dark" ? styles.dark : ""}`}>
      <a className={styles.skip} href="#email-preview">Skip to the email</a>
      <div className={styles.inner}>
        <header className={styles.header}>
          <Link className={styles.back} href="/design">Back to design previews</Link>
          <h1>A familiar face in your inbox</h1>
          <p>Two ways to present your Sorted sign-in code. The wording stays the same, with a larger code and the Sorted icon inside the email.</p>
          <p className={styles.status}>A201 · Design review · Example code only</p>
        </header>

        <div className={styles.controls}>
          <nav aria-label="Email design">
            {(["a", "b"] as const).map(value => (
              <Link key={value} href={href({ variant: value })} scroll={false} aria-current={variant === value ? "true" : undefined}>
                {value.toUpperCase()} · {OPTIONS[value].name}
              </Link>
            ))}
          </nav>
          <nav aria-label="Appearance">
            {(["light", "dark"] as const).map(value => (
              <Link key={value} href={href({ mode: value })} scroll={false} aria-current={theme === value ? "true" : undefined}>{value === "light" ? "Light" : "Dark"}</Link>
            ))}
          </nav>
          <nav aria-label="Email view">
            {(["email", "images-off", "plain"] as const).map(value => (
              <Link key={value} href={href({ state: value })} scroll={false} aria-current={view === value ? "true" : undefined}>
                {value === "email" ? "Images shown" : value === "images-off" ? "Images hidden" : "Plain text"}
              </Link>
            ))}
          </nav>
        </div>

        <div className={styles.review}>
          <section id="email-preview" aria-labelledby="email-heading" className={styles.preview}>
            <h2 id="email-heading">{variant.toUpperCase()} · {option.name}</h2>
            <p className={styles.description}>{option.description}</p>
            <div className={styles.message}>
              <div data-a201-band="sender" className={styles.sender}>
                <div data-a201-content>
                  <p className={styles.subject}>{SUBJECT}</p>
                  <p><span translate="no">Sorted</span> <span className={styles.address} translate="no">&lt;signin@auriqltd.co.uk&gt;</span></p>
                  <p className={styles.reply}>Reply to <span translate="no">info@auriqltd.co.uk</span></p>
                </div>
              </div>
              {view === "plain" ? <pre className={styles.plain}>{PLAIN_TEXT}</pre> : (
                <div
                  data-a201-document
                  className={styles.document}
                  // Fixed fixture markup from the same generator as the download.
                  // URL parameters are whitelisted enums, never interpolated HTML.
                  dangerouslySetInnerHTML={{ __html: emailFragment(variant, theme, view !== "images-off", true) }}
                />
              )}
            </div>
            <p className={styles.caption}>{view === "plain" ? "The existing plain-text fallback, unchanged." : view === "images-off" ? "Image-free fallback shown here. Actual blocked-image placeholders vary by mail client; the code and Sorted name remain text." : "Browser preview of the email body. Mail clients can change colours and spacing."}</p>
          </section>

          <section className={styles.notes} aria-label="Review notes">
            <h2>Before it starts sending</h2>
            <p>Choose A or B from this preview. The chosen design will then be added to the sender, with the plain-text version kept alongside it.</p>
            <p>Gmail, Apple Mail and Outlook still need real delivery checks in light and dark. These previews show the intended colours.</p>
            <div className={styles.downloads}>
              <button data-a201-download="html" type="button" onClick={() => download("html")}>Download {variant.toUpperCase()} HTML</button>
              <button data-a201-download="text" type="button" onClick={() => download("text")}>Download plain text</button>
            </div>
            <h2>The sender picture is separate</h2>
            <p>The icon inside an email does not change the picture beside the sender. Gmail branding needs a separate setup and may carry an annual certificate cost.</p>
            <p><a href="#sender-avatar">See the sender-avatar options and costs</a>. No DNS change or certificate purchase is part of this design round.</p>
          </section>
        </div>

        <section id="sender-avatar" className={styles.avatar} aria-labelledby="avatar-heading">
          <h2 id="avatar-heading">Putting Sorted beside the sender</h2>
          <p>Gmail accepts a verified brand logo through BIMI, a separate domain-authentication setup. A paid certificate is required for Gmail. Adding a Google profile photo is not a dependable fix for mail delivered through Resend.</p>
          <table role="table">
            <caption>Indicative GlobalSign starting prices, checked 4 December 2026. US dollars per year, before UK VAT, currency conversion or trademark costs.</caption>
            <thead><tr><th scope="col">Option</th><th scope="col">Annual cost</th><th scope="col">Gmail result and requirements</th></tr></thead>
            <tbody>
              <tr><th scope="row">Keep the current avatar</th><td>No certificate cost</td><td>The new icon appears inside the email. The inbox picture is still chosen by the mail provider.</td></tr>
              <tr><th scope="row">Common Mark Certificate (CMC)</th><td>From <span className={styles.price} translate="no">US$1,035</span></td><td>Brand logo without Gmail’s verified checkmark. The issuer requires evidence of at least 12 months of logo use.</td></tr>
              <tr><th scope="row">Verified Mark Certificate (VMC)</th><td>From <span className={styles.price} translate="no">US$1,450</span></td><td>Brand logo with Gmail’s verified checkmark. Normally needs a qualifying registered trademark.</td></tr>
            </tbody>
          </table>
          <p><a href="https://knowledge.workspace.google.com/admin/security/set-up-bimi">Google’s requirements</a> · <a href="https://www.globalsign.com/en/lp/lets-bimi-globalsign">Certificate eligibility and prices</a>. Get a written UK quote and confirm Sorted’s eligibility before buying. Mailbox providers retain the final choice over display.</p>
          <h3>The DNS steps, after a separate decision</h3>
          <ol>
            <li>Check Resend’s SPF and DKIM setup for <span translate="no">auriqltd.co.uk</span>, then review DMARC reports for every legitimate sender.</li>
            <li>Once those senders authenticate correctly, enforce DMARC with <code>p=quarantine</code> or <code>p=reject</code> and <code>pct=100</code>. Review subdomain coverage too.</li>
            <li>Prepare a compliant SVG logo, obtain the chosen certificate and host its PEM file over public HTTPS. Publish the checked BIMI TXT record at <code>default._bimi.auriqltd.co.uk</code>, then verify delivered messages.</li>
          </ol>
          <p>Apple Mail’s logo also depends on the recipient’s mail provider supporting BIMI. Exchange Online does not currently support BIMI. Neither client’s inbox picture is a condition for the email itself to work. <a href="https://developer.apple.com/support/bimi/">Apple’s guidance</a> · <a href="https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/bimi-support">Microsoft’s guidance</a>.</p>
        </section>
      </div>
    </main>
  );
}
