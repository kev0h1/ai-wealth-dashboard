/* eslint-disable @next/next/no-img-element -- Local SVG brand artwork is captured at the native export resolution. */
import type { CSSProperties } from "react";
import { FORMATS, MEDIA, OPTIONS, type Slot, type Theme, type Variant } from "./catalog";
import styles from "./creative.module.css";

// The surrounding shapes borrow the proportions and opposing angles of the
// existing bars. They are a flat graphic field, never an alternative logo.
function StackField({ variant }: { variant: Variant }) {
  return <svg className={styles.stackField} viewBox="0 0 3840 1646" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">
    {variant === "a" ? <>
      <g fill="var(--field)">
        <rect x="-450" y="-220" width="1550" height="310" rx="76" transform="rotate(28 325 -65)" />
        <rect x="-340" y="550" width="1320" height="270" rx="65" transform="rotate(-22 320 685)" />
        <rect x="110" y="1320" width="1570" height="300" rx="72" transform="rotate(12 895 1470)" />
        <rect x="2800" y="370" width="1410" height="245" rx="60" />
        <rect x="2850" y="1000" width="1410" height="245" rx="60" />
      </g>
      <g fill="var(--field-deep)">
        <rect x="640" y="275" width="670" height="150" rx="36" transform="rotate(19 975 350)" />
        <rect x="860" y="690" width="710" height="155" rx="37" transform="rotate(-13 1215 767)" />
        <rect x="1190" y="1070" width="620" height="145" rx="35" transform="rotate(5 1500 1142)" />
      </g>
      <g fill="none" stroke="var(--field-line)" strokeWidth="3">
        <rect x="-420" y="1080" width="1180" height="250" rx="60" transform="rotate(-30 170 1205)" />
        <rect x="2800" y="685" width="1300" height="245" rx="60" />
      </g>
    </> : variant === "b" ? <g transform="translate(1920 823) rotate(-8)" fill="none" stroke="var(--field-line)" strokeWidth="10">
      <rect x="-1790" y="-1430" width="3580" height="660" rx="160" transform="rotate(6.86)" />
      <rect x="-1920" y="-370" width="3840" height="660" rx="158" transform="rotate(-6.84)" />
      <rect x="-2080" y="690" width="4160" height="720" rx="175" />
    </g> : <g fill="var(--field)">
      <rect x="-950" y="-240" width="2040" height="450" rx="108" transform="rotate(-13 70 -15)" />
      <rect x="3000" y="1320" width="1780" height="410" rx="100" transform="rotate(-13 3890 1525)" />
    </g>}
  </svg>;
}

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
    <StackField variant={variant} />
    <div className={styles.safeContent}>
      <div data-c41-key="brand-mark" className={styles.brandMark}>
        <img data-c41-brand-image src={`${MEDIA}/brand-icon.svg`} width={1024} height={1024} alt="" aria-hidden="true" />
      </div>
      {variant === "c" && <p data-c41-key="brand-name" className={styles.wordmark} translate="no">Sorted</p>}
    </div>
  </article>;
}
