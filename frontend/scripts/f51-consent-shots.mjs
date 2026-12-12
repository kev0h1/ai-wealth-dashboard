// F51: renders the real OAuthConsentCard for each assistant at 390px, light and
// dark, for the Finexer journey screens. Not a check:* gate and not a /design
// preview. Run through the tsx loader:
//   node --no-warnings --experimental-loader ./scripts/_tsx-loader.mjs scripts/f51-consent-shots.mjs <outDir> <puppeteer-core path> <chrome path>
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import OAuthConsentCard from "../app/oauth/consent/OAuthConsentCard.tsx";

const [outDir, puppeteerPath, chromePath] = process.argv.slice(2);
mkdirSync(outDir, { recursive: true });
const { default: puppeteer } = await import(puppeteerPath);

const scopes = [
  { scope: "accounts:read", description: "" },
  { scope: "plans:read", description: "" },
  { scope: "insights:read", description: "" },
];
const css = (await postcss([tailwind()]).process(
  `@import "tailwindcss"; @source "../app/oauth/consent"; @custom-variant dark (&:is(.dark, .dark *));
   body { margin:0; background:#f0f2f7; color:#0f172a; font-family: system-ui, sans-serif; }
   .dark body, body.dark { background:#0f172a; color:#f1f5f9; } :root { color-scheme: light; } .dark { color-scheme: dark; }`,
  { from: new URL("../app/x.css", import.meta.url).pathname },
)).css;

const tmp = mkdtempSync(join(tmpdir(), "f51-shots-"));
const profile = mkdtempSync(join(tmpdir(), "f51-chrome-"));
const browser = await puppeteer.launch({ executablePath: chromePath, headless: true, userDataDir: profile, args: ["--no-sandbox"] });
try {
  for (const [name, host] of [["Claude", "claude.ai"], ["ChatGPT", "chatgpt.com"]]) {
    for (const theme of ["light", "dark"]) {
      const body = renderToStaticMarkup(h(OAuthConsentCard, { clientName: name, redirectHost: host, scopes, onApprove() {}, onDeny() {} }));
      const file = join(tmp, `${name}-${theme}.html`);
      writeFileSync(file, `<!doctype html><html class="${theme === "dark" ? "dark" : ""}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>${css}</style></head><body class="${theme === "dark" ? "dark" : ""}">${body}</body></html>`);
      const page = await browser.newPage();
      await page.setViewport({ width: 390, height: 844, deviceScaleFactor: 2 });
      await page.goto(`file://${file}`);
      await page.screenshot({ path: join(outDir, `consent-${name.toLowerCase()}-${theme}.png`), fullPage: true });
      await page.close();
    }
  }
} finally {
  await browser.close();
  rmSync(tmp, { recursive: true, force: true });
  rmSync(profile, { recursive: true, force: true });
}
console.log("shots ok");
