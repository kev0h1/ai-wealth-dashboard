import { SAFE_TO_SPEND } from "../marketing-kit/fixtures";

export const THEMES = ["light", "dark"] as const;
export const SLOTS = ["header", "search"] as const;
export const VARIANTS = ["a", "b"] as const;
export type Theme = (typeof THEMES)[number];
export type Slot = (typeof SLOTS)[number];
export type Variant = (typeof VARIANTS)[number];

// Measured from the Art Safe Area layers in Apple's official PSD templates,
// rechecked against Apple's specifications on 2 December 2026.
// See marketing/c41-app-store/specs.json.
export const FORMATS = {
  header: { width: 3840, height: 1646, safe: { x: 1097, y: 493, width: 1646, height: 661 }, label: "Header" },
  search: { width: 3840, height: 2560, safe: { x: 836, y: 765, width: 2168, height: 1030 }, label: "Search Results" },
} as const;

export const OPTIONS = {
  a: {
    name: "See your money",
    description: "A short headline beside the enlarged estimate. One figure, with no small print in the artwork.",
    alt: "Sorted. See your money. £312 estimated left to spend. Fictional example.",
  },
  b: {
    name: "The estimate first",
    description: "The figure leads from the left, paired with a quieter headline. The same fictional estimate as A.",
    alt: "Sorted. A clearer picture. £312 estimated left to spend. Fictional example.",
  },
} as const;

if (SAFE_TO_SPEND.status !== "ok") throw new Error("C41 requires the valued fictional C22 estimate.");

export const EXAMPLE_AMOUNT = new Intl.NumberFormat("en-GB", {
  style: "currency", currency: "GBP", maximumFractionDigits: 0,
}).format(SAFE_TO_SPEND.safe_to_spend);

export function assetFile(slot: Slot, variant: Variant, theme: Theme, small = false) {
  const size = small && slot === "search" ? "1920x1280" : `${FORMATS[slot].width}x${FORMATS[slot].height}`;
  return `sorted-${slot}-${variant}-${theme}-${size}.png`;
}

export const MEDIA = "/design-media/c41-app-store";
