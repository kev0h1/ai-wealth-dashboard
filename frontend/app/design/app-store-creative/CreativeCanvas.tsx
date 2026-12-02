/* eslint-disable @next/next/no-img-element -- Local SVG brand artwork is captured at the native export resolution. */
import type { CSSProperties } from "react";
import { FORMATS, MEDIA, OPTIONS, type Slot, type Theme, type Variant } from "./catalog";
import styles from "./creative.module.css";

export default function CreativeCanvas({ slot, variant, theme }: { slot: Slot; variant: Variant; theme: Theme }) {
  const format = FORMATS[slot];
  const option = OPTIONS[variant];
  const vars = {
    "--canvas-width": `${format.width}px`, "--canvas-height": `${format.height}px`,
    "--safe-x": `${format.safe.x}px`, "--safe-y": `${format.safe.y}px`,
    "--safe-width": `${format.safe.width}px`, "--safe-height": `${format.safe.height}px`,
  } as CSSProperties;
  return <article data-c41-artboard data-slot={slot} data-variant={variant} data-theme={theme}
    data-c41-alt={OPTIONS[variant].alt}
    aria-label={`${format.label}, option ${variant.toUpperCase()}, ${theme}`}
    className={`${styles.canvas} ${styles[slot]} ${styles[theme]} ${styles[`option${variant.toUpperCase()}`]}`} style={vars}>
    <div className={styles.safeContent}>
      <div data-c41-key="brand-mark" className={styles.brandMark}>
        <img data-c41-brand-image src={`${MEDIA}/brand-mark-${theme}.svg`} width={580} height={560} alt="" aria-hidden="true" />
      </div>
      <div className={styles.artCopy}>
        <h1 data-c41-key="headline">{option.headline.map((line, index) => <span key={line}>{index > 0 && <br />}{line}</span>)}</h1>
        <p data-c41-key="brand-name" className={styles.wordmark} translate="no">{variant === "a" ? "Sorted." : "Sorted"}</p>
        <p data-c41-key="supporting" className={styles.artSupporting}>{option.supporting}</p>
      </div>
    </div>
  </article>;
}
