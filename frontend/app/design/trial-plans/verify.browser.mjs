// Manual synthetic B66 acceptance checks. Run against an isolated preview
// server: B66_ORIGIN=http://127.0.0.1:3046 node app/design/trial-plans/verify.browser.mjs
// All external/API requests are blocked by the shared browser harness.
import assert from "node:assert/strict";
import path from "node:path";
import { openBrowser } from "../../../scripts/_plan-browser.mjs";

const origin = process.env.B66_ORIGIN ?? "http://127.0.0.1:3046";
const output = path.resolve(process.env.B66_QA_OUTPUT ?? "../.b66-review/round1");
const b = await openBrowser({ origin, output });
const capture = b.shot;
b.shot = async (...args) => {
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
  // A shared-host dev rebuild can serve HTML before its new chunks are ready.
  // Keep the hydration requirement; allow a bounded warm-up before failing.
  for (let attempt = 0; attempt < 4; attempt++) {
    try { await b.waitFor("document.querySelector('[data-b66-ready=true]')"); break; }
    catch (error) { if (attempt === 3) throw error; }
  }
  await b.settle();
};
const click = async label => { await b.activate(findButton(label)); await b.settle(); };
const measure = async name => {
  const data = await b.evaluate(`(() => {
    const round=n=>Math.round(n*100)/100;
    const dividers=Array.from(document.querySelectorAll('[data-divider]')).map(e=>{
      const child=e.querySelector('[data-divider-content]'),r=e.getBoundingClientRect(),c=child.getBoundingClientRect(),s=getComputedStyle(e);
      return {kind:e.dataset.divider,top:round(c.top-r.top-parseFloat(s.borderTopWidth)),bottom:round(r.bottom-c.bottom-parseFloat(s.borderBottomWidth))};
    });
    const trialCard=document.querySelector('[aria-label="Your Standard trial"]');
    if(trialCard){
      const card=trialCard.getBoundingClientRect(),first=trialCard.firstElementChild.getBoundingClientRect(),last=trialCard.querySelector(':scope > p').getBoundingClientRect(),rule=trialCard.querySelector('[data-divider="usage"]').getBoundingClientRect();
      dividers.push({kind:'trial-identity',top:round(first.top-card.top-parseFloat(getComputedStyle(trialCard).borderTopWidth)),bottom:round(rule.top-last.bottom)});
    }
    for(const row of document.querySelectorAll('[data-choice]')){
      const r=row.getBoundingClientRect(),c=row.querySelector('.min-w-0').getBoundingClientRect(),s=getComputedStyle(row);
      dividers.push({kind:'choice-identity',top:round(c.top-r.top-parseFloat(s.borderTopWidth)),bottom:round(r.bottom-c.bottom-parseFloat(s.borderBottomWidth))});
    }
    const smallTargets=Array.from(document.querySelectorAll('button,summary,a')).filter(e=>e.getClientRects().length&&e.getBoundingClientRect().height<43.9).map(e=>({label:e.textContent.trim(),height:e.getBoundingClientRect().height}));
    return {width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth,dividers,smallTargets};
  })()`);
  assert.equal(data.overflow, false, `${name}: horizontal document overflow`);
  assert.deepEqual(data.smallTargets, [], `${name}: targets below 44px`);
  for (const gap of data.dividers) assert.ok(Math.abs(gap.top - gap.bottom) <= 1, `${name}: unbalanced ${JSON.stringify(gap)}`);
  measurements.push({ name, ...data });
};

