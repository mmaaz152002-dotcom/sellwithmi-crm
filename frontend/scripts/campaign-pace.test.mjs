/* Paced campaign estimate (lib/campaignPace.ts) mirrors server rules. */
import { test } from "node:test";
import assert from "node:assert/strict";
import { capForDay, estimatePace } from "../src/lib/campaignPace.ts";

const plan = (patch = {}) => ({ sendMode: "paced", perDay: 1000,
  startDate: "2027-01-04", weekdaysOnly: false, rampAmount: 0,
  rampPercent: 0, paceCap: null, accountCap: null, ...patch });
const today = new Date(2027, 0, 1, 12); // Fri 2027-01-01 local

test("20k at 1k/day is 20 sending days", () => {
  const est = estimatePace(20000, plan(), today);
  assert.equal(est.sendingDays, 20);
  assert.equal(est.finishDate, "2027-01-23");
});

test("weekdays only skips weekends", () => {
  const est = estimatePace(20000, plan({ weekdaysOnly: true }), today);
  assert.equal(est.sendingDays, 20);
  assert.equal(est.finishDate, "2027-01-29");
});

test("ramp amount, percent and cap", () => {
  assert.equal(capForDay(plan({ perDay: 100, rampAmount: 50 }), 2), 200);
  assert.equal(capForDay(plan({ perDay: 100, rampPercent: 100, paceCap: 250 }), 3), 250);
  const est = estimatePace(1000, plan({ perDay: 100, rampPercent: 100, paceCap: 250 }), today);
  assert.deepEqual(est.batches.map(b => b.count), [100, 200, 250, 250, 200]);
});

test("account cap lower wins", () => {
  const est = estimatePace(2000, plan({ accountCap: 500 }), today);
  assert.equal(est.sendingDays, 4);
  assert.equal(est.effectivePerDay, 500);
});
