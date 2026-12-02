export const THEMES = ["light", "dark"] as const;
export const SLOTS = ["header", "search"] as const;
export const VARIANTS = ["a", "b", "c"] as const;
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
    name: "Your money. Sorted.",
    description: "The app name completes the headline. Spending, bills and plans explain what Sorted brings together.",
    headline: ["Your money."],
    supporting: "Spending. Bills. Plans.",
    alt: "Your money. Sorted. Spending. Bills. Plans. The Sorted mark shows three tilted stacks coming into alignment.",
  },
  b: {
    name: "Money makes more sense",
    description: "A benefit-led headline for understanding your money. The existing stacks mark and Sorted name anchor the composition.",
    headline: ["Money makes", "more sense."],
    supporting: "Spending. Bills. Plans.",
    alt: "Sorted. Money makes more sense. Spending. Bills. Plans. The Sorted falling-stacks mark sits beside the headline.",
  },
  c: {
    name: "Made clearer",
    description: "A straightforward introduction to seeing your spending, bills and plans together, with the Sorted identity alongside it.",
    headline: ["Your money.", "Made clearer."],
    supporting: "Spending. Bills. Plans.",
    alt: "Sorted. Your money. Made clearer. Spending. Bills. Plans. The Sorted falling-stacks mark completes the image.",
  },
} as const;

export function assetFile(slot: Slot, variant: Variant, theme: Theme, small = false) {
  const size = small && slot === "search" ? "1920x1280" : `${FORMATS[slot].width}x${FORMATS[slot].height}`;
  return `sorted-${slot}-${variant}-${theme}-${size}.png`;
}

export const MEDIA = "/design-media/c41-app-store";
