// Manual G515 regression fixture. Only fictional data, real production components.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import { openBrowser } from "./_plan-browser.mjs";

const root = process.cwd();
const out = await mkdtemp(path.join(tmpdir(), "g515-account-"));
const evidence = path.resolve("../.impeccable/review/g515");
await mkdir(evidence, { recursive: true });
const entry = `
import React,{useState} from 'react';import{createRoot}from'react-dom/client';
import UpcomingAccountsCard from './components/upcoming/UpcomingAccountsCard';
import UpcomingAccountDetails from './components/upcoming/UpcomingAccountDetails';
import HomeEstateSection from './components/HomeEstateSection';
import{positionsFromToday}from './lib/upcomingAccounts';
import{BalancesHiddenContext}from './lib/balancesHidden';
const q=new URLSearchParams(location.search),hidden=q.has('hidden');
document.documentElement.className=q.get('mode')==='dark'?'dark':'';
const bank=(id,name,balance)=>({id,name,balance,provider:'Northbridge',currency:'GBP',type:'BANK',subtype:'TRANSACTION',status:'connected',include_in_safe_to_spend:true});
const a=bank('affected','Affected current',240.13),b=bank('unaffected','Unaffected current',120.11),c=bank('fine','Ready current',500),manual={...bank('manual','Manual account',80),manual:true};
const eligibility=value=>({uncertain:false,plans_reserved:0,spend_from_headroom:value,spend_from_requires_move:false,after_payments_and_money_in:value,after_payments:value,after_payments_and_plans:value,low_point:value,low_point_and_plans:value});
const positions={affected:eligibility(-5.05),unaffected:eligibility(-12),fine:eligibility(8)};
const ready=positionsFromToday(positions,[a,b,c],'ready');
const summary=(account,value)=>({id:account.id,bank:account.provider,name:account.name,opening:account.balance,income:0,transfersIn:0,outgoing:account.balance-value,closing:value,shortfall:Math.max(0,-value),status:value<0?'short':'covered',firstShortDate:value<0?'2026-12-10':null,hasUnassignedIncome:false,events:[],position:ready[account.id]});
const affected={...summary(a,-5.05),updating:true},unaffected=summary(b,-12),fine=summary(c,8);
const unknown={...affected,id:'unknown',name:'Unknown prior figure',opening:null,outgoing:0,closing:null,shortfall:null,status:'unknown',firstShortDate:null,position:undefined};
const syncOnly={...summary(a,-5.05),id:'sync-only',name:'Bank sync only',position:positionsFromToday(positions,[a,b,c],'loading').affected};
function App(){const[opened,setOpened]=useState('');return <BalancesHiddenContext.Provider value={hidden}>
 <main data-opened={opened} className='mx-auto max-w-xl space-y-6 p-4'>
  <section data-g515-upcoming><UpcomingAccountsCard accounts={[affected,unaffected,unknown,fine]} plans={[]} plansStatus='ready' periodLabel='Payments through 15 December' onOpen={account=>setOpened(account.id)}/></section>
  <section data-g515-detail className='glass-card rounded-2xl p-4'><UpcomingAccountDetails account={affected} plans={[]} plansStatus='ready' periodLabel='Payments through 15 December'/></section>
  <section data-g515-estate><HomeEstateSection loading={false} accountCount={3} totalAccountCount={3} topPickAccounts={[a,b,manual]} pinnedIds={['affected']} onOpenAccount={()=>{}} onOpenInvestments={()=>{}} onViewAll={()=>{}} emptyState={null} availabilitySnapshot={{status:q.has('failed')?'failed':'ready',positions,updatingAccountIds:['affected','manual']}}/></section>
  <section data-g515-bank-sync><UpcomingAccountsCard accounts={[syncOnly]} plans={[]} plansStatus='ready' periodLabel='Payments through 15 December' onOpen={()=>{}}/></section>
 </main>
</BalancesHiddenContext.Provider>};createRoot(document.getElementById('root')).render(<App/>);`;

