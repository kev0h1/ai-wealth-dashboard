// A198 fold-in gate. Bundles the shipped login and email components with only
// platform, network and token/session fixture seams. It never reaches an API.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { tmpdir } from "node:os";
import path from "node:path";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import { openBrowser } from "./_plan-browser.mjs";

const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const out = await mkdtemp(path.join(tmpdir(), "a198-login-screen-"));
const evidence = path.join(frontend, ".impeccable/review/a198-foldin");
const retainEvidence = process.env.A198_SAVE_REVIEW === "1";
if (retainEvidence) await mkdir(evidence, { recursive: true });

const entry = `
import React from "react";
import { createRoot } from "react-dom/client";
import LoginScreen from "./components/LoginScreen";
const query = new URLSearchParams(location.search);
document.documentElement.className = query.get("theme") === "dark" ? "dark" : "";
window.fixture = { platform: query.get("platform") || "web", enabled: query.get("enabled") === "1", failure: query.get("failure") || "", method: query.get("method") || "code", requests: [], tokens: [], sessions: [], token: null, persistPending: false, late: null };
window.fetch=async(input,init={})=>{
  const u=String(input), f=window.fixture, method=String(init.method||'GET').toUpperCase();
  f.requests.push({u,method,body:init.body?JSON.parse(init.body):null});
  if(u.endsWith('/auth/email/enabled')) { if(f.failure==='enabled-error') throw Error('offline'); return new Response(JSON.stringify({enabled:f.enabled}),{status:f.failure==='enabled-404'?404:200}); }
  if(u.endsWith('/auth/email/request')) { if(f.failure==='request-429') return new Response('',{status:429,headers:{'Retry-After':'17'}}); if(f.failure==='request-404') return new Response('',{status:404}); return new Response(JSON.stringify({ok:true,method:f.method,expires_in:600}),{status:200}); }
  if(u.endsWith('/auth/email/verify')||u.endsWith('/auth/demo/login')) { if(f.failure==='late') return new Promise(resolve=>f.late={kind:'response',resolve}); if(f.failure==='invalid') return new Response('',{status:401}); return new Response(JSON.stringify({ok:true,session_token:u.endsWith('login')?'password-token':'code-token'}),{status:200}); }
  throw Error('unexpected fixture endpoint '+u);
};
async function signedIn(signal, fresh) { window.fixture.sessions.push({ signal: signal instanceof AbortSignal, fresh: !!fresh, token: window.fixture.token }); return "ok"; }
createRoot(document.getElementById("root")).render(<LoginScreen onSignedIn={signedIn}/>);
`;

const nativeFixture = `
export const isNativePlatform=()=>window.fixture.platform!=="web";
export const isIOSNative=()=>window.fixture.platform==="ios";
export const nativeGoogleLogin=async()=>"cancelled";
export const nativeAppleLogin=async()=>"cancelled";
export const cancelNativeLogin=()=>{};
`;
const apiFixture = `
export const API_BASE="/api";
export const gatedFetch=(...args)=>globalThis.fetch(...args);
`;
const authFixture = `
export const getToken=()=>window.fixture.token;
export const clearToken=()=>{window.fixture.token=null;};
export const setTokenAsync=token=>{window.fixture.tokens.push(token);window.fixture.token=token;if(window.fixture.persistPending)return new Promise(resolve=>window.fixture.late={kind:"persist",resolve});return Promise.resolve(true);};
`;

