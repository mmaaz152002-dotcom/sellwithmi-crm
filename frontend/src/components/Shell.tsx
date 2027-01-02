import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useIsFetching } from "@tanstack/react-query";
import { LayoutDashboard, Users, KanbanSquare, Inbox, Mail, FolderKanban, Zap,
         Wallet, Package, Settings, Search, Plus, LogOut, Sparkles,
         CalendarDays, Moon, Sun, Download, RefreshCw, Ellipsis, Bot,
         PanelLeftClose, PanelLeftOpen, Rows2, Rows3,
         type LucideIcon } from "lucide-react";
import { useAuth } from "../lib/auth";
import { api } from "../lib/api";
import {
  groupedNavItems, hasPermission, mobileNavItems, navAccessForPath,
  visibleNavItems, type NavItemId,
} from "../lib/navigation";
import { InboxUnreadBadge, NotificationsBell } from "./NotificationsBell";
import { CopilotDrawer } from "./Ai";
import CommandPalette from "./CommandPalette";
import { LogoIcon, LogoInline } from "./Logo";
import { applyDensity, useUiPrefs } from "../lib/uiPrefs";
import { PageSkeleton, skeletonVariantForPath } from "./PageLoading";
import { applyUpdate, canInstall, hasUpdate, onPwaChange, promptInstall } from "../lib/pwa";

/* Nav structure/context/permission rules live in lib/navigation.ts;
 * Shell only maps item ids to icons and renders the filtered result. */
/* Record<NavItemId, ...> makes a missing icon a compile error: an
 * unmapped id renders an undefined component and crashes the whole
 * Shell (React #130). Keep the ?? fallback at render sites too. */
const NAV_ICONS: Record<NavItemId, LucideIcon> = {
  dashboard: LayoutDashboard, calendar: CalendarDays, contacts: Users,
  pipeline: KanbanSquare, inbox: Inbox, products: Package, email: Mail,
  automations: Zap, projects: FolderKanban, finance: Wallet,
  chat: Bot, settings: Settings,
};

/* Warm the lazy route chunk on nav hover/focus/touch so the click
 * rarely suspends at all. Same modules main.tsx lazy-loads, so Vite
 * serves the already-fetched chunk. */
const ROUTE_PREFETCH: Record<string, () => Promise<unknown>> = {
  "/": () => import("../pages/Dashboard"),
  "/calendar": () => import("../pages/Calendar"),
  "/contacts": () => import("../pages/Contacts"),
  "/pipeline": () => import("../pages/Pipeline"),
  "/inbox": () => import("../pages/Inbox"),
  "/products": () => import("../pages/Pipeline"),
  "/email": () => import("../pages/Email"),
  "/automations": () => import("../pages/Automations"),
  "/projects": () => import("../pages/Projects"),
  "/finance": () => import("../pages/Finance"),
  "/chat": () => import("./Chatbot"),
  "/settings": () => import("../pages/Settings"),
};
const prefetched = new Set<string>();
function prefetchRoute(path: string) {
  if (prefetched.has(path)) return;
  prefetched.add(path);
  ROUTE_PREFETCH[path]?.().catch(() => prefetched.delete(path));
}
const prefetchProps = (path: string) => ({
  onMouseEnter: () => prefetchRoute(path),
  onFocus: () => prefetchRoute(path),
  onTouchStart: () => prefetchRoute(path),
});

/* Thin green progress bar while a route chunk or page data loads.
 * Delayed 120ms so fast/cached navigation shows nothing at all. */
function TopProgressBar({ active }: { active: boolean }) {
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    if (!active) { setVisible(false); return; }
    const t = setTimeout(() => setVisible(true), 120);
    return () => clearTimeout(t);
  }, [active]);
  if (!visible) return null;
  return <div className="fixed top-0 inset-x-0 z-50 h-[3px] overflow-hidden"
      role="progressbar" aria-label="Loading page">
    <div className="top-progress-bar h-full w-1/3 bg-[#00B14F] rounded-r-full" />
  </div>;
}

/* Suspense fallback INSIDE the Shell: sidebar/header stay mounted,
 * only the content area shows a layout-shaped skeleton. */
function RouteFallback({ pathname, onActive }: {
  pathname: string; onActive: (active: boolean) => void;
}) {
  useEffect(() => {
    onActive(true);
    return () => onActive(false);
  }, [onActive]);
  return <PageSkeleton variant={skeletonVariantForPath(pathname)}
    label="Loading page" />;
}

