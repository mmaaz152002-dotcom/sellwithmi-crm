/* Email block-editor design helpers (lib/emailDesign.ts).
 * Node's built-in runner + type stripping: npm run test:email-design */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  buildUtmUrl, darkPreviewHtml, designFromHtml, emptyDesign, ensureFooter,
  makeBlock, makeSection, moveItem, parseDesign, reId, subjectWarnings,
  variableToken,
} from "../src/lib/emailDesign.ts";

test("empty design has section + locked footer; lite has no footer", () => {
  const full = emptyDesign(false);
  assert.equal(full.blocks.at(-1).type, "footer");
  assert.equal(full.blocks.at(-1).locked, true);
  const lite = emptyDesign(true);
  assert.ok(!lite.blocks.some((b) => b.type === "footer"));
});

test("parseDesign round-trips and wraps legacy HTML as an HTML block", () => {
  const design = emptyDesign(false);
  const parsed = parseDesign(JSON.stringify(design));
  assert.deepEqual(parsed.blocks.map((b) => b.type),
    design.blocks.map((b) => b.type));
  const wrapped = parseDesign(null, "<p>Legacy</p>");
  assert.equal(wrapped.blocks[0].type, "html");
  assert.equal(wrapped.blocks[0].props.html, "<p>Legacy</p>");
  assert.equal(wrapped.blocks.at(-1).type, "footer");
  const fromHtml = designFromHtml("<p>x</p>", true);
  assert.equal(fromHtml.blocks.length, 1);
});

test("ensureFooter appends exactly once and never in lite mode", () => {
  const design = emptyDesign(false);
  design.blocks = design.blocks.filter((b) => b.type !== "footer");
  const once = ensureFooter(design);
  assert.equal(once.blocks.filter((b) => b.type === "footer").length, 1);
  assert.equal(ensureFooter(once), once);
  const lite = emptyDesign(true);
  assert.equal(ensureFooter(lite), lite);
});

test("moveItem, reId and section columns", () => {
  assert.deepEqual(moveItem(["a", "b", "c"], 0, 2), ["b", "c", "a"]);
  assert.deepEqual(moveItem(["a"], 0, 5), ["a"]);
  const section = makeSection(3);
  assert.equal(section.cols.length, 3);
  const copy = reId(section);
  assert.notEqual(copy.id, section.id);
  assert.notEqual(copy.cols[0][0].id, section.cols[0][0].id);
});

test("variable tokens with fallback and UTM builder", () => {
  assert.equal(variableToken("first_name"), "{{first_name}}");
  assert.equal(variableToken("first_name", "there"), "{{first_name|there}}");
  assert.equal(
    buildUtmUrl("https://example.org/page?x=1#top",
      { source: "newsletter", medium: "email", campaign: "launch" }),
    "https://example.org/page?x=1&utm_source=newsletter&utm_medium=email&utm_campaign=launch#top");
  assert.equal(buildUtmUrl("mailto:a@b.hu", { source: "x" }), "mailto:a@b.hu");
  assert.equal(buildUtmUrl("https://example.org", {}), "https://example.org");
});

test("subject warnings and dark preview transform", () => {
  assert.ok(subjectWarnings("").length);
  assert.ok(subjectWarnings("FREE MONEY!!!").some((w) => w.includes("spam")));
  assert.ok(subjectWarnings("x".repeat(70)).some((w) => w.includes("70")));
  assert.deepEqual(subjectWarnings("Your monthly update"), []);
  assert.equal(
    darkPreviewHtml("@media (prefers-color-scheme:dark){body{background:#000}}"),
    "@media all{body{background:#000}}");
});

test("brand button defaults flow into new button blocks", () => {
  const block = makeBlock("button", { button_background: "#123456",
    button_color: "#ffffff", button_radius: 20 });
  assert.equal(block.props.background, "#123456");
  assert.equal(block.props.radius, 20);
});

import { sanitizeCanvasHtml } from "../src/lib/emailDesign.ts";

test("sanitizeCanvasHtml strips scripts, handlers and unsafe URLs", () => {
  const dirty = `<p onclick="alert(1)">Hi<script>alert(2)</script>` +
    `<a href="javascript:alert(3)">x</a><a href="https://example.org">ok</a>` +
    `<img src="x" onerror="alert(4)"><iframe src="https://evil.example"></iframe>` +
    `<span style="color:red;behavior:url(evil)">y</span></p>`;
  const clean = sanitizeCanvasHtml(dirty);
  assert.ok(!/script|onclick|onerror|javascript:|iframe|behavior/i.test(clean), clean);
  assert.ok(clean.includes("https://example.org"));
  assert.ok(clean.includes("color:red"));
  assert.ok(clean.includes("Hi"));
});
