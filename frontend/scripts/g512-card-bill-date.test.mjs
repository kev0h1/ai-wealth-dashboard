// G512: browser contract for the real card-bill editor with in-memory services.
import assert from "node:assert/strict";
import { build } from "esbuild";
import { createServer } from "node:http";
import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { openBrowser } from "./_plan-browser.mjs";

const out = await mkdtemp(path.join(tmpdir(), "g512-card-bill-"));
const entry = `
import React from "react"; import {createRoot} from "react-dom/client";
import {CardBillAmountEdit} from "./components/upcoming/CardBillAmountEdit";
const bill={statement_start:"2026-11-01",statement_close:"2026-12-01",payment_due:"2026-12-15",next_payment_due:"2027-01-15",estimated_bill:175.4,payment_amount:175.4,payment_remaining:175.4,paid_since_close:0,spending_since_close:0,payment_method:"full",payment_account_id:null,status:"estimated",reason:null,estimated:true,next_payday:null,working:null};
window.fx={calls:[],refreshes:0,failDate:false,failRefresh:false,hidden:false,bill};
const services={getCardTerms:async()=>({cards:[{account_id:"card",statement_bill:window.fx.bill}]}),saveCardStatementAmount:async(_id,value,close)=>{window.fx.calls.push(["amount",value,close]);if(window.fx.failRollover)throw Object.assign(Error("rollover"),{status:409})},clearCardStatementAmount:async()=>{window.fx.calls.push(["clear"])},editUpcoming:async body=>{window.fx.calls.push(["date",body]);if(window.fx.failDate){window.fx.failDate=false;throw Error("offline")}}};
const root=createRoot(document.getElementById("root")); let generation=0;
window.render=(p={})=>root.render(<CardBillAmountEdit key={++generation} cardId="card" initialBill={window.fx.bill} statementKey="card-statement:card:2026-12-01" statementOccurrenceDate="2026-12-15" initialDueDate="2026-12-15" services={services} hiddenOverride={window.fx.hidden} onCancel={()=>{}} onSaved={async()=>{window.fx.refreshes++;if(window.fx.failRefresh){window.fx.failRefresh=false;throw Error("offline")}}} {...p}/>);
window.render();`;
const stubs={
  "@/lib/api":`export const api={};`, "@/components/PreferencesContext":`export const usePreferences=()=>({hideNetWorth:false,preferencesReady:true});`,
  "@/lib/balancesHidden":`export const BalancesHiddenContext={Provider:({children})=>children};`, "@/lib/verdictCache":`export const invalidateVerdictCache=()=>{};`,
  "@/components/card-settings/CardSettings.module.css":`export default {surface:"surface",link:"link"};`, "@/components/UpcomingFlowSheet":`const noop=()=>{};export const useFlowSubmission=()=>noop;`,
  "@/components/MoneyText":`export default function MoneyText({text}){return text}`, "./Fields":`export function TextField({children,label}){return <label>{label}{children}</label>};`,
  "@/components/DatePicker":`export function DateField({value,onChange,label}){return <input aria-label={label} value={value} onChange={e=>onChange(e.target.value)}/>};`,
};
await build({stdin:{contents:entry,resolveDir:process.cwd(),loader:"tsx"},bundle:true,jsx:"automatic",outfile:path.join(out,"bundle.js"),plugins:[{name:"g512",setup(b){b.onResolve({filter:/.*/},a=>stubs[a.path]?{path:a.path,namespace:"stub"}:null);b.onLoad({filter:/.*/,namespace:"stub"},a=>({contents:stubs[a.path],loader:"tsx",resolveDir:process.cwd()}))}}]});
const server=createServer(async(req,res)=>{res.setHeader("content-type",req.url==="/bundle.js"?"application/javascript":"text/html");res.end(req.url==="/bundle.js"?await readFile(path.join(out,"bundle.js")):"<div id=root></div><script src=/bundle.js></script>")}); await new Promise(r=>server.listen(0,"127.0.0.1",r));
const browser=await openBrowser({origin:`http://127.0.0.1:${server.address().port}`,output:out});
const set=(label,value)=>browser.evaluate(`(()=>{const e=[...document.querySelectorAll('input')].find(x=>x.getAttribute('aria-label')===${JSON.stringify(label)}||(x.name==='statement-amount'&&${JSON.stringify(label)}==='Statement amount'));const set=Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set;set.call(e,${JSON.stringify(value)});e.dispatchEvent(new Event('input',{bubbles:true}))})()`);
const save=()=>browser.evaluate(`document.querySelector('button[type=submit]').click()`);
const wait=async(expr)=>{for(let i=0;i<80;i++){if(await browser.evaluate(expr))return;await new Promise(r=>setTimeout(r,25));}throw Error(expr)};
try {
 await browser.viewport(390,844); await browser.navigate("/","document.querySelector('[aria-label=\"Due date for this payment\"]')");
 await set("Due date for this payment","2026-12-18"); await save(); await wait("window.fx.calls.length===1");
 assert.deepEqual(await browser.evaluate("window.fx.calls[0]"),["date",{key:"card-statement:card:2026-12-01",date:"2026-12-15",new_date:"2026-12-18",scope:"one"}],"date-only leaves prefilled amount untouched");
 await browser.evaluate("window.fx.calls=[];window.fx.failDate=true;window.render()"); await set("Statement amount","200.00"); await set("Due date for this payment","2026-12-18"); await save(); await wait("window.fx.calls.length===2 && document.querySelector('[role=alert]') && !document.querySelector('button[type=submit]').disabled"); await save(); await wait("window.fx.calls.length===3"); assert.equal(await browser.evaluate("window.fx.calls.filter(x=>x[0]==='amount').length"),1,"retry does not repeat amount");
 await browser.evaluate("window.fx.hidden=true;window.fx.calls=[];window.render()"); await wait("document.querySelector('[name=statement-amount]').disabled"); await set("Due date for this payment","2026-12-19"); await save(); await wait("window.fx.calls.length===1");
 await browser.evaluate("window.fx.hidden=false;window.fx.bill={...window.fx.bill,statement_close:'2027-01-01'};window.fx.calls=[];window.render()"); await wait("document.body.innerText.includes('no longer available')"); assert.equal(await browser.evaluate("window.fx.calls.length"),0,"rollover blocks writes");
 await browser.evaluate("window.fx.bill={...window.fx.bill,statement_close:'2026-12-01'};window.fx.calls=[];window.fx.failRefresh=true;window.render()"); await set("Due date for this payment","2026-12-20"); await save(); await wait("document.body.innerText.includes('Changes saved, but this view could not be refreshed')"); const writes=await browser.evaluate("window.fx.calls.length"); await save(); await wait("document.querySelector('button[type=submit]').textContent==='Save changes'"); assert.equal(await browser.evaluate("window.fx.calls.length"),writes,"refresh retry does not write again");
 await browser.evaluate("window.fx.calls=[];window.render({initialDueDate:'2026-12-18'})"); await wait("document.querySelector('[aria-label=\"Due date for this payment\"]')?.value==='2026-12-18'"); await set("Due date for this payment","2026-12-15"); await save(); await wait("window.fx.calls.length===1"); assert.equal(await browser.evaluate("window.fx.calls[0][1].date"),"2026-12-15");assert.equal(await browser.evaluate("window.fx.calls[0][1].new_date"),"2026-12-15","existing override can reset to its immutable raw date");
 await browser.evaluate("window.fx.calls=[];window.fx.failRollover=true;window.render()"); await set("Statement amount","200"); await save(); await wait("document.body.innerText.includes('no longer available')");assert.equal(await browser.evaluate("document.querySelector('button[type=submit]').disabled"),true,"rollover failure requires returning to the current statement");assert.equal(await browser.evaluate("window.fx.calls[0][2]"),"2026-12-01","server is given the selected statement identity");
 await browser.viewport(390,844); assert.equal(await browser.evaluate("document.documentElement.scrollWidth<=innerWidth"),true,"phone has no overflow"); await browser.evaluate("document.documentElement.classList.add('dark')"); assert.equal(await browser.evaluate("document.body.innerText.length>0"),true,"dark fixture remains rendered");
} finally { await browser.close(); await new Promise(r=>server.close(r)); }
console.log("g512-card-bill-date: ok");