async function trialJourney() {
  for (const mode of ["light", "dark"]) {
    for (const width of [390, 1440]) {
    await goto(`state=trial&mode=${mode}`, width);
    const before = await b.evaluate("document.querySelector('[aria-label=\"Your Standard trial\"] > p').innerText");
    assert.match(before, /8 December 2026/);
    assert.match(await text(), /2 days left/);
    await measure(`trial-${width}-${mode}`);
    await b.shot(`trial-${width}-${mode}`, { full: true });
    await b.activate("document.querySelector('[aria-label=\"Your Standard trial\"] a')");
    await b.waitFor("document.querySelector('#b66-content h1').textContent==='Your trial ends in 2 days'");
    const after = await b.evaluate("document.querySelector('[aria-label=\"Your Standard trial\"] > p').innerText");
    assert.equal(after, before, "Choosing the next plan must preserve trial expiry");
    await measure(`trial-to-choice-${width}-${mode}`);
    await b.shot(`choice-${width}-${mode}`, { full: true });
    results.push(`trial expiry survives navigation, ${width}px ${mode}`);
    }
  }
}

async function returnedPaths() {
  const paths = [
    ["lite-checkout", "state=paywall&plan=lite&period=annual", /Then Lite at £59\.99 per year/],
    ["lite-renewal", "state=choice&renewal=lite&plan=standard&period=annual", /If you do nothing, Lite renews.*£59\.99 per year/],
    ["ios-trial-choice", "state=choice&platform=ios&renewal=lite&period=annual", /Plus on iPhone, charged now/],
    ["ios-plus-paid", "state=paywall&platform=ios&plan=plus&period=annual", /Choose Plus, charged now/],
  ];
  for (const mode of ["light", "dark"]) {
    for (const width of [390, 1440]) {
      for (const [label, query, expected] of paths) {
        const name = `${label}-${width}-${mode}`;
        await goto(`${query}&mode=${mode}`, width);
        assert.match(await text(), expected);
        await measure(name);
        await b.shot(name, { full: true });
        results.push(name);
      }
    }
  }
}

