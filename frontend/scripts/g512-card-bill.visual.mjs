// G512 production visual fixture. It renders the shipped editor, SheetFrame, DateField and statement parts.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import postcss from "postcss";
import tailwind from "@tailwindcss/postcss";
import { openBrowser } from "./_plan-browser.mjs";

const out = await mkdtemp(path.join(tmpdir(), "g512-visual-"));
const evidence = path.resolve("../.impeccable/review/g512-foldin");
await mkdir(evidence, { recursive: true });
const entry = `
import React,{useState,useLayoutEffect} from "react"; import {createRoot} from "react-dom/client";import{createPortal}from"react-dom";
import {SheetFrame} from "./components/SheetFrame"; import {CardBillAmountEdit} from "./components/upcoming/CardBillAmountEdit";
const q=new URLSearchParams(location.search),mode=q.get('mode')||'light',hidden=q.has('hidden'),state=q.get('state')||'estimated';document.documentElement.className=mode==='dark'?'dark':'';
const due=state==='override'?'2026-12-18':'2026-12-15'; const bill={statement_start:'2026-11-01',statement_close:state==='rollover'?'2027-01-01':'2026-12-01',payment_due:'2026-12-15',next_payment_due:'2027-01-15',estimated_bill:175.4,payment_amount:175.4,payment_remaining:175.4,paid_since_close:0,spending_since_close:0,payment_method:state==='fixed'?'fixed':'full',payment_account_id:null,status:state==='paid'?'paid':'estimated',reason:null,estimated:true,next_payday:null,working:{balance_owed:175.4,balance_as_of:'2026-12-01T12:00:00Z',spent_since_close:0,credits_since_close:0,pending_excluded:0,stale_excluded:0,stale_excluded_count:0,card_estimate:175.4}};
const services={getCardTerms:async()=>({cards:[]}),saveCardStatementAmount:async()=>({}),clearCardStatementAmount:async()=>({}),editUpcoming:async()=>({})};
function Actions({children}){const[target,setTarget]=useState(null);useLayoutEffect(()=>{setTarget(document.getElementById("actions"))},[]);return target?createPortal(children,target):null}
function App(){return <SheetFrame title="Edit card bill" description="Northbridge Everyday card" onClose={()=>{}} bodyClassName="px-5 py-5" footer={()=><div id="actions" data-g512-footer/>}><CardBillAmountEdit cardId="card" initialBill={bill} statementKey="card-statement:card:2026-12-01" statementOccurrenceDate="2026-12-15" initialDueDate={due} services={services} hiddenOverride={hidden} onCancel={()=>{}} onSaved={async()=>{}} renderActions={actions=><Actions>{actions}</Actions>}/></SheetFrame>};createRoot(document.getElementById('root')).render(<App/>);`;
await build({stdin:{contents:entry,resolveDir:process.cwd(),loader:"tsx"},bundle:true,jsx:"automatic",loader:{".css":"local-css"},outfile:path.join(out,"bundle.js"),define:{"process.env":"{}"}});
const css=(await postcss([tailwind({base:process.cwd()})]).process(await readFile("app/globals.css","utf8"),{from:path.resolve("app/globals.css")})).css;
await writeFile(path.join(out,"styles.css"),`${css}\n${await readFile(path.join(out,"bundle.css"),"utf8")}`);
const server=createServer(async(req,res)=>{try{const u=req.url??"/";res.setHeader("content-type",u==="/bundle.js"?"application/javascript":u==="/styles.css"?"text/css":"text/html");res.end(u==="/bundle.js"||u==="/styles.css"?await readFile(path.join(out,u.slice(1))):"<meta name=viewport content='width=device-width,initial-scale=1'><link rel=stylesheet href=/styles.css><main id=root></main><script src=/bundle.js></script>")}catch{res.statusCode=404;res.end()}});
let browser; try {
 await new Promise(r=>server.listen(0,"127.0.0.1",r)); browser=await openBrowser({origin:`http://127.0.0.1:${server.address().port}`,output:evidence}); const readings=[];
 for(const width of [320,390,1440]) for(const mode of ["light","dark"]){await browser.viewport(width,width<500?844:900);await browser.navigate(`/?mode=${mode}`,"document.querySelector('[data-sheet-frame]')");const m=await browser.evaluate(`(()=>{const p=document.querySelector('[data-sheet-frame]'),date=[...p.querySelectorAll('label')].find(x=>x.textContent.includes('Due date'))?.parentElement,footer=p.querySelector('[data-g512-footer]'),r=p.getBoundingClientRect(),a=date?.previousElementSibling?.getBoundingClientRect(),b=date?.getBoundingClientRect(),label=date?.querySelector('label')?.getBoundingClientRect();return{overflow:document.documentElement.scrollWidth>innerWidth+1,footer:footer?.getBoundingClientRect().bottom<=r.bottom+1,targets:[...p.querySelectorAll('button')].filter(x=>!x.disabled&&x.getBoundingClientRect().height<44).length,gaps:a&&b&&label?[b.top-a.bottom,label.top-b.top-parseFloat(getComputedStyle(date).borderTopWidth)]:null}})()`);assert.equal(m.overflow,false);assert.equal(m.targets,0);assert.equal(m.footer,true);assert.ok(m.gaps&&Math.abs(m.gaps[0]-m.gaps[1])<=1,JSON.stringify(m.gaps));readings.push({width,mode,...m});if(width===390||width===1440)await browser.shot(`default-${width}-${mode}`)}
 await browser.viewport(390,844);for(const state of ["estimated","override","fixed","paid","rollover"])for(const suffix of ["","&hidden"]){await browser.navigate(`/?mode=light&state=${state}${suffix}`,"document.querySelector('[data-sheet-frame]')");const text=await browser.evaluate("document.body.innerText");if(suffix)assert.equal(text.includes("175.40"),false);if(state==="override")assert.equal(await browser.evaluate("document.querySelector('[aria-label^=\"Due date for this payment,\"]')?.textContent"),"18 Dec 2026");if(["paid","rollover"].includes(state))assert.equal(await browser.evaluate("!!document.querySelector('[aria-label^=\"Due date for this payment,\"]')"),false)}
 await browser.navigate("/?mode=dark","document.querySelector('[aria-label^=\"Due date for this payment,\"]')");await browser.activate("document.querySelector('[aria-label^=\"Due date for this payment,\"]')");assert.equal(await browser.evaluate("[...document.querySelectorAll('[role=dialog]')].some(x=>x.textContent.includes('Due date for this payment'))"),true);await browser.key("Escape");await browser.save("metrics",readings);
} finally {if(browser)await browser.close();await new Promise(r=>server.close(r));}
console.log("g512-card-bill.visual: ok");
