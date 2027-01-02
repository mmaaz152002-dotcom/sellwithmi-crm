/* UI prefs (density/sidebar/collapse) tests: node --test scripts/ui-prefs.test.mjs */
import { test } from "node:test";
import assert from "node:assert/strict";

const store = new Map();
globalThis.localStorage = {
  getItem: k => store.get(k) ?? null,
  setItem: (k, v) => store.set(k, v),
};
globalThis.window = { dispatchEvent: () => true };
globalThis.CustomEvent = class { constructor(type, init) {
  this.type = type; this.detail = init?.detail; } };

const { DEFAULT_PREFS, loadPrefs, savePrefs } =
  await import("../src/lib/uiPrefs.ts");

test("default density is compact, sidebar expanded", () => {
  assert.equal(DEFAULT_PREFS.density, "compact");
  assert.equal(loadPrefs("u1").density, "compact");
  assert.equal(loadPrefs("u1").sidebarCollapsed, false);
});

test("prefs persist per user and don't leak between users", () => {
  savePrefs("u1", { density: "comfortable", sidebarCollapsed: true,
                    collapsed: { "inbox-filters": true } });
  const mine = loadPrefs("u1");
  assert.equal(mine.density, "comfortable");
  assert.equal(mine.sidebarCollapsed, true);
  assert.equal(mine.collapsed["inbox-filters"], true);
  assert.equal(loadPrefs("u2").density, "compact");
});

test("corrupt stored prefs fall back to defaults", () => {
  store.set("crm-ui-prefs:u3", "{not json");
  assert.equal(loadPrefs("u3").density, "compact");
  store.set("crm-ui-prefs:u4", JSON.stringify({ density: "huge" }));
  assert.equal(loadPrefs("u4").density, "compact");
});
