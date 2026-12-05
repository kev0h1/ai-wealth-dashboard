// G511: real Home/Upcoming surfaces under the shared update journal. Run manually, never against live data.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import { openBrowser } from "./_plan-browser.mjs";

const root = process.cwd(), out = await mkdtemp(path.join(tmpdir(), "g511-updating-")), evidence = path.resolve("../.impeccable/review/g511-foldin");
await mkdir(evidence, { recursive: true });
const snapshot = JSON.parse(await readFile(path.resolve(root, "../backend/tests/scenarios/out/g481-kevins-shape-money-in-offsets-the-bill-and-is-not-short.json"), "utf8"));
const entry = `
import React,{useState,useSyncExternalStore}from"react";import{createRoot}from"react-dom/client";

import SafeToSpendCard from"./components/SafeToSpendCard";import UpcomingAccountsCard from"./components/upcoming/UpcomingAccountsCard";
import{BalancesHiddenContext}from"./lib/balancesHidden";import{createUpcomingUpdates,upcomingFiguresPending}from"./lib/upcomingUpdates";import{positionsFromToday}from"./lib/upcomingAccounts";
const snap=${JSON.stringify(snapshot)},q=new URLSearchParams(location.search),journal=createUpcomingUpdates();
document.documentElement.className=q.get('mode')==='dark'?'dark':'';
const safe={...snap.safe_to_spend,status:'ok',next_payday:snap.cashflow.next_payday,days_until_payday:snap.days_to_payday,bills_total:0,income_before_payday:0,buffer:0,last_synced:'2026-12-05T10:24:00Z'};
let write=q.has('ready')?null:journal.begin({kind:'edit',key:'fixture',date:'2026-12-15',new_amount:80});
function summaries(pending){const positions=positionsFromToday(snap.account_eligibility,snap.accounts,pending?'loading':'ready')||{};return Object.entries(positions).filter(([,p])=>p.availability||p.availabilityPending).map(([id,position])=>{const a=snap.accounts.find(x=>x.id===id);return{id,bank:a.provider,name:a.name,opening:a.balance,income:0,transfersIn:0,outgoing:0,closing:a.balance,shortfall:0,status:'covered',firstShortDate:null,hasUnassignedIncome:false,events:[],position}})}
function App(){const[hidden,setHidden]=useState(q.has('hidden')),[safeVersion,setSafe]=useState(1),[todayVersion,setToday]=useState(1);const state=useSyncExternalStore(journal.subscribe,journal.snapshot),pending=upcomingFiguresPending(state,{data_version:safeVersion},{data_version:todayVersion});return <BalancesHiddenContext.Provider value={hidden}><main className="mx-auto max-w-xl space-y-6 p-4"><aside data-g511-controls className="flex flex-wrap gap-2">{[['Begin write',()=>{write=journal.begin({kind:'edit',key:'fixture',new_amount:80})}],['Acknowledge receipt 2',()=>journal.acknowledge(write,{ok:true,data_version:2})],['Settle safe 2',()=>setSafe(2)],['Settle both 2',()=>{setSafe(2);setToday(2)}],['Toggle hidden',()=>setHidden(!hidden)]].map(([label,action])=><button key={label} type="button" className="min-h-11 rounded-lg border px-3 text-sm" onClick={action}>{label}</button>)}</aside><section data-g511-safe><SafeToSpendCard data={{...safe,data_version:safeVersion}} loading={false} onRetry={()=>{}} previewBalancesVisible={!hidden} syncing={pending?{kind:'background',asOf:safe.last_synced}:undefined}/></section><section data-g511-accounts><UpcomingAccountsCard accounts={summaries(pending)} periodLabel="Payments through 30 November" plans={[]} plansStatus="ready" onOpen={()=>{}}/></section></main></BalancesHiddenContext.Provider>};createRoot(document.getElementById('root')).render(<App/>);`;

