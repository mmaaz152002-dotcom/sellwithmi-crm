import { SkeletonBlock } from "../components/PageLoading";
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  AlertTriangle, Archive, ArrowLeft, Bell, CalendarClock, Check,
  CheckCircle2, ExternalLink, Inbox as InboxIcon, Link2, Loader2, Mail,
  ChevronDown, Plus, Reply, Search, Send, Settings2, Sparkles, SquareKanban, Star, Tag,
  Trash2, X,
} from "lucide-react";
import { api, type ApiError, type Paginated } from "../lib/api";
import Pagination, { type PageSize } from "../components/Pagination";
import { DealForm as SharedDealForm, isoOrUndefined, lineItemsPayload,
  normalizeDealOptions, type DealFormValues } from "../components/DealForm";
import { useAuth } from "../lib/auth";
import { EmailSettingsBanner } from "../components/EmailConnections";
import { useUiPrefs } from "../lib/uiPrefs";
import { AvailableIdentity, useAvailableIdentities } from "../lib/email";
import {
  EmailPreviewPanel, RenderedTemplate, SaveAsTemplateModal, TemplatePicker,
  plainToHtml,
} from "../components/EmailTemplates";

type Conversation = {
  id: string; business_id: string; business_name?: string; mailbox_id?: string;
  mailbox_name?: string; mailbox_email?: string; mailbox_color?: string;
  category?: string; category_label?: string; category_confidence?: number;
  category_reason?: string; category_source?: string;
  contact_business_id?: string; contact_name?: string; contact_email?: string;
  company_name?: string; company_role?: string; lead_score?: number;
  lifecycle_stage?: string; email_status?: string; deal_id?: string;
  deal_title?: string; deal_status?: string; deal_stage_id?: string;
  deal_stage_name?: string; pipeline_id?: string; campaign_id?: string;
  sequence_id?: string; subject: string; status: string; classification: string;
  classification_source: string; ai_classification?: string; ai_confidence?: number;
  suggested_reply?: string; assigned_user_id?: string; assigned_name?: string;
  labels: string[]; unread_count: number; needs_reply: boolean; is_starred: boolean;
  snoozed_until?: string; last_message_at: string; snippet: string; source?: string;
};
type Message = {
  id: string; direction: string; from_email: string; from_name?: string;
  to_emails: string[]; subject: string; body_text: string; body_html: string;
  snippet: string; message_id?: string; attachments: { filename: string; size: number }[];
  classification?: string; is_auto_reply: boolean; status: string;
  scheduled_at?: string; sent_at?: string; received_at?: string; created_at: string;
};
type Detail = Conversation & {
  messages: Message[];
  contact?: { id: string; name: string; email?: string; phone?: string;
    job_title?: string; city?: string; country?: string; company_name?: string;
    company_role?: string; lead_score: number; lifecycle_stage: string;
    email_status: string; tags: { id: string; name: string; color: string }[];
    lists: { id: string; name: string }[] } | null;
  deal?: { id: string; title: string; description?: string; status: string; stage_id: string;
    stage_name?: string; pipeline_id: string; mrr_minor: number;
    one_time_minor: number; currency: string; next_action?: string;
    next_action_date?: string } | null;
  finance?: { ltv_minor: number; mrr_minor: number; outstanding_minor: number;
    currency: string; next_billing_at?: string } | null;
  members: { user_id: string; name: string; role: string }[];
  exit_reasons: { id: string; name: string; category: string }[];
};
type Mailbox = { id: string; name: string; email_address: string; imap_host: string;
  imap_port: number; imap_username?: string; has_password: boolean; use_ssl: boolean;
  folder: string; sending_account_id?: string; create_contacts: boolean;
  is_active: boolean; sync_status: string; sync_message?: string;
  last_synced_at?: string; source?: string };
type Named = { id: string; name: string; email?: string; from_email?: string;
  is_active?: boolean; subject?: string; body_html?: string; body_text?: string;
  stages?: { id: string; name: string; is_won: boolean; is_lost: boolean }[] };

/* Reply/compose senders come only from identities assigned for inbox use
   to this user in the business (Settings -> Email). */
type InboxSender = { id: string; identity_id: string; name: string;
  from_email: string; is_default: boolean; mailbox_id?: string };
type OmniMailbox = { id: string; business_id: string; business_name?: string;
  name: string; email_address: string; color: string; unread_count: number;
  conversation_count: number; shared: boolean;
  assignees: { user_id: string; name: string }[] };
const CATEGORIES = [["customer_lead", "Customer / Lead"], ["support", "Support"],
  ["billing", "Billing"], ["newsletter", "Newsletter / Marketing"],
  ["notification", "Notification / Receipt"], ["spam_like", "Spam-like"]] as const;
const VIEWS = [["customers", "Customers"], ["newsletters", "Newsletters"],
  ["notifications", "Notifications"], ["all", "All mail"]] as const;
const toInboxSenders = (items: AvailableIdentity[] | undefined): InboxSender[] =>
  (items ?? []).flatMap(i => i.sending_account_id
    ? [{ id: i.sending_account_id, identity_id: i.identity_id, name: i.name,
         from_email: i.from_email, is_default: i.is_default,
         mailbox_id: i.mailbox_id ?? undefined }] : []);

/** Insert rendered template text into a composer, keeping typed text:
    at the cursor when the field was used, appended otherwise. Replacing a
    non-empty selection asks first. */
function insertRenderedIntoComposer(
  el: HTMLTextAreaElement | null, current: string, insert: string,
  setBody: (v: string) => void, cursorKnown: boolean,
) {
  const trimmed = insert.trim();
  if (!trimmed) return;
  if (!current.trim()) { setBody(trimmed); return; }
  if (el && cursorKnown) {
    const start = el.selectionStart ?? current.length;
    const end = el.selectionEnd ?? current.length;
    if (end > start && !confirm("Replace the selected text with this template?")) return;
    const before = current.slice(0, start);
    const after = current.slice(end);
    const sepBefore = before && !/\s$/.test(before) ? "\n\n" : "";
    const sepAfter = after && !/^\s/.test(after) ? "\n\n" : "";
    setBody(before + sepBefore + trimmed + sepAfter + after);
    requestAnimationFrame(() => {
      el.focus();
      const caret = (before + sepBefore + trimmed).length;
      el.setSelectionRange(caret, caret);
    });
    return;
  }
  setBody(current.replace(/\s+$/, "") + "\n\n" + trimmed);
}

const FILTERS = [["all", "All"], ["interested", "Interested"], ["question", "Questions"],
  ["not_interested", "Not interested"], ["unread", "Unread"], ["needs_reply", "Needs reply"],
  ["mine", "Mine"], ["archived", "Archived"]] as const;

const classBadge = (c: string) =>
  c === "interested" ? "bg-[#E3FAF5] text-[#007A38]"
  : c === "question" ? "bg-[#DBEAFE] text-[#1D4ED8]"
  : c === "not_interested" ? "bg-[#F0F0F0] text-[#555]"
  : c === "auto_reply" ? "bg-[#FEF3C7] text-[#92400E]"
  : "bg-[#FEF3C7] text-[#92400E]";
