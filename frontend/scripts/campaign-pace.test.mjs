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

import { isoToLocalInput, localInputToIso } from "../src/lib/campaignPace.ts";

test("scheduled_at round-trips through datetime-local without TZ shift", () => {
  const iso = "2027-06-15T08:30:00.000Z";
  const local = isoToLocalInput(iso);
  // Local wall-clock fields must match the viewer's timezone conversion,
  // and converting back must return the exact same instant.
  const d = new Date(iso);
  const pad = (n) => String(n).padStart(2, "0");
  assert.equal(local,
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`);
  assert.equal(localInputToIso(local), iso);
  assert.equal(isoToLocalInput(null), "");
  assert.equal(isoToLocalInput("not-a-date"), "");
  assert.equal(localInputToIso(""), null);
});

test("naive UTC ISO from the API is not parsed as local time", () => {
  assert.equal(isoToLocalInput("2027-06-15T08:30:00"),
               isoToLocalInput("2027-06-15T08:30:00.000Z"));
  assert.equal(localInputToIso(isoToLocalInput("2027-06-15T08:30:00")),
               "2027-06-15T08:30:00.000Z");
});
