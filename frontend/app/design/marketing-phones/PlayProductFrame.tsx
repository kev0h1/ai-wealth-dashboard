"use client";

import { useLayoutEffect, useRef, type ReactNode } from "react";
import { PLAY_VIEWPORT_WIDTHS, type PhoneVariant } from "./catalog";
import PhoneFrame from "./PhoneFrame";
import styles from "./phones.module.css";

type Props = { variant: PhoneVariant; children: ReactNode };

/**
 * A full-height Pixel surround for the 9:16 upload canvas. It deliberately
 * reuses the native chassis and safe-area behaviour of the existing Android
 * artwork, while the wider product viewport keeps critical proposal controls
 * and the bottom navigation in the captured display.
 */
export default function PlayProductFrame({ variant, children }: Props) {
  const frameRef = useRef<HTMLDivElement>(null);
  const logicalWidth = PLAY_VIEWPORT_WIDTHS[variant];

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
    <PhoneFrame model="pixel9" viewportWidth={logicalWidth}>{children}</PhoneFrame>
  </div>;
}