if (["journey", "returned"].includes(process.env.B66_QA_PHASE)) {
  try {
    if (process.env.B66_QA_PHASE === "journey") await trialJourney();
    else await returnedPaths();
    assert.deepEqual(b.exceptions, []);
    assert.deepEqual(b.apiRequests, []);
    await b.save(process.env.B66_QA_PHASE === "journey" ? "trial-navigation" : "returned-paths", { results, measurements });
    console.log(JSON.stringify({ passed: results.length, output, phase: process.env.B66_QA_PHASE }));
  } finally { b.close(); }
} else {
try {
  // Full route/theme/device matrix, with one capture per product state.
  for (const mode of ["light", "dark"]) {
    for (const state of ["paywall", "returning", "trial", "choice", "limit"]) {
      const name = `${state}-390-${mode}`;
      await goto(`state=${state}&mode=${mode}`);
      await measure(name);
      const body = await text();
      assert.doesNotMatch(body, /\u2014/, `${name}: em dash`);
      if (state === "paywall") {
        assert.match(body, /Most popular/);
        assert.match(body, /Try Standard free for 14 days/);
        assert.match(body, /£9\.99 per month/);
        await b.shot(`${name}-initial`);
      }
      if (state === "returning") assert.match(body, /already used your free trial/);
      if (state === "trial" || state === "choice") assert.match(body, /You've used 47 of 150 Penny messages/);
      await b.shot(name, { full: true });
      results.push(name);
    }
    for (const state of ["paywall", "choice"]) {
      const name = `${state}-1440-${mode}`;
      await goto(`state=${state}&mode=${mode}`, 1440);
      await measure(name);
      await b.shot(name, { full: true });
      results.push(name);
    }
  }

  // Prices and savings are checked against independent, hand-derived pence.
  for (const [plan, monthly, annual, saved] of [
    ["lite", "£5.99", "£59.99", "£11.89"],
    ["standard", "£9.99", "£99.99", "£19.89"],
    ["plus", "£12.99", "£129.99", "£25.89"],
  ]) {
    for (const period of ["monthly", "annual"]) {
      await goto(`plan=${plan}&period=${period}`);
      const shown = await b.evaluate(`document.querySelector('[data-price="${plan}"]').innerText`);
      assert.ok(shown.includes(period === "monthly" ? monthly : annual));
      const body = await text();
      if (period === "annual") assert.ok(body.includes(`Save ${saved} a year`));
      const features = await b.evaluate(`document.querySelector('[data-features="${plan}"]').innerText`);
      assert.ok(features.indexOf("Penny") < features.indexOf("connected accounts"));
      assert.match(body, /Try Standard free for 14 days/);
      if (plan === "standard" && period === "annual") await b.shot("standard-annual-390-light", { full: true });
    }
  }
  results.push("all paid prices, savings and Standard trial routes");

  // Every supported paid pick begins with the same Standard entitlement.
  for (const [platform, plans] of [["web", ["lite", "standard", "plus"]], ["android", ["lite", "standard", "plus"]], ["ios", ["lite", "standard"]]]) {
    for (const plan of plans) {
      await goto(`state=paywall&platform=${platform}&plan=${plan}&period=monthly`);
      assert.match(await text(), /Try Standard free for 14 days/);
      assert.match(await text(), new RegExp(`Then ${plan[0].toUpperCase()}${plan.slice(1)} at`));
    }
  }
  results.push("supported Web, Android and iOS picks all start a Standard trial");

  // A checkout pick is a renewal pick, while an active screen's plan is only
  // the editable draft. Changing the draft must not change the no-action row.
  for (const [renewal, priceCopy] of [["lite", "£5.99"], ["plus", "£12.99"]]) {
    await goto(`state=choice&renewal=${renewal}&plan=${renewal}&period=monthly`);
    assert.match(await b.evaluate("document.querySelector('[data-renewal-heading]').innerText"), new RegExp(`${renewal[0].toUpperCase()}${renewal.slice(1)} after your trial`));
    assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), new RegExp(`${renewal[0].toUpperCase()}${renewal.slice(1)} renews.*${priceCopy}`));
    await b.activate("document.querySelector('[data-choice=standard]')");
    await b.waitFor("document.querySelector('[data-choice=standard]').getAttribute('aria-checked') === 'true'");
    assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), new RegExp(`${renewal[0].toUpperCase()}${renewal.slice(1)} renews.*${priceCopy}`), "draft must not change saved renewal");
  }
  await goto("state=choice&renewal=lite&period=annual");
  assert.equal(await b.evaluate("document.querySelector('[data-choice=lite]').getAttribute('aria-checked')"), "true", "active view defaults its draft to saved renewal");
  assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), /Lite renews.*£59\.99 per year/);
  results.push("active draft stays independent from Lite and Plus saved renewals, monthly and yearly");

  // iOS cannot offer Plus as a deferred trial renewal, including stale links.
  await goto("state=choice&platform=ios&renewal=plus&plan=plus&period=annual", 390);
  assert.equal(await b.evaluate("document.querySelector('[data-choice=standard]').getAttribute('aria-checked')"), "true");
  assert.equal(await b.evaluate("!!document.querySelector('[data-choice=plus]')"), false);
  assert.match(await b.evaluate("document.querySelector('[data-renewal-heading]').innerText"), /Standard after your trial/);
  assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), /Standard renews.*£99\.99 per year/);
  results.push("stale iOS Plus draft and renewal normalise to Standard without a Plus radio");

  await goto("plan=statements&mode=dark", 320);
  await measure("statements-320-dark");
  assert.match(await text(), /10 Penny messages/);
  assert.match(await text(), /No connected accounts/);
  assert.doesNotMatch(await text(), /Try Standard free for 14 days/);
  await click("Continue with Statements");
  assert.match(await text(), /No trial or paid subscription has started/);
  await b.shot("statements-320-dark", { full: true });
  results.push("free Statements, 320px");

  // Radio selection and compare use real keyboard/mouse input.
  await goto("state=paywall");
  await b.activate("document.querySelector('[aria-label=\"Billing period\"] [role=radio]')", false);
  await b.key("ArrowRight", "ArrowRight", 39);
  await b.waitFor("document.querySelector('[aria-label=\"Billing period\"] [role=radio][aria-checked=true]').textContent==='Yearly'");
  assert.match(await text(), /Save £19.89/);
  await b.activate("document.querySelector('[data-comparison] summary')", false);
  await b.waitFor("document.querySelector('[data-comparison]').open");
  assert.match(await text(), /Up to 5/);
  await b.shot("comparison-390-light", { full: true });
  results.push("keyboard period radio, real comparison disclosure");

  await goto("state=paywall&plan=lite&platform=ios&mode=dark");
  await click("Try Standard free for 14 days");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  assert.match(await b.evaluate("document.querySelector('[data-sheet-frame]').innerText"), /Start your Standard trial/);
  await b.key("Escape", "Escape", 27);
  await b.waitFor("!document.querySelector('[data-sheet-frame]')");
  assert.match(await b.evaluate("document.activeElement.textContent"), /Try Standard free for 14 days/);
  results.push("trial review and Escape focus restoration");

  await goto("state=choice&plan=lite&renewal=standard&scenario=over-cap&mode=dark");
  await click("Review Lite");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  assert.match(await b.evaluate("document.querySelector('[data-sheet-frame]').innerText"), /Accounts above the limit will be paused/);
  await measure("over-cap-sheet");
  await b.shot("over-cap-sheet-390-dark");
  await click("Confirm Lite");
  await b.waitFor("!document.querySelector('[data-sheet-frame]')");
  await b.waitFor("new URLSearchParams(location.search).get('renewal') === 'lite' && document.querySelector('[data-renewal-heading]').textContent === 'Lite after your trial'");
  assert.match(await text(), /Lite is selected for/);
  assert.match(await text(), /£5.99 per month/);
  assert.match(await b.evaluate("location.search"), /renewal=lite/);
  assert.match(await b.evaluate("location.search"), /renewal_source=choice/);
  await goto("state=choice&renewal=lite&renewal_source=choice");
  assert.match(await b.evaluate("document.querySelector('[data-renewal-heading]').innerText"), /Lite after your trial/);
  results.push("Lite cap consequence and renewal confirmation");

  await goto("state=choice&plan=statements&scenario=save-error");
  await click("Review Statements");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  await click("Cancel renewal and use Statements");
  await b.waitFor("document.querySelector('[role=alert]')");
  assert.match(await b.evaluate("document.querySelector('[role=alert]').innerText"), /Nothing has changed/);
  await b.shot("save-error-sheet-390-light");
  await click("Try again");
  await b.waitFor("!document.querySelector('[data-sheet-frame]')");
  assert.match(await text(), /Renewal cancelled/);
  results.push("failed save is retriable and only final confirmation cancels");

  // Store continuations remain explicitly pending. Android supports a Plus
  // renewal pick; iOS uses Lite or Standard in the trial-choice list.
  for (const [platform, plan] of [["ios", "lite"], ["android", "plus"]]) {
    await goto(`state=choice&plan=${plan}&platform=${platform}&mode=dark`);
    await click(`Review ${plan === "plus" ? "Plus" : "Lite"}`);
    await b.waitFor("document.querySelector('[data-sheet-frame]')");
    assert.match(await b.evaluate("document.querySelector('[data-sheet-frame]').innerText"), /Returning here without confirmation leaves your renewal unchanged/);
    await b.shot(`store-choice-${platform}-390-dark`);
    await click(`Continue in ${platform === "ios" ? "the App Store" : "Google Play"}`);
    await b.waitFor("!document.querySelector('[data-sheet-frame]')");
    assert.match(await text(), /Your renewal is unchanged until the store confirms it/);
    results.push(`${platform} change remains pending without store confirmation`);
  }

  // Apple Plus is a separate paid upgrade, never an iOS trial renewal.
  await goto("state=choice&platform=ios&renewal=standard&plan=lite&period=monthly&mode=dark", 320);
  assert.match(await b.evaluate("document.querySelector('[data-apple-upgrade]').innerText"), /charged now.*separate from your trial renewal choice/is);
  await click("Review paid Plus upgrade");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  assert.match(await b.evaluate("document.querySelector('[data-sheet-frame]').innerText"), /Plus has no free trial.*starts Plus and ends your Standard trial immediately/i);
  await measure("ios-paid-plus-sheet-320-dark");
  await b.shot("ios-paid-plus-sheet-320-dark", { full: true });
  await click("Continue in the App Store");
  assert.match(await text(), /No purchase has been made; your Standard trial and renewal are unchanged/);
  assert.match(await b.evaluate("document.querySelector('[data-renewal-heading]').innerText"), /Standard after your trial/);
  results.push("iOS paid Plus upgrade is separate, charged now and unconfirmed trial renewal remains unchanged");

  // Initial iOS Plus is paid now, whereas Web and Android Plus retain the
  // Standard trial and their selected Plus renewal.
  for (const platform of ["web", "android"]) {
    await goto(`state=paywall&platform=${platform}&plan=plus`);
    assert.match(await text(), /Try Standard free for 14 days/);
    assert.match(await text(), /Then Plus at £12\.99 per month/);
  }
  await goto("state=paywall&platform=ios&plan=plus&mode=light", 320);
  assert.match(await text(), /Plus on iPhone has no free trial.*charged now/i);
  assert.match(await text(), /Choose Plus, charged now/);
  assert.doesNotMatch(await text(), /Try Standard free for 14 days/);
  await measure("ios-plus-paywall-320-light");
  await b.shot("ios-plus-paywall-320-light", { full: true });
  results.push("initial Plus is trialled on Web and Android, paid now on iOS");

  // Web cancellation persists after confirmation and after a fresh route.
  await goto("state=choice&renewal=standard&plan=statements&period=annual", 320);
  await click("Review Statements and cancel renewal");
  await b.waitFor("document.querySelector('[data-sheet-frame]')");
  await click("Cancel renewal and use Statements");
  await b.waitFor("!document.querySelector('[data-sheet-frame]')");
  await b.waitFor("new URLSearchParams(location.search).get('renewal') === 'statements'");
  assert.match(await text(), /Renewal cancelled.*Standard trial continues/i);
  assert.match(await b.evaluate("location.search"), /renewal=statements/);
  await goto("state=choice&renewal=statements&renewal_source=choice&period=annual", 320);
  assert.match(await b.evaluate("document.querySelector('[data-renewal-heading]').innerText"), /Renewal cancelled/);
  assert.match(await b.evaluate("document.querySelector('[data-no-action]').innerText"), /move to Statements for free/);
  await measure("statements-cancellation-320-light");
  await b.shot("statements-cancellation-320-light", { full: true });
  results.push("web Statements cancellation persists while the Standard trial continues");

  await goto("state=trial&scenario=unavailable&mode=dark");
  assert.match(await text(), /Your usage is unavailable/);
  assert.doesNotMatch(await text(), /0 of 150/);
  await b.shot("usage-unavailable-390-dark", { full: true });
  await click("Retry usage");
  assert.match(await text(), /You've used 47 of 150 Penny messages/);
  results.push("unknown usage stays unknown and retry recovers");

  await goto("state=limit");
  await click("Not now");
  assert.equal(await b.evaluate("!!document.querySelector('[data-upgrade-prompt]')"), false);
  assert.match(await text(), /keep using your existing accounts/);
  results.push("limit prompt dismisses without interrupting existing accounts");

  await trialJourney();
  await returnedPaths();
  assert.deepEqual(b.exceptions, [], "browser exceptions");
  assert.deepEqual(b.apiRequests, [], "preview must not request the API");
  await b.save("measurements", measurements);
  await b.save("results", { results, exceptions: b.exceptions, apiRequests: b.apiRequests });
  console.log(JSON.stringify({ passed: results.length, output, dividerKinds: [...new Set(measurements.flatMap(item => item.dividers.map(d => d.kind)))] }));
} finally { b.close(); }
}
