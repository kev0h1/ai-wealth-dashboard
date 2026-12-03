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

export const ORIGINAL_PALETTE = {
  colour: "#0f172a", field: "#19253b", deep: "#28384f", line: "#334155",
} as const;

export const OPTIONS = {
  a: {
    name: "Deep navy",
    colour: "#1e293b", field: "#28374c", deep: "#374a60", line: "#425366",
    description: "The original composition on a deeper navy palette.",
    headerAlt: "Falling stacks of angled bars and outlines in a deep navy palette.",
    alt: "The original falling-stacks composition with angled bars, outlines and the Sorted app icon, in a deep navy palette.",
  },
  b: {
    name: "Slate",
    colour: "#334155", field: "#3d4f66", deep: "#4c627a", line: "#576b80",
    description: "The same composition with a mid-depth slate palette.",
    headerAlt: "Falling stacks of angled bars and outlines in a slate palette.",
    alt: "The original falling-stacks composition with angled bars, outlines and the Sorted app icon, in a slate palette.",
  },
  c: {
    name: "Blue slate",
    colour: "#3c4664", field: "#465475", deep: "#556789", line: "#60708f",
    description: "The same composition with a slightly bluer palette.",
    headerAlt: "Falling stacks of angled bars and outlines in a blue slate palette.",
    alt: "The original falling-stacks composition with angled bars, outlines and the Sorted app icon, in a blue slate palette.",
  },
} as const;

export function artworkAlt(slot: Slot, variant: Variant) {
  return slot === "header" ? OPTIONS[variant].headerAlt : OPTIONS[variant].alt;
}

export function assetFile(slot: Slot, variant: Variant, small = false) {
  const size = small && slot === "search" ? "1920x1280" : `${FORMATS[slot].width}x${FORMATS[slot].height}`;
  return `sorted-${slot}-${variant}-${size}.png`;
}

export const MEDIA = "/design-media/c41-app-store";
