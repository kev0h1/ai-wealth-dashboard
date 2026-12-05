// F46 design round only. This shape matches F45; no published notice is loaded.
export type Notice = {
  id: string;
  documents: ("privacy" | "terms")[];
  version: string;
  effective_date: string;
  summary: string;
  links: { document: "privacy" | "terms"; label: string; url: string }[];
};

export const EXAMPLES = [
  ["both", "Both documents"],
  ["privacy", "Privacy only"],
  ["terms", "Terms only"],
  ["long", "Long summary"],
  ["save-error", "Dismiss fails once"],
  ["none", "No notice"],
] as const;
export type Example = typeof EXAMPLES[number][0];

export function fixtureNotice(example: Example, next = false): Notice | null {
  if (example === "none") return null;
  const documents: Notice["documents"] = example === "privacy" ? ["privacy"] : example === "terms" ? ["terms"] : ["privacy", "terms"];
  return {
    id: next ? "example-change-2" : "example-change-1",
    documents,
    version: next ? "2027-02" : "2027-01",
    effective_date: next ? "2027-02-01" : "2027-01-01",
    summary: next
      ? "We have made a further update. Read the updated documents for the details of this change."
      : example === "long"
        ? "We have clarified how we use bank data, which service providers help us deliver Sorted, and how to contact us about a complaint. The updated documents explain these changes in more detail. You can read them now or find them again in Settings. This example uses a longer summary to check that all of the wording remains readable on a small screen, without truncation or a separate scrolling area.\n\nThe full documents remain available after you dismiss this notice."
        : example === "privacy"
          ? "We have clarified how we use bank data and which service providers help us deliver Sorted."
          : example === "terms"
            ? "We have clarified how to contact us about a complaint and what happens next."
            : "We have clarified how we use bank data and how to contact us about a complaint.",
    links: documents.map(document => ({
      document,
      label: document === "privacy" ? "Privacy Policy" : "Terms of Service",
      url: document === "privacy" ? "/privacy" : "/terms",
    })),
  };
}
