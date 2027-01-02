import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

const SRC = new URL("../src", import.meta.url).pathname;
const read = (p) => readFileSync(join(SRC, p), "utf8");
const tsxFiles = readdirSync(SRC, { recursive: true })
  .filter((f) => String(f).endsWith(".tsx")).map(String);

// Regression: .page-enter keeps a transform, trapping fixed descendants
// in the content column -> partial gray backdrop blocks. All overlays
// must portal via components/Modal.tsx.
test("shared overlay portals to body with backdrop/scroll-lock/focus trap", () => {
  const modal = read("components/Modal.tsx");
  assert.match(modal, /createPortal\(/);
  assert.match(modal, /document\.body/);
  assert.match(modal, /overlay-backdrop fixed inset-0/);
  assert.match(modal, /document\.body\.style\.overflow = "hidden"/);
  assert.match(modal, /e\.key === "Escape"/);
  assert.match(modal, /e\.key === "Tab"/);
  for (const name of ["Modal", "Drawer", "Overlay", "ConfirmDialog",
                      "FullScreenOverlay", "Portal"])
    assert.match(modal, new RegExp(`export function ${name}\\b`));
});

test("no page-local fixed inset-0 backdrops outside shared overlay", () => {
  // Allowlist: elements inside an already-portalled full-screen workspace.
  const allow = new Set([
    "components/AutomationCanvas.tsx", // expanded config panel in builder
    "components/EmailBlockEditor.tsx", // transparent menu click-catcher
  ]);
  const offenders = [];
  for (const f of tsxFiles) {
    if (f === "components/Modal.tsx" || allow.has(f)) continue;
    if (/fixed inset-0/.test(read(f))) offenders.push(f);
  }
  assert.deepEqual(offenders, []);
});

test("no duplicated local Modal implementations", () => {
  for (const f of tsxFiles) {
    if (f === "components/Modal.tsx") continue;
    assert.doesNotMatch(read(f), /bg-black\/(30|40|45|50)/,
      `${f} hand-rolls a backdrop; use components/Modal.tsx`);
  }
});

test("page-enter does not retain its transform", () => {
  const css = readFileSync(join(SRC, "index.css"), "utf8");
  assert.match(css, /\.page-enter \{ animation: page-enter 180ms ease-out backwards; \}/);
  assert.match(css, /\.overlay-backdrop \{[^}]*rgba\(46, 46, 46, \.5\)/);
});
