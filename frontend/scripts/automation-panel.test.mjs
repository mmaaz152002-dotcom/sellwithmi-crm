/* Automation node-config panel sizing tests (pure lib, node --test). */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  PANEL_DEFAULT, PANEL_EMAIL_DEFAULT, PANEL_MAX, PANEL_MIN,
  clampPanelWidth, isEmailEditorStep, panelStorageKey, parsePanelWidths,
  resolvePanelWidth,
} from "../src/lib/automationPanel.ts";

test("email steps default wide (720-900), normal steps stay compact", () => {
  assert.ok(PANEL_EMAIL_DEFAULT >= 720 && PANEL_EMAIL_DEFAULT <= 900);
  const widths = parsePanelWidths(null);
  assert.equal(resolvePanelWidth(widths, true, 1600), PANEL_EMAIL_DEFAULT);
  assert.equal(resolvePanelWidth(widths, false, 1600), PANEL_DEFAULT);
});

test("clamp honours min, absolute max and viewport share", () => {
  assert.equal(clampPanelWidth(100, 1600), PANEL_MIN);
  assert.equal(clampPanelWidth(5000, 4000), PANEL_MAX);
  assert.equal(clampPanelWidth(860, 800), 736); // 92% of viewport
  assert.equal(clampPanelWidth(Number.NaN, 1600), PANEL_DEFAULT);
});

test("persisted widths round-trip per user; garbage falls back", () => {
  assert.notEqual(panelStorageKey("u1"), panelStorageKey("u2"));
  assert.deepEqual(parsePanelWidths(JSON.stringify({ normal: 480, email: 960 })),
    { normal: 480, email: 960 });
  assert.deepEqual(parsePanelWidths("{nope"),
    { normal: PANEL_DEFAULT, email: PANEL_EMAIL_DEFAULT });
  assert.deepEqual(parsePanelWidths(JSON.stringify({ normal: -5, email: "x" })),
    { normal: PANEL_DEFAULT, email: PANEL_EMAIL_DEFAULT });
  // Stored oversize values are clamped, not trusted.
  assert.equal(parsePanelWidths(JSON.stringify({ email: 99999 })).email, PANEL_MAX);
});

test("only block-editor steps count as email-editor steps", () => {
  assert.equal(isEmailEditorStep("send_custom_email", {}), true);
  assert.equal(isEmailEditorStep("send_email", {}), true);
  assert.equal(isEmailEditorStep("send_email", { template_id: "t1" }), false);
  assert.equal(isEmailEditorStep("send_email", { template_name: "Welcome" }), false);
  assert.equal(isEmailEditorStep("wait", {}), false);
  assert.equal(isEmailEditorStep(undefined), false);
});
