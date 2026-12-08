import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { micromark } from "micromark";
import { gfmTable, gfmTableHtml } from "micromark-extension-gfm-table";
import { stripMcpSections } from "../../frontend/lib/legalContent.ts";
import { assertPublicLegalCopy } from "./legal-copy.mjs";

const abbreviatedOffice = "124 City Road, London, EC1V 2NX, United Kingdom";

function splitTitle(markdown, source) {
  const match = markdown.match(/^# ([^\n]+)\n+(?:\n)?([\s\S]*)$/);
  if (!match) throw new Error(source + " must begin with one level-one heading");
  return { title: match[1], body: match[2] };
}

function render(markdown) {
  return micromark(markdown, {
    extensions: [gfmTable()],
    htmlExtensions: [gfmTableHtml()],
    allowDangerousHtml: false,
  });
}

/**
 * Builds the public legal pages from the app's authoritative Markdown.
 * The title remains outside rendered HTML so callers can place exactly one
 * page heading in their layout.
 */
export async function loadLegalPages(repoRoot, registeredOffice) {
  const documents = [
    { slug: "privacy", file: "privacy.md" },
    { slug: "terms", file: "terms.md" },
  ];

  return Promise.all(documents.map(async ({ slug, file }) => {
    const source = join(repoRoot, "frontend", "content", file);
    const markdown = stripMcpSections(await readFile(source, "utf8"), false)
      .replaceAll(abbreviatedOffice, registeredOffice);
    const { title, body } = splitTitle(markdown, source);
    const html = render(body);
    assertPublicLegalCopy(`${title} ${html}`, slug, source);
    return { slug, title, html };
  }));
}
