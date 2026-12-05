// Shipped content/controller/CSS in a disposable local browser fixture.
// No retained /design route, signed-in account or real policy request.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import { openBrowser } from "./_plan-browser.mjs";

const scratch = await mkdtemp(path.join(tmpdir(), "f46-notice-"));
const output = process.env.F46_EVIDENCE ?? await mkdtemp(path.join(tmpdir(), "f46-evidence-"));
await mkdir(output, { recursive: true });
const entry = `
import React,{useEffect,useMemo,useState,useSyncExternalStore}from'react';import{createRoot}from'react-dom/client';
import{PolicyNoticeContent}from'./components/PolicyNoticeView';import{createPolicyNoticeController}from'./lib/policyNotice';
const p=new URLSearchParams(location.search),example=p.get('state')||'both',origin='https://uat.wealth.auriqltd.co.uk';
document.documentElement.classList.toggle('dark',p.get('mode')==='dark');
const documents=example==='privacy'?['privacy']:example==='terms'?['terms']:['privacy','terms'];
let latest={id:'example-a',version:'2099-01',effective_date:'2099-01-01',documents,summary:example==='long'?'A plain summary of changes to the Privacy Policy and Terms. '.repeat(14):'We have clarified how we use bank data and how to contact us about a complaint.',links:documents.map(document=>({document,label:document==='privacy'?'Privacy Policy':'Terms of Service',url:origin+'/'+document}))};
if(example==='none'||example==='loading')latest=null;
let fail=example==='save-error';const acknowledgements=new Set();window.fixture={posts:[],reads:0};
function App(){const[locked,setLocked]=useState(false);const c=useMemo(()=>createPolicyNoticeController({current:()=>true,read:async()=>{window.fixture.reads++;if(example==='loading')await new Promise(()=>{});return latest&&!acknowledgements.has(latest.id)?latest:null},acknowledge:async id=>{window.fixture.posts.push(id);await new Promise(r=>setTimeout(r,150));if(fail){fail=false;throw Error('fixture offline')}acknowledgements.add(id);return{acknowledged:true}}}),[]);
const state=useSyncExternalStore(c.subscribe,c.getSnapshot,c.getServerSnapshot);
useEffect(()=>{window.fixture.controller=c;window.fixture.newChange=()=>{latest={...latest,id:'example-b',version:'2099-02',effective_date:'2099-02-01'};return c.refresh(true)};window.fixture.lock=()=>{c.stop();setLocked(true)};window.fixture.unlock=()=>{setLocked(false);return c.start()};void c.start();return()=>c.stop()},[c]);
return <PolicyNoticeContent state={state} onDismiss={c.dismiss} locked={locked} appOrigin={origin}><section data-example-page style={{paddingTop:p.get('page')==='settings'?'max(24px, var(--page-safe-top, env(safe-area-inset-top, 0px)))':'var(--page-safe-top, env(safe-area-inset-top, 0px))'}}><div data-example-content style={{padding:p.get('page')==='settings'?'0 16px':'20px 16px 0'}}><h1 style={{fontSize:20,fontWeight:700}}>Example app content</h1><a href='#details' style={{display:'inline-flex',minHeight:44,alignItems:'center'}}>Continue</a></div></section></PolicyNoticeContent>}
createRoot(document.getElementById('app-shell')).render(<App/>);
`;
const server = createServer(async (req, res) => {
  try {
    const url = req.url ?? "/";
    if (["/bundle.js", "/styles.css"].includes(url)) {
      res.setHeader("Content-Type", url.endsWith("css") ? "text/css" : "text/javascript");
      res.end(await readFile(path.join(scratch, url.slice(1))));
    } else if (url === "/Figtree.ttf") {
      res.setHeader("Content-Type", "font/ttf");
      res.end(await readFile("public/design-media/c22/crafted/fonts/Figtree.ttf"));
    } else {
      res.setHeader("Content-Type", "text/html");
      res.end(`<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><link rel="stylesheet" href="/styles.css"><style>@font-face{font-family:Figtree;src:url(/Figtree.ttf)}:root{--font-figtree:Figtree}body{margin:0;font-family:Figtree,sans-serif;background:#f0f2f7;color:#0f172a}.dark{color-scheme:dark}.dark body{background:#0f172a;color:#f1f5f9}</style></head><body><main id="app-shell"></main><script src="/bundle.js"></script></body></html>`);
    }
  } catch { res.statusCode = 404; res.end("missing"); }
});
let browser;
const readings = [];
try {
  await build({ stdin: { contents: entry, resolveDir: process.cwd(), loader: "tsx" }, bundle: true, loader: { ".css": "local-css" }, outfile: path.join(scratch, "bundle.js"), jsx: "automatic", define: { "process.env": "{}" } });
  const globalCss = (await postcss([tailwind({ base: process.cwd() })]).process(await readFile("app/globals.css", "utf8"), { from: path.resolve("app/globals.css") })).css;
  await writeFile(path.join(scratch, "styles.css"), globalCss + "\n" + await readFile(path.join(scratch, "bundle.css"), "utf8"));
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  browser = await openBrowser({ origin: `http://127.0.0.1:${server.address().port}`, output });
  await browser.call("Network.setCacheDisabled", { cacheDisabled: true });
  await browser.call("Emulation.setFocusEmulationEnabled", { enabled: true });
  await browser.call("Page.bringToFront");
  const open = async (query, width = 390, safeTop = 0) => {
    await browser.viewport(width, 844);
    await browser.call("Emulation.setSafeAreaInsetsOverride", { insets: { top: safeTop, left: 0, right: 0, bottom: 0 } });
    await browser.navigate(`/?${query}`, "window.fixture?.controller");
    await browser.waitFor("window.fixture.reads>0");
    await browser.settle();
  };
  const measure = async (label, safeTop = 0, expectedGap = 20) => {
    await browser.settle();
    const m = await browser.evaluate(`(()=>{
      const card=document.querySelector('[data-policy-notice]'),box=e=>e.getBoundingClientRect(),css=e=>getComputedStyle(e);
      const background=e=>css(e).backgroundColor==='rgba(0, 0, 0, 0)'&&e.parentElement?background(e.parentElement):css(e).backgroundColor;
      const lum=color=>{const c=color.match(/[\\d.]+/g).slice(0,3).map(Number).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4});return .2126*c[0]+.7152*c[1]+.0722*c[2]};
      const basic={overflow:document.documentElement.scrollWidth>innerWidth+1,visible:!!card};if(!card)return basic;
      const body=card.querySelector('[data-notice-body]'),links=card.querySelector('[data-notice-links]'),br=box(body),lr=box(links),items=[...links.children].map(box),r=box(card);
      return {...basic,cardTop:r.top,cardBottom:r.bottom,body:[box(body.firstElementChild).top-br.top,br.bottom-box(body.lastElementChild).bottom],links:[Math.min(...items.map(r=>r.top))-lr.top-1,lr.bottom-Math.max(...items.map(r=>r.bottom))],contentGap:box(document.querySelector('[data-example-content] h1')).top-r.bottom,small:[...card.querySelectorAll('button,a')].filter(e=>box(e).height<43.9).map(e=>e.textContent),urls:[...links.children].map(e=>e.href),contrast:[...card.querySelectorAll('h2,p,a,span,button')].filter(e=>!e.disabled).map(e=>{const a=lum(css(e).color),b=lum(background(e));return(Math.max(a,b)+.05)/(Math.min(a,b)+.05)})};
    })()`);
    readings.push({ label, safeTop, ...m });
    assert.equal(m.overflow, false, `${label}: overflow`);
    if (!m.visible) return;
    assert.equal(m.cardTop, 20 + safeTop, `${label}: one safe inset before the notice`);
    assert.equal(m.contentGap, expectedGap, `${label}: no second safe inset before app content`);
    for (const pair of [m.body, m.links]) assert.ok(Math.abs(pair[0] - pair[1]) <= 1, `${label}: divider symmetry`);
    assert.deepEqual(m.small, []);
    assert.ok(m.contrast.every(ratio => ratio >= 4.5), `${label}: contrast`);
    assert.ok(m.urls.length && m.urls.every(url => /^https:\/\/uat\.wealth\.auriqltd\.co\.uk\/(privacy|terms)$/.test(url)), `${label}: actual F45 absolute document links`);
  };
  for (const mode of ["light", "dark"]) for (const width of [320, 390, 1280]) {
    for (const state of ["both", "privacy", "terms", "long"]) {
      const safe = width < 600 ? 44 : 0;
      await open(`mode=${mode}&state=${state}`, width, safe);
      await measure(`${mode}-${width}-${state}`, safe);
      if (state === "both" && width !== 320) await browser.shot(`${mode}-${width}`);
      if (state === "long" && width === 320) await browser.shot(`${mode}-${width}-long`, { full: true });
    }
  }
  for (const page of ["home", "settings"]) for (const mode of ["light", "dark"]) {
    await open(`mode=${mode}&page=${page}`, 390, 44);
    await measure(`${page}-${mode}-safe-area`, 44, page === "settings" ? 24 : 20);
  }
  await open("state=save-error", 390, 44);
  await browser.key("Tab", "Tab", 9);
  const dismiss = "document.querySelector('[aria-label=\"Dismiss policy update\"]')";
  await browser.evaluate(`${dismiss}.focus()`);
  assert.equal(await browser.evaluate(`${dismiss}.matches(':focus-visible')`), true);
  await browser.key("Enter", "Enter", 13);
  await browser.waitFor("document.body.innerText.includes('We couldn’t save your dismissal')");
  await measure("failed-save", 44);
  await browser.shot("failed-save");
  await browser.activate(dismiss);
  await browser.waitFor("!document.querySelector('[data-policy-notice]')");
  assert.equal(await browser.evaluate("document.activeElement?.textContent"), "Policy update dismissed.");
  assert.equal(await browser.evaluate("getComputedStyle(document.querySelector('[data-example-page]')).paddingTop"), "44px", "page regains its own top inset after dismissal");
  await browser.evaluate("window.fixture.newChange()");
  await browser.waitFor("document.querySelector('time')?.dateTime==='2099-02-01'");
  await measure("new-change", 44);
  await browser.evaluate("window.fixture.lock()"); await browser.waitFor("!document.querySelector('[data-policy-notice]')");
  assert.equal(await browser.evaluate("!!document.querySelector('[data-example-page]')"), true, "locking keeps page content mounted");
  await browser.evaluate("window.fixture.unlock()"); await browser.waitFor("document.querySelector('[data-policy-notice]')");
  for (const state of ["none", "loading"]) {
    await open(`state=${state}`, 390, 44);
    await measure(state);
    assert.equal(await browser.evaluate("!!document.querySelector('[data-policy-notice]')"), false);
  }
  assert.deepEqual(browser.exceptions, []);
  assert.deepEqual(browser.apiRequests, []);
  await browser.save("checks", { readings, exceptions: browser.exceptions, apiRequests: browser.apiRequests });
  console.log(`F46: ${readings.length} production geometry/contrast checks, real-content dismissal/retry/focus, native safe-area restoration and newer-change behaviour passed. ${output}`);
} catch (error) {
  if (browser) {
    await browser.shot("failed", { full: true });
    const page = await browser.evaluate("({ready:document.readyState,visible:document.visibilityState,html:document.documentElement.outerHTML.slice(-4000),resources:performance.getEntriesByType('resource').map(r=>({name:r.name,size:r.transferSize,duration:r.duration}))})");
    await browser.save("checks-incomplete", { readings, error: error.message, exceptions: browser.exceptions, page });
  }
  throw error;
} finally {
  browser?.close();
  if (server.listening) await new Promise(resolve => server.close(resolve));
  await rm(scratch, { recursive: true, force: true });
}
