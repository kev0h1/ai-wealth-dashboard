import assert from "node:assert/strict";
import { createElement as h } from "react";
import { renderToStaticMarkup as render } from "react-dom/server";
import PlanPicker from "../components/PlanPicker.tsx";
import TrialPlanSummary from "../components/TrialPlanSummary.tsx";
import TrialPlanChoices from "../components/TrialPlanChoices.tsx";
import AccountLimitPrompt from "../components/AccountLimitPrompt.tsx";
import { accountUpgradePrompt } from "../lib/subscriptionUpgrade.ts";
import { consentErrorMessage } from "../lib/startConsent.ts";
import { annualStoreSaving, isImmediateTrialChange, offeredTrialTier, saveTrialPlanChoice } from "../lib/trialPlans.ts";
import { b66Fixture } from "./fixtures/b66-trial-plans.ts";

const noop = () => {};
const picker = (info, tier = "standard", period = "monthly", extra = {}) => render(h(PlanPicker, { info, context: "settings", previewOnly: true, nativeOverride: false, initialTier: tier, initialPeriod: period, ...extra }));
const newAccount = b66Fixture({ active: false });
for (const tier of ["lite", "standard", "plus"]) for (const period of ["monthly", "annual"]) {
  const html = picker(newAccount, tier, period);
  const trial = tier === "plus" ? "Plus" : "Standard";
  assert.match(html, new RegExp(`Try ${trial} free for 14 days`));
  assert.match(html, /One free trial per person across all plans and platforms/);
  assert.doesNotMatch(html, /connector|\bMCP\b|No assistant/i);
  const offer = html.split('aria-label="Selected plan and offer"')[1].split("data-plan-comparison")[0];
  assert.ok(offer.indexOf("Penny messages") < offer.indexOf("connected accounts"), "Penny precedes accounts");
  if (tier === "standard") assert.match(offer, /Most popular/);
  if (period === "annual") assert.match(offer, new RegExp(tier === "lite" ? "£11\\.89" : tier === "standard" ? "£19\\.89" : "£25\\.89"));
}
for (const tier of ["lite", "standard", "plus"]) {
  const html = picker(b66Fixture({ active: false, eligible: false }), tier);
  assert.doesNotMatch(html, /Try (?:Standard|Plus) free/);
  assert.match(html, /already used your free trial/);
}
const statements = picker(newAccount, "statements");
assert.match(statements, /Free plan/); assert.match(statements, /No connected accounts/);
assert.match(statements, /No trial or payment details needed/);
assert.doesNotMatch(statements, /Try .* free|Start with 14 days/);
for (const [tier, entitled] of [["lite", "standard"], ["standard", "standard"], ["plus", "plus"]]) assert.equal(offeredTrialTier(tier), entitled);

for (const trialTier of ["standard", "plus"]) for (const renewalTier of ["lite", "standard", "plus", "statements"]) {
  const info = b66Fixture({ trialTier, renewalTier });
  const html = render(h(TrialPlanSummary, { info }));
  assert.match(html, new RegExp(`data-trial-tier="${trialTier}"`));
  assert.match(html, new RegExp(`47 of ${trialTier === "plus" ? 300 : 150} Penny messages`));
  assert.doesNotMatch(html, /connector|\bMCP\b/);
  assert.match(html, renewalTier === "statements" ? /Renewal cancelled/ : new RegExp(`${renewalTier[0].toUpperCase()+renewalTier.slice(1)} after your trial`));
}
const missingUsage = render(h(TrialPlanSummary, { info: b66Fixture({ usage: false }), onRetry: noop }));
assert.match(missingUsage, /Your usage is unavailable/); assert.match(missingUsage, /Retry usage/);
assert.doesNotMatch(missingUsage, /used 0|47 of/);
for (const provider of ["apple", "google"]) {
  const info = b66Fixture({ provider, renewalTier: "standard" });
  info.trial.pending_store_confirmation = { tier: "lite", billing_period: "monthly", requested_at: "2026-12-08T12:00:00Z" };
  const html = render(h(TrialPlanChoices, { info, channel: provider === "apple" ? "storekit" : "play", storePrices: { lite: "£6.49", standard: "£10.49", plus: "£13.49" }, onOpenStore: async () => {} }));
  assert.match(html, /Standard after your trial/); assert.doesNotMatch(html, /Lite after your trial/);
  assert.match(html, /awaiting store confirmation/); assert.match(html, /£6\.49/);
  assert.doesNotMatch(html, /connector|\bMCP\b/);
}
const liteApple = b66Fixture({ provider: "apple", billedTier: "lite" });
for (const tier of ["standard", "plus"]) assert.equal(isImmediateTrialChange(liteApple, liteApple.trial.choices.find(c => c.tier === tier)), true);
assert.equal(isImmediateTrialChange(b66Fixture({ provider: "apple", trialTier: "plus" }), { tier: "lite", effective_at: "renewal" }), false);

