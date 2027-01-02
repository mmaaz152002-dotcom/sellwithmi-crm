/* Skeleton variant mapping tests: npm run test:loading */
import { test } from "node:test";
import assert from "node:assert/strict";
import { skeletonVariantForPath } from "../src/lib/pageSkeleton.ts";

test("every nav route maps to a layout-shaped skeleton", () => {
  assert.equal(skeletonVariantForPath("/"), "dashboard");
  assert.equal(skeletonVariantForPath("/pipeline"), "board");
  assert.equal(skeletonVariantForPath("/projects"), "board");
  assert.equal(skeletonVariantForPath("/contacts"), "table");
  assert.equal(skeletonVariantForPath("/inbox"), "table");
  assert.equal(skeletonVariantForPath("/finance"), "table");
  assert.equal(skeletonVariantForPath("/email"), "table");
  assert.equal(skeletonVariantForPath("/products"), "table");
  assert.equal(skeletonVariantForPath("/automations"), "cards");
  assert.equal(skeletonVariantForPath("/calendar"), "cards");
  assert.equal(skeletonVariantForPath("/chat"), "chat");
  assert.equal(skeletonVariantForPath("/settings"), "settings");
  assert.equal(skeletonVariantForPath("/contacts/biz1/c1"), "detail");
  assert.equal(skeletonVariantForPath("/companies/biz1/co1"), "detail");
  assert.equal(skeletonVariantForPath("/anything-else"), "table");
});