const Badge = ({ c }: { c: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${classBadge(c)}`}>
    {c.replaceAll("_", " ")}</span>;
const initials = (name?: string) =>
  (name || "?").split(" ").map(x => x[0]).slice(0, 2).join("").toUpperCase();
const money = (minor: number, currency = "EUR") =>
  new Intl.NumberFormat("en-IE", { style: "currency", currency }).format(minor / 100);
const when = (iso?: string) => {
  if (!iso) return "";
  const d = new Date(iso); const today = new Date();
  return d.toDateString() === today.toDateString()
    ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString([], { day: "numeric", month: "short" });
};

function Modal({ title, onClose, children, wide }: { title: string;
  onClose: () => void; children: React.ReactNode; wide?: boolean }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className={`bg-white rounded-[20px] w-full ${wide ? "max-w-3xl" : "max-w-2xl"} max-h-[90dvh] overflow-y-auto p-6`}>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}
const Field = ({ label, children }: { label: string; children: React.ReactNode }) =>
  <label className="block text-sm"><span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div></label>;

export default function InboxPage() {
  const { businessId, me } = useAuth();
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const [filter, setFilter] = useState("all");
  const [view, setView] = useState("customers");
  const [starredOnly, setStarredOnly] = useState(false);
  const [bulkIds, setBulkIds] = useState<string[]>([]);
  const { isCollapsed, toggleSection } = useUiPrefs(me?.user.id);
  const filtersCollapsed = isCollapsed("inbox-filters");
  const [mailboxId, setMailboxId] = useState("");
  const [showSegmentation, setShowSegmentation] = useState(false);
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(params.get("conversation_id"));
  const [showMailboxes, setShowMailboxes] = useState(false);
  const [showCompose, setShowCompose] = useState(Boolean(params.get("compose_cb")));
  const [notice, setNotice] = useState("");
  const [selectedMessageIds, setSelectedMessageIds] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(25);

  const isAll = !businessId || businessId === "all";
  const listPath = useMemo(() => {
    const q = new URLSearchParams();
    if (["unread", "needs_reply", "mine", "archived"].includes(filter)) q.set("filter", filter);
    if (["interested", "question", "not_interested"].includes(filter)) q.set("classification", filter);
    q.set("view", starredOnly ? "all" : view);
    if (starredOnly) q.set("starred", "true");
    if (mailboxId) q.set("mailbox_id", mailboxId);
    if (search) q.set("search", search);
    q.set("page", String(page)); q.set("page_size", String(pageSize));
    return isAll ? `/api/v1/inbox/conversations?${q}`
      : `/api/v1/businesses/${businessId}/inbox/conversations?${q}`;
  }, [businessId, isAll, filter, view, starredOnly, mailboxId, search, page, pageSize]);
  useEffect(() => { setPage(1); setBulkIds([]); }, [businessId, filter, view, starredOnly, mailboxId, search]);
  const list = useQuery({
    queryKey: ["inbox-list", listPath],
    queryFn: () => api.get<Paginated<Conversation> & {
      conversations: Conversation[]; unread_count: number;
      starred_count: number;
      mailboxes: OmniMailbox[]; category_counts: Record<string, number> }>(listPath),
  });
  const conversations = list.data?.conversations ?? [];
  const selected = conversations.find(c => c.id === selectedId) ?? conversations[0];
  const detailBusiness = selected?.business_id;
  const detail = useQuery({
    queryKey: ["inbox-detail", detailBusiness, selected?.id],
    queryFn: () => api.get<Detail>(
      `/api/v1/businesses/${detailBusiness}/inbox/conversations/${selected!.id}`),
    enabled: Boolean(selected && detailBusiness),
  });
  useEffect(() => { setSelectedMessageIds([]); }, [selected?.id]);
  useEffect(() => {
    if (selected && selected.unread_count > 0) {
      api.patch(`/api/v1/businesses/${selected.business_id}/inbox/conversations/${selected.id}`,
        { unread: false }).then(() => {
          qc.invalidateQueries({ queryKey: ["inbox-list"] });
          qc.invalidateQueries({ queryKey: ["inbox-unread"] });
        }).catch(() => {});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id]);

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ["inbox-list"] });
    qc.invalidateQueries({ queryKey: ["inbox-detail"] });
    qc.invalidateQueries({ queryKey: ["inbox-unread"] });
  };
  const toggleStar = useMutation({
    mutationFn: (c: Conversation) => api.patch(
      `/api/v1/businesses/${c.business_id}/inbox/conversations/${c.id}`,
      { is_starred: !c.is_starred }),
    onSuccess: invalidate,
    onError: e => setNotice(e instanceof Error ? e.message : "Star failed"),
  });
  const bulkStar = useMutation({
    mutationFn: (starred: boolean) => api.post<{ updated: number }>(
      "/api/v1/inbox/conversations/bulk-star", {
        starred,
        items: conversations.filter(c => bulkIds.includes(c.id))
          .map(c => ({ business_id: c.business_id, conversation_id: c.id })),
      }),
    onSuccess: r => { setBulkIds([]); invalidate();
      setNotice(`${r.updated} thread${r.updated === 1 ? "" : "s"} updated.`); },
    onError: e => setNotice(e instanceof Error ? e.message : "Bulk star failed"),
  });
  /* Keyboard: "s" stars/unstars the open thread (not while typing). */
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || e.key.toLowerCase() !== "s") return;
      const el = e.target as HTMLElement | null;
      if (el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA"
          || el.tagName === "SELECT" || el.isContentEditable)) return;
      const current = detail.data ?? selected;
      if (current) { e.preventDefault(); toggleStar.mutate(current); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [detail.data?.id, detail.data?.is_starred, selected?.id, selected?.is_starred]);

  return <div>
    <div className="flex flex-wrap items-center gap-3 mb-4">
      <div className="flex-1 min-w-[220px]">
        <h1 className="text-2xl font-semibold">Inbox
          {list.data && list.data.unread_count > 0 &&
            <span className="ml-2 align-middle px-2.5 py-1 rounded-full bg-[#00B14F] text-white text-xs font-bold">
              {list.data.unread_count} unread</span>}</h1>
        <p className="text-sm text-[#555]">Omni inbox — every mailbox assigned to you, segregated by color
          {isAll ? " across all businesses" : ""}.</p>
      </div>
      <button className="btn-ghost flex items-center gap-2 text-sm"
        onClick={() => setShowSegmentation(true)}><Sparkles size={16} /> Segmentation</button>
      {!isAll && <button className="btn-ghost flex items-center gap-2 text-sm"
        onClick={() => setShowMailboxes(true)}><Settings2 size={16} /> Mailboxes</button>}
      <button className="btn-primary flex items-center gap-2 text-sm"
        onClick={() => setShowCompose(true)}><Plus size={16} /> Compose</button>
    </div>
    {notice && <div className="card p-3 mb-3 text-sm bg-[#E3FAF5] border-[#BDEED3]">{notice}</div>}
    {list.isError && <div className="card p-6 text-sm text-[#B91C1C]">
      Could not load conversations. {(list.error as Error).message}
      <button className="btn-ghost ml-3" onClick={() => list.refetch()}>Retry</button></div>}

    <div className="grid gap-3 min-w-0 xl:grid-cols-[340px_minmax(0,1fr)_320px] lg:grid-cols-[320px_minmax(0,1fr)]">
      {/* Thread list */}
      <section className={`card p-3 h-fit min-w-0 lg:sticky lg:top-24 ${selectedId ? "hidden lg:block" : ""}`}
        aria-label="Threads">
        <div className="flex items-center gap-2 px-1 pb-2">
          <h2 className="font-semibold flex-1">Threads
            <span className="ml-2 text-xs bg-[#F0F2F1] rounded-full px-2 py-0.5">{list.data?.total ?? conversations.length}</span></h2>
        </div>
        <div className="flex flex-wrap gap-1.5 mb-2" role="tablist" aria-label="Inbox views">
          {VIEWS.map(([id, label]) =>
            <button key={id} role="tab" aria-selected={!starredOnly && view === id}
              onClick={() => { setView(id); setStarredOnly(false); setSelectedId(null); }}
              className={`px-2.5 py-1 rounded-full text-[13px] font-bold ${!starredOnly && view === id
                ? "bg-[#00B14F] text-white" : "bg-[#E3FAF5] text-[#007A38]"}`}>{label}
              {list.data?.category_counts && id !== "all" &&
                <span className="ml-1 opacity-80">{
                  id === "customers"
                    ? (list.data.category_counts.customer_lead ?? 0) +
                      (list.data.category_counts.support ?? 0) +
                      (list.data.category_counts.billing ?? 0) +
                      (list.data.category_counts.uncategorized ?? 0)
                    : id === "newsletters"
                      ? list.data.category_counts.newsletter ?? 0
                      : (list.data.category_counts.notification ?? 0) +
                        (list.data.category_counts.spam_like ?? 0)}</span>}
            </button>)}
          <button role="tab" aria-selected={starredOnly}
            onClick={() => { setStarredOnly(!starredOnly); setSelectedId(null); }}
            className={`px-2.5 py-1 rounded-full text-[13px] font-bold flex items-center gap-1 ${starredOnly
              ? "bg-[#F59E0B] text-white" : "bg-[#FEF3C7] text-[#92400E]"}`}>
            <Star size={13} aria-hidden className={starredOnly ? "fill-white" : "fill-[#F59E0B] text-[#F59E0B]"} />
            Starred
            <span className="opacity-80">{list.data?.starred_count ?? 0}</span>
          </button>
          <button type="button" aria-expanded={!filtersCollapsed}
            aria-label={filtersCollapsed ? "Expand inbox filters" : "Collapse inbox filters"}
            title="Mailbox + status filters"
            className="ml-auto px-2 py-1 rounded-full text-[13px] font-semibold bg-white border border-[#E5E7EB] flex items-center gap-1"
            onClick={() => toggleSection("inbox-filters")}>
            Filters
            <ChevronDown size={14} aria-hidden
              className={`transition-transform ${filtersCollapsed ? "-rotate-90" : ""}`} />
          </button>
        </div>
        {!filtersCollapsed && <>
        {(list.data?.mailboxes?.length ?? 0) > 0 &&
          <div className="flex flex-wrap gap-1.5 mb-3" aria-label="Mailboxes">
            <button onClick={() => { setMailboxId(""); setSelectedId(null); }}
              className={`px-3 py-1.5 rounded-full text-[13px] font-semibold ${!mailboxId
                ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
              All mailboxes</button>
            {list.data!.mailboxes.map(m =>
              <button key={m.id} title={`${m.business_name ?? ""} · ${m.assignees.map(a => a.name).join(", ")}`}
                onClick={() => { setMailboxId(m.id); setSelectedId(null); }}
                className={`px-3 py-1.5 rounded-full text-[13px] font-semibold flex items-center gap-1.5 ${mailboxId === m.id
                  ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
                <span className="w-2.5 h-2.5 rounded-full shrink-0"
                  style={{ background: m.color }} />
                {m.email_address}
                {isAll && m.business_name && <span className="opacity-70">· {m.business_name}</span>}
                {m.unread_count > 0 &&
                  <span className="px-1.5 rounded-full bg-[#00B14F] text-white text-[11px] font-bold">
                    {m.unread_count}</span>}
              </button>)}
          </div>}
        <div className="flex flex-wrap gap-1.5 mb-3">
          {FILTERS.map(([id, label]) =>
            <button key={id} onClick={() => { setFilter(id); setSelectedId(null); }}
              className={`px-3 py-1.5 rounded-full text-[13px] font-semibold ${filter === id
                ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}
        </div>
        </>}
        <div className="relative mb-2">
          <Search size={15} className="absolute left-3 top-2.5 text-[#777]" />
          <input className="input !pl-9" placeholder="Search threads…" value={search}
            onChange={e => setSearch(e.target.value)} aria-label="Search threads" />
        </div>
        {list.isLoading && <div className="space-y-2">{[1, 2, 3].map(i =>
          <div key={i} className="h-20 rounded-2xl bg-[#F0F2F1] animate-pulse" />)}</div>}
        {!list.isLoading && conversations.length === 0 &&
          <div className="text-center py-10 px-4">
            <InboxIcon className="mx-auto text-[#00B14F]" size={32} />
            <p className="font-semibold mt-2">No conversations</p>
            <p className="text-sm text-[#555] mt-1">Replies to campaigns and sequences
              will appear here. Connect a mailbox or wait for the first reply.</p></div>}
        {conversations.length > 0 && <div className="flex items-center gap-2 mb-1.5 px-1 text-[13px]">
          <label className="flex items-center gap-1.5 cursor-pointer font-semibold">
            <input type="checkbox" className="accent-[#00B14F]"
              aria-label="Select all threads on this page"
              checked={bulkIds.length === conversations.length}
              onChange={e => setBulkIds(e.target.checked
                ? conversations.map(c => c.id) : [])} />
            {bulkIds.length ? `${bulkIds.length} selected` : "Select"}
          </label>
          {bulkIds.length > 0 && <>
            <button className="btn-ghost !px-2.5" disabled={bulkStar.isPending}
              onClick={() => bulkStar.mutate(true)}>
              <Star size={13} aria-hidden /> Star</button>
            <button className="btn-ghost !px-2.5" disabled={bulkStar.isPending}
              onClick={() => bulkStar.mutate(false)}>Unstar</button>
            <button className="font-semibold text-[#007A38]"
              onClick={() => setBulkIds([])}>Clear</button>
          </>}
        </div>}
        <div className="space-y-1 max-h-[70dvh] overflow-y-auto">
          {conversations.map(c =>
            <div key={c.id} className={`relative rounded-2xl border ${selected?.id === c.id
                ? "bg-[#E3FAF5] border-[#BDEED3]" : "border-transparent hover:bg-[#F7FAF8]"}`}>
            <button onClick={() => setSelectedId(c.id)}
              className="w-full text-left rounded-2xl p-2.5 pr-9">
              <div className="flex items-start gap-2.5">
                <span className="w-9 h-9 shrink-0 rounded-full bg-[#2E2E2E] text-white grid place-items-center text-[13px] font-bold">
                  {initials(c.contact_name)}</span>
                <span className="flex-1 min-w-0">
                  <span className="flex items-center gap-1.5">
                    <span className={`truncate ${c.unread_count ? "font-bold" : "font-semibold"}`}>
                      {c.contact_name || c.contact_email || "Unknown"}</span>
                    {c.unread_count > 0 && <span className="w-2 h-2 rounded-full bg-[#00B14F] shrink-0" />}
                    <span className="ml-auto text-xs text-[#777] shrink-0">{when(c.last_message_at)}</span>
                  </span>
                  <span className="block text-[13px] text-[#555] truncate">
                    {c.company_name || c.business_name || ""}{c.source === "sample_seed" ? " · sample" : ""}</span>
                  <span className="block text-[13px] text-[#555] truncate mt-0.5">{c.snippet}</span>
                  <span className="flex gap-1.5 mt-1.5 flex-wrap">
                    {c.mailbox_email &&
                      <span className="px-2 py-1 rounded-full text-[11px] font-bold text-white flex items-center gap-1"
                        style={{ background: c.mailbox_color ?? "#2E2E2E" }}>
                        {c.mailbox_email}</span>}
                    {c.category_label &&
                      <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1] text-[#444]">
                        {c.category_label}</span>}
                    <Badge c={c.classification} />
                    {c.assigned_name &&
                      <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#DBEAFE] text-[#1D4ED8]">
                        {c.assigned_name}</span>}
                    {c.needs_reply && <span className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#FEF3C7] text-[#92400E]">Needs reply</span>}
                  </span>
                </span>
              </div>
            </button>
            <input type="checkbox" className="absolute left-2 bottom-2 accent-[#00B14F]"
              aria-label={`Select thread ${c.subject}`}
              checked={bulkIds.includes(c.id)}
              onChange={e => setBulkIds(e.target.checked
                ? [...bulkIds, c.id] : bulkIds.filter(id => id !== c.id))} />
            <button type="button"
              aria-label={c.is_starred ? `Unstar ${c.subject}` : `Star ${c.subject}`}
              aria-pressed={c.is_starred}
              title={c.is_starred ? "Starred (important) — click to unstar"
                : "Star as important"}
              className="absolute right-1.5 top-1.5 p-1.5 rounded-full hover:bg-[#FEF3C7]"
              onClick={() => toggleStar.mutate(c)}>
              <Star size={16} aria-hidden
                className={c.is_starred ? "fill-[#F59E0B] text-[#F59E0B]" : "text-[#B9B9B9]"} />
            </button>
            </div>)}
        </div>
        {list.data && <Pagination page={page} pageSize={pageSize}
          total={list.data.total} label="threads" fetching={list.isFetching}
          onPage={p => { setPage(p); setSelectedId(null); }}
          onPageSize={size => { setPageSize(size); setPage(1); }} />}
      </section>

      {/* Thread view */}
      <section className={`${selectedId ? "" : "hidden lg:block"}`} aria-label="Conversation">
        {!selected && !list.isLoading &&
          <div className="card p-10 text-center text-sm text-[#555]">Select a thread to read it.</div>}
        {selected && detail.isLoading &&
          <div className="card p-6 space-y-3">{[1, 2].map(i =>
            <div key={i} className="h-32 rounded-2xl bg-[#F0F2F1] animate-pulse" />)}</div>}
        {selected && detail.isError &&
          <div className="card p-6 text-sm text-[#B91C1C]">Could not load this thread.
            <button className="btn-ghost ml-3" onClick={() => detail.refetch()}>Retry</button></div>}
        {selected && detail.data &&
          <Thread detail={detail.data} onBack={() => setSelectedId(null)}
            invalidate={invalidate} setNotice={setNotice}
            selectedMessageIds={selectedMessageIds}
            setSelectedMessageIds={setSelectedMessageIds} />}
      </section>

      {/* Right panel */}
      {selected && detail.data &&
        <aside className="hidden xl:block space-y-4 h-fit sticky top-24" aria-label="Actions">
          <ActionPanel detail={detail.data} invalidate={invalidate} setNotice={setNotice}
            selectedMessageIds={selectedMessageIds}
            setSelectedMessageIds={setSelectedMessageIds} />
        </aside>}
    </div>
    {selected && detail.data &&
      <div className="xl:hidden mt-4">
        <ActionPanel detail={detail.data} invalidate={invalidate} setNotice={setNotice}
          selectedMessageIds={selectedMessageIds}
          setSelectedMessageIds={setSelectedMessageIds} />
      </div>}

    {showMailboxes && !isAll &&
      <Mailboxes businessId={businessId} onClose={() => setShowMailboxes(false)}
        isAdmin={Boolean(me?.memberships.some(m =>
          m.business_id === businessId &&
          (m.role === "owner" || m.role === "admin")))}
        setNotice={setNotice} invalidate={invalidate} />}
    {showSegmentation &&
      <SegmentationSettings memberships={me?.memberships ?? []}
        defaultBusiness={isAll ? (me?.memberships[0]?.business_id ?? "") : businessId}
        onClose={() => setShowSegmentation(false)} invalidate={invalidate}
        setNotice={setNotice} />}
    {showCompose &&
      <Compose defaultBusiness={isAll ? (me?.memberships[0]?.business_id ?? "") : businessId}
        memberships={me?.memberships ?? []}
        presetContact={params.get("compose_cb") ?? undefined}
        onClose={() => setShowCompose(false)} invalidate={invalidate}
        setNotice={setNotice} />}
  </div>;
}

function Thread({ detail, onBack, invalidate, setNotice,
  selectedMessageIds, setSelectedMessageIds }: {
  detail: Detail; onBack: () => void; invalidate: () => void;
  setNotice: (s: string) => void; selectedMessageIds: string[];
  setSelectedMessageIds: (ids: string[]) => void }) {
  const toggleMessage = (id: string) => setSelectedMessageIds(
    selectedMessageIds.includes(id)
      ? selectedMessageIds.filter(x => x !== id)
      : [...selectedMessageIds, id]);
  const qc = useQueryClient();
  const [body, setBody] = useState("");
  const [mode, setMode] = useState<"reply" | "forward">("reply");
  const [forwardTo, setForwardTo] = useState("");
  const [schedule, setSchedule] = useState("");
  const [accountId, setAccountId] = useState("");
  const [showPreview, setShowPreview] = useState(false);
  const [showSaveTemplate, setShowSaveTemplate] = useState(false);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const cursorKnown = useRef(false);
  const available = useAvailableIdentities(detail.business_id, "inbox");
  const senderOptions = toInboxSenders(available.data?.items);
  const sendersKey = senderOptions.map(a => a.id).join(",");
  useEffect(() => { // reply from the mailbox the mail arrived on
    if (senderOptions.length && !senderOptions.some(a => a.id === accountId))
      setAccountId((senderOptions.find(a => a.mailbox_id &&
          a.mailbox_id === detail.mailbox_id) ??
        senderOptions.find(a => a.is_default) ?? senderOptions[0]).id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sendersKey]);
  const identityId = senderOptions.find(a => a.id === accountId)?.identity_id ?? null;
  const patch = useMutation({
    mutationFn: (data: Record<string, unknown>) => api.patch(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}`, data),
    onSuccess: invalidate,
    onError: e => setNotice(e instanceof Error ? e.message : "Update failed"),
  });
  const send = useMutation({
    mutationFn: () => api.post<Message>(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}/reply`, {
        body_text: body, mode,
        to_email: mode === "forward" ? forwardTo : undefined,
        sending_account_id: accountId || undefined,
        scheduled_at: schedule ? new Date(schedule).toISOString() : undefined,
      }),
    onSuccess: msg => {
      setBody(""); setSchedule("");
      setNotice(msg.status === "scheduled" ? "Reply scheduled." : "Reply sent.");
      invalidate();
    },
    onError: e => setNotice(e instanceof Error ? e.message : "Send failed"),
  });
  const addNote = useMutation({
    mutationFn: (text: string) => api.post(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}/notes`,
      { body: text }),
    onSuccess: () => { setBody(""); invalidate(); },
    onError: e => setNotice(e instanceof Error ? e.message : "Note failed"),
  });
  const [noteMode, setNoteMode] = useState(false);
  useEffect(() => {
    const handler = (e: Event) => {
      const text = (e as CustomEvent<string>).detail;
      if (text) { setBody(text); setNoteMode(false); setMode("reply"); }
    };
    window.addEventListener("ai-insert-reply", handler);
    return () => window.removeEventListener("ai-insert-reply", handler);
  }, []);

  return <div className="card p-5">
    <div className="flex items-start gap-2 flex-wrap">
      <button className="lg:hidden btn-ghost !px-3" onClick={onBack} aria-label="Back to threads">
        <ArrowLeft size={16} /></button>
      <div className="flex-1 min-w-[200px]">
        <div className="text-[13px] text-[#777]">Inbox / {detail.company_name || detail.business_name}</div>
        <h2 className="text-xl font-semibold leading-snug">{detail.subject}</h2>
        <div className="flex gap-1.5 mt-2 flex-wrap">
          {detail.mailbox_email &&
            <span className="px-2.5 py-1 rounded-full text-xs font-bold text-white"
              style={{ background: detail.mailbox_color ?? "#2E2E2E" }}>
              {detail.mailbox_email}{detail.business_name ? ` · ${detail.business_name}` : ""}</span>}
          {detail.category_label &&
            <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1] text-[#444]"
              title={detail.category_reason ?? ""}>
              {detail.category_label}
              {detail.category_confidence != null ? ` · ${detail.category_confidence}%` : ""}
              {detail.category_source ? ` · ${detail.category_source}` : ""}</span>}
          {detail.assigned_name &&
            <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#DBEAFE] text-[#1D4ED8]">
              Assigned: {detail.assigned_name}</span>}
          <Badge c={detail.classification} />
          {detail.sequence_id && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1]">via sequence</span>}
          {detail.campaign_id && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1]">via campaign</span>}
          {detail.labels.map(l => <span key={l} className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#DBEAFE] text-[#1D4ED8]">{l}</span>)}
          {selectedMessageIds.length > 0 && <span
            className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">
            {selectedMessageIds.length} selected for AI summary
            <button className="ml-1.5 underline" onClick={() => setSelectedMessageIds([])}>
              Clear</button></span>}
        </div>
      </div>
      <div className="flex gap-1">
        <button aria-label={detail.is_starred ? "Unstar thread" : "Star thread"}
          aria-pressed={detail.is_starred}
          title={detail.is_starred ? "Starred (important) — S to unstar"
            : "Star as important — S"}
          className="p-1.5 rounded-full hover:bg-[#FEF3C7]"
          onClick={() => patch.mutate({ is_starred: !detail.is_starred })}>
          <Star size={18} className={detail.is_starred ? "fill-[#F59E0B] text-[#F59E0B]" : "text-[#555]"} /></button>
        <button aria-label="Snooze one day" className="p-2 rounded-full hover:bg-[#F0F2F1]"
          onClick={() => patch.mutate({ status: "snoozed",
            snoozed_until: new Date(Date.now() + 86400000).toISOString() })}>
          <CalendarClock size={18} className="text-[#555]" /></button>
        <button aria-label={detail.status === "archived" ? "Unarchive" : "Archive"}
          className="p-2 rounded-full hover:bg-[#F0F2F1]"
          onClick={() => patch.mutate({ status: detail.status === "archived" ? "open" : "archived" })}>
          <Archive size={18} className="text-[#555]" /></button>
      </div>
    </div>

    <div className="mt-5 space-y-4">
      {detail.messages.map(msg =>
        <article key={msg.id} className={`rounded-2xl border p-4 ${selectedMessageIds.includes(msg.id)
          ? "border-[#00B14F] ring-1 ring-[#00B14F] " : ""}${msg.direction === "internal"
          ? "bg-[#FEF3C7]/60 border-[#FDE68A]"
          : msg.direction === "outbound" ? "bg-[#F7FAF8] border-[#E5E7EB] ml-6"
          : "bg-white border-[#E5E7EB] mr-2"}`}>
          <div className="flex items-center gap-2.5 flex-wrap">
            <span className="w-9 h-9 rounded-full bg-[#2E2E2E] text-white grid place-items-center text-xs font-bold">
              {initials(msg.from_name || msg.from_email)}</span>
            <div className="flex-1 min-w-[160px]">
              <div className="font-semibold text-sm">{msg.from_name || msg.from_email}
                <span className="font-normal text-[#777]"> {msg.from_email}</span></div>
              <div className="text-xs text-[#777]">
                {msg.direction === "internal" ? "Internal note"
                  : msg.direction === "outbound" ? `To ${msg.to_emails.join(", ")}` : "Inbound"}
                {" · "}{when(msg.received_at || msg.sent_at || msg.created_at)}
                {msg.status === "scheduled" && ` · scheduled ${when(msg.scheduled_at)}`}
                {msg.is_auto_reply && " · auto-reply"}</div>
            </div>
            {msg.direction !== "internal" && <label
              className="flex items-center gap-1.5 text-xs font-semibold text-[#555] cursor-pointer"
              title="Include this message in the AI summary for Add to pipeline">
              <input type="checkbox" className="w-4 h-4 accent-[#00B14F]"
                checked={selectedMessageIds.includes(msg.id)}
                onChange={() => toggleMessage(msg.id)}
                aria-label={`Select message from ${msg.from_name || msg.from_email} for AI summary`} />
              Select</label>}
            {msg.classification && <Badge c={msg.classification} />}
          </div>
          {msg.body_html
            ? <iframe title="Email body" sandbox="" srcDoc={msg.body_html}
                className="w-full h-44 mt-3 bg-white rounded-xl border border-[#E5E7EB]" />
            : <p className="whitespace-pre-wrap text-sm mt-3 leading-relaxed">{msg.body_text}</p>}
          {msg.attachments.length > 0 &&
            <div className="mt-2 text-xs text-[#555]">Attachments (metadata only):{" "}
              {msg.attachments.map(a => `${a.filename} (${Math.round(a.size / 1024)} KB)`).join(", ")}</div>}
        </article>)}
    </div>

    <div className="mt-5 border-t border-[#E5E7EB] pt-4">
      <div className="flex flex-wrap gap-1.5 mb-3">
        {(["reply", "forward"] as const).map(m =>
          <button key={m} onClick={() => { setMode(m); setNoteMode(false); }}
            className={`px-3 py-1.5 rounded-full text-[13px] font-semibold capitalize ${mode === m && !noteMode
              ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{m}</button>)}
        <button onClick={() => setNoteMode(true)}
          className={`px-3 py-1.5 rounded-full text-[13px] font-semibold ${noteMode
            ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>Internal note</button>
        {!noteMode && <>
          <TemplatePicker businessId={detail.business_id} conversationId={detail.id}
            contactBusinessId={detail.contact_business_id ?? detail.contact?.id ?? null}
            identityId={identityId} sendingAccountId={accountId || null}
            purpose="reply"
            onInsert={(rendered: RenderedTemplate) =>
              insertRenderedIntoComposer(bodyRef.current, body,
                rendered.text || rendered.html.replace(/<[^>]+>/g, " "),
                setBody, cursorKnown.current)} />
          <button type="button" className="btn-ghost text-sm !h-9"
            disabled={!body.trim()} onClick={() => setShowSaveTemplate(true)}>
            Save as template</button>
          <button type="button" className="btn-ghost text-sm !h-9" aria-expanded={showPreview}
            onClick={() => setShowPreview(!showPreview)}>
            {showPreview ? "Hide preview" : "Recipient preview"}</button>
          <select className="input !w-auto !h-9 text-sm" value={accountId} aria-label="Sending identity"
            onChange={e => setAccountId(e.target.value)}>
            {!accountId && <option value="">
              {senderOptions.length ? "Select identity…" : "No inbox identity assigned"}</option>}
            {senderOptions.map(a =>
              <option key={a.id} value={a.id}>
                {a.name} ({a.from_email}){a.is_default ? " — default" : ""}</option>)}
          </select>
        </>}
      </div>
      {!noteMode && !available.isLoading && senderOptions.length === 0 &&
        <p className="text-sm text-[#92400E] bg-[#FEF3C7] rounded-xl px-3 py-2 mb-2">
          No inbox identity is assigned to you for this business. An
          Owner/Admin can assign one in Settings → Email.</p>}
      {mode === "forward" && !noteMode &&
        <input className="input mb-2" type="email" placeholder="Forward to email"
          value={forwardTo} onChange={e => setForwardTo(e.target.value)} />}
      <textarea ref={bodyRef} className="input !h-32 py-2" value={body}
        onFocus={() => { cursorKnown.current = true; }}
        onSelect={() => { cursorKnown.current = true; }}
        onChange={e => setBody(e.target.value)}
        placeholder={noteMode ? "Internal note (not sent)…"
          : detail.suggested_reply ? "Write your reply… (AI suggestion is in the actions panel)"
          : "Write your reply…"} aria-label="Reply body" />
      <div className="flex flex-wrap items-center gap-2 mt-3">
        {!noteMode && <label className="text-sm text-[#555] flex items-center gap-2">
          Schedule <input type="datetime-local" className="input !w-auto !h-9"
            value={schedule} onChange={e => setSchedule(e.target.value)} /></label>}
        <span className="flex-1" />
        {noteMode
          ? <button className="btn-primary text-sm" disabled={!body.trim() || addNote.isPending}
              onClick={() => addNote.mutate(body)}>Add note</button>
          : <button className="btn-primary flex items-center gap-2 text-sm"
              disabled={!body.trim() || send.isPending || (mode === "forward" && !forwardTo)}
              onClick={() => send.mutate()}>
              {mode === "forward" ? <Send size={15} /> : <Reply size={15} />}
              {schedule ? "Schedule send" : mode === "forward" ? "Forward" : "Send reply"}</button>}
      </div>
      {send.isError && <p className="text-sm text-[#B91C1C] mt-2">{(send.error as Error).message}</p>}
      {!noteMode && showPreview && <div className="mt-3">
        <EmailPreviewPanel businessId={detail.business_id}
          subject={mode === "forward" ? `Fwd: ${detail.subject}`
            : detail.subject.toLowerCase().startsWith("re:")
              ? detail.subject : `Re: ${detail.subject}`}
          bodyHtml={plainToHtml(body)} bodyText={body} purpose="reply"
          conversationId={detail.id}
          contactBusinessId={detail.contact_business_id ?? detail.contact?.id ?? null}
          identityId={identityId} sendingAccountId={accountId || null}
          note="Exactly as the recipient sees it, with your signature and the business footer. Updates as you type or change identity/template." />
      </div>}
      {showSaveTemplate && <SaveAsTemplateModal businessId={detail.business_id}
        initialSubject={detail.subject.toLowerCase().startsWith("re:")
          ? detail.subject : `Re: ${detail.subject}`}
        initialBodyText={body} onClose={() => setShowSaveTemplate(false)}
        onSaved={setNotice} />}
    </div>
  </div>;
}

function ActionPanel({ detail, invalidate, setNotice,
  selectedMessageIds, setSelectedMessageIds }: {
  detail: Detail; invalidate: () => void; setNotice: (s: string) => void;
  selectedMessageIds: string[];
  setSelectedMessageIds: (ids: string[]) => void }) {
  const [stageId, setStageId] = useState("");
  const [nextAction, setNextAction] = useState("Follow up on email reply");
  const [due, setDue] = useState("");
  const [tagId, setTagId] = useState("");
  const [listId, setListId] = useState("");
  const [sequenceId, setSequenceId] = useState("");
  const [exitReasonId, setExitReasonId] = useState("");
  const [tone, setTone] = useState("friendly");
  const aiClassify = useMutation({
    mutationFn: () => api.post<any>(
      `/api/v1/businesses/${detail.business_id}/ai/conversations/${detail.id}/classify`),
    onSuccess: () => { setNotice("AI classification updated."); invalidate(); },
    onError: e => setNotice(e instanceof Error ? e.message : "AI classify failed"),
  });
  const aiReply = useMutation({
    mutationFn: () => api.post<any>(
      `/api/v1/businesses/${detail.business_id}/ai/conversations/${detail.id}/suggested-reply`,
      { tone }),
    onSuccess: r => {
      window.dispatchEvent(new CustomEvent("ai-insert-reply",
        { detail: r.body_text }));
      setNotice("AI draft inserted into composer — edit before sending.");
      invalidate();
    },
    onError: e => setNotice(e instanceof Error ? e.message : "AI reply failed"),
  });
  const pipelines = useQuery({
    queryKey: ["pipelines", detail.business_id],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${detail.business_id}/pipelines`),
  });
  const tags = useQuery({
    queryKey: ["tags", detail.business_id],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${detail.business_id}/tags`),
  });
  const lists = useQuery({
    queryKey: ["lists", detail.business_id],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${detail.business_id}/lists`),
  });
  const sequences = useQuery({
    queryKey: ["sequences", detail.business_id],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${detail.business_id}/email/sequences`),
  });
  const pipeline = pipelines.data?.find(p => p.id === detail.pipeline_id)
    ?? pipelines.data?.[0];
  const act = useMutation({
    mutationFn: (data: Record<string, unknown>) => api.post(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}/actions`, data),
    onSuccess: (_r, vars) => {
      setNotice(`Done: ${String(vars.action).replaceAll("_", " ")}.`);
      invalidate();
    },
    onError: e => setNotice(e instanceof Error ? e.message : "Action failed"),
  });
  const patch = useMutation({
    mutationFn: (data: Record<string, unknown>) => api.patch(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}`, data),
    onSuccess: invalidate,
    onError: e => setNotice(e instanceof Error ? e.message : "Update failed"),
  });

  return <div className="space-y-4">
    <AddToPipeline detail={detail} invalidate={invalidate}
      selectedMessageIds={selectedMessageIds}
      setSelectedMessageIds={setSelectedMessageIds} />
    <section className="card p-4" aria-label="AI actions">
      <div className="flex items-center gap-2">
        <span className="w-8 h-8 rounded-xl bg-[#E3FAF5] grid place-items-center">
          <Sparkles size={17} className="text-[#007A38]" /></span>
        <h3 className="font-semibold flex-1">AI Actions</h3>
        <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">
          OpenRouter</span>
      </div>
      <p className="text-[13px] text-[#555] mt-2">Classification</p>
      <div className="flex items-baseline gap-2">
        <span className="text-xl font-semibold capitalize">
          {(detail.ai_classification || detail.classification).replaceAll("_", " ")}</span>
        {detail.ai_confidence != null &&
          <span className="text-[#007A38] font-bold">{detail.ai_confidence}%</span>}
      </div>
      <p className="text-xs text-[#777]">
        {detail.ai_classification ? "AI classification"
          : `Heuristic classification (${detail.classification_source}) — run AI classify when configured.`}</p>
      {detail.suggested_reply
        ? <div className="mt-3 rounded-2xl bg-[#E3FAF5] p-3 text-sm whitespace-pre-wrap">
            <div className="font-semibold mb-1">AI suggested reply</div>{detail.suggested_reply}
            <button className="btn-ghost text-sm mt-2 block" onClick={() =>
              window.dispatchEvent(new CustomEvent("ai-insert-reply",
                { detail: detail.suggested_reply }))}>Insert into composer</button></div>
        : <p className="text-xs text-[#777] mt-2">No AI suggested reply yet.</p>}
      <div className="flex flex-wrap gap-2 mt-3">
        <button className="btn-ghost text-sm" disabled={aiClassify.isPending}
          onClick={() => aiClassify.mutate()}>
          {aiClassify.isPending ? "Classifying…" : "AI classify"}</button>
        <select className="input !w-auto !h-9 text-sm" value={tone} aria-label="Reply tone"
          onChange={e => setTone(e.target.value)}>
          {["friendly", "professional", "short", "warm", "direct"].map(t =>
            <option key={t} value={t}>{t}</option>)}
        </select>
        <button className="btn-primary text-sm" disabled={aiReply.isPending}
          onClick={() => aiReply.mutate()}>
          {aiReply.isPending ? "Drafting…" : detail.suggested_reply ? "Regenerate reply" : "AI suggested reply"}</button>
      </div>
      <p className="text-xs text-[#777] mt-2">AI only drafts — you edit and send.</p>
      <label className="block text-sm mt-3"><span className="font-semibold text-[#555]">Set classification</span>
        <select className="input mt-1" value={detail.classification}
          onChange={e => patch.mutate({ classification: e.target.value })}>
          {["interested", "question", "not_interested", "auto_reply", "other", "needs_review"]
            .map(c => <option key={c} value={c}>{c.replaceAll("_", " ")}</option>)}
        </select></label>
      <label className="block text-sm mt-3"><span className="font-semibold text-[#555]">
        Inbox category {detail.category_reason ? `— ${detail.category_reason}` : ""}</span>
        <select className="input mt-1" value={detail.category ?? ""}
          onChange={e => { patch.mutate({ category: e.target.value });
            setNotice("Category corrected — future mail from this sender follows it."); }}>
          <option value="" disabled>Not segmented yet</option>
          {CATEGORIES.map(([id, label]) =>
            <option key={id} value={id}>{label}</option>)}
        </select></label>
      <label className="block text-sm mt-3"><span className="font-semibold text-[#555]">Assign to</span>
        <select className="input mt-1" value={detail.assigned_user_id ?? ""}
          onChange={e => patch.mutate({ assigned_user_id: e.target.value || null })}>
          <option value="">Unassigned</option>
          {detail.members.map(m => <option key={m.user_id} value={m.user_id}>{m.name} ({m.role})</option>)}
        </select></label>
    </section>

    <section className="card p-4" aria-label="Contact and deal">
      <h3 className="font-semibold">Contact & deal</h3>
      {detail.contact ? <div className="text-sm mt-2 space-y-1">
        <div className="font-semibold">{detail.contact.name}</div>
        <div className="text-[#555]">{detail.contact.email}</div>
        <div className="text-[#555]">{[detail.contact.company_name, detail.contact.company_role]
          .filter(Boolean).join(" · ")}</div>
        <div className="text-[#555]">Lead score {detail.contact.lead_score} ·{" "}
          {detail.contact.lifecycle_stage} · email {detail.contact.email_status}</div>
        <div className="flex flex-wrap gap-1 pt-1">
          {detail.contact.tags.map(t =>
            <span key={t.id} className="px-2 py-0.5 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">{t.name}</span>)}
        </div>
      </div> : <p className="text-sm text-[#555] mt-2">No matched contact
        {detail.contact_email ? ` (${detail.contact_email})` : ""}.</p>}
      {detail.deal ? <div className="text-sm mt-3 border-t border-[#E5E7EB] pt-3 space-y-1">
        <div className="font-semibold">{detail.deal.title}</div>
        {detail.deal.description?.trim() && <p title={detail.deal.description}
          className="text-[#555] line-clamp-2">{detail.deal.description}</p>}
        <div className="text-[#555]">Stage: {detail.deal.stage_name} · {detail.deal.status}</div>
        <div className="text-[#555]">{money(detail.deal.mrr_minor, detail.deal.currency)}/mo MRR ·{" "}
          {money(detail.deal.one_time_minor, detail.deal.currency)} one-time</div>
        {detail.deal.next_action &&
          <div className="text-[#555]">Next: {detail.deal.next_action}</div>}
      </div> : <p className="text-sm text-[#555] mt-3">No linked deal.</p>}
      {detail.finance && <div className="text-sm mt-3 border-t border-[#E5E7EB] pt-3 space-y-1">
        <div className="font-semibold">Finance</div>
        <div className="text-[#555]">LTV {money(detail.finance.ltv_minor, detail.finance.currency)} ·{" "}
          MRR {money(detail.finance.mrr_minor, detail.finance.currency)} ·{" "}
          Outstanding {money(detail.finance.outstanding_minor, detail.finance.currency)}</div>
      </div>}
    </section>

    <section className="card p-4 space-y-3" aria-label="One-click actions">
      <h3 className="font-semibold">One-click actions</h3>
      {detail.deal ? <>
        <div className="flex gap-2">
          <select className="input flex-1" value={stageId} aria-label="Move deal to stage"
            onChange={e => setStageId(e.target.value)}>
            <option value="">Move deal to stage…</option>
            {(pipeline?.stages ?? []).map(s =>
              <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <button className="btn-ghost text-sm" disabled={!stageId || act.isPending}
            onClick={() => act.mutate({ action: "move_deal", stage_id: stageId,
              exit_reason_id: exitReasonId || undefined })}>Move</button>
        </div>
        <div className="flex gap-2">
          <button className="btn-ghost text-sm flex-1" disabled={act.isPending}
            onClick={() => act.mutate({ action: "mark_won" })}>
            <Check size={15} className="inline mr-1" />Mark won</button>
          <button className="btn-ghost text-sm flex-1 !text-[#B91C1C]" disabled={act.isPending}
            onClick={() => act.mutate({ action: "mark_lost",
              exit_reason_id: exitReasonId || undefined,
              exit_category: exitReasonId ? undefined : "not_interested" })}>
            Mark lost</button>
        </div>
        <select className="input" value={exitReasonId} aria-label="Exit reason"
          onChange={e => setExitReasonId(e.target.value)}>
          <option value="">Exit reason (for lost)…</option>
          {detail.exit_reasons.map(r =>
            <option key={r.id} value={r.id}>{r.name}</option>)}
        </select>
      </> : <p className="text-sm text-[#555]">No linked deal yet — use
          <b> Add to pipeline</b> above to create one from this thread.</p>}
      <div className="space-y-2">
        <input className="input" value={nextAction} aria-label="Next action title"
          onChange={e => setNextAction(e.target.value)} />
        <div className="flex gap-2">
          <input type="datetime-local" className="input flex-1" value={due}
            aria-label="Next action due" onChange={e => setDue(e.target.value)} />
          <button className="btn-ghost text-sm" disabled={!nextAction.trim() || act.isPending}
            onClick={() => act.mutate({ action: "create_next_action", title: nextAction,
              due_at: due ? new Date(due).toISOString() : undefined })}>
            Add next action</button>
        </div>
      </div>
      <div className="flex gap-2">
        <select className="input flex-1" value={tagId} aria-label="Add tag"
          onChange={e => setTagId(e.target.value)}>
          <option value="">Add tag…</option>
          {(tags.data ?? []).map(t => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
        <button className="btn-ghost text-sm" disabled={!tagId || act.isPending}
          onClick={() => act.mutate({ action: "add_tag", tag_id: tagId })}>
          <Tag size={15} /></button>
      </div>
      <div className="flex gap-2">
        <select className="input flex-1" value={listId} aria-label="Add to list"
          onChange={e => setListId(e.target.value)}>
          <option value="">Add to list…</option>
          {(lists.data ?? []).map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
        </select>
        <button className="btn-ghost text-sm" disabled={!listId || act.isPending}
          onClick={() => act.mutate({ action: "add_list", list_id: listId })}>Add</button>
      </div>
      <div className="flex gap-2">
        <select className="input flex-1" value={sequenceId} aria-label="Start sequence"
          onChange={e => setSequenceId(e.target.value)}>
          <option value="">Start sequence…</option>
          {(sequences.data ?? []).map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
        </select>
        <button className="btn-ghost text-sm" disabled={!sequenceId || act.isPending}
          onClick={() => act.mutate({ action: "start_sequence", sequence_id: sequenceId })}>
          Start</button>
      </div>
      <div className="flex gap-2">
        <button className="btn-ghost text-sm flex-1" disabled={act.isPending}
          onClick={() => act.mutate({ action: "stop_sequence" })}>Stop sequence</button>
        <button className="btn-ghost text-sm flex-1 !text-[#B91C1C]" disabled={act.isPending}
          onClick={() => act.mutate({ action: "unsubscribe" })}>
          <Trash2 size={15} className="inline mr-1" />Unsubscribe</button>
      </div>
      <button className="btn-ghost text-sm w-full" disabled={act.isPending}
        onClick={() => act.mutate({ action: "suppress" })}>Suppress contact</button>
    </section>
  </div>;
}

/* ---------- Add to pipeline (shared DealForm + AI summary) ---------- */
type ExistingDealRef = { id: string; title: string; stage_name?: string };
type DuplicateInfo = { message: string; existing: ExistingDealRef[] };

const asRec = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === "object" && !Array.isArray(v)
    ? v as Record<string, unknown> : null;

/** 409 duplicate contract: detail {message, existing_deals:[...]}. */
function parseDuplicate(error: unknown): DuplicateInfo | null {
  const err = error as Partial<ApiError>;
  if (!err || err.status !== 409) return null;
  const root = asRec(err.data);
  const detail = asRec(root?.detail) ?? root ?? {};
  const rawList = detail.existing_deals ?? detail.duplicates
    ?? root?.existing_deals;
  const existing = (Array.isArray(rawList) ? rawList : []).flatMap(v => {
    const r = asRec(v);
    if (!r || typeof r.id !== "string") return [];
    return [{ id: r.id,
      title: typeof r.title === "string" ? r.title : "Existing deal",
      stage_name: typeof r.stage_name === "string"
        ? r.stage_name : undefined }];
  });
  return { existing,
    message: typeof detail.message === "string" ? detail.message
      : error instanceof Error ? error.message
      : "A similar deal already exists for this contact." };
}

function createdDealId(data: unknown): string | null {
  const root = asRec(data);
  if (!root) return null;
  if (typeof root.id === "string") return root.id;
  if (typeof root.deal_id === "string") return root.deal_id;
  const deal = asRec(root.deal);
  return deal && typeof deal.id === "string" ? deal.id : null;
}

const cleanSubject = (subject: string) =>
  subject.replace(/^(\s*(re|fwd?|aw|wg)\s*:\s*)+/i, "").trim();

function AddToPipeline({ detail, invalidate, selectedMessageIds,
  setSelectedMessageIds }: { detail: Detail; invalidate: () => void;
  selectedMessageIds: string[];
  setSelectedMessageIds: (ids: string[]) => void }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { setBusinessId } = useAuth();
  const [open, setOpen] = useState(false);
  const [openCount, setOpenCount] = useState(0);
  const [duplicate, setDuplicate] = useState<DuplicateInfo | null>(null);
  const [dupError, setDupError] = useState("");
  const [lastValues, setLastValues] = useState<DealFormValues | null>(null);
  const [creatingAnyway, setCreatingAnyway] = useState(false);
  const [toast, setToast] = useState<{ dealId: string | null; title: string;
    pipelineId: string } | null>(null);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 10000);
    return () => clearTimeout(t);
  }, [toast]);

  const options = useQuery({
    queryKey: ["deal-options", detail.business_id, detail.id],
    enabled: open,
    queryFn: async () => normalizeDealOptions(await api.get<unknown>(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}/deal-options`)),
  });

  const openDeal = (dealId: string, pipelineId?: string) => {
    setBusinessId(detail.business_id);
    navigate(`/pipeline?deal_id=${dealId}` +
      (pipelineId ? `&pipeline_id=${pipelineId}` : ""));
  };

  const create = async (values: DealFormValues, force: boolean) => {
    const data = await api.post<unknown>(
      `/api/v1/businesses/${detail.business_id}/inbox/conversations/${detail.id}/create-deal`,
      { title: values.title, description: values.description.trim(),
        contact_business_id: values.contact_business_id || undefined,
        company_id: values.company_id || undefined,
        pipeline_id: values.pipeline_id, stage_id: values.stage_id,
        owner_user_id: values.owner_user_id || undefined,
        probability: values.probability ?? undefined,
        expected_close_at: isoOrUndefined(values.expected_close_date),
        next_action: values.next_action || undefined,
        next_action_date: isoOrUndefined(values.next_action_date),
        source: values.source || "inbox",
        line_items: lineItemsPayload(values.line_items),
        force });
    setOpen(false); setDuplicate(null); setDupError("");
    setToast({ dealId: createdDealId(data), title: values.title,
      pipelineId: values.pipeline_id });
    invalidate();
    qc.invalidateQueries({ queryKey: ["board"] });
    qc.invalidateQueries({ queryKey: ["deals"] });
    qc.invalidateQueries({ queryKey: ["deal-options"] });
  };

  const subjectTitle = cleanSubject(detail.subject);
  const fallbackTitle = subjectTitle && subjectTitle.toLowerCase() !== "(no subject)"
    ? subjectTitle
    : `${detail.contact?.name || detail.contact_name || detail.company_name
        || detail.contact_email || "New lead"} — new deal`;
  const linked = detail.deal;

  return <>
    <section className="card p-4" aria-label="Pipeline">
      <div className="flex items-center gap-2">
        <span className="w-8 h-8 rounded-xl bg-[#E3FAF5] grid place-items-center">
          <SquareKanban size={17} className="text-[#007A38]" /></span>
        <h3 className="font-semibold flex-1">Pipeline</h3>
        {linked && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">
          In pipeline</span>}
      </div>
      {linked ? <div className="mt-3">
        <div className="rounded-2xl bg-[#E3FAF5] p-3 text-sm">
          <div className="font-semibold flex items-center gap-1.5">
            <Link2 size={15} className="text-[#007A38] shrink-0" />
            <span className="truncate">{linked.title}</span></div>
          <div className="text-[#555] mt-0.5">
            {linked.stage_name ? `${linked.stage_name} · ` : ""}{linked.status}
            {" · "}{money(linked.mrr_minor, linked.currency)}/mo MRR</div>
          {linked.description?.trim() && <p title={linked.description}
            className="text-[#555] mt-1 line-clamp-2">{linked.description}</p>}
        </div>
        <button className="btn-primary text-sm w-full mt-3 flex items-center justify-center gap-2"
          onClick={() => openDeal(linked.id, linked.pipeline_id)}>
          Open deal <ExternalLink size={15} /></button>
        <button className="btn-ghost text-sm w-full mt-2"
          onClick={() => { setOpenCount(c => c + 1); setOpen(true); }}>
          Add another deal to pipeline</button>
      </div> : <div className="mt-3">
        <p className="text-sm text-[#555]">Turn this conversation into a
          deal — pipeline, stage, owner and products are prefilled and
          editable, with an optional AI summary as the description.</p>
        <button className="btn-primary text-sm w-full mt-3 flex items-center justify-center gap-2 !py-3"
          onClick={() => { setOpenCount(c => c + 1); setOpen(true); }}>
          <SquareKanban size={16} /> Add to pipeline</button>
      </div>}
    </section>

    {open && <Modal title="Add to pipeline" wide
      onClose={() => { setOpen(false); setDuplicate(null); }}>
      {options.isLoading && <div className="space-y-3"
        aria-label="Loading deal options">
        {[1, 2, 3, 4].map(i => <div key={i}
          className="h-12 rounded-xl bg-[#F0F2F1] animate-pulse" />)}
        <p className="text-sm text-[#777]">Loading pipelines, products and
          owners…</p></div>}
      {options.isError && <div className="text-sm">
        <div className="card p-4 text-[#B91C1C] bg-[#FEF2F2] mb-3" role="alert">
          Could not load deal options for this conversation.{" "}
          {options.error instanceof Error ? options.error.message : ""}</div>
        <div className="flex justify-end gap-2">
          <button className="btn-ghost text-sm" onClick={() => setOpen(false)}>
            Cancel</button>
          <button className="btn-primary text-sm"
            onClick={() => options.refetch()}>Retry</button>
        </div></div>}
      {options.data && <>
        {(options.data.linkedDeal || options.data.existingDeals.length > 0)
          && !linked && <div className="card p-3.5 mb-4 text-sm bg-[#FEF3C7] border-[#FDE68A]">
          <span className="font-semibold flex items-center gap-1.5">
            <AlertTriangle size={15} className="text-[#92400E]" />
            This contact may already have a deal</span>
          <ul className="mt-1.5 space-y-1">
            {[options.data.linkedDeal, ...options.data.existingDeals]
              .filter((d): d is ExistingDealRef => Boolean(d))
              .map(d => <li key={d.id} className="flex items-center gap-2">
                <span className="flex-1 truncate">{d.title}
                  {d.stage_name ? ` · ${d.stage_name}` : ""}</span>
                <button className="btn-ghost text-xs !px-3 !py-1"
                  onClick={() => openDeal(d.id)}>Open existing</button>
              </li>)}
          </ul>
          <p className="text-[#555] mt-1">You can still create a new deal
            below.</p></div>}
        <SharedDealForm key={`${detail.id}-${openCount}`}
          businessId={detail.business_id} options={options.data}
          defaultSource="inbox" submitLabel="Add to pipeline"
          initial={{ title: options.data.defaults.title || fallbackTitle,
            contact_business_id: detail.contact_business_id
              ?? detail.contact?.id ?? options.data.contact?.id,
            source: "inbox" }}
          onCancel={() => setOpen(false)}
          onSubmit={async values => {
            setLastValues(values);
            await create(values, false);
          }}
          onSubmitError={error => {
            const dup = parseDuplicate(error);
            if (dup) { setDuplicate(dup); setDupError(""); return true; }
            return false;
          }}
          descriptionExtra={({ description, setDescription }) =>
            <AiSummaryPanel businessId={detail.business_id}
              conversationId={detail.id} messages={detail.messages}
              selectedMessageIds={selectedMessageIds}
              setSelectedMessageIds={setSelectedMessageIds}
              description={description} setDescription={setDescription} />}
        />
      </>}
    </Modal>}

    {duplicate && <div className="fixed inset-0 z-40 bg-black/50 grid place-items-center p-4"
      role="alertdialog" aria-modal="true" aria-label="Possible duplicate deal">
      <div className="bg-white rounded-[20px] w-full max-w-lg max-h-[90dvh] overflow-y-auto p-6">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <AlertTriangle size={20} className="text-[#D97706]" />
          Possible duplicate deal</h2>
        <p className="text-sm text-[#555] mt-2">{duplicate.message}</p>
        {duplicate.existing.length > 0 && <ul className="mt-3 space-y-2">
          {duplicate.existing.map(d => <li key={d.id}
            className="border border-[#E5E7EB] rounded-2xl p-3 flex items-center gap-2 text-sm">
            <span className="flex-1 min-w-0">
              <span className="font-semibold block truncate">{d.title}</span>
              {d.stage_name && <span className="text-[#777]">{d.stage_name}</span>}
            </span>
            <button className="btn-ghost text-sm shrink-0"
              onClick={() => openDeal(d.id)}>Open existing</button>
          </li>)}
        </ul>}
        {dupError && <p className="text-sm text-[#B91C1C] mt-3" role="alert">
          {dupError}</p>}
        <p className="text-sm text-[#555] mt-3">Your form entries are kept
          either way.</p>
        <div className="flex flex-wrap justify-end gap-2 mt-4">
          <button className="btn-ghost text-sm" disabled={creatingAnyway}
            onClick={() => setDuplicate(null)}>Back to form</button>
          <button className="btn-primary text-sm"
            disabled={creatingAnyway || !lastValues}
            onClick={async () => {
              if (!lastValues) return;
              setCreatingAnyway(true); setDupError("");
              try { await create(lastValues, true); }
              catch (e) {
                const dup = parseDuplicate(e);
                if (dup) setDuplicate(dup);
                setDupError(e instanceof Error ? e.message
                  : "Could not create the deal");
              } finally { setCreatingAnyway(false); }
            }}>
            {creatingAnyway ? "Creating…" : "Create anyway"}</button>
        </div>
      </div>
    </div>}

    {toast && <div role="status"
      className="fixed bottom-4 right-4 z-50 w-[min(360px,calc(100vw-2rem))] card p-4 shadow-[0_12px_32px_rgba(15,23,42,.12)]">
      <div className="flex items-start gap-2.5">
        <CheckCircle2 size={20} className="text-[#00B14F] shrink-0 mt-0.5" />
        <div className="flex-1 min-w-0">
          <div className="font-semibold text-sm">Deal added to pipeline</div>
          <div className="text-sm text-[#555] truncate">{toast.title}</div>
          {toast.dealId && <button className="btn-primary text-sm mt-2.5"
            onClick={() => { const id = toast.dealId; setToast(null);
              if (id) openDeal(id, toast.pipelineId); }}>
            Open deal</button>}
        </div>
        <button aria-label="Dismiss" className="p-1 hover:bg-[#F0F2F1] rounded-full"
          onClick={() => setToast(null)}><X size={16} /></button>
      </div>
    </div>}
  </>;
}

