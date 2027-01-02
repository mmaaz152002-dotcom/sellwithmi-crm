/* Context- and permission-aware navigation metadata (pure, no React).
 *
 * Single source of truth for the sidebar, mobile bottom nav + More sheet,
 * Cmd+K quick actions and the direct-URL guard, so every surface filters
 * the same way. This is UX only: the backend re-checks every permission
 * and business scope on every request (see backend/app/permissions.py,
 * which ROLE_PERMISSIONS below mirrors exactly — keep them in sync).
 *
 * Contexts:
 *   "all"      only in the All Businesses context
 *   "business" only when one specific business is selected
 *   "both"     either context (aggregate view in All Businesses)
 *
 * Permission semantics:
 *   - no permission: always visible (Dashboard, Settings — personal /
 *     backend-scoped home surfaces)
 *   - string: that permission is required
 *   - string[]: any one of them is enough (Calendar aggregates several
 *     permission-scoped sources)
 *   In All Businesses a "both" item is visible when ANY membership grants
 *   the permission (the aggregate APIs scope rows to those businesses);
 *   in a specific business only that membership counts.
 */

export const ROLES = ["owner", "admin", "manager", "cfo", "sales", "team",
  "finance", "viewer"] as const;
export type Role = (typeof ROLES)[number];

/* Mirror of backend/app/permissions.py PERMISSIONS. Owner is "*". */
const ALL_PERMS = ["dashboard.view","contacts.view","contacts.edit","contacts.delete",
  "deals.view","deals.edit","deals.delete","products.view","products.manage",
  "pipelines.manage","inbox.view","inbox.edit","inbox.send","email.view",
  "email.edit","email.send","email.brand.manage","automations.view","automations.edit",
  "projects.view","projects.edit","finance.view","finance.edit","ai.view",
  "ai.use","ai.manage","business.view","business.manage","settings.edit",
  "email.accounts.manage","logs.view","logs.manage","mcp.manage",
  "api_keys.manage","users.view","users.manage","roles.manage","audit.view",
  "booking.manage"];
const CORE = ["ai.manage","email.accounts.manage","logs.view","logs.manage",
  "mcp.manage","api_keys.manage","users.manage","roles.manage",
  "business.manage","settings.edit"];
export const ROLE_PERMISSIONS: Record<Role, readonly string[]> = {
  owner: ["*"],
  admin: ALL_PERMS,
  manager: ALL_PERMS.filter((p) => !CORE.includes(p)),
  cfo: ALL_PERMS.filter((p) => !CORE.includes(p)
    && !["email.edit","email.send","automations.edit","email.brand.manage"].includes(p)),
  sales: ["business.view","dashboard.view","contacts.view","contacts.edit",
    "deals.view","deals.edit","products.view","email.view","email.edit",
    "email.send","inbox.view","inbox.edit","inbox.send","automations.view",
    "projects.view","booking.manage","ai.view","ai.use"],
  team: ["business.view","dashboard.view","contacts.view","projects.view",
    "projects.edit"],
  finance: ["business.view","dashboard.view","contacts.view","deals.view",
    "products.view","finance.view","finance.edit","projects.view"],
  viewer: ["business.view","dashboard.view","contacts.view","deals.view",
    "products.view","projects.view"],
};

export function hasPermission(role: string, permission: string): boolean {
  const perms = ROLE_PERMISSIONS[role as Role];
  return Boolean(perms && (perms.includes("*") || perms.includes(permission)));
}

export type MembershipLike = {
  business_id: string;
  business_name?: string;
  role: string;
  permissions?: readonly string[];
};

export type NavContext = "all" | "business" | "both";
export type NavGroup = "Overview" | "Sales" | "Marketing" | "Operations"
  | "Money" | "System";

export type NavItemId = "dashboard" | "calendar" | "contacts" | "pipeline"
  | "inbox" | "products" | "email" | "automations" | "projects"
  | "finance" | "chat" | "settings";

export type NavItem = {
  id: NavItemId;
  path: string;
  label: string;
  group: NavGroup;
  context: NavContext;
  permission?: string | readonly string[];
};

