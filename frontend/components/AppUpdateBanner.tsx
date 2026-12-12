"use client";

import { useId } from "react";
import type { OptionalAppUpdate } from "@/lib/appVersion";
import { ArrowDown, ArrowUpRight, X } from "@/lib/phosphorIcons";
import styles from "./AppUpdateBanner.module.css";

export default function AppUpdateBanner({ update, onDismiss }: {
  update: OptionalAppUpdate;
  onDismiss: () => void;
}) {
  const titleId = useId();
  const store = update.platform === "ios" ? "App Store" : "Google Play";

  return (
    <div className={styles.slot}>
      <section className={styles.banner} aria-labelledby={titleId} data-app-update-banner>
        <div className={styles.message}>
          <ArrowDown size={20} aria-hidden="true" />
          <p id={titleId} role="status">Update available</p>
        </div>
        <div className={styles.actions}>
          <a
            href={update.storeUrl}
            target="_blank"
            rel="noopener noreferrer"
            aria-label={`Open ${update.platform === "ios" ? "the " : ""}${store}`}
            className={styles.store}
            translate="no"
          >
            {store}<ArrowUpRight size={14} aria-hidden="true" />
          </a>
          <button type="button" className={styles.dismiss} onClick={onDismiss} aria-label="Dismiss update">
            <X size={18} aria-hidden="true" />
          </button>
        </div>
      </section>
    </div>
  );
}