export function useDarkMode() {
  const [dark, setDark] = useState(() =>
    localStorage.getItem("theme") === "dark" ||
    (!localStorage.getItem("theme") &&
     window.matchMedia?.("(prefers-color-scheme: dark)").matches));
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    localStorage.setItem("theme", dark ? "dark" : "light");
  }, [dark]);
  return { dark, toggle: () => setDark((d) => !d) };
}

export default function Shell() {
  const { me, setMe, businessId, setBusinessId } = useAuth();
  const nav = useNavigate();
  const location = useLocation();
  const [copilot, setCopilot] = useState(false);
  const [palette, setPalette] = useState(false);
  const [more, setMore] = useState(false);
  const [notice, setNotice] = useState("");
  const [routeLoading, setRouteLoading] = useState(false);
  const fetching = useIsFetching();
  const setRouteActive = useCallback(
    (active: boolean) => setRouteLoading(active), []);
  const [, setTick] = useState(0);
  const { dark, toggle } = useDarkMode();
  const { prefs, update: updatePrefs } = useUiPrefs(me?.user.id);
  const sidebarCollapsed = prefs.sidebarCollapsed;
  useEffect(() => { applyDensity(prefs.density); }, [prefs.density]);
  useEffect(() => onPwaChange(() => setTick((t) => t + 1)), []);
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(""), 6000);
    return () => clearTimeout(t);
  }, [notice]);
  /* One-off notice handed over by a redirect (e.g. /reports -> Insights). */
  useEffect(() => {
    const handed = (location.state as { notice?: string } | null)?.notice;
    if (handed) {
      setNotice(handed);
      nav(location.pathname + location.hash, { replace: true, state: null });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.state]);

  const memberships = me?.memberships ?? [];
  const visible = visibleNavItems(businessId, memberships);
  const grouped = groupedNavItems(businessId, memberships);
  const mobile = mobileNavItems(visible);
  const can = (id: string) => visible.some((i) => i.id === id);
  const showCopilot = businessId === "all"
    ? memberships.some((m) => hasPermission(m.role, "ai.use"))
    : hasPermission(
        memberships.find((m) => m.business_id === businessId)?.role ?? "",
        "ai.use");

  /* Switching context while on a page that is hidden in the new context
   * lands on the Dashboard with a small notice. Landing on a hidden
   * page by direct URL is different: NavGuard explains instead. */
  const prevBusinessId = useRef(businessId);
  useEffect(() => {
    const previous = prevBusinessId.current;
    prevBusinessId.current = businessId;
    if (previous === businessId || !me) return;
    const access = navAccessForPath(location.pathname, businessId, memberships);
    if (access && !access.allowed) {
      const where = businessId === "all" ? "All Businesses"
        : memberships.find((m) => m.business_id === businessId)
            ?.business_name ?? "that business";
      setNotice(access.reason === "context"
        ? `${access.item.label} isn't part of the ${where} view — `
          + "showing your Dashboard instead."
        : `You don't have ${access.item.label} access in ${where} — `
          + "showing your Dashboard instead.");
      nav("/", { replace: true });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [businessId]);

  /* A remembered business that is no longer accessible falls back to
   * All Businesses instead of leaving every page permission-denied. */
  useEffect(() => {
    if (me && businessId !== "all"
        && !memberships.some((m) => m.business_id === businessId)) {
      setNotice("That business is no longer in your workspace — "
        + "showing All Businesses.");
      setBusinessId("all");
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [me, businessId]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault(); setPalette((p) => !p);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  const logout = async () => {
    await api.logout().catch(() => {}); setMe(null); nav("/login");
  };
  const switcher = (cls: string, label: string) => (
    <select aria-label={label} value={businessId}
      onChange={(e) => setBusinessId(e.target.value)} className={cls}>
      <option value="all">All Businesses</option>
      {me?.memberships.map((m) =>
        <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}
    </select>);

  return (
    <div className="min-h-screen md:flex">
      <TopProgressBar active={routeLoading || fetching > 0} />
      <aside className={`hidden md:flex shrink-0 flex-col bg-[#2E2E2E] text-[#E8E8E8] sticky top-0 h-screen overflow-y-auto transition-[width] duration-150 ${sidebarCollapsed ? "w-16 p-2" : "w-60 p-4"}`}>
        <div className={`flex items-center ${sidebarCollapsed ? "justify-center" : "px-2"}`}>
          {sidebarCollapsed ? <LogoIcon /> : <LogoInline variant="dark" />}
        </div>
        {!sidebarCollapsed &&
          switcher("mt-5 w-full rounded-xl bg-[#3D3D3D] border border-white/10 px-3 py-2 text-sm font-semibold",
                  "Business switcher")}
        <nav className="mt-4 flex-1" aria-label="Main">
          {grouped.map(({ group, items }) => (
            <div key={group} className="mb-2">
              {!sidebarCollapsed && <p className="px-3 pb-1 text-[11px] font-semibold uppercase
                            tracking-widest text-[#8A8A8A]">{group}</p>}
              <div className="space-y-0.5">
                {items.map((item) => {
                  const Icon = NAV_ICONS[item.id] ?? Sparkles;
                  return <NavLink key={item.id} to={item.path} {...prefetchProps(item.path)}
                    end={item.path === "/"} title={sidebarCollapsed ? item.label : undefined}
                    aria-label={sidebarCollapsed ? item.label : undefined}
                    className={({ isActive }) =>
                      `flex items-center rounded-xl text-sm font-medium ${sidebarCollapsed ? "justify-center px-0 py-2.5" : "gap-3 px-3 py-2"} ${isActive ? "bg-[#00B14F] text-white" : "hover:bg-[#3D3D3D]"}`}>
                    <Icon size={18} aria-hidden />
                    {!sidebarCollapsed && item.label}
                    {item.id === "inbox" && <InboxUnreadBadge />}
                  </NavLink>;
                })}
              </div>
            </div>))}
        </nav>
        <div className="border-t border-white/10 pt-3 px-2">
          {!sidebarCollapsed && <>
            <div className="text-sm font-semibold">{me?.user.name}</div>
            <div className="text-xs text-[#A3A3A3] truncate">{me?.user.email}</div>
          </>}
          <button onClick={logout} title={sidebarCollapsed ? "Log out" : undefined}
            aria-label="Log out"
            className={`mt-2 flex items-center gap-2 text-sm hover:text-white ${sidebarCollapsed ? "justify-center w-full" : ""}`}>
            <LogOut size={16} aria-hidden />{!sidebarCollapsed && "Log out"}</button>
          <button onClick={() => updatePrefs({ sidebarCollapsed: !sidebarCollapsed })}
            aria-label={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            aria-expanded={!sidebarCollapsed}
            title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
            className={`mt-2 flex items-center gap-2 text-sm text-[#A3A3A3] hover:text-white ${sidebarCollapsed ? "justify-center w-full" : ""}`}>
            {sidebarCollapsed ? <PanelLeftOpen size={16} aria-hidden />
              : <><PanelLeftClose size={16} aria-hidden /> Collapse</>}
          </button>
        </div>
      </aside>
      <div className="flex-1 min-w-0 pb-20 md:pb-0">
        <header className="sticky top-0 z-10 bg-[#F7F7F7]/90 backdrop-blur border-b border-[#E5E7EB] px-4 md:px-5 py-2 flex items-center gap-2 sm:gap-3">
          {switcher("md:hidden rounded-xl border px-2 py-2 text-sm font-semibold bg-white max-w-[140px]",
                    "Business switcher mobile")}
          <button onClick={() => setPalette(true)} aria-label="Open global search"
            className="hidden sm:flex flex-1 max-w-md items-center gap-2 bg-white border border-[#E5E7EB] rounded-full px-4 py-2 text-sm text-[#777] text-left">
            <Search size={16} aria-hidden />
            <span className="flex-1">Search contacts, deals, tasks…</span>
            <kbd className="text-xs border rounded px-1.5 py-0.5">Ctrl K</kbd>
          </button>
          <button onClick={() => setPalette(true)} aria-label="Open global search"
            className="sm:hidden p-2"><Search size={20} aria-hidden /></button>
          <div className="flex-1 sm:hidden" />
          {showCopilot && <button className="btn-ghost flex items-center gap-1 text-sm"
            onClick={() => setCopilot(true)}>
            <Sparkles size={16} aria-hidden /> AI</button>}
          <button aria-label={prefs.density === "compact"
              ? "Switch to comfortable density" : "Switch to compact density"}
            aria-pressed={prefs.density === "compact"}
            title={prefs.density === "compact" ? "Density: compact" : "Density: comfortable"}
            className="btn-ghost !px-2.5"
            onClick={() => updatePrefs({ density:
              prefs.density === "compact" ? "comfortable" : "compact" })}>
            {prefs.density === "compact"
              ? <Rows3 size={16} aria-hidden /> : <Rows2 size={16} aria-hidden />}
          </button>
          <button aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
            aria-pressed={dark} className="btn-ghost !px-2.5" onClick={toggle}>
            {dark ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}</button>
          <NotificationsBell />
          {can("pipeline")
            ? <button className="btn-primary flex items-center gap-1 text-sm"
                onClick={() => nav("/pipeline?new=1")}>
                <Plus size={16} aria-hidden /> New Deal</button>
            : can("contacts") && <button
                className="btn-primary flex items-center gap-1 text-sm"
                onClick={() => nav("/contacts")}>
                <Plus size={16} aria-hidden /> New Contact</button>}
        </header>
        <main className="p-3 md:p-5 max-w-[1500px] mx-auto">
          <Suspense fallback={<RouteFallback pathname={location.pathname}
              onActive={setRouteActive} />}>
            {/* key=pathname (not search) so filter/query changes do
                not remount or re-animate the page. */}
            <div key={location.pathname} className="page-enter">
              <Outlet />
            </div>
          </Suspense>
        </main>
      </div>
      <nav className="md:hidden fixed bottom-0 inset-x-0 bg-[#2E2E2E] text-[#E8E8E8] grid grid-cols-5 py-2 z-20"
           aria-label="Mobile">
        {mobile.map((item) => {
          const Icon = NAV_ICONS[item.id] ?? Sparkles;
          return <NavLink key={item.id} to={item.path} {...prefetchProps(item.path)} end={item.path === "/"}
            className={({ isActive }) =>
              `flex flex-col items-center gap-0.5 text-[11px] py-1 ${isActive ? "text-[#00B14F]" : ""}`}>
            <Icon size={20} aria-hidden />{item.label}</NavLink>;
        })}
        <button aria-label="More navigation" aria-expanded={more}
          className="flex flex-col items-center gap-0.5 text-[11px] py-1"
          onClick={() => setMore(true)}>
          <Ellipsis size={20} aria-hidden />More</button>
      </nav>
      {more && <div className="md:hidden fixed inset-0 z-30 bg-black/40"
                    role="dialog" aria-modal="true" aria-label="More navigation"
                    onClick={() => setMore(false)}>
        <nav className="absolute bottom-0 inset-x-0 max-h-[85dvh] overflow-y-auto bg-[#2E2E2E] text-[#E8E8E8] rounded-t-3xl p-4"
             onClick={(e) => e.stopPropagation()}>
          {grouped.map(({ group, items }) => (
            <div key={group} className="mb-3">
              <p className="px-1 pb-1.5 text-[11px] font-semibold uppercase
                            tracking-widest text-[#8A8A8A]">{group}</p>
              <div className="grid grid-cols-3 gap-2">
                {items.map((item) => {
                  const Icon = NAV_ICONS[item.id] ?? Sparkles;
                  return <NavLink key={item.id} to={item.path} {...prefetchProps(item.path)}
                    end={item.path === "/"} onClick={() => setMore(false)}
                    className={({ isActive }) =>
                      `flex flex-col items-center gap-1 rounded-xl px-2 py-3 text-xs ${isActive ? "bg-[#00B14F] text-white" : "hover:bg-[#3D3D3D]"}`}>
                    <Icon size={20} aria-hidden />{item.label}</NavLink>;
                })}
              </div>
            </div>))}
          <button onClick={logout}
            className="flex w-full items-center justify-center gap-2 rounded-xl px-2 py-3 text-xs hover:bg-[#3D3D3D]">
            <LogOut size={20} aria-hidden />Log out</button>
        </nav>
      </div>}
      {notice && <div role="status"
          className="fixed bottom-20 md:bottom-4 left-4 right-4 sm:right-auto z-40 card shadow-lg px-4 py-3 text-sm max-w-sm">
          {notice}
          <button aria-label="Dismiss notice"
            className="ml-3 font-semibold text-[#007A38]"
            onClick={() => setNotice("")}>Dismiss</button>
        </div>}
      {(canInstall() || hasUpdate()) &&
        <div className="fixed bottom-20 md:bottom-4 right-4 z-40 card shadow-lg p-3 flex items-center gap-3"
             role="status">
          {hasUpdate()
            ? <><span className="text-sm">A new version is available.</span>
                <button className="btn-primary text-sm flex items-center gap-1"
                  onClick={applyUpdate}><RefreshCw size={14} aria-hidden /> Update</button></>
            : <><span className="text-sm">Install SellWithMI CRM as an app.</span>
                <button className="btn-primary text-sm flex items-center gap-1"
                  onClick={() => promptInstall()}>
                  <Download size={14} aria-hidden /> Install</button></>}
        </div>}
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
      <CopilotDrawer open={copilot} onClose={() => setCopilot(false)} />
    </div>);
}
