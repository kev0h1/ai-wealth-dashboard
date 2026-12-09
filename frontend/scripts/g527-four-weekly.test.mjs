// G527: the client four-weekly period agrees with backend pay_period.py (28-day cycle from a payday).
import assert from "node:assert/strict";
import { getPayPeriodWithConfig, periodRhythmLabel } from "../lib/payPeriod.ts";

const cfg = { type: "four_weekly", weekday: 5, referenceDate: "2026-01-02" };
const iso = (d) => d.toISOString().slice(0, 10);
const at = (s) => new Date(`${s}T00:00:00Z`);
const period = (s) => getPayPeriodWithConfig(at(s), cfg).map(iso);

// Same cases as backend/tests/test_g527_four_weekly.py.
assert.deepEqual(period("2027-01-05"), ["2027-01-01", "2027-01-28"], "13 x 28 = 364 days: the payday slides a day earlier");
assert.deepEqual(period("2025-12-31"), ["2025-12-05", "2026-01-01"], "dates before the reference stay on the grid");
assert.deepEqual(period("2026-01-02"), ["2026-01-02", "2026-01-29"]);
assert.deepEqual(getPayPeriodWithConfig(at("2026-12-30"), { ...cfg, referenceDate: "2026-12-18" }).map(iso), ["2026-12-18", "2027-01-14"], "spans a month end");

const starts = new Set();
for (let t = at("2026-01-02").getTime(); t <= at("2027-01-31").getTime(); t += 86400000) {
  const [s, e] = getPayPeriodWithConfig(new Date(t), cfg);
  assert.equal((e.getTime() - s.getTime()) / 86400000, 27);
  assert.equal((s.getTime() - at("2026-01-02").getTime()) / 86400000 % 28, 0);
  starts.add(iso(s));
}
assert.equal([...starts].filter((s) => s.startsWith("2026")).length, 13, "13 paydays in a year");
assert.equal(periodRhythmLabel(cfg), "every 4 weeks");
console.log("ok  g527-four-weekly");
