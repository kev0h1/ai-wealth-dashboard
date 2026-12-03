import type { CSSProperties } from "react";
import { FORMATS, OPTIONS, type Slot, type Variant } from "./catalog";
import styles from "./creative.module.css";

export default function CreativeCanvas({ slot, variant }: { slot: Slot; variant: Variant }) {
  const format = FORMATS[slot];
  const option = OPTIONS[variant];
  const vars = {
    "--canvas-width": `${format.width}px`, "--canvas-height": `${format.height}px`,
    "--safe-x": `${format.safe.x}px`, "--safe-y": `${format.safe.y}px`,
    "--safe-width": `${format.safe.width}px`, "--safe-height": `${format.safe.height}px`,
    "--art-colour": option.colour,
  } as CSSProperties;
  return <article data-c41-artboard data-slot={slot} data-variant={variant} data-c41-background={option.colour}
    data-c41-alt={option.alt} aria-label={`${format.label}, ${option.name}. ${option.alt}`}
    className={styles.canvas} style={vars}>
    <div className={styles.safeContent}>
      <svg data-c41-composition className={styles.artComposition} viewBox="0 0 1646 661"
        preserveAspectRatio="xMidYMid meet" width={1646} height={661} aria-hidden="true" focusable="false">
        <rect data-c41-key="top-bar" data-c41-bar="top" x="80" y="70" width="960" height="135" rx="32"
          fill="#cbd5e1" transform="rotate(6.86 560 137.5)" />
        <rect data-c41-key="middle-bar" data-c41-bar="middle" x="460" y="250" width="1100" height="135" rx="32"
          fill="#94a3b8" transform="rotate(-6.84 1010 317.5)" />
        <rect data-c41-key="accent-bar" data-c41-bar="accent" x="220" y="506" width="1190" height="135" rx="33"
          fill="#7c3aed" />
      </svg>
    </div>
  </article>;
}
