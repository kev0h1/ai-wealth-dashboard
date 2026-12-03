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
    name: "Deep navy",
    colour: "#1e293b",
    description: "The deepest candidate, drawn from the app’s dark surface palette.",
    alt: "Two large angled slate bars above one settled violet bar on a deep navy background. No wording or app icon.",
  },
  b: {
    name: "Slate",
    colour: "#334155",
    description: "A middle-depth slate, with more separation from the black page.",
    alt: "Two large angled slate bars above one settled violet bar on a slate background. No wording or app icon.",
  },
  c: {
    name: "Blue slate",
    colour: "#3c4664",
    description: "A bluer alternative, keeping the same quiet depth and artwork.",
    alt: "Two large angled slate bars above one settled violet bar on a blue slate background. No wording or app icon.",
  },
} as const;

export function assetFile(slot: Slot, variant: Variant, small = false) {
  const size = small && slot === "search" ? "1920x1280" : `${FORMATS[slot].width}x${FORMATS[slot].height}`;
  return `sorted-${slot}-${variant}-${size}.png`;
}

export const MEDIA = "/design-media/c41-app-store";