export const NAV_GROUPS: readonly NavGroup[] = ["Overview", "Sales",
  "Marketing", "Operations", "Money", "System"];

/* The nav matrix. Verified against each page's All-Businesses support:
 * Contacts/Inbox/Projects/Finance aggregate across businesses and
 * Calendar is a unified cross-business feed; Pipeline, Email,
 * Automations and Products are per-business only, so they are hidden in
 * All Businesses. There is no Reports item: Dashboard (incl. its
 * Insights section) is the single analytics home. */
export const NAV_ITEMS: readonly NavItem[] = [
  { id: "dashboard", path: "/", label: "Dashboard", group: "Overview",
    context: "both" },
  { id: "calendar", path: "/calendar", label: "Calendar", group: "Overview",
    context: "both",
    permission: ["projects.view", "deals.view", "finance.view", "email.view"] },
  { id: "contacts", path: "/contacts", label: "Contacts", group: "Sales",
    context: "both", permission: "contacts.view" },
  { id: "pipeline", path: "/pipeline", label: "Pipeline", group: "Sales",
    context: "business", permission: "deals.view" },
  { id: "inbox", path: "/inbox", label: "Inbox", group: "Sales",
    context: "both", permission: "inbox.view" },
  { id: "products", path: "/products", label: "Products", group: "Sales",
    context: "business", permission: "products.view" },
  { id: "email", path: "/email", label: "Email", group: "Marketing",
    context: "business", permission: "email.view" },
  { id: "automations", path: "/automations", label: "Automations",
    group: "Marketing", context: "business", permission: "automations.view" },
  { id: "projects", path: "/projects", label: "Projects", group: "Operations",
    context: "both", permission: "projects.view" },
  { id: "finance", path: "/finance", label: "Finance", group: "Money",
    context: "both", permission: "finance.view" },
  { id: "chat", path: "/chat", label: "Assistant", group: "System",
    context: "business", permission: "ai.use" },
  { id: "settings", path: "/settings", label: "Settings", group: "System",
    context: "both" },
];

const permissionList = (item: NavItem): readonly string[] =>
  item.permission === undefined ? []
    : typeof item.permission === "string" ? [item.permission]
    : item.permission;

const roleGrants = (role: string, item: NavItem,
    membership?: MembershipLike): boolean => {
  const needed = permissionList(item);
  if (needed.length === 0) return true;
  /* Server-configured permissions (custom roles) win over defaults. */
  if (membership?.permissions) {
    return needed.some((p) => membership.permissions!.includes(p));
  }
  return needed.some((p) => hasPermission(role, p));
};
export const membershipHas = (m: MembershipLike, permission: string): boolean =>
  m.permissions ? m.permissions.includes(permission)
    : hasPermission(m.role, permission);

/** Membership for the selected business, or undefined in All/unknown. */
export function currentMembership(
  businessId: string, memberships: readonly MembershipLike[],
): MembershipLike | undefined {
  return memberships.find((m) => m.business_id === businessId);
}

export type NavAccess =
  | { allowed: true; item: NavItem }
  | { allowed: false; item: NavItem;
      reason: "context" | "permission" | "unknown-business" };

export function navAccess(
  item: NavItem, businessId: string,
  memberships: readonly MembershipLike[],
): NavAccess {
  const isAll = businessId === "all";
  if ((item.context === "business" && isAll)
      || (item.context === "all" && !isAll)) {
    return { allowed: false, item, reason: "context" };
  }
  if (permissionList(item).length === 0) return { allowed: true, item };
  if (isAll) {
    return memberships.some((m) => roleGrants(m.role, item, m))
      ? { allowed: true, item }
      : { allowed: false, item, reason: "permission" };
  }
  const membership = currentMembership(businessId, memberships);
  if (!membership) return { allowed: false, item, reason: "unknown-business" };
  return roleGrants(membership.role, item, membership)
    ? { allowed: true, item }
    : { allowed: false, item, reason: "permission" };
}

export const canAccessNavItem = (
  item: NavItem, businessId: string,
  memberships: readonly MembershipLike[],
): boolean => navAccess(item, businessId, memberships).allowed;

