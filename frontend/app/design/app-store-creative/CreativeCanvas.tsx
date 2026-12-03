/* eslint-disable @next/next/no-img-element -- Preserve the existing vector app icon in native exports. */
import type { CSSProperties } from "react";
import { artworkAlt, FORMATS, MEDIA, OPTIONS, ORIGINAL_PALETTE, type Slot, type Variant } from "./catalog";
import styles from "./creative.module.css";

// Frozen geometry from the previous Fall into place composition.
function OriginalStackField() {
  return <svg data-c41-composition className={styles.stackField} viewBox="0 0 3840 1646" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">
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
  </svg>;
}

export default function CreativeCanvas({ slot, variant, reference = false }: { slot: Slot; variant: Variant; reference?: boolean }) {
  const format = FORMATS[slot];
  const option = OPTIONS[variant];
  const palette = reference ? ORIGINAL_PALETTE : option;
  const vars = {
    "--canvas-width": `${format.width}px`, "--canvas-height": `${format.height}px`,
    "--safe-x": `${format.safe.x}px`, "--safe-y": `${format.safe.y}px`,
    "--safe-width": `${format.safe.width}px`, "--safe-height": `${format.safe.height}px`,
    "--art-colour": palette.colour, "--field": palette.field,
    "--field-deep": palette.deep, "--field-line": palette.line,
  } as CSSProperties;
  return <article data-c41-artboard data-slot={slot} data-variant={variant} data-c41-background={palette.colour}
    data-c41-reference={reference ? "true" : undefined} data-c41-alt={artworkAlt(slot, variant)}
    aria-label={`${format.label}, ${option.name}. ${artworkAlt(slot, variant)}`}
    className={`${styles.canvas} ${styles[slot]}`} style={vars}>
    <OriginalStackField />
    {slot === "search" && <div className={styles.safeContent}>
      <div data-c41-key="brand-mark" className={styles.brandMark}>
        <img data-c41-brand-image src={`${MEDIA}/brand-icon.svg`} width={1024} height={1024} alt="" aria-hidden="true" />
      </div>
    </div>}
  </article>;
}
