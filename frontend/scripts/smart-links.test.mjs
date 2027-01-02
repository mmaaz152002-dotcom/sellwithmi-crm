/* Smart Links helper tests: node --test scripts/smart-links.test.mjs */
import { test } from "node:test";
import assert from "node:assert/strict";
import { actionLabel, cleanAction, slugifySmartLink,
  smartLinkPlaceholder, validateSmartLinkForm }
  from "../src/lib/smartLinks.ts";

test("slugify from name (accents, punctuation, repeats)", () => {
  assert.equal(slugifySmartLink("Book a Demo!"), "book-a-demo");
  assert.equal(slugifySmartLink("  Árvíztűrő  tükör -- 2027 "),
    "arvizturo-tukor-2027");
  assert.equal(slugifySmartLink(""), "");
  assert.equal(slugifySmartLink("!!!"), "");
});

test("placeholder form matches backend", () => {
  assert.equal(smartLinkPlaceholder("book-demo"),
    "{{smart_link:book-demo}}");
});

test("form validation mirrors backend slug/url rules", () => {
  assert.deepEqual(validateSmartLinkForm({
    name: "Demo", slug: "book-demo",
    destinationUrl: "https://example.com/demo" }), {});
  const bad = validateSmartLinkForm({
    name: " ", slug: "Bad Slug!",
    destinationUrl: "javascript:alert(1)" });
  assert.match(bad.name, /required/);
  assert.match(bad.slug, /3-80/);
  assert.match(bad.destinationUrl, /http/);
  assert.match(validateSmartLinkForm({
    name: "x", slug: "ok-slug",
    destinationUrl: "https://user:pass@example.com" }).destinationUrl,
    /credentials/);
});

test("cleanAction drops empties, keeps masked webhook secret", () => {
  assert.deepEqual(cleanAction({ type: "webhook", config: {
    url: "https://example.com/hook", secret: "***", has_secret: true,
    title: "" } }),
    { type: "webhook", config: { url: "https://example.com/hook",
      secret: "***" } });
  assert.deepEqual(cleanAction({ type: "move_deal_stage", config: {
    stage_id: "s1", create_if_missing: false } }),
    { type: "move_deal_stage",
      config: { stage_id: "s1", create_if_missing: false } });
});

test("action labels cover the backend catalog", () => {
  assert.equal(actionLabel("add_tag"), "Add tag");
  assert.equal(actionLabel("webhook"), "Send webhook");
  assert.equal(actionLabel("unknown_thing"), "unknown thing");
});
