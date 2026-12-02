import type { CSSProperties } from "react";
import MoneyText from "@/components/MoneyText";
import { EXAMPLE_AMOUNT, FORMATS, OPTIONS, type Slot, type Theme, type Variant } from "./catalog";
import styles from "./creative.module.css";

export default function CreativeCanvas({ slot, variant, theme }: { slot: Slot; variant: Variant; theme: Theme }) {
  const format = FORMATS[slot];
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
      <div className={styles.artCopy}>
        <h1 data-c41-key="headline">{variant === "a" ? <>See your<br />money.</> : <>A clearer<br />picture.</>}</h1>
        <p data-c41-key="wordmark" className={styles.wordmark} translate="no">Sorted</p>
      </div>
      <div className={styles.estimate}>
        <p data-c41-key="estimate-label" className={styles.estimateLabel}>Estimated<br />left to spend</p>
        <p data-c41-key="amount" className={styles.artAmount}><MoneyText text={EXAMPLE_AMOUNT} unmasked /></p>
      </div>
    </div>
  </article>;
}
