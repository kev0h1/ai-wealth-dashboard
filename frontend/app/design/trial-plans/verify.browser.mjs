// Manual synthetic B66 acceptance checks. Run against an isolated preview:
// B66_ORIGIN=http://127.0.0.1:3046 node app/design/trial-plans/verify.browser.mjs
// The shared browser harness blocks API and external requests.
import assert from "node:assert/strict";
import path from "node:path";
import { openBrowser } from "../../../scripts/_plan-browser.mjs";

const origin = process.env.B66_ORIGIN ?? "http://127.0.0.1:3046";
const output = path.resolve(process.env.B66_QA_OUTPUT ?? "../.b66-review");
const b = await openBrowser({ origin, output });
const assertNoConnector = async () => {
  const copy = await b.evaluate("[document.querySelector('#b66-content')?.innerText,...Array.from(document.querySelectorAll('[data-sheet-frame]')).map(e=>e.innerText)].filter(Boolean).join('\\n')");
  assert.doesNotMatch(copy, /\bconnector\b|\bMCP\b/i, "Finexer approval is pending: no connector claims may be visible");
};
const capture = b.shot;
b.shot = async (...args) => {
  await assertNoConnector();
  await b.evaluate("document.querySelector('nextjs-portal')?.style.setProperty('display','none','important')");
  return capture(...args);
};
const results = [];
const measurements = [];
const text = () => b.evaluate("document.querySelector('#b66-content').innerText");
const findButton = label => `Array.from(document.querySelectorAll('button')).find(e=>e.textContent.trim().startsWith(${JSON.stringify(label)}))`;
const goto = async (query, width = 390) => {
  await b.viewport(width, 844);
  await b.navigate(`/design/trial-plans?${query}`, "document.querySelector('#b66-content h1')");
  for (let attempt = 0; attempt < 4; attempt++) {
    try { await b.waitFor("document.querySelector('[data-b66-ready=true]')"); break; }
    catch (error) { if (attempt === 3) throw error; }
  }
  await b.settle();
  await assertNoConnector();
};
const click = async label => { await b.activate(findButton(label)); await b.settle(); await assertNoConnector(); };
const title = tier => tier[0].toUpperCase() + tier.slice(1);
const measure = async name => {
  const data = await b.evaluate(`(() => {
    const round=n=>Math.round(n*100)/100, dividers=[];
    for(const e of document.querySelectorAll('[data-divider]')) {
      const c=e.querySelector('[data-divider-content]'), r=e.getBoundingClientRect(), cr=c.getBoundingClientRect(), s=getComputedStyle(e);
      dividers.push({kind:e.dataset.divider,top:round(cr.top-r.top-parseFloat(s.borderTopWidth)),bottom:round(r.bottom-cr.bottom-parseFloat(s.borderBottomWidth))});
    }
    const card=document.querySelector('[data-trial-card]');
    if(card) {
      const r=card.getBoundingClientRect(), first=card.firstElementChild.getBoundingClientRect(), last=card.querySelector(':scope > p').getBoundingClientRect(), usage=card.querySelector('[data-divider=usage]').getBoundingClientRect(), s=getComputedStyle(card);
      dividers.push({kind:'trial-identity',top:round(first.top-r.top-parseFloat(s.borderTopWidth)),bottom:round(usage.top-last.bottom)});
    }
    for(const e of document.querySelectorAll('[data-choice]')) {
      const r=e.getBoundingClientRect(), c=e.querySelector('.min-w-0').getBoundingClientRect(), s=getComputedStyle(e);
      dividers.push({kind:'choice-identity',top:round(c.top-r.top-parseFloat(s.borderTopWidth)),bottom:round(r.bottom-c.bottom-parseFloat(s.borderBottomWidth))});
    }
    const smallTargets=Array.from(document.querySelectorAll('button,summary,a')).filter(e=>e.getClientRects().length&&e.getBoundingClientRect().height<43.9).map(e=>({label:e.textContent.trim(),height:e.getBoundingClientRect().height}));
    return {width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,dividers,smallTargets};
  })()`);
  assert.equal(data.overflow, false, `${name}: horizontal overflow`);
  assert.deepEqual(data.smallTargets, [], `${name}: targets below 44px`);
  for (const gap of data.dividers) assert.ok(Math.abs(gap.top - gap.bottom) <= 1, `${name}: unbalanced ${JSON.stringify(gap)}`);
  measurements.push({ name, ...data });
};

