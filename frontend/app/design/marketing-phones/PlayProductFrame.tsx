"use client";

import { useLayoutEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { PLAY_VIEWPORT_WIDTHS, type PhoneVariant } from "./catalog";
import styles from "./phones.module.css";

type Props = { variant: PhoneVariant; children: ReactNode };

/**
 * A clean 9:16 upload composition, rather than a reduced handset mock-up.
 * The internal product canvas is deliberately a little larger than the export
 * canvas, then scaled as one unit. This preserves the production layout while
 * keeping the proposal actions and bottom navigation in the captured frame.
 */
export default function PlayProductFrame({ variant, children }: Props) {
  const frameRef = useRef<HTMLDivElement>(null);
  const logicalWidth = PLAY_VIEWPORT_WIDTHS[variant];
  const scale = 360 / logicalWidth;
  const logicalHeight = 640 / scale;
  const viewport = {
    width: logicalWidth,
    height: logicalHeight,
    transform: `scale(${scale})`,
  } as CSSProperties;

  useLayoutEffect(() => {
    const frame = frameRef.current;
    if (!frame) return;
    frame.querySelector("[data-c22-navigation]")?.setAttribute("data-c22-play-nav", "true");
    const proposal = frame.querySelector("[data-c22-proposal]");
    proposal?.setAttribute("data-c22-play-proposal", "true");
    const actionButtons = [...frame.querySelectorAll("button")].filter(button => /^(Create goal|Confirm|Cancel)$/.test(button.textContent?.trim() ?? ""));
    actionButtons.forEach(button => button.setAttribute("data-c22-play-action", "true"));
    actionButtons[0]?.parentElement?.setAttribute("data-c22-play-actions", "true");
    const card = actionButtons[0]?.closest("[aria-label='Goal proposal'], .glass-card");
    card?.setAttribute("data-c22-play-proposal-card", "true");
  }, []);

  return <div className={styles.playFrame} ref={frameRef} data-c22-play-frame data-c22-play-variant={variant} data-c22-logical-width={logicalWidth}>
    <div className={styles.playViewport} data-c22-play-viewport data-c22-product-viewport data-c22-viewport-ready="true" aria-hidden="true" inert style={viewport}>{children}</div>
  </div>;
}