/** Structured AI summary (object) -> readable editable description text. */
function formatSummary(value: unknown): string {
  if (typeof value === "string") return value.trim();
  const root = asRec(value);
  if (!root) return "";
  if (typeof root.text === "string") return root.text.trim();
  const lines: string[] = [];
  for (const [key, v] of Object.entries(root)) {
    const label = key.replaceAll("_", " ")
      .replace(/^\w/, c => c.toUpperCase());
    if (typeof v === "string" && v.trim())
      lines.push(key === "summary" || key === "overview"
        ? v.trim() : `${label}: ${v.trim()}`);
    else if (Array.isArray(v) && v.length) {
      lines.push(`${label}:`);
      for (const item of v)
        lines.push(`- ${typeof item === "string" ? item
          : JSON.stringify(item)}`);
    } else if (typeof v === "number" || typeof v === "boolean")
      lines.push(`${label}: ${String(v)}`);
  }
  return lines.join("\n").trim();
}

function AiSummaryPanel({ businessId, conversationId, messages,
  selectedMessageIds, setSelectedMessageIds, description,
  setDescription }: { businessId: string; conversationId: string;
  messages: Message[]; selectedMessageIds: string[];
  setSelectedMessageIds: (ids: string[]) => void; description: string;
  setDescription: (v: string) => void }) {
  const selectable = messages.filter(m => m.direction !== "internal");
  const [mode, setMode] = useState<"full" | "selected">(
    selectedMessageIds.length ? "selected" : "full");
  const [state, setState] = useState<"idle" | "loading" | "done"
    | "not_configured" | "error">("idle");
  const [error, setError] = useState("");
  const [excerpt, setExcerpt] = useState("");
  const [info, setInfo] = useState("");
  const [pending, setPending] = useState<string | null>(null);

  const applyText = (text: string) => {
    if (!text.trim()) return;
    if (description.trim() && description.trim() !== text.trim())
      setPending(text);
    else setDescription(text);
  };

  const generate = async () => {
    setState("loading"); setError(""); setPending(null);
    try {
      const data = asRec(await api.post<unknown>(
        `/api/v1/businesses/${businessId}/inbox/conversations/${conversationId}/ai-summary`,
        { mode, message_ids: mode === "selected" ? selectedMessageIds : [] }))
        ?? {};
      const text = formatSummary(data.summary);
      const fallback = typeof data.fallback_excerpt === "string"
        ? data.fallback_excerpt
        : typeof data.excerpt === "string" ? data.excerpt : "";
      setExcerpt(fallback);
      const count = typeof data.message_count === "number"
        ? data.message_count : null;
      setInfo([count != null ? `${count} message${count === 1 ? "" : "s"} summarized` : "",
        data.truncated === true ? "thread was truncated for AI" : ""]
        .filter(Boolean).join(" · "));
      if (data.configured === false || !text) {
        setState("not_configured");
        return;
      }
      applyText(text);
      setState("done");
    } catch (e) {
      setState("error");
      setError(e instanceof Error ? e.message : "AI summary failed");
    }
  };

  const toggle = (id: string) => setSelectedMessageIds(
    selectedMessageIds.includes(id)
      ? selectedMessageIds.filter(x => x !== id)
      : [...selectedMessageIds, id]);

  return <div className="mt-2 rounded-2xl border border-[#BDEED3] bg-[#F7FAF8] p-3.5">
    <div className="flex flex-wrap items-center gap-2">
      <Sparkles size={16} className="text-[#007A38]" />
      <span className="font-semibold text-sm flex-1">AI summary</span>
      <div className="flex bg-white border border-[#E5E7EB] rounded-full p-1"
        role="group" aria-label="Summary scope">
        {([["full", "Full thread"], ["selected",
          `Select messages${selectedMessageIds.length
            ? ` (${selectedMessageIds.length})` : ""}`]] as const)
          .map(([id, label]) => <button key={id} type="button"
            aria-pressed={mode === id} onClick={() => setMode(id)}
            className={`px-3 py-1 rounded-full text-[13px] font-semibold ${mode === id
              ? "bg-[#00B14F] text-white" : "text-[#555]"}`}>{label}</button>)}
      </div>
      <button type="button" className="btn-primary text-sm !py-1.5"
        disabled={state === "loading"
          || (mode === "selected" && !selectedMessageIds.length)}
        onClick={generate}>
        {state === "loading"
          ? <span className="flex items-center gap-1.5">
              <Loader2 size={14} className="animate-spin" /> Summarizing…</span>
          : "Generate summary"}</button>
    </div>
    <p className="text-xs text-[#777] mt-1.5">
      Fills the description above — you can edit it before creating the deal.
      {mode === "selected" && " Tick messages here or in the thread."}</p>

    {mode === "selected" && <div className="mt-2.5">
      <div className="flex items-center gap-2 text-sm mb-1.5">
        <span className="font-semibold">{selectedMessageIds.length} of{" "}
          {selectable.length} selected</span>
        <span className="flex-1" />
        <button type="button" className="btn-ghost text-xs !px-3 !py-1"
          onClick={() => setSelectedMessageIds(selectable.map(m => m.id))}>
          Select all</button>
        <button type="button" className="btn-ghost text-xs !px-3 !py-1"
          onClick={() => setSelectedMessageIds([])}>Select none</button>
      </div>
      <div className="max-h-48 overflow-y-auto space-y-1.5 pr-1">
        {selectable.map(m => <label key={m.id}
          className={`flex items-start gap-2.5 rounded-xl border p-2.5 cursor-pointer text-sm ${selectedMessageIds.includes(m.id)
            ? "border-[#00B14F] bg-[#E3FAF5]" : "border-[#E5E7EB] bg-white"}`}>
          <input type="checkbox" className="w-4 h-4 mt-0.5 accent-[#00B14F]"
            checked={selectedMessageIds.includes(m.id)}
            onChange={() => toggle(m.id)}
            aria-label={`Include message from ${m.from_name || m.from_email}`} />
          <span className="flex-1 min-w-0">
            <span className="font-semibold block truncate">
              {m.from_name || m.from_email}
              <span className="font-normal text-[#777]"> · {m.direction}
                {" · "}{when(m.received_at || m.sent_at || m.created_at)}</span>
            </span>
            <span className="block text-[#555] line-clamp-2">
              {m.snippet || m.body_text.slice(0, 160)}</span>
          </span>
        </label>)}
        {!selectable.length && <p className="text-sm text-[#777]">
          No messages in this thread yet.</p>}
      </div>
    </div>}

    {state === "loading" && <p className="text-sm text-[#555] mt-2.5">
      Reading the {mode === "full" ? "full thread" : "selected messages"}…
      your form entries are untouched.</p>}
    {state === "error" && <div role="alert"
      className="text-sm text-[#B91C1C] bg-[#FEF2F2] rounded-xl px-3 py-2 mt-2.5">
      AI summary failed: {error}. Your form entries are kept — try again or
      write the description yourself.</div>}
    {state === "not_configured" && <div
      className="text-sm bg-[#FEF3C7] rounded-xl px-3 py-2.5 mt-2.5">
      <span className="font-semibold text-[#92400E]">
        AI is not configured</span>
      <span className="text-[#555]"> — no summary was generated. An
        Owner/Admin can enable it in Settings → AI (OpenRouter key in the
        backend .env).{excerpt
          ? " You can insert a plain excerpt of the thread instead." : ""}</span>
      {excerpt && <button type="button" className="btn-ghost text-sm mt-2 block"
        onClick={() => applyText(excerpt)}>Insert excerpt</button>}
    </div>}
    {state === "done" && !pending && <p className="text-sm text-[#007A38] mt-2.5">
      Summary added to the description{info ? ` (${info})` : ""} — edit it
      freely before creating the deal.</p>}
    {pending && <div className="text-sm bg-white border border-[#E5E7EB] rounded-xl px-3 py-2.5 mt-2.5">
      <span className="font-semibold">Description already has text.</span>
      <span className="text-[#555]"> Replace it with the generated text, or
        append below it?</span>
      <div className="flex flex-wrap gap-2 mt-2">
        <button type="button" className="btn-primary text-sm !py-1.5"
          onClick={() => { setDescription(pending); setPending(null); }}>
          Replace</button>
        <button type="button" className="btn-ghost text-sm !py-1.5"
          onClick={() => {
            setDescription(description.replace(/\s+$/, "") + "\n\n" + pending);
            setPending(null); }}>Append</button>
        <button type="button" className="btn-ghost text-sm !py-1.5"
          onClick={() => setPending(null)}>Keep mine</button>
      </div>
    </div>}
  </div>;
}

