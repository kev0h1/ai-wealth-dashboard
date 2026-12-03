export const THEMES = ["light", "dark"] as const;
export const SLOTS = ["header", "search"] as const;
export const VARIANTS = ["a", "b", "c"] as const;
export type Theme = (typeof THEMES)[number];
export type Slot = (typeof SLOTS)[number];
export type Variant = (typeof VARIANTS)[number];

// Measured from the Art Safe Area layers in Apple's official PSD templates,
// rechecked against Apple's specifications on 3 December 2026.
// See marketing/c41-app-store/specs.json.
export const FORMATS = {
  header: { width: 3840, height: 1646, safe: { x: 1097, y: 493, width: 1646, height: 661 }, label: "Header" },
  search: { width: 3840, height: 2560, safe: { x: 836, y: 765, width: 2168, height: 1030 }, label: "Search Results" },
} as const;

export const OPTIONS = {
  a: {
    name: "Fall into place",
    description: "No words. Loose, angled stacks settle towards the app icon, turning its falling-bars idea into a full-width composition.",
    alt: "Angled slate bars fall into a calmer alignment around the original Sorted app icon. No wording.",
  },
  b: {
    name: "The stack, up close",
    description: "No words. A close-up line study of the three bars frames the original app icon, with the graphic continuing beyond the crop.",
    alt: "The original Sorted app icon centred within an oversized line drawing of its three stacked bars. No wording.",
  },
  c: {
    name: "Simply Sorted",
    description: "Just the app icon and Sorted. A quieter signature with no headline, feature list or supporting slogan.",
    alt: "The original dark-tile Sorted app icon beside the word Sorted, with quiet cropped stack shapes at the edges.",
  },
} as const;

export function assetFile(slot: Slot, variant: Variant, theme: Theme, small = false) {
  const size = small && slot === "search" ? "1920x1280" : `${FORMATS[slot].width}x${FORMATS[slot].height}`;
  return `sorted-${slot}-${variant}-${theme}-${size}.png`;
}

export const MEDIA = "/design-media/c41-app-store";
