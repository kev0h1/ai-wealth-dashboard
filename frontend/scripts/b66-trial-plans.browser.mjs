// Manual synthetic host of actual production components, using built Next CSS
// and fonts. No auth bypass, retained preview route, live API or store purchase.
import assert from "node:assert/strict";
import { readFile, mkdtemp } from "node:fs/promises";
import { existsSync } from "node:fs";
import { createServer } from "node:http";
import path from "node:path";
import { build } from "esbuild";
import { openBrowser } from "./_plan-browser.mjs";

const scratch = await mkdtemp("/tmp/b66-production-host-");
const html = await readFile(".next/server/app/design.html", "utf8");
const links = (html.match(/<link[^>]+>/g) ?? []).filter(link => /stylesheet|\.woff2/.test(link)).join("");
const htmlClass = html.match(/<html[^>]*class="([^"]*)"/)?.[1] ?? "";
const bodyClass = html.match(/<body[^>]*class="([^"]*)"/)?.[1] ?? "";
// No DSN is present, so the production reporting boundary never loads Sentry.
// Keep that optional import external rather than bundling Next's server router.
await build({ entryPoints: ["scripts/fixtures/b66-trial-plans-browser.tsx"], outfile: path.join(scratch, "host.js"), bundle: true, platform: "browser", format: "iife", external: ["@sentry/nextjs"], define: { "process.env.NODE_ENV": '"production"', "process.env": "{}" }, loader: { ".module.css": "local-css" } });
const server = createServer(async (req,res) => {
  try {
    const pathname = new URL(req.url,"http://localhost").pathname;
    if (pathname.startsWith("/_next/static/") && !pathname.includes("..")) {
      res.setHeader("Content-Type",pathname.endsWith(".css")?"text/css":"font/woff2");
      res.end(await readFile(path.join(".next/static",pathname.slice("/_next/static/".length))));
    } else if (pathname === "/host.js" || pathname === "/host.css") {
      res.setHeader("Content-Type",pathname.endsWith(".css")?"text/css; charset=utf-8":"text/javascript; charset=utf-8");res.end(await readFile(path.join(scratch,pathname.slice(1))));
    } else if (pathname.startsWith("/api/")) { res.statusCode=404;res.end("No API in this synthetic host"); }
    else {
      res.setHeader("Content-Type","text/html; charset=utf-8");
      res.end(`<!doctype html><html lang="en" class="${htmlClass}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">${links}${existsSync(path.join(scratch,"host.css"))?'<link rel="stylesheet" href="/host.css">':""}</head><body class="${bodyClass}"><div id="root"></div><script src="/host.js"></script></body></html>`);
    }
  } catch { res.statusCode=404;res.end("Not found"); }
});
await new Promise(resolve=>server.listen(0,"127.0.0.1",resolve));
const output=path.resolve(process.argv[2]??"../.b66-review/browser");
const b=await openBrowser({origin:`http://127.0.0.1:${server.address().port}`,output});
const results=[], measurements=[];
const text=()=>b.evaluate("document.body.innerText");
const button=label=>`[...document.querySelectorAll('button')].find(e=>e.getClientRects().length&&e.textContent.trim().startsWith(${JSON.stringify(label)}))`;
const click=async label=>{await b.settle();await b.activate(button(label));await b.settle();};
const go=async(query,width=390)=>{
  await b.viewport(width,1000);await b.navigate('/?'+query,"document.querySelector('[data-b66-production]')");
  if((query.includes('view=paywall')||query.includes('view=returning'))&&/provider=(apple|google)/.test(query))await b.waitFor("!document.body.innerText.includes('Loading plans…')");
  await b.settle();
};
const layout=async label=>{
  const m=await b.evaluate(`(()=>{
    const visible=e=>e.getClientRects().length&&getComputedStyle(e).visibility!=='hidden';
    const boxes=[...document.querySelectorAll('[data-divider]')].filter(visible).map(e=>{
      const r=e.getBoundingClientRect(),s=getComputedStyle(e),id=e.dataset.divider;
      let c=e.querySelector(':scope > [data-divider-content]');
      let cr=c?.getBoundingClientRect();
      if(!cr){const children=[...e.children].filter(visible).map(x=>x.getBoundingClientRect());if(!children.length)return null;cr={top:Math.min(...children.map(x=>x.top)),bottom:Math.max(...children.map(x=>x.bottom))};}
      if(id==='trial-identity'){const card=e.closest('[data-trial-card]'),u=card.querySelector('[data-divider="usage"]');return{id,top:cr.top-card.getBoundingClientRect().top-parseFloat(getComputedStyle(card).borderTopWidth),bottom:u.getBoundingClientRect().top-cr.bottom};}
      return{id,top:cr.top-r.top-parseFloat(s.borderTopWidth),bottom:r.bottom-cr.bottom-parseFloat(s.borderBottomWidth)};
    }).filter(Boolean);
    const scope=document.querySelector('[data-sheet-frame]')??document.querySelector('main');
    const small=[...scope.querySelectorAll('button,a,[role=radio],summary')].filter(visible).filter(e=>e.getBoundingClientRect().height<43.5).map(e=>e.textContent.trim());
    const clipped=[scope,...scope.querySelectorAll('[data-sheet-body]')].filter(e=>e.scrollWidth>e.clientWidth+1).map(e=>e.getAttribute('data-sheet-body')!==null?'sheet body':'content');
    return{width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth+1,clipped,small,boxes};
  })()`);
  assert.equal(m.overflow,false,`${label}: document overflow`);assert.deepEqual(m.clipped,[],`${label}: clipped content`);assert.deepEqual(m.small,[],`${label}: target below44px`);
  for(const gap of m.boxes)assert.ok(Math.abs(gap.top-gap.bottom)<=1,`${label}/${gap.id}: ${gap.top}/${gap.bottom}`);
  const rendered=await text();assert.doesNotMatch(rendered,/\bconnector\b|\bMCP\b/i,`${label}: connector advertising`);
  measurements.push({label,...m});return m;
};
const group=async(label,run)=>{if(process.env.B66_BROWSER_ONLY&&!label.includes(process.env.B66_BROWSER_ONLY))return;await run();results.push(label);console.log('PASS '+label);};
try {
  const main=[
    ['standard-paywall','view=paywall&provider=stripe&plan=standard'],
    ['apple-lite-yearly','view=paywall&provider=apple&plan=lite&period=annual'],
    ['play-plus','view=paywall&provider=google&plan=plus'],
    ['trial-usage','view=trial&provider=stripe&trial=standard&renewal=lite'],
    ['plus-trial-choice','view=choice&provider=apple&trial=plus&billed=plus&renewal=plus&plan=lite&period=annual'],
    ['apple-lite-upgrade','view=choice&provider=apple&trial=standard&billed=lite&renewal=lite&plan=standard'],
    ['account-cap','view=limit&provider=stripe'],
  ];
  for(const mode of ['light','dark'])for(const width of [390,1440])for(const [name,q] of main){
    await group(`${name}-${width}-${mode}`,async()=>{
      await go(q+'&mode='+mode,width);
      if(name==='apple-lite-yearly')assert.match(await text(),/Try Standard free for 14 days/);
      if(name==='play-plus')assert.match(await text(),/Try Plus free for 14 days/);
      if(name==='plus-trial-choice')assert.match(await text(),/47 of 300/);
      if(name==='apple-lite-upgrade')assert.match(await text(),/Review Standard upgrade, charged now/);
      await layout(name+'-'+width+'-'+mode);
      if((width===390&&mode==='light')||(width===1440&&mode==='dark')){
        if(name==='apple-lite-upgrade'){await click('Review Standard upgrade');await b.waitFor("document.querySelector('[data-sheet-frame]')");await layout(name+'-sheet-'+width+'-'+mode);}
        await b.shot(name+'-'+width+'-'+mode,{full:!await b.evaluate("!!document.querySelector('[data-sheet-frame]')")});
      }
    });
  }
  for(const provider of ['stripe','apple','google'])await group('returning-'+provider,async()=>{
    await go(`view=returning&provider=${provider}&plan=plus`);assert.doesNotMatch(await text(),/Try Plus free/);assert.match(await text(),/already used your free trial/);await layout('returning-'+provider);
  });
  for(const mode of ['light','dark'])await group('statements-320-'+mode,async()=>{
    await go('view=paywall&plan=statements&mode='+mode,320);assert.match(await text(),/No connected accounts/);assert.doesNotMatch(await text(),/Try .* free/);await layout('statements-320-'+mode);if(mode==='dark')await b.shot('statements-320-dark',{full:true});
  });
  await group('web-plus-renewal-keeps-trial',async()=>{
    await go('view=choice&trial=plus&billed=plus&plan=lite');await click('Review Lite');assert.equal((await b.evaluate('b66Calls')).choose,0);await click('Confirm Lite for');await b.waitFor("document.querySelector('[data-renewal-heading]')?.textContent.includes('Lite after')");assert.match(await text(),/47 of 300/);assert.equal((await b.evaluate('b66Calls')).choose,1);await layout('web-plus-saved');
  });
  for(const provider of ['apple','google'])await group('store-pending-'+provider,async()=>{
    await go(`view=choice&provider=${provider}&trial=plus&billed=plus&renewal=plus&plan=lite`);await click('Review Lite');await click(provider==='apple'?'Continue in the App Store':'Continue in Google Play');await b.waitFor("document.body.innerText.includes('Until the store confirms')");assert.match(await text(),/Plus after your trial/);assert.doesNotMatch(await text(),/Lite after your trial/);assert.equal((await b.evaluate('b66Calls')).purchase,0);await layout('pending-'+provider);
    await click('Refresh confirmed plan');await b.waitFor("!document.body.innerText.includes('Until the store confirms')");assert.match(await text(),/awaiting store confirmation/);assert.match(await text(),/Plus after your trial/);
    await b.evaluate('b66ConfirmStore()');await click('Refresh confirmed plan');await b.waitFor("document.querySelector('[data-renewal-heading]')?.textContent.includes('Lite after')");assert.match(await text(),/47 of 300/);assert.doesNotMatch(await text(),/Until the store confirms|awaiting store confirmation|Confirm your change in/);await layout('confirmed-'+provider);
  });
  await group('apple-lite-paid-now-320',async()=>{
    await go('view=choice&provider=apple&trial=standard&billed=lite&renewal=lite&plan=standard',320);await click('Review Standard upgrade');await b.waitFor("document.querySelector('[data-sheet-frame]')");assert.match(await text(),/ends your free trial immediately/);await layout('apple-lite-paid-now-320');await b.shot('apple-upgrade-320');await click('Continue in the App Store');await b.waitFor("document.body.innerText.includes('Until the store confirms')");assert.equal((await b.evaluate('b66Calls')).purchase,0);await b.evaluate('b66ConfirmStore()');await click('Refresh confirmed plan');await b.waitFor("document.body.innerText.includes('Your plan has changed')");
  });
  await group('statements-cancels-renewal-only',async()=>{
    await go('view=choice&plan=statements');await click('Review Statements');await click('Cancel renewal and use Statements');await b.waitFor("document.body.innerText.includes('Renewal cancelled')");assert.match(await text(),/47 of 150/);assert.match(await text(),/Standard trial/);await layout('cancelled-trial');
  });
  for(const scenario of ['save-error','lost-response','read-error'])await group('web-'+scenario,async()=>{
    await go('view=choice&plan=lite&scenario='+scenario);await click('Review Lite');await click('Confirm Lite for');
    if(scenario==='save-error'){await b.waitFor("document.body.innerText.includes('Your choice has not been confirmed')");await click('Confirm Lite for');}
    if(scenario==='read-error'){await b.waitFor("document.body.innerText.includes('Could not verify your renewal')");assert.equal(await b.evaluate(`${button('Review Lite')}.disabled`),true);await click('Refresh confirmed plan');}
    await b.waitFor("document.querySelector('[data-renewal-heading]')?.textContent.includes('Lite after')");assert.match(await text(),/47 of 150/);await layout(scenario);
  });
  await group('usage-retry',async()=>{
    await go('view=trial&scenario=usage-error');assert.match(await text(),/Your usage is unavailable/);await click('Retry usage');await b.waitFor("document.body.innerText.includes('47 of 150')");await layout('usage-retried');
  });
  for(const provider of ['apple','google'])await group('missing-store-price-'+provider,async()=>{
    await go(`view=paywall&provider=${provider}&scenario=price-error`);await b.waitFor("document.body.innerText.includes('Price unavailable')");assert.doesNotMatch(await text(),/Try .* free/);await layout('missing-price-'+provider);
  });
  for(const provider of ['apple','google'])await group('picked-native-sku-'+provider,async()=>{
    await go(`view=paywall&provider=${provider}&plan=lite&period=annual`);await click('Try Standard free');await click(provider==='apple'?'Continue in the App Store':'Continue in Google Play');await b.waitFor('b66Calls.purchase===1');assert.equal(await b.evaluate('b66LastPurchase'),'b66.lite.annual');assert.equal((await b.evaluate('b66Calls')).checkout,0);
  });
  await group('keyboard-and-comparison',async()=>{
    await go('view=paywall&plan=standard');await b.evaluate("document.querySelector('[aria-label=\"Choose a plan\"] [aria-checked=true]').focus()");await b.key('End','End',35);await b.waitFor("document.querySelector('[aria-label=\"Choose a plan\"] [aria-checked=true]')?.textContent.includes('Statements')");await b.activate("document.querySelector('[data-plan-comparison] summary')");await b.waitFor("document.querySelector('[data-plan-comparison]').open");assert.match(await text(),/Penny messages reset monthly/);await layout('keyboard-comparison');
  });
  await group('bank-cap-opens-real-plan-flow',async()=>{
    await go('view=bank-limit&plan=standard');
    if(!await b.evaluate("!!document.querySelector('[data-account-limit-prompt]')")){await b.activate("[...document.querySelectorAll('button')].find(e=>e.textContent.includes('Sorted Test Bank'))");}
    await b.waitFor("document.querySelector('[data-account-limit-prompt]')");await click('See Standard');await b.waitFor("document.querySelector('[data-plan-picker]')");assert.match(await text(),/Ask Penny whenever you need her/);assert.equal((await b.evaluate('b66Calls')).checkout,0);await layout('bank-cap-plan');
  });
  await group('reminder-with-penny-closed',async()=>{await go('view=reminder');await b.waitFor("document.body.innerText.includes('Your trial ends in 2 days')");assert.match(await text(),/47 of 150/);const calls=await b.evaluate('b66Calls');assert.equal(calls.choose,0);assert.equal(calls.checkout,0);assert.ok(calls.reads>0);await layout('reminder');});
  assert.deepEqual(b.exceptions,[]);assert.deepEqual(b.apiRequests,[]);
  await b.save('results',{groups:results,measurements,exceptions:b.exceptions,apiRequests:b.apiRequests});
  console.log(JSON.stringify({groups:results.length,measurements:measurements.length,exceptions:0,apiRequests:0,output}));
} catch(error) {
  await b.save('failure',{message:error.message,dom:await b.evaluate("({text:document.body.innerText,calls:window.b66Calls,money:[...document.querySelectorAll('.money')].map(e=>({text:e.textContent,html:e.outerHTML,whiteSpace:getComputedStyle(e).whiteSpace,width:e.getBoundingClientRect().width})),buttons:[...document.querySelectorAll('button')].map(e=>({text:e.textContent,disabled:e.disabled,rect:e.getBoundingClientRect().toJSON()}))})")});
  await b.shot('failure');throw error;
} finally { b.close(); await new Promise(resolve=>server.close(resolve)); }
