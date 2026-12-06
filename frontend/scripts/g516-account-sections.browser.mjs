// Manual G516 regression fixture. Only fictional data, real production components.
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
const out = await mkdtemp(path.join(tmpdir(), "g516-account-"));
const evidence = path.resolve("../.impeccable/review/g516");
await mkdir(evidence, { recursive: true });
const entry = `
import React,{useState,useSyncExternalStore}from'react';import{createRoot}from'react-dom/client';
import UpcomingAccountsCard from './components/upcoming/UpcomingAccountsCard';
import{BalancesHiddenContext}from './lib/balancesHidden';
import{createUpcomingUpdates,upcomingPendingAccountIds}from './lib/upcomingUpdates';
import{FINE_FOLD_KEY}from './lib/upcomingAccountStatus';
const q=new URLSearchParams(location.search),journal=createUpcomingUpdates();let write;
document.documentElement.className=q.get('mode')==='dark'?'dark':'';
if(!q.has('restore'))sessionStorage.removeItem(FINE_FOLD_KEY);if(q.has('open'))sessionStorage.setItem(FINE_FOLD_KEY,'1');
const base=[['m','Move needed',8,true],['b','Everyday beta',27.42],['r','Existing shortfall',-5.05],['c','Everyday gamma',10],['a','Everyday alpha',82.31]];
function App(){const state=useSyncExternalStore(journal.subscribe,journal.snapshot),[cash,setCash]=useState(1),[today,setToday]=useState(1),[reverse,setReverse]=useState(false),[period,setPeriod]=useState(false),[opened,setOpened]=useState('');
 const pending=new Set(upcomingPendingAccountIds(state,base.map(x=>x[0]),{data_version:cash},{data_version:today}));
 const accounts=base.map(([id,name,amount,requiresMove])=>{const value=id==='a'&&q.has('changed')&&cash>=2&&today>=2?-1.05:amount;return{id,name,bank:'Northbridge',opening:200,income:0,transfersIn:0,outgoing:200-value,closing:value,shortfall:Math.max(0,-value),status:value<0?'short':'covered',firstShortDate:value<0?'2026-12-10':null,hasUnassignedIncome:false,events:[],updating:pending.has(id),position:{availability:{kind:'ready',value,requiresMove:!!requiresMove,working:null}}}});
 if(reverse)accounts.reverse();
 const begin=()=>{write=journal.begin({kind:'dismiss',key:'fixture'})};
 const actions=[['begin',begin],['fine',()=>journal.acknowledge(write,{ok:true,data_version:2,affected_account_ids:['a']})],['attention',()=>journal.acknowledge(write,{ok:true,data_version:2,affected_account_ids:['r']})],['all',()=>journal.acknowledge(write,{ok:true,data_version:2,affected_account_ids:null})],['cash',()=>setCash(2)],['today',()=>setToday(2)],['reverse',()=>setReverse(v=>!v)],['period',()=>setPeriod(v=>!v)]];
 return <BalancesHiddenContext.Provider value={q.has('hidden')}><main data-opened={opened} data-cash={cash} data-today={today} className='mx-auto max-w-xl p-4'><section data-g516-card><UpcomingAccountsCard accounts={accounts} periodLabel={period?'Payments through 15 January':'Payments through 15 December'} onOpen={a=>setOpened(a.id)}/></section><aside data-controls className='mt-6 flex flex-wrap gap-2'>{actions.map(([key,fn])=><button type='button' key={key} data-action={key} onClick={fn} className='min-h-11 rounded-lg border px-3'>{key}</button>)}</aside></main></BalancesHiddenContext.Provider>};createRoot(document.getElementById('root')).render(<React.StrictMode><App/></React.StrictMode>);
`;
await build({ stdin: { contents: entry, resolveDir: root, loader: "tsx" }, bundle: true, jsx: "automatic", loader: { ".css": "local-css" }, outfile: path.join(out, "bundle.js"), define: { "process.env.NODE_ENV": '"development"', "process.env": "{}" }, plugins: [{ name: "peripheral", setup(b) {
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


const groups = `(()=>{const card=document.querySelector('[data-g516-card]'),fine=card.querySelector('[data-fine-region]');return{attention:[...card.querySelectorAll('[data-account-row]')].filter(e=>!e.closest('[data-fine-region]')).map(e=>e.dataset.accountRow),fine:[...fine.querySelectorAll('[data-account-row]')].map(e=>e.dataset.accountRow),label:card.querySelector('[data-fine-fold]').textContent,open:card.querySelector('[data-fine-fold]').getAttribute('aria-expanded'),inert:fine.hasAttribute('inert')}})()`;
let browser;
try {
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 browser=await openBrowser({origin:`http://127.0.0.1:${server.address().port}`,output:evidence});
 const action=async key=>{await browser.activate(`document.querySelector('[data-action=${key}]')`);await browser.settle()};
 const expect=async(attention,fine,open,updating)=>{const actual=await browser.evaluate(groups);assert.deepEqual(actual.attention,attention);assert.deepEqual(actual.fine,fine);assert.equal(actual.open,String(open));assert.equal(actual.inert,!open);assert.equal(actual.label.includes(' · Updating'),updating);return actual};
 const shot=async name=>{await browser.settle();const clip=await browser.evaluate(`(()=>{const r=document.querySelector('[data-g516-card]').getBoundingClientRect();return{x:r.x+scrollX,y:r.y+scrollY,width:r.width,height:r.height,scale:1}})()`);const result=await browser.call('Page.captureScreenshot',{format:'png',captureBeyondViewport:true,clip});await writeFile(path.join(evidence,name+'.png'),Buffer.from(result.data,'base64'))};
 const metrics=[];
 for(const width of[320,390,1440])for(const mode of['light','dark']){
  await browser.viewport(width,width<500?844:1100);await browser.navigate('/?mode='+mode,`document.querySelector('[data-fine-fold]')`);
  await expect(['r','m'],['b','c','a'],false,false);
  await action('begin');await expect(['r','m'],['b','c','a'],false,true);
  await action('fine');await expect(['r','m'],['b','c','a'],false,true);assert.equal(await browser.evaluate("document.querySelector('[data-fine-fold] [aria-live=polite]')?.getAttribute('aria-atomic')"),'true');
  await action('reverse');await expect(['r','m'],['b','c','a'],false,true);
  await action('cash');await expect(['r','m'],['b','c','a'],false,true);
  const measure=async phase=>{const geometry=await browser.evaluate(`(()=>{const elements=[...document.querySelectorAll('[data-balanced-row]')].filter(e=>!e.closest('[inert]'));return{overflow:document.documentElement.scrollWidth>innerWidth+1,rows:elements.map(e=>{const r=e.getBoundingClientRect(),c=e.querySelector('[data-row-content]').getBoundingClientRect(),s=getComputedStyle(e);return{id:e.dataset.balancedRow,top:c.top-r.top-parseFloat(s.borderTopWidth),bottom:r.bottom-c.bottom-parseFloat(s.borderBottomWidth),height:r.height}})}})()`);assert.equal(geometry.overflow,false);const bankLabels=await browser.evaluate("[...document.querySelectorAll('[data-bank-badge] + span > strong')].filter(e=>!e.closest('[inert]')).map(e=>({text:e.textContent,height:e.getBoundingClientRect().height,lineHeight:parseFloat(getComputedStyle(e).lineHeight)}))");for(const label of bankLabels){assert.equal(label.text,'Northbridge');assert.ok(label.height<=label.lineHeight+1,'bank label must stay on one line')}for(const row of geometry.rows){assert.ok(Math.abs(row.top-row.bottom)<=1,JSON.stringify(row));assert.ok(row.height>=44)}metrics.push({width,mode,phase,...geometry})};
  await measure('collapsed-updating');if(width!==320)await shot(`closed-${width}-${mode}`);
  await browser.activate(`document.querySelector('[data-fine-fold]')`);await expect(['r','m'],['b','c','a'],true,true);
  assert.equal(await browser.evaluate(`document.querySelector('[data-account-row=a] [data-status-amount]').textContent`),'£82.31');
  assert.equal(await browser.evaluate(`document.querySelector('[data-account-row=a] [data-status-text]').textContent`),'Updating');
  await measure('expanded-updating');if(width===390)await shot(`open-${width}-${mode}`);
  await action('today');await expect(['r','m'],['b','c','a'],true,false);
  await action('period');await expect(['r','m'],['a','c','b'],true,false);
 }
 await browser.save('metrics',metrics);
 // New settled status alone may move a row. Matching only one resource cannot.
 await browser.viewport(390,844);await browser.navigate('/?changed',`document.querySelector('[data-fine-fold]')`);
 await action('begin');await action('fine');await action('reverse');await action('cash');await expect(['r','m'],['b','c','a'],false,true);
 await action('today');await expect(['r','a','m'],['b','c'],false,false);await shot('settled-changed-390-light');
 // The suffix describes fine rows only, and attention rank is frozen while checking.
 await browser.navigate('/',`document.querySelector('[data-fine-fold]')`);await action('begin');await action('attention');await expect(['r','m'],['b','c','a'],false,false);
 assert.equal(await browser.evaluate(`document.querySelector('[data-account-row=r] [data-status-cue]').textContent`),'Checking');
 await browser.navigate('/?open',`document.querySelector('[data-fine-fold]')?.getAttribute('aria-expanded')==='true'`);await action('begin');await action('all');await expect(['r','m'],['b','c','a'],true,true);
 await browser.activate(`document.querySelector('[data-fine-fold]')`);await expect(['r','m'],['b','c','a'],false,true);
 await action('cash');await action('today');await expect(['r','m'],['b','c','a'],false,false);
 // Saved fold choice, keyboard navigation and a StrictMode rerender with default plans.
 await browser.navigate('/',`document.querySelector('[data-fine-fold]')`);await browser.key('Tab','Tab',9);await browser.key('Tab','Tab',9);await browser.key('Tab','Tab',9);
 assert.equal(await browser.evaluate(`document.activeElement?.hasAttribute('data-fine-fold')`),true);await browser.key('Enter','Enter',13);await expect(['r','m'],['b','c','a'],true,false);
 await browser.navigate('/?restore',`document.querySelector('[data-fine-fold]')?.getAttribute('aria-expanded')==='true'`);await expect(['r','m'],['b','c','a'],true,false);
 await browser.navigate('/?hidden&open',`document.querySelector('[data-fine-fold]')?.getAttribute('aria-expanded')==='true'`);await action('begin');await action('fine');await expect(['r','m'],['b','c','a'],true,true);
 assert.equal(await browser.evaluate(`document.querySelector('[data-account-row=a] [data-status-amount]').textContent`),'£••••');
 assert.deepEqual(browser.exceptions,[]);assert.deepEqual(browser.apiRequests,[]);
}finally{if(browser)await browser.close();await new Promise(resolve=>server.close(resolve))}
console.log('G516: stable sections, matching versions, saved fold choice, keyboard, themes and balanced dividers passed');