assert.equal(annualStoreSaving({ price: 9.99, currencyCode: "GBP" }, { price: 99.99, currencyCode: "GBP" }), "£19.89");
assert.equal(annualStoreSaving({ price: 8.75, currencyCode: "GBP" }, { price: 100.01, currencyCode: "GBP" }), "£4.99");
for (const [m,y] of [[{},{}],[{price:9.99,currencyCode:"GBP"},{price:99.99,currencyCode:"USD"}],[{price:0,currencyCode:"GBP"},{price:99.99,currencyCode:"GBP"}],[{price:9.99,currencyCode:"GBP"},{price:999,currencyCode:"GBP"}]]) assert.equal(annualStoreSaving(m,y), null);

const before = b66Fixture();
const choice = before.trial.choices.find(c=>c.tier==="lite");
const confirmed = b66Fixture({renewalTier:"lite"});
let paths=0;
for(const writeFails of [false,true])for(const read of [before,confirmed,null]){
  const order=[];
  const result=await saveTrialPlanChoice(choice,{
    choose:async()=>{order.push("write");if(writeFails)throw Error("lost response");return {provider:"stripe",tier:"lite",billing_period:"monthly",effective_at:before.trial.ends_at};},
    refresh:async()=>{order.push("read");if(!read)throw Error("offline");return read;},
    openStore:async()=>{throw Error("Stripe never opens a store");},
  });
  assert.deepEqual(order,["write","read"]);
  assert.equal(result.kind,!read?"unknown":read===confirmed?"confirmed":"rejected");paths++;
}
for(const provider of ["apple","google"])for(const storeFails of [false,true])for(const settled of [false,true]){
  const order=[];
  const result=await saveTrialPlanChoice(choice,{
    choose:async()=>{order.push("write");return {provider,tier:"lite",billing_period:"monthly",effective_at:before.trial.ends_at,pending_store_confirmation:true,store_action:{provider,action:provider==="apple"?"crossgrade":"manage_subscription"}};},
    openStore:async()=>{order.push("store");if(storeFails)throw Error("cannot open");},
    refresh:async()=>{order.push("read");return b66Fixture({provider,renewalTier:settled?"lite":"standard"});},
  });
  assert.deepEqual(order,["write","store","read"]);
  assert.equal(result.kind,settled?"confirmed":"pending");paths++;
}
const raw={code:"CONNECTION_LIMIT_REACHED",upgrade_prompt:{kind:"accounts",current_tier:"lite",suggested_tier:"standard",billing_period:"monthly",price_gbp:9.99,suggested_limit:25,blocking:false,dismissible:true}};
const prompt=accountUpgradePrompt(raw);assert.ok(prompt);
assert.equal(accountUpgradePrompt({...raw,upgrade_prompt:{...raw.upgrade_prompt,price_gbp:Number.NaN}}),null);
assert.equal(accountUpgradePrompt({...raw,code:"BANK_PROVIDER_REJECTED"}),null);
const error={name:"ApiError",status:402,detail:raw,message:"Account limit"};
assert.deepEqual(consentErrorMessage(error).upgradePrompt,prompt);
assert.equal(consentErrorMessage({...error,status:502}).upgradePrompt,undefined);
const promptHtml=render(h(AccountLimitPrompt,{prompt,onSeePlan:noop,onDismiss:noop}));
assert.match(promptHtml,/See Standard/);assert.match(promptHtml,/Not now/);assert.match(promptHtml,/150 Penny messages/);assert.match(promptHtml,/25 connected accounts/);
assert.doesNotMatch(promptHtml,/connector|\bMCP\b|text-red|text-rose/);
console.log(`B66: production paywall, fixed trial entitlement, confirmed renewal, SKU savings, cap prompt and ${paths} write/read-back paths passed.`);