function Mailboxes({ businessId, isAdmin, onClose, setNotice, invalidate }: {
  businessId: string; isAdmin: boolean; onClose: () => void;
  setNotice: (s: string) => void; invalidate: () => void }) {
  const qc = useQueryClient();
  const boxes = useQuery({
    queryKey: ["mailboxes", businessId],
    queryFn: () => api.get<Mailbox[]>(
      `/api/v1/businesses/${businessId}/inbox/mailboxes`),
    enabled: isAdmin, retry: false,
  });
  const available = useAvailableIdentities(businessId, "inbox", !isAdmin);
  const refresh = () => qc.invalidateQueries({ queryKey: ["mailboxes", businessId] });
  const sync = useMutation({
    mutationFn: (id: string) => api.post<{ processed: number; duplicates: number }>(
      `/api/v1/businesses/${businessId}/inbox/mailboxes/${id}/sync`),
    onSuccess: r => {
      setNotice(`Sync complete: ${r.processed} new, ${r.duplicates} duplicates.`);
      refresh(); invalidate();
    },
    onError: e => { setNotice(e instanceof Error ? e.message : "Sync failed"); refresh(); },
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/businesses/${businessId}/inbox/mailboxes/${id}`),
    onSuccess: refresh,
  });
  const assigned = available.data?.items ?? [];
  return <Modal title="Mailboxes (IMAP)" onClose={onClose}>
    <div className="space-y-3">
      <EmailSettingsBanner text={isAdmin
        ? "Personal inboxes are set up in Settings → Email: add the " +
          "mailbox there and assign it to one or more people per business (shared omni inbox). " +
          "Existing mailboxes below can still be synced."
        : "Inboxes are set up by an Owner/Admin in Settings → Email. " +
          "You only see the inbox assigned to you — never any passwords."} />
      {isAdmin ? <>
        {boxes.isLoading && <div className="space-y-2" role="status" aria-busy="true" aria-label="Loading mailboxes"><SkeletonBlock className="h-10 w-full" /><SkeletonBlock className="h-10 w-full" /></div>}
        {boxes.isError && <p className="text-sm text-[#B91C1C]">
          Could not load mailboxes. {(boxes.error as Error).message}</p>}
        {(boxes.data ?? []).map(m =>
          <div key={m.id} className="border border-[#E5E7EB] rounded-2xl p-3 flex flex-wrap items-center gap-2">
            <Mail size={18} className="text-[#007A38]" />
            <div className="flex-1 min-w-[180px]">
              <div className="font-semibold text-sm">{m.name}</div>
              <div className="text-xs text-[#555]">{m.email_address} · {m.imap_host}:{m.imap_port}/{m.folder}
                {" · "}{m.sync_status}{m.last_synced_at ? ` · synced ${when(m.last_synced_at)}` : ""}
                {m.source === "sample_seed" ? " · sample" : ""}</div>
              {m.sync_message && <div className="text-xs text-[#B91C1C]">{m.sync_message}</div>}
            </div>
            <button className="btn-ghost text-sm" disabled={!m.is_active || sync.isPending}
              onClick={() => sync.mutate(m.id)}>Sync now</button>
            <button className="btn-ghost text-sm !text-[#B91C1C]" aria-label={`Delete ${m.name}`}
              onClick={() => { if (confirm(`Delete mailbox "${m.name}"?`))
                remove.mutate(m.id); }}><Trash2 size={15} /></button>
          </div>)}
        {boxes.data?.length === 0 &&
          <p className="text-sm text-[#555]">No mailbox yet. Add a connection
            with IMAP fields and an inbox identity in Settings → Email /
            SMTP; replies will sync into threads and stop sequences
            automatically.</p>}
      </> : <>
        <h3 className="font-semibold text-sm">Inbox identities assigned to you</h3>
        {available.isLoading &&
          <div className="h-14 rounded-xl bg-[#F0F2F1] animate-pulse" />}
        {!available.isLoading && assigned.length === 0 &&
          <p className="text-sm text-[#555]">None yet for this business. Ask
            an Owner/Admin to assign an inbox identity to you.</p>}
        <ul className="space-y-2">{assigned.map(i =>
          <li key={i.identity_id} className="border border-[#E5E7EB] rounded-2xl p-3 text-sm">
            <span className="font-medium">{i.name}</span>
            <span className="block text-[#555] break-all">
              {i.from_name ? `${i.from_name} <${i.from_email}>` : i.from_email}</span>
            {i.is_default &&
              <span className="inline-block mt-1 px-2.5 py-1 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">Default</span>}
          </li>)}</ul>
      </>}
      <div className="flex justify-end">
        <button type="button" className="btn-ghost" onClick={onClose}>Close</button>
      </div>
    </div>
  </Modal>;
}


function SegmentationSettings({ memberships, defaultBusiness, onClose,
  invalidate, setNotice }: {
  memberships: { business_id: string; business_name: string }[];
  defaultBusiness: string; onClose: () => void; invalidate: () => void;
  setNotice: (s: string) => void }) {
  const [businessId, setBusinessId] = useState(defaultBusiness);
  const [progress, setProgress] = useState("");
  const [running, setRunning] = useState(false);
  const settings = useQuery({
    queryKey: ["inbox-settings", businessId],
    queryFn: () => api.get<{ notify_categories: string[];
      auto_archive_newsletters_days: number | null; ai_segmentation: boolean;
      auto_star_categories: string[]; auto_star_senders: string[] }>(
      `/api/v1/businesses/${businessId}/inbox/settings`),
    enabled: Boolean(businessId),
  });
  const save = useMutation({
    mutationFn: (data: Record<string, unknown>) => api.patch(
      `/api/v1/businesses/${businessId}/inbox/settings`, data),
    onSuccess: () => { settings.refetch(); setNotice("Segmentation settings saved."); },
    onError: e => setNotice(e instanceof Error ? e.message : "Save failed"),
  });
  const backfill = async (useAi: boolean) => {
    setRunning(true); setProgress("Starting…");
    try {
      let total = 0;
      for (let i = 0; i < 100; i++) {
        const r = await api.post<{ processed: number; remaining: number;
          ai_used: number }>(
          `/api/v1/businesses/${businessId}/inbox/segment-backfill`,
          { limit: 100, use_ai: useAi, confirm_cost: useAi,
            only_uncategorized: true });
        total += r.processed;
        setProgress(`Classified ${total} threads · ${r.remaining} remaining` +
          (r.ai_used ? ` · AI used on ${r.ai_used} in last batch` : " · rules only"));
        if (!r.processed || r.remaining <= 0) break;
      }
      invalidate();
      setNotice("Backfill done. Customers view is now clean.");
    } catch (e) {
      setProgress(e instanceof Error ? e.message : "Backfill failed");
    } finally { setRunning(false); }
  };
  const notify = settings.data?.notify_categories ?? ["customer_lead", "support"];
  const autoStar = settings.data?.auto_star_categories ?? [];
  const [sendersText, setSendersText] = useState<string | null>(null);
  return <Modal title="Inbox segmentation" onClose={onClose}>
    <div className="space-y-4 text-sm">
      <Field label="Business">
        <select className="input" value={businessId}
          onChange={e => setBusinessId(e.target.value)}>
          {memberships.map(m =>
            <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}
        </select></Field>
      {settings.isLoading && <p className="text-[#555]">Loading settings…</p>}
      {settings.data && <>
        <div>
          <div className="font-semibold text-[#555] mb-1.5">Notify me for</div>
          <div className="flex flex-wrap gap-2">
            {CATEGORIES.map(([id, label]) =>
              <label key={id} className="flex items-center gap-1.5 px-3 py-1.5 rounded-full border border-[#E5E7EB] cursor-pointer">
                <input type="checkbox" className="accent-[#00B14F]"
                  checked={notify.includes(id)}
                  onChange={e => save.mutate({ notify_categories: e.target.checked
                    ? [...notify, id] : notify.filter(c => c !== id) })} />
                {label}</label>)}
          </div>
          <p className="text-xs text-[#777] mt-1">
            Newsletters and notifications stay silent unless ticked.</p>
        </div>
        <Field label="Auto-archive newsletters">
          <select className="input"
            value={settings.data.auto_archive_newsletters_days ?? ""}
            onChange={e => save.mutate(e.target.value === ""
              ? { clear_auto_archive: true }
              : { auto_archive_newsletters_days: Number(e.target.value) })}>
            <option value="">Never</option>
            <option value="0">Immediately</option>
            <option value="7">After 7 days</option>
            <option value="30">After 30 days</option>
            <option value="90">After 90 days</option>
          </select></Field>
        <div>
          <div className="font-semibold text-[#555] mb-1.5">
            Auto-star important mail</div>
          <div className="flex flex-wrap gap-2">
            {CATEGORIES.map(([id, label]) =>
              <label key={id} className="flex items-center gap-1.5 px-2.5 py-1 rounded-full border border-[#E5E7EB] cursor-pointer">
                <input type="checkbox" className="accent-[#F59E0B]"
                  checked={autoStar.includes(id)}
                  onChange={e => save.mutate({ auto_star_categories: e.target.checked
                    ? [...autoStar, id] : autoStar.filter(c => c !== id) })} />
                <Star size={12} aria-hidden className="fill-[#F59E0B] text-[#F59E0B]" />
                {label}</label>)}
          </div>
          <p className="text-xs text-[#777] mt-1">
            Matching mail is starred for everyone with mailbox access,
            including existing threads. Your own stars stay personal.</p>
          <div className="flex gap-2 mt-2">
            <input className="input flex-1" aria-label="Auto-star senders"
              placeholder="Auto-star senders, comma separated (vip@example.com)"
              value={sendersText ?? (settings.data.auto_star_senders ?? []).join(", ")}
              onChange={e => setSendersText(e.target.value)} />
            <button className="btn-ghost" disabled={save.isPending}
              onClick={() => save.mutate({ auto_star_senders:
                (sendersText ?? "").split(",").map(s => s.trim()).filter(Boolean) })}>
              Save senders</button>
          </div>
        </div>
        <label className="flex items-center gap-2 cursor-pointer">
          <input type="checkbox" className="accent-[#00B14F]"
            checked={settings.data.ai_segmentation}
            onChange={e => save.mutate({ ai_segmentation: e.target.checked })} />
          Use AI (classify model) only when rules are uncertain</label>
        <div className="border-t border-[#E5E7EB] pt-3">
          <div className="font-semibold text-[#555]">Classify existing inbox</div>
          <p className="text-xs text-[#777] mt-1">
            Rules first (free). AI runs only on uncertain threads and only
            if you pick the AI option.</p>
          <div className="flex flex-wrap gap-2 mt-2">
            <button className="btn-ghost text-sm" disabled={running}
              onClick={() => backfill(false)}>Backfill (rules only)</button>
            <button className="btn-primary text-sm" disabled={running}
              onClick={() => backfill(true)}>Backfill with AI</button>
          </div>
          {progress && <p className="mt-2 text-[#444]" role="status">{progress}</p>}
        </div>
      </>}
    </div>
  </Modal>;
}

function Compose({ defaultBusiness, memberships, presetContact, onClose, invalidate, setNotice }: {
  defaultBusiness: string;
  memberships: { business_id: string; business_name: string }[];
  presetContact?: string; onClose: () => void; invalidate: () => void;
  setNotice: (s: string) => void }) {
  const [businessId, setBusinessId] = useState(defaultBusiness);
  const [contactId, setContactId] = useState(presetContact ?? "");
  const [toEmail, setToEmail] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [accountId, setAccountId] = useState("");
  const [schedule, setSchedule] = useState("");
  const [showPreview, setShowPreview] = useState(false);
  const [showSaveTemplate, setShowSaveTemplate] = useState(false);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const cursorKnown = useRef(false);
  const contacts = useQuery({
    queryKey: ["compose-contacts", businessId],
    queryFn: async () => (await api.get<Paginated<{ id: string; name: string; email?: string }>>(
      `/api/v1/businesses/${businessId}/contacts?page_size=100`)).items,
    enabled: Boolean(businessId),
  });
  const available = useAvailableIdentities(businessId, "inbox",
    Boolean(businessId));
  const senderOptions = toInboxSenders(available.data?.items);
  const sendersKey = senderOptions.map(a => a.id).join(",");
  useEffect(() => { // preselect default inbox identity for the business
    if (senderOptions.length && !senderOptions.some(a => a.id === accountId))
      setAccountId((senderOptions.find(a => a.is_default) ??
        senderOptions[0]).id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sendersKey]);
  const identityId = senderOptions.find(a => a.id === accountId)?.identity_id ?? null;
  const send = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/inbox/compose`, {
      contact_business_id: contactId || undefined,
      to_email: toEmail || undefined, subject, body_text: body,
      sending_account_id: accountId || undefined,
      scheduled_at: schedule ? new Date(schedule).toISOString() : undefined,
    }),
    onSuccess: () => {
      setNotice(schedule ? "Email scheduled." : "Email sent and added to inbox.");
      invalidate(); onClose();
    },
    onError: e => setNotice(e instanceof Error ? e.message : "Send failed"),
  });
  return <Modal title="Compose email" onClose={onClose}>
    <form className="space-y-3" onSubmit={e => { e.preventDefault(); send.mutate(); }}>
      <Field label="Business">
        <select className="input" value={businessId}
          onChange={e => { setBusinessId(e.target.value); setContactId(""); setAccountId("");
            setShowPreview(false); }}>
          {memberships.map(m =>
            <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}
        </select></Field>
      <Field label="Contact (optional)">
        <select className="input" value={contactId} onChange={e => setContactId(e.target.value)}>
          <option value="">No contact — use email below</option>
          {(contacts.data ?? []).map(c =>
            <option key={c.id} value={c.id}>{c.name} ({c.email})</option>)}
        </select></Field>
      <Field label="To email (if no contact)">
        <input className="input" type="email" value={toEmail}
          onChange={e => setToEmail(e.target.value)} /></Field>
      <Field label="Sending identity">
        <select className="input" value={accountId} onChange={e => setAccountId(e.target.value)}>
          {!accountId && <option value="">
            {senderOptions.length ? "Select identity…" : "No inbox identity assigned"}</option>}
          {senderOptions.map(a =>
            <option key={a.id} value={a.id}>
              {a.name} ({a.from_email}){a.is_default ? " — default" : ""}</option>)}
        </select>
        {!available.isLoading && senderOptions.length === 0 &&
          <span className="block text-xs text-[#B91C1C] mt-1">
            No inbox identity assigned to you for this business — an
            Owner/Admin can assign one in Settings → Email.</span>}
      </Field>
      <Field label="Subject"><input className="input" required value={subject}
        onChange={e => setSubject(e.target.value)} /></Field>
      <div className="flex flex-wrap gap-2">
        <TemplatePicker businessId={businessId} contactBusinessId={contactId || null}
          identityId={identityId} sendingAccountId={accountId || null}
          purpose="general"
          onInsert={(rendered: RenderedTemplate) => {
            if (rendered.subject && (!subject.trim() ||
                confirm("Replace the subject with the template subject?")))
              setSubject(rendered.subject);
            insertRenderedIntoComposer(bodyRef.current, body,
              rendered.text || rendered.html.replace(/<[^>]+>/g, " "),
              setBody, cursorKnown.current);
          }} />
        <button type="button" className="btn-ghost text-sm !h-9" disabled={!body.trim()}
          onClick={() => setShowSaveTemplate(true)}>Save as template</button>
        <button type="button" className="btn-ghost text-sm !h-9" aria-expanded={showPreview}
          onClick={() => setShowPreview(!showPreview)}>
          {showPreview ? "Hide preview" : "Recipient preview"}</button>
      </div>
      <Field label="Message"><textarea ref={bodyRef} className="input !h-36 py-2" required
        value={body} onFocus={() => { cursorKnown.current = true; }}
        onSelect={() => { cursorKnown.current = true; }}
        onChange={e => setBody(e.target.value)} /></Field>
      {showPreview && <EmailPreviewPanel businessId={businessId} subject={subject}
        bodyHtml={plainToHtml(body)} bodyText={body} purpose="general"
        contactBusinessId={contactId || null} identityId={identityId}
        sendingAccountId={accountId || null}
        note="Exactly as the recipient sees it, with your signature and the business footer. Updates as you type or change identity/template." />}
      {showSaveTemplate && <SaveAsTemplateModal businessId={businessId} purpose="general"
        initialSubject={subject} initialBodyText={body}
        onClose={() => setShowSaveTemplate(false)} onSaved={setNotice} />}
      <Field label="Schedule (optional)">
        <input className="input" type="datetime-local" value={schedule}
          onChange={e => setSchedule(e.target.value)} /></Field>
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-ghost" onClick={onClose}>Cancel</button>
        <button className="btn-primary flex items-center gap-2" disabled={send.isPending}>
          <Send size={15} />{schedule ? "Schedule" : "Send"}</button>
      </div>
      {send.isError && <p className="text-sm text-[#B91C1C]">{(send.error as Error).message}</p>}
    </form>
  </Modal>;
}