const server = createServer(async (req, res) => {
  try {
    const url = req.url ?? "/";
    if (url === "/bundle.js" || url === "/styles.css") {
      res.setHeader("Content-Type", url.endsWith("css") ? "text/css; charset=utf-8" : "application/javascript; charset=utf-8");
      res.end(await readFile(path.join(out, url.slice(1)))); return;
    }
    if (url.startsWith("/fonts/")) {
      res.setHeader("Content-Type", "font/ttf");
      res.end(await readFile(path.join(frontend, "public/design-media/c22/crafted/fonts", path.basename(url)))); return;
    }
    if (url === "/icons/icon-192.png") {
      res.setHeader("Content-Type", "image/png");
      res.end(await readFile(path.join(frontend, "public/icons/icon-192.png"))); return;
    }
    res.setHeader("Content-Type", "text/html; charset=utf-8");
    res.end(`<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><link rel="stylesheet" href="/styles.css"><style>@font-face{font-family:Figtree;src:url(/fonts/Figtree.ttf);font-display:swap}:root{--font-figtree:Figtree}body{margin:0;font-family:Figtree,sans-serif;background:#f0f2f7}.dark{color-scheme:dark}.dark body{background:#0f172a}</style></head><body><main id="root"></main><script src="/bundle.js"></script></body></html>`);
  } catch { res.statusCode = 404; res.end("missing"); }
});