export function visibleNavItems(
  businessId: string, memberships: readonly MembershipLike[],
): NavItem[] {
  return NAV_ITEMS.filter((item) =>
    canAccessNavItem(item, businessId, memberships));
}

/** Visible items grouped in NAV_GROUPS order; empty groups are dropped. */
export function groupedNavItems(
  businessId: string, memberships: readonly MembershipLike[],
): { group: NavGroup; items: NavItem[] }[] {
  const visible = visibleNavItems(businessId, memberships);
  return NAV_GROUPS
    .map((group) => ({ group, items: visible.filter((i) => i.group === group) }))
    .filter((g) => g.items.length > 0);
}

/** Exact nav-route match (record pages like /contacts/:id are not nav). */
export function navItemForPath(pathname: string): NavItem | undefined {
  const path = pathname.length > 1 && pathname.endsWith("/")
    ? pathname.slice(0, -1) : pathname;
  return NAV_ITEMS.find((item) => item.path === path);
}

/** Access verdict for a pathname, or null when it is not a nav route. */
export function navAccessForPath(
  pathname: string, businessId: string,
  memberships: readonly MembershipLike[],
): NavAccess | null {
  const item = navItemForPath(pathname);
  return item ? navAccess(item, businessId, memberships) : null;
}

/** Businesses where this item would be visible if selected — used to
 * offer a one-click switch from the hidden-page state. */
export function businessesWhereVisible(
  item: NavItem, memberships: readonly MembershipLike[],
): MembershipLike[] {
  return memberships.filter((m) =>
    canAccessNavItem(item, m.business_id, memberships));
}

/* Mobile bottom bar: preferred destinations first, filled from the rest
 * of the visible nav so a hidden item (e.g. Pipeline in All Businesses)
 * never leaves a gap. The More sheet shows everything visible. */
const MOBILE_PRIORITY: NavItemId[] = ["dashboard", "inbox", "pipeline", "projects",
  "contacts", "calendar", "finance", "email", "automations", "products",
  "settings"];
export function mobileNavItems(visible: readonly NavItem[]): NavItem[] {
  const byId = new Map(visible.map((i) => [i.id, i]));
  const picked = MOBILE_PRIORITY
    .map((id) => byId.get(id)).filter((i): i is NavItem => Boolean(i));
  return picked.slice(0, 4);
}

export const isAdminAnywhere = (
  memberships: readonly MembershipLike[],
): boolean =>
  memberships.some((m) => membershipHas(m, "users.manage"));

/* Settings submenus: General always (personal profile/2FA/notifications
 * live there in every context); Email and Logs are Owner/Admin in the
 * All Businesses context only, because both span every business.
 * Per-business sections inside General (team, AI, API, audit) render
 * only in a specific-business context — see Settings.tsx. */
export type SettingsTab = "general" | "users" | "roles" | "email" | "logs" | "llm" | "mcp";
export function visibleSettingsTabs(
  businessId: string, memberships: readonly MembershipLike[],
): { id: SettingsTab; label: string }[] {
  const tabs: { id: SettingsTab; label: string }[] =
    [{ id: "general", label: "General" }];
  if (businessId === "all") {
    if (memberships.some((m) => membershipHas(m, "users.manage"))) {
      tabs.push({ id: "users", label: "Users" });
    }
    if (memberships.some((m) => membershipHas(m, "roles.manage"))) {
      tabs.push({ id: "roles", label: "User Roles" });
    }
    if (memberships.some((m) => membershipHas(m, "email.accounts.manage"))) {
      tabs.push({ id: "email", label: "Email" });
    }
    if (memberships.some((m) => membershipHas(m, "logs.view"))) {
      tabs.push({ id: "logs", label: "Logs" });
    }
    if (memberships.some((m) => membershipHas(m, "mcp.manage"))) {
      tabs.push({ id: "mcp", label: "MCP" });
    }
  }
  if (memberships.some((m) => membershipHas(m, "ai.view"))) {
    tabs.push({ id: "llm", label: "LLM" });
  }
  return tabs;
}

export const canSeeSettingsTab = (
  tab: SettingsTab, businessId: string,
  memberships: readonly MembershipLike[],
): boolean =>
  visibleSettingsTabs(businessId, memberships).some((t) => t.id === tab);
