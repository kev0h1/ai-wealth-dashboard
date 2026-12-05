// Synthetic browser review, with the shared helper blocking API/external traffic.
import assert from "node:assert/strict";
import { openBrowser } from "../../../scripts/g293-browser-helper.mjs";

const browser = await openBrowser({ origin: process.argv[2] ?? "http://127.0.0.1:3164", output: process.argv[3] ?? "/tmp/f46-review" });
const results = [];
const ready = "document.querySelector('[data-policy-preview][data-ready=true]')";
const dismiss = "document.querySelector('[aria-label=\"Dismiss policy update\"]')";
const button = label => `[...document.querySelectorAll('button')].find(e=>e.textContent.trim()===${JSON.stringify(label)})`;
const go = async (variant, mode, state = "both", width = 390, controls = false) => {
  await browser.viewport(width, 844);
  await browser.navigate(`/design/policy-notice?variant=${variant}&mode=${mode}&state=${state}${controls ? "" : "&clean=1"}`, ready);
};
const measure = async label => {
  const data = await browser.evaluate(`(()=>{
    const root=document.querySelector('[data-policy-notice]'),box=e=>e.getBoundingClientRect();
    const visible=e=>e.getClientRects().length>0;
    const css=e=>getComputedStyle(e);
    const luminance=color=>{const c=color.match(/[\\d.]+/g).slice(0,3).map(Number).map(v=>{v/=255;return v<=.04045?v/12.92:((v+.055)/1.055)**2.4});return .2126*c[0]+.7152*c[1]+.0722*c[2]};
    const background=e=>{const bg=css(e).backgroundColor;return bg==='rgba(0, 0, 0, 0)'&&e.parentElement?background(e.parentElement):bg};
    const controls=[...document.querySelectorAll('button,a')].filter(visible);
    const data={width:innerWidth,overflow:document.documentElement.scrollWidth>innerWidth+1,small:controls.filter(e=>box(e).height<43.5).map(e=>e.textContent),contrast:controls.concat(root?[...root.querySelectorAll('h2,p,span')]:[]).filter(e=>!e.disabled&&visible(e)).map(e=>{const a=luminance(css(e).color),b=luminance(background(e));return{text:e.textContent.slice(0,40),ratio:(Math.max(a,b)+.05)/(Math.min(a,b)+.05)}})};
    if(!root)return data;
    const body=root.querySelector('[data-notice-body]'),links=root.querySelector('[data-notice-links]');
    const br=box(body),lr=box(links),rr=box(root),first=box(body.firstElementChild),last=box(body.lastElementChild);
    const linkRects=[...links.children].map(box),top=Math.min(...linkRects.map(r=>r.top)),bottom=Math.max(...linkRects.map(r=>r.bottom));
    return {...data,notice:{height:rr.height,right:rr.right,bottom:rr.bottom},bodyClearance:{top:first.top-br.top,bottom:br.bottom-last.bottom},linkClearance:{top:top-lr.top-parseFloat(css(links).borderTopWidth),bottom:lr.bottom-bottom},outerClearance:{top:Math.min(br.top,lr.top)-rr.top-1,bottom:rr.bottom-Math.max(br.bottom,lr.bottom)-1},links:[...links.children].map(e=>({label:e.textContent,url:e.getAttribute('href'),target:e.target,rel:e.rel}))};
  })()`);
  results.push({ label, ...data });
  assert.equal(data.overflow, false, `${label}: horizontal overflow`);
  assert.deepEqual(data.small, [], `${label}: touch target below 44px`);
  assert.ok(data.contrast.every(item => item.ratio >= 4.5), `${label}: text contrast`);
  if (data.bodyClearance) {
    assert.ok(Math.abs(data.bodyClearance.top - data.bodyClearance.bottom) <= 1, `${label}: body clearance`);
    assert.ok(Math.abs(data.linkClearance.top - data.linkClearance.bottom) <= 1, `${label}: link clearance`);
    if (label.startsWith("b-")) assert.ok(Math.abs(data.outerClearance.top - data.outerClearance.bottom) <= 1, `${label}: outer clearance`);
    assert.ok(data.links.every(link => ["/privacy", "/terms"].includes(link.url) && link.target === "_blank" && link.rel.includes("noopener")));
  }
};

try {
  for (const variant of ["a", "b"]) for (const mode of ["light", "dark"]) {
    for (const width of [320, 390, 1280]) {
      await go(variant, mode, "both", width);
      const label = `${variant}-${mode}-${width}`;
      await measure(label);
      if (width !== 320) await browser.shot(label, { full: true });
    }
    await go(variant, mode, "long", 320);
    await measure(`${variant}-${mode}-long-320`);
    await browser.shot(`${variant}-${mode}-long-320`, { full: true });
    for (const state of ["privacy", "terms", "none"]) {
      await go(variant, mode, state);
      await measure(`${variant}-${mode}-${state}`);
      assert.equal(await browser.evaluate("document.querySelectorAll('[data-notice-links] a').length"), state === "none" ? 0 : 1);
    }
    await go(variant, mode, "save-error", 390, true);
    await browser.key("Tab", "Tab", 9);
    await browser.evaluate(`${dismiss}.focus()`);
    assert.equal(await browser.evaluate(`${dismiss}.matches(':focus-visible')`), true);
    await browser.key("Enter", "Enter", 13);
    await browser.waitFor(`${dismiss}?.disabled`);
    await browser.waitFor("document.body.innerText.includes('We couldn’t save your dismissal')");
    await measure(`${variant}-${mode}-save-error`);
    assert.equal(await browser.evaluate("!!document.querySelector('[data-policy-notice]')"), true);
    await browser.activate(dismiss);
    await browser.waitFor("!document.querySelector('[data-policy-notice]')");
    assert.equal(await browser.evaluate("document.activeElement===document.querySelector('[data-content-title]')"), true);
    await browser.activate(button("Reopen same example"));
    assert.equal(await browser.evaluate("!!document.querySelector('[data-policy-notice]')"), false);
    await browser.activate(button("Show a newer change"));
    await browser.waitFor("document.querySelector('[data-policy-notice] time')?.dateTime==='2027-02-01'");
    await measure(`${variant}-${mode}-new-change`);
  }
  await go("a", "light", "both", 390, true);
  await browser.shot("review-controls", { full: true });
  assert.deepEqual(browser.exceptions, []);
  assert.deepEqual(browser.apiRequests, []);
  const storage = await browser.evaluate("({local:Object.keys(localStorage),session:Object.keys(sessionStorage).filter(key=>!key.startsWith('wd_scroll:/design/policy-notice'))})");
  assert.deepEqual(storage, { local: [], session: [] });
  await browser.save("checks", { results, exceptions: browser.exceptions, apiRequests: browser.apiRequests, storage });
  console.log(`F46: ${results.length} responsive/contrast/divider checks; keyboard dismissal, failure/retry, same/new-change behaviour, no API or app-storage writes. Evidence: ${browser.output}`);
} catch (error) {
  await browser.shot("failed-view", { full: true });
  await browser.save("checks-incomplete", { results, error: error.message, exceptions: browser.exceptions, apiRequests: browser.apiRequests });
  throw error;
} finally {
  browser.close();
}