let browser;
try {
  await build({
    stdin: { contents: entry, resolveDir: frontend, loader: "tsx" }, bundle: true, jsx: "automatic", loader: { ".css": "local-css" }, outfile: path.join(out, "bundle.js"), define: { "process.env": "{}" },
    plugins: [{ name: "a198-fixture-boundaries", setup(bundle) {
      const replace = (filter, pathName) => bundle.onResolve({ filter }, () => ({ path: pathName, namespace: "a198" }));
      replace(/^@\/lib\/nativeAuth$/, "native"); replace(/^@\/lib\/api$/, "api"); replace(/^@\/lib\/auth$/, "auth");
      bundle.onLoad({ filter: /.*/, namespace: "a198" }, args => ({ contents: args.path === "native" ? nativeFixture : args.path === "api" ? apiFixture : authFixture, loader: "js" }));
    }}],
  });
  const css = (await postcss([tailwind({ base: frontend })]).process(await readFile(path.join(frontend, "app/globals.css"), "utf8"), { from: path.join(frontend, "app/globals.css") })).css;
  let componentCss = ""; try { componentCss = await readFile(path.join(out, "bundle.css"), "utf8"); } catch {}
  await writeFile(path.join(out, "styles.css"), css + "\n" + componentCss);
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  browser = await openBrowser({ origin: `http://127.0.0.1:${server.address().port}`, output: retainEvidence ? evidence : out });
  await browser.viewport(390, 844);

  const email = "#signin-email", code = "#signin-code", password = "#signin-password";
  const text = () => browser.evaluate("document.body.innerText");
  const button = label => `Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===${JSON.stringify(label)})`;
  const tap = async label => { await browser.waitFor(button(label)); await browser.activate(button(label)); };
  const open = async params => { await browser.navigate(`/?${params}`, "window.fixture"); await browser.settle(); };
  const emailButton = `Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='Continue with email')`;
  const emailAvailable = () => browser.evaluate(`!!(${emailButton})`);
  const beginEmail = async () => {
    if (!await browser.evaluate(`!!document.querySelector(${JSON.stringify(email)})`)) await tap("Continue with email");
    await browser.waitFor(`!!document.querySelector(${JSON.stringify(email)})`);
  };
  const submitEmail = async address => {
    await beginEmail();
    await browser.type(`document.querySelector(${JSON.stringify(email)})`, address); await tap("Continue");
  };
  const requestChallenge = async address => {
    await submitEmail(address);
    await browser.waitFor(`!!document.querySelector(${JSON.stringify(code)})||!!document.querySelector(${JSON.stringify(password)})`);
  };

  // Feature discovery fails closed on explicit false, 404 and a rejected fetch.
  for (const failure of ["", "enabled-404", "enabled-error"]) {
    await open(`enabled=0&failure=${failure}`); await browser.waitFor("window.fixture.requests.some(x=>x.u.endsWith('/auth/email/enabled'))");
    assert.equal(await emailAvailable(), false, `email stays unavailable when enabled endpoint is ${failure || 'false'}`);
  }
  // The old reviewer affordances have gone, and the obsolete query cannot
  // create an email entry point while the server feature remains off.
  await open("enabled=0&demo=1");
  assert.equal(await browser.evaluate("!!document.querySelector('[aria-label=\"Sorted logo\"]')"), false, "logo is not an interactive reveal control");
  assert.equal(await browser.evaluate("document.body.innerText.includes('Demo sign-in')"), false, "demo entry is removed");
  assert.equal(await emailAvailable(), false, "old reviewer routes cannot reveal email sign-in");

  // Server-enabled email appears alongside the available provider controls on every target.
  for (const platform of ["web", "ios", "android"]) {
    await open(`enabled=1&platform=${platform}`); await browser.waitFor(`!!(${emailButton})`);
    assert.match(await text(), /Continue with Google/);
    assert.equal(await browser.evaluate(`(()=>{const s=(${emailButton}).querySelector('svg[data-phosphor-icon="envelope-simple"]');return !!s&&s.getAttribute('aria-hidden')==='true'&&s.getAttribute('width')==='20'&&s.getAttribute('fill')==='currentColor'})()`), true, "A200: email button carries a decorative 20px Phosphor envelope in currentColor");
    assert.equal(await browser.evaluate("!!Array.from(document.querySelectorAll('button')).find(b=>b.textContent.includes('Apple'))"), platform === "ios");
  }

  // Keyboard submits the real form; the transport normalises its request and
  // the single OTP field accepts a pasted six digit value.
  await open("enabled=1"); await browser.evaluate(`${emailButton}.click()`); await browser.waitFor(`!!document.querySelector(${JSON.stringify(email)})`); await browser.type(`document.querySelector(${JSON.stringify(email)})`, "  Person@Example.COM "); await browser.key("Enter", "Enter", 13); await browser.waitFor(`!!document.querySelector(${JSON.stringify(code)})`);
  assert.deepEqual(await browser.evaluate("window.fixture.requests.filter(x=>x.u.endsWith('/auth/email/request'))[0].body"), { email: "person@example.com" });
  assert.equal(await browser.evaluate(`document.querySelectorAll(${JSON.stringify(code)}).length`), 1);
  assert.equal(await browser.evaluate(`document.querySelector(${JSON.stringify(code)}).autocomplete`), "one-time-code");
  await browser.type(`document.querySelector(${JSON.stringify(code)})`, "12ab34567"); assert.equal(await browser.evaluate(`document.querySelector(${JSON.stringify(code)}).value`), "123456");

  // Code and arbitrary server-directed password routes persist before the
  // fresh session callback; it receives the actual AbortSignal.
  await browser.evaluate("window.fixture.persistPending=true"); await tap("Sign in"); await browser.waitFor("window.fixture.late?.kind==='persist'");
  assert.equal(await browser.evaluate("window.fixture.sessions.length"), 0); await browser.evaluate("window.fixture.late.resolve(true)"); await browser.waitFor("window.fixture.sessions.length===1");
  assert.deepEqual(await browser.evaluate("window.fixture.tokens"), ["code-token"]); assert.deepEqual(await browser.evaluate("window.fixture.sessions[0]"), { signal: true, fresh: true, token: "code-token" });
  await open("enabled=1&method=password"); await requestChallenge("arbitrary@example.com");
  assert.equal(await browser.evaluate(`!!document.querySelector(${JSON.stringify(password)})`), true, "server method selects password for any address"); await browser.type(`document.querySelector(${JSON.stringify(password)})`, "review-secret"); await tap("Sign in"); await browser.waitFor("window.fixture.sessions.length===1");
  assert.deepEqual(await browser.evaluate("window.fixture.tokens"), ["password-token"]);

  // Request errors and Back have clear, safe outcomes. A late verification
  // response after Back must neither write the token nor establish a session.
  await open("enabled=1&failure=request-429"); await submitEmail("a@example.com"); await browser.waitFor("document.body.innerText.includes('Too many attempts')"); assert.match(await text(), /1[78] seconds/);
  await open("enabled=1&failure=late"); await requestChallenge("late@example.com"); await browser.type(`document.querySelector(${JSON.stringify(code)})`, "123456"); await tap("Sign in"); await browser.waitFor("window.fixture.late?.kind==='response'"); await tap("Back to sign-in options"); await browser.evaluate("window.fixture.late.resolve(new Response(JSON.stringify({ok:true,session_token:'late'}),{status:200}))"); await browser.settle();
  assert.equal(await browser.evaluate("window.fixture.tokens.length"), 0); assert.equal(await browser.evaluate("window.fixture.sessions.length"), 0); assert.equal(await browser.evaluate("document.activeElement?.textContent.trim()"), "Continue with email", "Back restores its entry control focus");

  // Visual fold-in evidence: state snapshots, no overflow, 44px targets and
  // a symmetric identity row at phone/desktop and a 320px long address.
  const readings = [];
  for (const [width, state] of [[390, "options"], [390, "email"], [390, "code"], [390, "password"], [390, "error"], [1440, "options"], [1440, "email"], [1440, "code"], [1440, "password"], [1440, "error"], [320, "code"]]) for (const theme of ["light", "dark"]) {
    const method = state === "password" ? "password" : "code"; const failure = state === "error" ? "request-404" : "";
    await browser.viewport(width, width === 320 ? 720 : width === 1440 ? 1000 : 844); await open(`enabled=1&method=${method}&theme=${theme}&failure=${failure}`);
    if (state === "options") await browser.waitFor(emailButton);
    else if (state === "email") await beginEmail();
    else if (state === "error") { await submitEmail("error@example.com"); await browser.waitFor("document.body.innerText.includes('not available')"); }
    else await requestChallenge(width === 320 ? "very.long.address.for.a.narrow.screen@example.example" : "identity@example.com");
    const metrics = await browser.evaluate(`(()=>{const row=document.querySelector('[data-email-identity]'),input=document.querySelector('#signin-email,#signin-code,#signin-password');const r=row?.getBoundingClientRect(),style=row?getComputedStyle(row):null,children=row?[...row.children].map(x=>x.getBoundingClientRect()):[];return{width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth+1,inputSize:input?parseFloat(getComputedStyle(input).fontSize):null,small:[...document.querySelectorAll('button,input,a')].filter(x=>!x.disabled&&x.getBoundingClientRect().height>0&&x.getBoundingClientRect().height<43.9).map(x=>x.textContent||x.id),identity:row?[Math.min(...children.map(x=>x.top))-r.top-parseFloat(style.borderTopWidth),r.bottom-parseFloat(style.borderBottomWidth)-Math.max(...children.map(x=>x.bottom))]:null};})()`);
    assert.equal(metrics.overflow, false, `${width}px ${theme} has no horizontal overflow`); assert.deepEqual(metrics.small, [], `${width}px ${theme} controls are at least 44px`);
    if (metrics.inputSize !== null) assert.ok(metrics.inputSize >= 16, "touch fields remain at least 16px");
    if (metrics.identity) assert.deepEqual(metrics.identity, [12, 12], `identity row is balanced: ${metrics.identity}`);
    readings.push({ state, theme, ...metrics });
    if (retainEvidence) {
      await browser.evaluate("Promise.all([...document.images].map(image=>image.decode().catch(()=>{})))");
      await browser.shot(`${state}-${width}-${theme}`, { full: true });
    }
  }
  if (retainEvidence) await writeFile(path.join(evidence, "metrics.json"), JSON.stringify(readings, null, 2));
  assert.deepEqual(browser.exceptions, [], "no browser exceptions"); assert.deepEqual(browser.apiRequests, [], "all API traffic stayed inside the synthetic fixture");
  console.log(`a198 login-screen: ${readings.length} visual states and integration flows passed`);
} finally {
  browser?.close(); if (server.listening) await new Promise(resolve => server.close(resolve)); await rm(out, { recursive: true, force: true });
}