await build({ stdin: { contents: entry, resolveDir: root, loader: "tsx" }, bundle: true, jsx: "automatic", loader: { ".css": "local-css" }, outfile: path.join(out, "bundle.js"), define: { "process.env.NODE_ENV": '"production"', "process.env": "{}" }, plugins: [{ name: "peripheral", setup(b) {
  b.onResolve({ filter: /PennySheetProvider$/ }, () => ({ path: "penny", namespace: "peripheral" }));
  b.onResolve({ filter: /IconProvider$/ }, () => ({ path: "icons", namespace: "peripheral" }));
  b.onResolve({ filter: /^next\/navigation$/ }, () => ({ path: "navigation", namespace: "peripheral" }));
  b.onLoad({ filter: /.*/, namespace: "peripheral" }, args => ({ contents: args.path === "penny" ? "export const setPennyScreenView=()=>{};export const usePennySheet=()=>({open(){}});" : args.path === "icons" ? "export const useCategoryIcons=()=>({icons:{}});" : "export const useRouter=()=>({push(){},prefetch(){}});export const usePathname=()=>'/';export const useSearchParams=()=>new URLSearchParams();" }));
} }] });
const css = (await postcss([tailwind({ base: root })]).process(await readFile("app/globals.css", "utf8"), { from: path.resolve("app/globals.css") })).css;
await writeFile(path.join(out, "styles.css"), `${css}\n${await readFile(path.join(out, "bundle.css"), "utf8")}`);
const html = `<meta name=viewport content="width=device-width,initial-scale=1"><link rel=stylesheet href=/styles.css><style>@font-face{font-family:Figtree;src:url(/fonts/Figtree.ttf);font-display:swap}@font-face{font-family:JetBrains;src:url(/fonts/JetBrainsMono.ttf);font-display:swap}:root{--font-figtree:Figtree;--font-jbmono:JetBrains}body{margin:0;font-family:Figtree,sans-serif}</style><div id=root></div><script src=/bundle.js></script>`;
const server = createServer(async (req, res) => {
  try {
    const url = new URL(req.url ?? "/", "http://fixture").pathname;
    const asset = url === "/bundle.js" || url === "/styles.css";
    const font = /^\/fonts\/(Figtree|JetBrainsMono)\.ttf$/.test(url);
    res.setHeader("content-type", font ? "font/ttf" : url === "/bundle.js" ? "application/javascript" : url === "/styles.css" ? "text/css" : "text/html");
    res.end(asset ? await readFile(path.join(out, url.slice(1))) : font ? await readFile(path.join(root, "public/design-media/c22/crafted/fonts", path.basename(url))) : html);
  } catch { res.statusCode = 404; res.end(); }
});

const readings = `(()=>{
 const text=selector=>document.querySelector(selector)?.textContent;
 const row=id=>'[data-g515-upcoming] [data-account-row="'+id+'"]';
 const home=id=>document.querySelectorAll('[data-g515-estate] button[aria-label]')[{affected:0,unaffected:1,manual:2}[id]]?.parentElement;
 return {
  affected:text(row('affected')+' [data-status-amount]'),caption:text(row('affected')+' [data-status-text]'),
  cue:text(row('affected')+' [data-status-cue]'),signal:document.querySelector(row('affected')+' [data-status-signal]')?.getAttribute('data-status-signal'),
  unaffected:text(row('unaffected')),unknown:text(row('unknown')),detail:text('[data-g515-detail]'),
  working:!!document.querySelector('[data-g515-detail] [data-g417-working]'),
  homeAffected:home('affected')?.querySelector('[data-g339-availability]')?.textContent,
  homeUnaffected:home('unaffected')?.querySelector('[data-g339-availability]')?.textContent,
  homeManual:!!home('manual')?.querySelector('[data-g339-availability]'),
  homeAria:home('affected')?.querySelector('button')?.getAttribute('aria-label'),
  bankSync:text('[data-g515-bank-sync]'),bankPlaceholder:!!document.querySelector('[data-g515-bank-sync] [data-status-amount] [aria-hidden="true"]')
 };
})()`;

