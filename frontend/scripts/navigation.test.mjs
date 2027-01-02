/* Nav matrix tests for src/lib/navigation.ts.
 * No test runner is installed in the frontend, so this uses Node's
 * built-in test runner + type stripping:  npm run test:nav
 * (node --test scripts/navigation.test.mjs) */
import { test } from "node:test";
import assert from "node:assert/strict";
import {
  NAV_ITEMS, businessesWhereVisible, canSeeSettingsTab, groupedNavItems,
  hasPermission, mobileNavItems, navAccessForPath, navItemForPath,
  visibleNavItems, visibleSettingsTabs,
} from "../src/lib/navigation.ts";

const m = (business_id, role) => ({ business_id, business_name: business_id, role });
const labels = (businessId, memberships) =>
  visibleNavItems(businessId, memberships).map((i) => i.label);

test("permission mirror matches backend roles", () => {
  assert.equal(hasPermission("owner", "anything.at.all"), true);
  assert.equal(hasPermission("admin", "finance.view"), true);
  assert.equal(hasPermission("manager", "finance.view"), true);
  assert.equal(hasPermission("manager", "finance.edit"), true);
  assert.equal(hasPermission("manager", "users.manage"), false);
  assert.equal(hasPermission("manager", "ai.manage"), false);
  assert.equal(hasPermission("cfo", "email.view"), true);
  assert.equal(hasPermission("cfo", "email.edit"), false);
  assert.equal(hasPermission("cfo", "finance.edit"), true);
  assert.equal(hasPermission("sales", "finance.view"), false);
  assert.equal(hasPermission("sales", "automations.view"), true);
  assert.equal(hasPermission("sales", "automations.edit"), false);
  assert.equal(hasPermission("team", "inbox.view"), false);
  assert.equal(hasPermission("finance", "finance.edit"), true);
  assert.equal(hasPermission("viewer", "deals.view"), true);
  assert.equal(hasPermission("viewer", "email.view"), false);
  assert.equal(hasPermission("nonsense", "contacts.view"), false);
});

test("All Businesses: aggregates only, no Pipeline/Email/Automations/Products/Reports", () => {
  assert.deepEqual(labels("all", [m("a", "owner")]),
    ["Dashboard", "Calendar", "Contacts", "Inbox", "Projects", "Finance",
     "Settings"]);
  assert.equal(navItemForPath("/reports"), undefined);
  assert.equal(NAV_ITEMS.some((i) => i.label === "Reports"), false);
});

test("specific business: full menu subject to that business's role", () => {
  const memberships = [m("a", "owner"), m("b", "viewer")];
  assert.deepEqual(labels("a", memberships),
    ["Dashboard", "Calendar", "Contacts", "Pipeline", "Inbox", "Products",
     "Email", "Automations", "Projects", "Finance", "Assistant", "Settings"]);
  // Viewer in b: no Inbox/Email/Automations/Finance even though owner in a.
  assert.deepEqual(labels("b", memberships),
    ["Dashboard", "Calendar", "Contacts", "Pipeline", "Products",
     "Projects", "Settings"]);
});

test("role menus: team, finance, sales", () => {
  assert.deepEqual(labels("a", [m("a", "team")]),
    ["Dashboard", "Calendar", "Contacts", "Projects", "Settings"]);
  assert.deepEqual(labels("a", [m("a", "finance")]),
    ["Dashboard", "Calendar", "Contacts", "Pipeline", "Products",
     "Projects", "Finance", "Settings"]);
  assert.deepEqual(labels("a", [m("a", "sales")]),
    ["Dashboard", "Calendar", "Contacts", "Pipeline", "Inbox", "Products",
     "Email", "Automations", "Projects", "Assistant", "Settings"]);
});

test("All Businesses permission is any-membership (aggregate scope)", () => {
  const memberships = [m("a", "viewer"), m("b", "finance")];
  // Finance visible in All because b grants finance.view...
  assert.ok(labels("all", memberships).includes("Finance"));
  // ...but not inside a, where the role is viewer.
  assert.ok(!labels("a", memberships).includes("Finance"));
  assert.ok(labels("b", memberships).includes("Finance"));
  // Inbox needs inbox.view somewhere; neither role has it.
  assert.ok(!labels("all", memberships).includes("Inbox"));
});

