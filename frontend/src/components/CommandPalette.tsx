import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { Building2, CalendarDays, FileText, FolderKanban, Inbox, KanbanSquare,
         LayoutDashboard, Package, Plus, Search, SquareCheck, Users } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { navAccessForPath, visibleNavItems, type NavItemId }
  from "../lib/navigation";

type Item = { id: string; business_id: string; business_name?: string;
              title: string; subtitle?: string; url: string };
type SearchResult = { groups: Record<string, Item[]>; total: number };

const GROUP_META: Record<string, { label: string; Icon: any }> = {
  pages: { label: "Pages", Icon: LayoutDashboard },
  contacts: { label: "Contacts", Icon: Users },
  companies: { label: "Companies", Icon: Building2 },
  deals: { label: "Deals", Icon: KanbanSquare },
  projects: { label: "Projects", Icon: FolderKanban },
  tasks: { label: "Tasks", Icon: SquareCheck },
  conversations: { label: "Conversations", Icon: Inbox },
  products: { label: "Products", Icon: Package },
  invoices: { label: "Invoices", Icon: FileText },
};

/* Quick actions are gated by the same nav visibility as the sidebar:
 * e.g. "New deal" disappears in All Businesses (Pipeline is per
 * business) and for roles without deals.view. */
const ACTIONS: { navId: NavItemId; title: string; subtitle: string;
                  url: string }[] = [
  { navId: "pipeline", title: "New deal", subtitle: "Open pipeline",
    url: "/pipeline?new=1" },
  { navId: "contacts", title: "New contact", subtitle: "Open contacts",
    url: "/contacts" },
  { navId: "inbox", title: "Open inbox",
    subtitle: "Replies and conversations", url: "/inbox" },
  { navId: "calendar", title: "Open calendar",
    subtitle: "Tasks, meetings, renewals", url: "/calendar" },
  { navId: "projects", title: "Open projects",
    subtitle: "Boards and My Tasks", url: "/projects" },
];

function loadRecent(): Item[] {
  try { return JSON.parse(localStorage.getItem("crm-recent") || "[]"); }
  catch { return []; }
}
function saveRecent(item: Item) {
  const next = [item, ...loadRecent().filter((r) => r.url !== item.url)].slice(0, 6);
  localStorage.setItem("crm-recent", JSON.stringify(next));
}