let browser;
try {
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  browser = await openBrowser({ origin: `http://127.0.0.1:${server.address().port}`, output: evidence });
  const metrics = [];
  for (const width of [320, 390, 1440]) for (const mode of ["light", "dark"]) {
    await browser.viewport(width, width < 500 ? 844 : 1100);
    await browser.navigate(`/?mode=${mode}`, "document.querySelector('[data-account-row=affected] [data-updating]')");
    const r = await browser.evaluate(readings);
    assert.equal(r.affected, "−£5.05"); assert.equal(r.caption, "Updating"); assert.equal(r.cue, "Checking"); assert.equal(r.signal, "unknown");
    assert.match(r.unaffected, /Short/); assert.match(r.unaffected, /−£12/); assert.doesNotMatch(r.unaffected, /Updating|Checking/);
    assert.match(r.unknown, /Not yet known/); assert.match(r.unknown, /Updating/); assert.doesNotMatch(r.unknown, /£/);
    assert.match(r.detail, /Available to spend/); assert.match(r.detail, /−£5\.05/); assert.match(r.detail, /Checking/); assert.equal(r.working, false);
    assert.doesNotMatch(r.detail, /Projected at payday|Suggested move|Short/);
    assert.match(r.homeAffected, /−£5/); assert.match(r.homeAffected, /Checking · Updating/); assert.match(r.homeAria, /last confirmed/);
    assert.match(r.homeUnaffected, /−£12/); assert.doesNotMatch(r.homeUnaffected, /Updating|Checking/); assert.equal(r.homeManual, false);
    assert.match(r.bankSync, /Checking/); assert.match(r.bankSync, /Figure pending/); assert.doesNotMatch(r.bankSync, /Updating|−£5/); assert.equal(r.bankPlaceholder, true);
    const geometry = await browser.evaluate(`(()=>{
      const clearance=(outer,inner)=>{const r=outer.getBoundingClientRect(),c=inner.getBoundingClientRect(),s=getComputedStyle(outer);return{top:c.top-r.top-parseFloat(s.borderTopWidth),bottom:r.bottom-c.bottom-parseFloat(s.borderBottomWidth),height:r.height}};
      const rows=[...document.querySelectorAll('[data-balanced-row]')].filter(e=>!e.closest('[inert]')).map(e=>({id:e.getAttribute('data-balanced-row'),...clearance(e,e.querySelector('[data-row-content]'))}));
      const estate=[...document.querySelectorAll('[data-g515-estate] button[aria-label]')].map(button=>{const e=button.parentElement,r=e.getBoundingClientRect(),blocks=[...e.children].filter(c=>c!==button),rects=blocks.map(c=>c.getBoundingClientRect()),s=getComputedStyle(e);return{id:button.getAttribute('aria-label'),height:r.height,top:Math.min(...rects.map(c=>c.top))-r.top-parseFloat(s.borderTopWidth),bottom:r.bottom-Math.max(...rects.map(c=>c.bottom))-parseFloat(s.borderBottomWidth)}});
      return{overflow:document.documentElement.scrollWidth>innerWidth+1,fonts:document.fonts.check('16px Figtree')&&document.fonts.check('16px JetBrains'),small:[...document.querySelectorAll('button')].filter(e=>!e.disabled&&!e.closest('[inert]')&&e.getBoundingClientRect().height<43.9).map(e=>e.textContent),rows,estate};
    })()`);
    assert.equal(geometry.overflow, false); assert.equal(geometry.fonts, true); assert.deepEqual(geometry.small, []);
    for (const row of [...geometry.rows, ...geometry.estate]) assert.ok(Math.abs(row.top - row.bottom) <= 1, JSON.stringify(row));
    metrics.push({ width, mode, ...geometry, readings: r });
    if (width !== 320) await browser.shot(`affected-${width}-${mode}`, { full: true });
  }
  await browser.save("metrics", metrics);
  await browser.viewport(390, 844);
  await browser.navigate("/?hidden", "document.querySelector('[data-g515-estate]')");
  const masked = await browser.evaluate(readings);
  assert.equal(masked.affected, "−£••••"); assert.match(masked.homeAffected, /−£••••/); assert.match(masked.homeAria, /negative amount hidden/);
  assert.equal(masked.caption, "Updating"); assert.equal(masked.cue, "Checking"); assert.doesNotMatch(masked.detail, /−£5/);
  await browser.shot("affected-390-masked", { full: true });
  await browser.navigate("/?failed", "document.querySelector('[data-g515-estate]')");
  assert.match((await browser.evaluate(readings)).homeAffected, /−£5/); // Previous stored amount survives a failed forecast refresh.
  await browser.navigate("/", "document.querySelector('[data-g515-upcoming]')");
  const firstAccount = await browser.evaluate("document.querySelector('[data-g515-upcoming] [data-account-row]').getAttribute('data-account-row')");
  await browser.key("Tab", "Tab", 9);
  assert.equal(await browser.evaluate("document.activeElement?.getAttribute('data-account-row')"), firstAccount);
  await browser.key("Enter", "Enter", 13);
  await browser.waitFor(`document.querySelector('main').dataset.opened===${JSON.stringify(firstAccount)}`);
  await browser.activate("document.querySelector('[data-g515-upcoming] [data-fine-fold]')");
  await browser.waitFor("document.querySelector('[data-g515-upcoming] [data-fine-fold]').getAttribute('aria-expanded')==='true'");
  assert.equal(await browser.evaluate("!!document.querySelector('[data-account-row=fine]')?.closest('[inert]')"), false);
  assert.deepEqual(browser.exceptions, []); assert.deepEqual(browser.apiRequests, []);
  await browser.save("metrics", metrics);
} finally {
  if (browser) await browser.close();
  await new Promise(resolve => server.close(resolve));
}
console.log("G515: retained figures, scope presentation, masking, keyboard, themes and balanced dividers passed");
