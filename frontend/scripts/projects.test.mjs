/* Projects form validation tests: node --test scripts/projects.test.mjs
 * (parent: add to package.json "test" script — this job could not edit it) */
import { test } from "node:test";
import assert from "node:assert/strict";
import { parseAmount, toMinor, hoursToMinutes, dateOrderError,
  validateProjectForm, validateTaskForm, validateManualMinutes }
  from "../src/lib/projectForms.ts";

const project = { name: "Site", start_at: "", due_at: "",
  budget_hours: "", budget_amount: "", hourly: "", cost: "" };

test("project form requires a non-blank name", () => {
  assert.match(validateProjectForm({ ...project, name: "   " }).name,
    /required/);
  assert.deepEqual(validateProjectForm(project), {});
});

test("project form rejects negative / non-numeric / overflowing money", () => {
  // Negative and NaN used to reach the API (or JSON null for Infinity)
  // and fail silently or as an unmapped server error.
  assert.match(validateProjectForm({ ...project, budget_amount: "-5" })
    .budget_amount, /negative/);
  assert.match(validateProjectForm({ ...project, hourly: "abc" }).hourly,
    /number/);
  assert.match(validateProjectForm({ ...project, budget_amount: "1e30" })
    .budget_amount, /too large/);
  assert.deepEqual(validateProjectForm(
    { ...project, budget_amount: "1250,50", budget_hours: "2.5" }), {});
});

test("project form rejects start after due", () => {
  assert.match(validateProjectForm({ ...project,
    start_at: "2027-02-01", due_at: "2027-01-01" }).due_at, /Start date/);
  assert.equal(dateOrderError("", "2027-01-01"), undefined);
});

test("amount parsing and minor-unit conversion", () => {
  assert.equal(parseAmount("", "X").value, 0);
  assert.equal(parseAmount("12,5", "X").value, 12.5);
  assert.equal(toMinor(12.5), 1250);
  assert.equal(hoursToMinutes(1.5), 90);
});

test("task form validation", () => {
  assert.match(validateTaskForm({ title: " ", due_at: "",
    estimate_minutes: "" }).title, /required/);
  assert.match(validateTaskForm({ title: "T", due_at: "",
    estimate_minutes: "-3" }).estimate_minutes, /whole minutes/);
  assert.match(validateTaskForm({ title: "T", due_at: "",
    estimate_minutes: "1.5" }).estimate_minutes, /whole minutes/);
  assert.deepEqual(validateTaskForm({ title: "T",
    due_at: "2027-01-01T10:00", estimate_minutes: "45" }), {});
});

test("manual minutes must be a positive whole number", () => {
  assert.match(validateManualMinutes(""), /whole minutes/);
  assert.match(validateManualMinutes("-30"), /whole minutes/);
  assert.match(validateManualMinutes("1.5"), /whole minutes/);
  assert.match(validateManualMinutes("999999"), /100,000/);
  assert.equal(validateManualMinutes("45"), undefined);
});
