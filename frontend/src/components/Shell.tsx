import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { useEffect, useState } from "react";
import { LayoutDashboard, Users, KanbanSquare, Inbox, Mail, FolderKanban, Zap,
         Wallet, Package, BarChart3, Settings, Search, Plus, LogOut, Sparkles,
         CalendarDays, Moon, Sun, Download, RefreshCw, Ellipsis } from "lucide-react";
import { useAuth } from "../lib/auth";
import { api } from "../lib/api";
import { InboxUnreadBadge, NotificationsBell } from "./NotificationsBell";
import { CopilotDrawer } from "./Ai";
import CommandPalette from "./CommandPalette";
import { applyUpdate, canInstall, hasUpdate, onPwaChange, promptInstall } from "../lib/pwa";

const NAV = [
  ["/", "Dashboard", LayoutDashboard], ["/contacts", "Contacts", Users],
  ["/pipeline", "Pipeline", KanbanSquare], ["/email", "Email", Mail],
  ["/inbox", "Inbox", Inbox], ["/calendar", "Calendar", CalendarDays],
  ["/projects", "Projects", FolderKanban], ["/automations", "Automations", Zap],
  ["/finance", "Finance", Wallet], ["/products", "Products", Package],
  ["/reports", "Reports", BarChart3], ["/settings", "Settings", Settings],
] as const;
const MOBILE_NAV = [NAV[0], NAV[4], NAV[2], NAV[6]] as const;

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
  const [copilot, setCopilot] = useState(false);
  const [palette, setPalette] = useState(false);
  const [more, setMore] = useState(false);
  const [, setTick] = useState(0);
  const { dark, toggle } = useDarkMode();
  useEffect(() => onPwaChange(() => setTick((t) => t + 1)), []);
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
      <aside className="hidden md:flex w-60 shrink-0 flex-col bg-[#2E2E2E] text-[#E8E8E8] p-4 sticky top-0 h-screen overflow-y-auto">
        <div className="text-xl font-bold px-2">SellWith<span className="text-[#00B14F]">MI</span>
          <span className="block text-xs font-medium text-[#A3A3A3] tracking-widest">CRM</span></div>
        {switcher("mt-5 w-full rounded-xl bg-[#3D3D3D] border border-white/10 px-3 py-2.5 text-sm font-semibold",
                  "Business switcher")}
        <nav className="mt-5 space-y-1 flex-1" aria-label="Main">
          {NAV.map(([to, label, Icon]) => (
            <NavLink key={to} to={to} end={to === "/"}
              className={({ isActive }) =>
                `flex items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium ${isActive ? "bg-[#00B14F] text-white" : "hover:bg-[#3D3D3D]"}`}>
              <Icon size={18} aria-hidden />{label}
              {to === "/inbox" && <InboxUnreadBadge />}
            </NavLink>))}
        </nav>
        <div className="border-t border-white/10 pt-3 px-2">
          <div className="text-sm font-semibold">{me?.user.name}</div>
          <div className="text-xs text-[#A3A3A3] truncate">{me?.user.email}</div>
          <button onClick={logout}
            className="mt-2 flex items-center gap-2 text-sm hover:text-white">
            <LogOut size={16} aria-hidden /> Log out</button>
        </div>
      </aside>
      <div className="flex-1 min-w-0 pb-20 md:pb-0">
        <header className="sticky top-0 z-10 bg-[#F7F7F7]/90 backdrop-blur border-b border-[#E5E7EB] px-4 md:px-6 py-3 flex items-center gap-2 sm:gap-3">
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
          <button className="btn-ghost flex items-center gap-1 text-sm"
            onClick={() => setCopilot(true)}>
            <Sparkles size={16} aria-hidden /> AI</button>
          <button aria-label={dark ? "Switch to light mode" : "Switch to dark mode"}
            aria-pressed={dark} className="btn-ghost !px-2.5" onClick={toggle}>
            {dark ? <Sun size={16} aria-hidden /> : <Moon size={16} aria-hidden />}</button>
          <NotificationsBell />
          <button className="btn-primary flex items-center gap-1 text-sm"
            onClick={() => nav("/pipeline?new=1")}>
            <Plus size={16} aria-hidden /> New Deal</button>
        </header>
        <main className="p-4 md:p-6 max-w-[1500px] mx-auto"><Outlet /></main>
      </div>
      <nav className="md:hidden fixed bottom-0 inset-x-0 bg-[#2E2E2E] text-[#E8E8E8] grid grid-cols-5 py-2 z-20"
           aria-label="Mobile">
        {MOBILE_NAV.map(([to, label, Icon]) => (
          <NavLink key={to} to={to} end={to === "/"}
            className={({ isActive }) =>
              `flex flex-col items-center gap-0.5 text-[11px] py-1 ${isActive ? "text-[#00B14F]" : ""}`}>
            <Icon size={20} aria-hidden />{label}</NavLink>))}
        <button aria-label="More navigation" aria-expanded={more}
          className="flex flex-col items-center gap-0.5 text-[11px] py-1"
          onClick={() => setMore(true)}>
          <Ellipsis size={20} aria-hidden />More</button>
      </nav>
      {more && <div className="md:hidden fixed inset-0 z-30 bg-black/40"
                    role="dialog" aria-modal="true" aria-label="More navigation"
                    onClick={() => setMore(false)}>
        <nav className="absolute bottom-0 inset-x-0 bg-[#2E2E2E] text-[#E8E8E8] rounded-t-3xl p-4 grid grid-cols-3 gap-2"
             onClick={(e) => e.stopPropagation()}>
          {NAV.map(([to, label, Icon]) => (
            <NavLink key={to} to={to} end={to === "/"} onClick={() => setMore(false)}
              className={({ isActive }) =>
                `flex flex-col items-center gap-1 rounded-xl px-2 py-3 text-xs ${isActive ? "bg-[#00B14F] text-white" : "hover:bg-[#3D3D3D]"}`}>
              <Icon size={20} aria-hidden />{label}</NavLink>))}
          <button onClick={logout}
            className="flex flex-col items-center gap-1 rounded-xl px-2 py-3 text-xs hover:bg-[#3D3D3D]">
            <LogOut size={20} aria-hidden />Log out</button>
        </nav>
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