await build({stdin:{contents:entry,resolveDir:root,loader:"tsx"},bundle:true,jsx:"automatic",loader:{".css":"local-css"},outfile:path.join(out,"bundle.js"),define:{"process.env.NODE_ENV":"\"production\"","process.env":"{}"},plugins:[{name:"router",setup(b){b.onResolve({filter:/PennySheetProvider$/},()=>({path:"penny",namespace:"peripheral"}));b.onLoad({filter:/.*/,namespace:"peripheral"},()=>({contents:"export const setPennyScreenView=()=>{};export const usePennySheet=()=>({open(){}});"}));b.onResolve({filter:/^next\/navigation$/},()=>({path:"navigation",namespace:"router"}));b.onLoad({filter:/.*/,namespace:"router"},()=>({contents:"export const useRouter=()=>({push(){},prefetch(){}});export const usePathname=()=>\"/\";export const useSearchParams=()=>new URLSearchParams();"}));}}]});
const css=(await postcss([tailwind({base:root})]).process(await readFile(path.join(root,"app/globals.css"),"utf8"),{from:path.join(root,"app/globals.css")})).css;
await writeFile(path.join(out,"styles.css"),`${css}\n${await readFile(path.join(out,"bundle.css"),"utf8")}`);
const server=createServer(async(req,res)=>{try{const u=req.url??"/";res.setHeader("content-type",u==="/bundle.js"?"application/javascript":u==="/styles.css"?"text/css":"text/html");res.end(u==="/bundle.js"||u==="/styles.css"?await readFile(path.join(out,u.slice(1))):"<meta name=viewport content='width=device-width,initial-scale=1'><link rel=stylesheet href=/styles.css><main id=root></main><script src=/bundle.js></script>")}catch{res.statusCode=404;res.end()}});
let browser;
try {
 await new Promise(r=>server.listen(0,"127.0.0.1",r));
 browser=await openBrowser({origin:`http://127.0.0.1:${server.address().port}`,output:evidence});const metrics=[];
 for(const width of [320,390,1440]) for(const mode of ["light","dark"]) for(const phase of ["pending","ready"]){
  await browser.viewport(width,width<500?844:1100);await browser.navigate(`/?mode=${mode}${phase==='ready'?'&ready':''}`,"document.querySelector('[data-g511-safe] h2')");
  const m=await browser.evaluate(`(()=>{const rows=[...document.querySelectorAll('[data-balanced-row]')].filter(e=>!e.closest('[inert]')),controls=[...document.querySelectorAll('button')].filter(e=>!e.closest('[inert]'));return{overflow:document.documentElement.scrollWidth>innerWidth+1,small:controls.filter(e=>!e.disabled&&e.getBoundingClientRect().height<43.9).map(e=>e.textContent),rows:rows.map(e=>{const r=e.getBoundingClientRect(),c=e.querySelector('[data-row-content]').getBoundingClientRect(),css=getComputedStyle(e);return{top:c.top-r.top-parseFloat(css.borderTopWidth),bottom:r.bottom-c.bottom-parseFloat(css.borderBottomWidth)}})}})()`);
  assert.equal(m.overflow,false);assert.deepEqual(m.small,[]);for(const row of m.rows)assert.ok(Math.abs(row.top-row.bottom)<=1,JSON.stringify(row));metrics.push({width,mode,phase,...m});
  if(phase==='pending'){const text=await browser.evaluate("document.body.innerText");assert.match(text,/Updating/);assert.match(text,/Last known amount/);assert.match(text,/Checking/);assert.match(text,/Figure pending/);assert.doesNotMatch(text,/Short/)}
  if(width===390||width===1440)await browser.shot(`${phase}-${width}-${mode}`,{full:true});
 }
 await browser.viewport(390,844);await browser.navigate('/','document.querySelector("[data-g511-controls]")');
 await browser.activate('document.querySelector("[data-g511-controls] button:nth-child(2)")');
 await browser.activate('document.querySelector("[data-g511-controls] button:nth-child(3)")');
 assert.match(await browser.evaluate('document.body.innerText'),/Updating/,'safe alone cannot clear the shared cue');
 await browser.activate('document.querySelector("[data-g511-controls] button:nth-child(4)")');
 assert.doesNotMatch(await browser.evaluate('document.body.innerText'),/Updating|Figure pending/,'both matching displayed payloads settle');
 await browser.navigate('/?hidden','document.querySelector("[data-g511-safe] h2")');
 assert.doesNotMatch(await browser.evaluate('document.body.innerText'),/£5\.05|Short/,'hidden pending figures reveal no amount or old risk');
 await browser.save('metrics',metrics);
} finally {if(browser)await browser.close();await new Promise(r=>server.close(r));}
console.log('G511: real Updating and Checking surfaces, matching versions, themes and balanced dividers passed');