test("no memberships: only always-visible home surfaces", () => {
  assert.deepEqual(labels("all", []), ["Dashboard", "Settings"]);
  assert.deepEqual(labels("ghost", []), ["Dashboard", "Settings"]);
});

test("grouped nav keeps group order and drops empty groups", () => {
  const groups = groupedNavItems("all", [m("a", "owner")])
    .map((g) => [g.group, g.items.map((i) => i.label)]);
  assert.deepEqual(groups, [
    ["Overview", ["Dashboard", "Calendar"]],
    ["Sales", ["Contacts", "Inbox"]],
    ["Operations", ["Projects"]],
    ["Money", ["Finance"]],
    ["System", ["Settings"]],
  ]);
});

test("direct-URL access verdicts: context vs permission vs unknown", () => {
  const memberships = [m("a", "sales"), m("b", "viewer")];
  assert.equal(navAccessForPath("/pipeline", "all", memberships).reason,
    "context");
  assert.equal(navAccessForPath("/finance", "a", memberships).reason,
    "permission");
  assert.equal(navAccessForPath("/finance", "ghost", memberships).reason,
    "unknown-business");
  assert.equal(navAccessForPath("/inbox", "all", memberships).allowed, true);
  // Record pages are not nav routes: guard leaves them to the backend.
  assert.equal(navAccessForPath("/contacts/a/123", "all", memberships), null);
  assert.equal(navAccessForPath("/reports", "all", memberships), null);
});

test("businessesWhereVisible offers only businesses granting access", () => {
  const memberships = [m("a", "sales"), m("b", "finance"), m("c", "viewer")];
  const finance = NAV_ITEMS.find((i) => i.id === "finance");
  assert.deepEqual(
    businessesWhereVisible(finance, memberships).map((x) => x.business_id),
    ["b"]);
  const pipeline = NAV_ITEMS.find((i) => i.id === "pipeline");
  assert.deepEqual(
    businessesWhereVisible(pipeline, memberships).map((x) => x.business_id),
    ["a", "b", "c"]);
});

test("mobile bottom nav fills gaps from visible items", () => {
  const all = mobileNavItems(visibleNavItems("all", [m("a", "owner")]))
    .map((i) => i.label);
  assert.deepEqual(all, ["Dashboard", "Inbox", "Projects", "Contacts"]);
  const biz = mobileNavItems(visibleNavItems("a", [m("a", "owner")]))
    .map((i) => i.label);
  assert.deepEqual(biz, ["Dashboard", "Inbox", "Pipeline", "Projects"]);
  const team = mobileNavItems(visibleNavItems("a", [m("a", "team")]))
    .map((i) => i.label);
  assert.deepEqual(team, ["Dashboard", "Projects", "Contacts", "Calendar"]);
});

test("settings tabs: Email + Logs only Owner/Admin in All Businesses", () => {
  const admin = [m("a", "admin")];
  assert.deepEqual(visibleSettingsTabs("all", admin).map((t) => t.id),
    ["general", "users", "roles", "email", "logs", "mcp", "llm"]);
  assert.deepEqual(visibleSettingsTabs("a", admin).map((t) => t.id),
    ["general", "llm"]);
  assert.deepEqual(visibleSettingsTabs("all", [m("a", "manager")])
    .map((t) => t.id), ["general", "llm"]);
  assert.deepEqual(visibleSettingsTabs("all", [m("a", "team")])
    .map((t) => t.id), ["general"]);
  assert.equal(canSeeSettingsTab("email", "all", [m("a", "owner")]), true);
  assert.equal(canSeeSettingsTab("logs", "a", [m("a", "owner")]), false);
});

test("every nav item has a Shell icon (missing icon crashes React #130)", async () => {
  const { readFile } = await import("node:fs/promises");
  const shell = await readFile(new URL("../src/components/Shell.tsx", import.meta.url), "utf8");
  const block = shell.match(/const NAV_ICONS[^=]*= \{([^}]*)\}/s);
  assert.ok(block, "NAV_ICONS map not found in Shell.tsx");
  const keys = [...block[1].matchAll(/(?:^|[\s,])(\w+):/g)].map((x) => x[1]);
  assert.deepEqual(keys.sort(), NAV_ITEMS.map((i) => i.id).sort());
});