export default function CommandPalette({ open, onClose }:
  { open: boolean; onClose: () => void }) {
  const nav = useNavigate();
  const { businessId, setBusinessId, me } = useAuth();
  const [q, setQ] = useState("");
  const [debounced, setDebounced] = useState("");
  const [cursor, setCursor] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (open) { setQ(""); setDebounced(""); setCursor(0);
      setTimeout(() => inputRef.current?.focus(), 30); }
  }, [open ]);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);

  const search = useQuery({
    queryKey: ["global-search", debounced, businessId],
    queryFn: () => api.get<SearchResult>(
      `/api/v1/search?q=${encodeURIComponent(debounced)}&business_id=${businessId}`),
    enabled: open && debounced.length >= 2,
  });

  const flat: { group: string; item: Item }[] = useMemo(() => {
    if (debounced.length < 2) {
      const memberships = me?.memberships ?? [];
      const visible = visibleNavItems(businessId, memberships);
      const visibleIds = new Set(visible.map((i) => i.id));
      /* Recents pointing at pages hidden in their stored context (or at
       * the removed /reports) are dropped, not offered. */
      const recent = loadRecent().filter((item) => {
        const path = item.url.split(/[?#]/)[0];
        if (path === "/reports") return false;
        const access = navAccessForPath(
          path, item.business_id || businessId, memberships);
        return !access || access.allowed;
      }).map((item) => ({ group: "recent", item }));
      const actions = ACTIONS.filter((a) => visibleIds.has(a.navId))
        .map((a, i) => ({
          group: "actions",
          item: { id: `action-${i}`, business_id: businessId,
                  title: a.title, subtitle: a.subtitle, url: a.url } }));
      const pages = visible.map((item) => ({
        group: "pages",
        item: { id: `page-${item.id}`, business_id: businessId,
                title: item.label, subtitle: item.group, url: item.path } }));
      const businesses = [
        ...(businessId !== "all" ? [{
          group: "businesses",
          item: { id: "all", business_id: "all",
                  title: "Switch to All Businesses",
                  subtitle: "Aggregate view", url: "switch:all" } }] : []),
        ...memberships.map((m) => ({
          group: "businesses",
          item: { id: m.business_id, business_id: m.business_id,
                  title: `Switch to ${m.business_name}`, subtitle: m.role,
                  url: `switch:${m.business_id}` } }))];
      return [...recent, ...actions, ...pages, ...businesses];
    }
    return Object.entries(search.data?.groups ?? {})
      .flatMap(([group, items]) => items.map((item) => ({ group, item })));
  }, [debounced, search.data, businessId, me]);

  useEffect(() => { setCursor(0); }, [debounced, search.data]);

  const choose = (entry?: { group: string; item: Item }) => {
    if (!entry) return;
    const { item } = entry;
    if (item.url.startsWith("switch:")) {
      setBusinessId(item.url.slice(7)); onClose(); return;
    }
    saveRecent(item);
    if (item.business_id && item.business_id !== "all") setBusinessId(item.business_id);
    onClose(); nav(item.url);
  };

  if (!open) return null;
  let lastGroup = "";
  return (
    <div className="fixed inset-0 z-50 bg-black/40 p-4 pt-[10vh]"
         role="dialog" aria-modal="true" aria-label="Global search"
         onClick={onClose}>
      <div className="card max-w-xl mx-auto shadow-xl overflow-hidden"
           onClick={(e) => e.stopPropagation()}>
        <div className="flex items-center gap-2 px-4 py-3 border-b border-[#E5E7EB]">
          <Search size={18} className="text-[#777]" aria-hidden />
          <input ref={inputRef} value={q} onChange={(e) => setQ(e.target.value)}
            placeholder="Search contacts, deals, tasks, invoices…"
            aria-label="Search"
            className="flex-1 outline-none bg-transparent text-sm"
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault();
                setCursor((c) => Math.min(c + 1, flat.length - 1)); }
              if (e.key === "ArrowUp") { e.preventDefault();
                setCursor((c) => Math.max(c - 1, 0)); }
              if (e.key === "Enter") choose(flat[cursor]);
              if (e.key === "Escape") onClose();
            }} />
          <kbd className="text-xs border rounded px-1.5 py-0.5 text-[#777]">Esc</kbd>
        </div>
        <div className="max-h-[55vh] overflow-y-auto p-2" role="listbox"
             aria-label="Search results">
          {search.isLoading && debounced.length >= 2 &&
            <div className="space-y-2 p-2" aria-label="Loading results">
              {[1, 2, 3].map((i) => <div key={i}
                className="h-10 rounded-xl bg-[#F0F2F1] animate-pulse" />)}
            </div>}
          {!search.isLoading && debounced.length >= 2 && flat.length === 0 &&
            <p className="text-sm text-[#555] p-3">
              No results for “{debounced}” in businesses you can access.</p>}
          {flat.map((entry, i) => {
            const showGroup = entry.group !== lastGroup;
            lastGroup = entry.group;
            const meta = GROUP_META[entry.group];
            const Icon = meta?.Icon ?? (entry.group === "actions" ? Plus : CalendarDays);
            return <div key={`${entry.group}-${entry.item.id}-${entry.item.url}`}>
              {showGroup && <p className="px-2 pt-2 pb-1 text-xs font-semibold uppercase tracking-wide text-[#777]">
                {meta?.label ?? entry.group}</p>}
              <button role="option" aria-selected={i === cursor}
                className={`w-full flex items-center gap-3 text-left rounded-xl px-3 py-2.5 ${i === cursor ? "bg-[#E3FAF5]" : "hover:bg-[#F7FAF8]"}`}
                onMouseEnter={() => setCursor(i)}
                onClick={() => choose(entry)}>
                <Icon size={16} className="text-[#007A38] shrink-0" aria-hidden />
                <span className="flex-1 min-w-0">
                  <span className="block text-sm font-medium truncate">{entry.item.title}</span>
                  {entry.item.subtitle && <span className="block text-xs text-[#777] truncate">
                    {entry.item.subtitle}
                    {entry.item.business_name ? ` · ${entry.item.business_name}` : ""}</span>}
                </span>
              </button>
            </div>;
          })}
        </div>
        <p className="px-4 py-2 text-xs text-[#777] border-t border-[#E5E7EB]">
          ↑↓ navigate · Enter open · results only from businesses you can access</p>
      </div>
    </div>);
}