try {
  // Keep the five baseline screens reviewed in both themes.
  for (const mode of ["light", "dark"]) for (const state of ["paywall", "returning", "trial", "choice", "limit"]) {
    await goto(`state=${state}&mode=${mode}`);
    const body = await text();
    assert.doesNotMatch(body, /\u2014/, `${state}: em dash`);
    if (state === "returning") assert.match(body, /already used your free trial/i);
    await measure(`${state}-390-${mode}`);
    await b.shot(`${state}-390-${mode}`, { full: true });
    results.push(`baseline ${state}, ${mode}`);
  }

  // Lite/Standard map to Standard; Plus maps to Plus, by platform and billing period.
  for (const platform of ["web", "ios", "android"]) for (const period of ["monthly", "annual"]) for (const plan of ["lite", "standard", "plus"]) {
    await goto(`state=paywall&platform=${platform}&plan=${plan}&period=${period}`);
    const trial = plan === "plus" ? "Plus" : "Standard";
    assert.match(await text(), new RegExp(`Try ${trial} free for 14 days`));
    assert.match(await text(), new RegExp(`Then ${title(plan)} at`));
  }
  results.push("trial mapping on Web, iOS and Android for monthly and yearly picks");

  // Returning must not offer a second trial, including Plus.
  for (const platform of ["web", "ios", "android"]) for (const plan of ["lite", "standard", "plus"]) {
    await goto(`state=returning&platform=${platform}&plan=${plan}`);
    assert.match(await text(), /already used your free trial/i);
    assert.doesNotMatch(await text(), /Try (?:Plus|Standard) free for 14 days/);
  }
  results.push("one trial per person across all plans and platforms");

  // A real preview-control navigation from Plus checkout carries its picked trial forward.
  await goto("state=paywall&plan=plus&platform=web");
  await b.activate("document.querySelector('[data-preview-controls] summary')");
  await b.waitFor("document.querySelector('[data-preview-controls]').open");
  await b.activate("Array.from(document.querySelectorAll('[aria-label=\"Preview screens\"] a')).find(e=>e.textContent==='Your trial')");
  await b.waitFor("document.querySelector('[data-trial-card][data-trial-tier=plus]')");
  const expiry = await b.evaluate("document.querySelector('[data-trial-card] > p').textContent");
  assert.match(expiry, /8 December 2026/);
  assert.match(await text(), /2 days left/);
  await b.activate("document.querySelector('[data-trial-card] a')");
  await b.waitFor("document.querySelector('#b66-content h1').textContent==='Your trial ends in 2 days'");
  assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "plus");
  assert.match(await b.evaluate("location.search"), /trial=plus/);
  assert.equal(await b.evaluate("document.querySelector('[data-trial-card] > p').textContent"), expiry);
  results.push("paywall Plus control navigation preserves its Plus entitlement through day 12");

  // Plus stays the entitled tier while renewal drafts change. Web persists after confirmation;
  // store continuation stays pending and cannot reset the trial or renewal.
  for (const [platform, isWeb] of [["web", true], ["ios", false], ["android", false]]) for (const draft of ["lite", "standard", "statements"]) {
    await goto(`state=choice&platform=${platform}&trial=plus&renewal=plus&plan=${draft}&period=monthly`);
    assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "plus");
    assert.match(await text(), /47 of 300 Penny messages/);
    assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), /Plus renews.*£12\.99 per month/);
    assert.equal(await b.evaluate(`document.querySelector('[data-choice=${draft}]').dataset.effectiveAt`), draft === "statements" ? "period_end" : "renewal");
    await click(draft === "statements" ? "Review Statements and cancel renewal" : `Review ${title(draft)}`);
    await b.waitFor("document.querySelector('[data-sheet-frame]')");
    if (isWeb) {
      await click(draft === "statements" ? "Cancel renewal and use Statements" : `Confirm ${title(draft)} for`);
      await b.waitFor("!document.querySelector('[data-sheet-frame]')");
      await b.waitFor(`new URLSearchParams(location.search).get('renewal') === '${draft}'`);
      assert.match(await b.evaluate("location.search"), new RegExp(`trial=plus.*renewal=${draft}|renewal=${draft}.*trial=plus`));
      assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "plus");
      assert.match(await text(), /47 of 300 Penny messages/);
      assert.equal(await b.evaluate("document.querySelector('[data-trial-card] > p').textContent"), expiry);
      if (draft === "statements") assert.match(await text(), /Renewal cancelled/);
      else assert.match(await b.evaluate("document.querySelector('[data-renewal-heading]').innerText"), new RegExp(`${title(draft)} after your trial`));
      await goto(await b.evaluate("location.search.slice(1)"));
      assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "plus");
      assert.match(await text(), /47 of 300 Penny messages/);
      assert.equal(await b.evaluate("document.querySelector('[data-trial-card] > p').textContent"), expiry);
    } else {
      await click(`Continue in ${platform === "ios" ? "the App Store" : "Google Play"}`);
      await b.waitFor("!document.querySelector('[data-sheet-frame]') && document.querySelector('[data-notice]')");
      assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "plus");
      assert.match(await text(), /renewal is unchanged until the store confirms/i);
      assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), /Plus renews.*£12\.99 per month/);
    }
  }
  results.push("Plus 47/300 entitlement survives persisted Web and pending store drafts");

  // iOS's only immediate exception: Standard trial to Plus, charged now. There is no separate upgrade card.
  await goto("state=choice&platform=ios&trial=standard&renewal=standard&plan=plus&period=annual", 320);
  assert.equal(await b.evaluate("document.querySelector('[data-choice=plus]').dataset.effectiveAt"), "now");
  assert.match(await text(), /Paid upgrade now\. Ends your current trial/i);
  assert.equal(await b.evaluate("!!document.querySelector('[data-apple-upgrade]')"), false);
  await click("Review Plus upgrade, charged now");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  const upgradeSheet = await b.evaluate("document.querySelector('[data-sheet-frame]').innerText");
  assert.match(upgradeSheet, /Plus starts and charges now/);
  assert.match(upgradeSheet, /ends your Standard trial immediately/);
  assert.match(upgradeSheet, /does not start another free trial/);
  assert.match(upgradeSheet, /£129\.99 charged now/);
  await measure("apple-standard-plus-sheet-320");
  await b.shot("apple-standard-plus-sheet-320");
  await click("Continue in the App Store");
  await b.waitFor("!document.querySelector('[data-sheet-frame]') && document.querySelector('[data-notice]')");
  assert.match(await text(), /trial and renewal are unchanged/i);
  assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "standard");
  results.push("iOS Standard-to-Plus immediate paid exception");

  await goto("state=choice&platform=ios&trial=plus&renewal=plus&plan=lite&period=annual", 390);
  assert.equal(await b.evaluate("document.querySelector('[data-choice=lite]').dataset.effectiveAt"), "renewal");
  assert.match(await text(), /Your Plus trial continues until it ends/i);
  results.push("iOS Plus-to-Lite stays Plus until renewal");

  // Plus's initial sheet has the free entitlement, never paid-now copy, on every platform.
  for (const platform of ["web", "ios", "android"]) {
    await goto(`state=paywall&platform=${platform}&plan=plus&period=monthly&mode=dark`, 320);
    await measure(`plus-checkout-${platform}-320-dark`);
    if (platform === "ios") await b.shot("plus-checkout-ios-320-dark", { full: true });
    await click("Try Plus free for 14 days");
    await b.waitFor("document.querySelector('[data-sheet-frame]')");
    const sheet = await b.evaluate("document.querySelector('[data-sheet-frame]').innerText");
    assert.match(sheet, /Start your Plus trial/);
    assert.match(sheet, /300 Penny messages/);
    assert.match(sheet, /unlimited connected accounts/);
    assert.match(sheet, /Then Plus renews/);
    assert.doesNotMatch(sheet, /charged now/i);
    if (platform === "ios") {
      await measure("plus-start-sheet-ios-320-dark");
      await b.shot("plus-start-sheet-ios-320-dark");
    }
    await b.key("Escape", "Escape", 27);
    await b.waitFor("!document.querySelector('[data-sheet-frame]')");
    assert.match(await b.evaluate("document.activeElement.textContent"), /Try Plus free for 14 days/);
  }
  results.push("Plus new-trial sheet is free on Web, iOS and Android");

  await goto("state=paywall&plan=statements&mode=dark", 320);
  assert.match(await text(), /10 Penny messages/); assert.match(await text(), /No connected accounts/);
  assert.doesNotMatch(await text(), /free for 14 days/i);
  await click("Continue with Statements");
  assert.match(await text(), /No trial or paid subscription has started/);
  results.push("Statements is free, bank-free and has no trial");

  for (const [plan, monthly, annual, saved] of [["lite", "£5.99", "£59.99", "£11.89"], ["standard", "£9.99", "£99.99", "£19.89"], ["plus", "£12.99", "£129.99", "£25.89"]]) for (const period of ["monthly", "annual"]) {
    await goto(`state=paywall&plan=${plan}&period=${period}`);
    assert.ok((await b.evaluate(`document.querySelector('[data-price=${plan}]').innerText`)).includes(period === "monthly" ? monthly : annual));
    if (period === "annual") assert.ok((await text()).includes(`Save ${saved} a year`));
    const features = await b.evaluate(`document.querySelector('[data-features=${plan}]').innerText`);
    assert.ok(features.indexOf('Penny') < features.indexOf('connected accounts'));
  }
  results.push("paid prices and annual savings reconcile");

  for (const [renewal, trial, monthly, annual] of [["lite", "standard", "£5.99", "£59.99"], ["plus", "plus", "£12.99", "£129.99"]]) for (const period of ["monthly", "annual"]) {
    await goto(`state=choice&trial=${trial}&renewal=${renewal}&plan=${renewal}&period=${period}`);
    const saved = await b.evaluate("document.querySelector('[data-no-action]').innerText");
    assert.ok(saved.includes(`${title(renewal)} renews`));
    assert.ok(saved.includes(period === "monthly" ? monthly : annual));
    await b.activate("document.querySelector('[data-choice=standard]')");
    await b.waitFor("document.querySelector('[data-choice=standard]').getAttribute('aria-checked')==='true'");
    assert.equal(await b.evaluate("document.querySelector('[data-no-action]').innerText"), saved);
  }
  results.push("monthly and yearly no-action renewal remains independent of the draft");

  // Retain keyboard, comparison, explicit retriable cancellation, cap and retry coverage.
  await goto("state=paywall");
  await b.activate("document.querySelector('[aria-label=\"Billing period\"] [role=radio]')", false);
  await b.key("ArrowRight", "ArrowRight", 39);
  await b.waitFor("document.querySelector('[aria-label=\"Billing period\"] [aria-checked=true]').textContent==='Yearly'");
  await b.activate("document.querySelector('[data-comparison] summary')", false);
  await b.waitFor("document.querySelector('[data-comparison]').open");
  await assertNoConnector();
  assert.match(await text(), /Penny messages reset monthly, including on yearly plans/);
  assert.match(await text(), /Up to 5/);
  await goto("state=choice&trial=plus&renewal=plus&plan=statements&scenario=save-error");
  await click("Review Statements and cancel renewal");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  await click("Cancel renewal and use Statements");
  await b.waitFor("document.querySelector('[data-sheet-frame] [role=alert]')");
  assert.match(await b.evaluate("document.querySelector('[role=alert]').innerText"), /Nothing has changed/);
  assert.equal(await b.evaluate("new URLSearchParams(location.search).get('renewal')"), "plus");
  await click("Try again");
  await b.waitFor("!document.querySelector('[data-sheet-frame]') && new URLSearchParams(location.search).get('renewal')==='statements'");
  assert.match(await text(), /Renewal cancelled/);
  assert.equal(await b.evaluate("document.querySelector('[data-trial-card]').dataset.trialTier"), "plus");
  results.push("a failed cancellation preserves renewal and only a confirmed retry cancels it");
  await goto("state=choice&trial=standard&renewal=standard&plan=lite&scenario=over-cap");
  await click("Review Lite");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  assert.match(await b.evaluate("document.querySelector('[data-sheet-frame]').innerText"), /Accounts above the limit will be paused/);
  await b.key("Escape", "Escape", 27);
  await b.waitFor("!document.querySelector('[data-sheet-frame]')");
  assert.match(await b.evaluate("document.activeElement.textContent"), /Review Lite/);
  await goto("state=trial&trial=plus&scenario=unavailable");
  assert.doesNotMatch(await text(), /0 of 300/); await click("Retry usage"); assert.match(await text(), /47 of 300 Penny messages/);
  await goto("state=limit"); await click("Not now"); assert.match(await text(), /keep using your existing accounts/);
  results.push("keyboard, cap, usage retry and limit paths");

  // Bounded changed-surface evidence, four routes per theme and requested width.
  for (const mode of ["light", "dark"]) for (const width of [390, 1440]) for (const [name, query] of [
    ["android-lite-hidden", "state=paywall&platform=android&plan=lite"],
    ["android-standard-hidden", "state=paywall&platform=android&plan=standard"],
    ["approved-trial-choice", "state=choice&platform=ios&trial=standard&renewal=standard&plan=standard"],
    ["plus-checkout", "state=paywall&plan=plus"],
    ["plus-day12-downgrade", "state=choice&trial=plus&renewal=plus&plan=lite"],
    ["apple-standard-plus", "state=choice&platform=ios&trial=standard&renewal=standard&plan=plus"],
    ["apple-plus-lite", "state=choice&platform=ios&trial=plus&renewal=plus&plan=lite"],
  ]) {
    await goto(`${query}&mode=${mode}`, width);
    await measure(`${name}-${width}-${mode}`);
    await b.shot(`${name}-${width}-${mode}`, { full: true });
    results.push(`${name}-${width}-${mode}`);
  }

  assert.deepEqual(b.exceptions, [], "browser exceptions");
  assert.deepEqual(b.apiRequests, [], "preview must not request the API");
  await b.save("measurements", measurements);
  await b.save("results", { results, exceptions: b.exceptions, apiRequests: b.apiRequests });
  console.log(JSON.stringify({ passed: results.length, output }));
} finally { b.close(); }
