import PhoneFrame from "./PhoneFrame";
import PlayProductFrame from "./PlayProductFrame";
import ProductScreen from "./ProductScreen";
import { FORMATS, STORIES, isPlayFormat, type PhoneFormat, type PhoneTheme, type PhoneVariant, type StoryId } from "./catalog";
import styles from "./phones.module.css";
import type { CSSProperties } from "react";

type Props = { format: PhoneFormat; story: StoryId; theme: PhoneTheme; variant: PhoneVariant };

export default function PhoneArtboard({ format, story, theme, variant }: Props) {
  const spec = FORMATS[format];
  const item = STORIES[story];
  const geometry = {
    width: spec.cssWidth,
    height: spec.cssHeight,
    "--phone-body-ratio": String(spec.bodyAspectRatio),
    "--phone-display-ratio": String(spec.displayAspectRatio),
  } as CSSProperties;
  const className = `${styles.artboard} ${styles[`artboard${variant.toUpperCase()}`]} ${styles[theme]} ${theme === "dark" ? "dark" : ""} ${styles[format]}`;
  const withHeadline = format === "android-play-headline";
  if (isPlayFormat(format)) return <article
    className={className}
    data-c22-artboard
    data-c22-format={format}
    data-c22-variant={variant}
    data-c22-theme={theme}
    data-c22-play-artboard
    role="img"
    aria-label={`${withHeadline ? item.headline + " " : ""}${item.title}, ${spec.modelLabel} illustrative phone artwork`}
    style={geometry}
  >
    {withHeadline && <div className={styles.artCopy} data-c22-copy><h1>{item.headline}</h1></div>}
    <PlayProductFrame variant={variant}><ProductScreen story={story} theme={theme} showFullSpendJourney={!withHeadline} /></PlayProductFrame>
  </article>;
  return <article
    className={className}
    data-c22-artboard
    data-c22-format={format}
    data-c22-variant={variant}
    data-c22-theme={theme}
    role="img"
    aria-label={`${item.title}, ${spec.modelLabel} illustrative phone artwork`}
    style={geometry}
  >
    <div className={styles.artCopy} data-c22-copy>
      <h1>{item.headline}</h1>
    </div>
    <div className={styles.phoneStage}>
      <PhoneFrame model={spec.model} viewportWidth={spec.viewportWidth}><ProductScreen story={story} theme={theme} /></PhoneFrame>
    </div>
    <p className={styles.frameNote}>Fictional example · 17 November 2026</p>
  </article>;
}
