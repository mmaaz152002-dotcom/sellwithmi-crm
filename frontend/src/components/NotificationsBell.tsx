import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Bell } from "lucide-react";
import { api } from "../lib/api";

const when = (iso?: string) => {
  if (!iso) return "";
  const d = new Date(iso); const today = new Date();
  return d.toDateString() === today.toDateString()
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { day: "numeric", month: "short" });
};

export function NotificationsBell() {
  const [open, setOpen] = useState(false);
  const navigate = useNavigate();
  const qc = useQueryClient();
  const counts = useQuery({
    queryKey: ["inbox-unread"],
    queryFn: () => api.get<{ unread_conversations: number; unread_notifications: number }>(
      "/api/v1/inbox/unread-count"),
    refetchInterval: 60000,
  });
  const notes = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api.get<{ id: string; type?: string; link_url?: string; title: string; body?: string; is_read: boolean;
      created_at: string }[]>("/api/v1/inbox/notifications"),
    enabled: open,
  });
  const total = counts.data?.unread_notifications ?? 0;
  return <div className="relative">
    <button aria-label={`Notifications${total ? `, ${total} unread` : ""}`}
      className="relative p-1" onClick={() => setOpen(!open)}>
      <Bell size={20} className="text-[#555]" />
      {total > 0 && <span className="absolute -top-1 -right-1 min-w-4 h-4 px-0.5 rounded-full bg-[#00B14F] text-white text-[10px] font-bold grid place-items-center">{total}</span>}
    </button>
    {open && <div className="absolute right-0 mt-2 w-80 max-w-[90vw] card shadow-lg z-30 p-3">
      <div className="flex items-center mb-2">
        <span className="font-semibold text-sm flex-1">Notifications</span>
        <button className="text-xs font-semibold text-[#007A38]"
          onClick={async () => {
            await api.post("/api/v1/inbox/notifications/read-all");
            qc.invalidateQueries({ queryKey: ["notifications"] });
            qc.invalidateQueries({ queryKey: ["inbox-unread"] });
          }}>Mark all read</button>
      </div>
      {notes.isLoading && <p className="text-sm text-[#555]">Loading…</p>}
      {notes.data?.length === 0 && <p className="text-sm text-[#555]">No notifications yet.
        New email replies will appear here.</p>}
      <div className="space-y-1 max-h-80 overflow-y-auto">
        {(notes.data ?? []).map(n =>
          <button key={n.id} className={`w-full text-left rounded-xl p-2.5 ${n.is_read ? "" : "bg-[#E3FAF5]"}`}
            onClick={async () => {
              await api.post(`/api/v1/inbox/notifications/${n.id}/read`);
              qc.invalidateQueries({ queryKey: ["notifications"] });
              qc.invalidateQueries({ queryKey: ["inbox-unread"] });
              if (n.link_url) { setOpen(false); navigate(n.link_url); }
            }}>
            {n.type && <span className="block text-[11px] font-semibold uppercase tracking-wide text-[#007A38]">{n.type.replaceAll("_", " ")}</span>}
            <span className="block text-sm font-semibold">{n.title}</span>
            {n.body && <span className="block text-xs text-[#555] truncate">{n.body}</span>}
            <span className="block text-xs text-[#777]">{when(n.created_at)}</span>
          </button>)}
      </div>
    </div>}
  </div>;
}

export function InboxUnreadBadge() {
  const counts = useQuery({
    queryKey: ["inbox-unread"],
    queryFn: () => api.get<{ unread_conversations: number }>("/api/v1/inbox/unread-count"),
    refetchInterval: 60000,
  });
  const n = counts.data?.unread_conversations ?? 0;
  if (!n) return null;
  return <span className="ml-auto min-w-5 h-5 px-1 rounded-full bg-[#00B14F] text-white text-[11px] font-bold grid place-items-center">{n}</span>;
}
