import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Archive, ArrowLeft, Bell, CalendarClock, Check, Inbox as InboxIcon, Mail,
  Plus, Reply, Search, Send, Settings2, Sparkles, Star, Tag, Trash2, X,
} from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { EmailSettingsBanner } from "../components/EmailConnections";
import { AvailableIdentity, useAvailableIdentities } from "../lib/email";
import {
  EmailPreviewPanel, RenderedTemplate, SaveAsTemplateModal, TemplatePicker,
  plainToHtml,
} from "../components/EmailTemplates";

type Conversation = {
  id: string; business_id: string; business_name?: string; mailbox_id?: string;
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
  deal?: { id: string; title: string; status: string; stage_id: string;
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
   to this user in the business (Settings -> Email / SMTP). */
type InboxSender = { id: string; identity_id: string; name: string;
  from_email: string; is_default: boolean };
const toInboxSenders = (items: AvailableIdentity[] | undefined): InboxSender[] =>
  (items ?? []).flatMap(i => i.sending_account_id
    ? [{ id: i.sending_account_id, identity_id: i.identity_id, name: i.name,
         from_email: i.from_email, is_default: i.is_default }] : []);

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

function Modal({ title, onClose, children }: { title: string; onClose: () => void;
  children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-2xl max-h-[90dvh] overflow-y-auto p-6">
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
  const [search, setSearch] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(params.get("conversation_id"));
  const [showMailboxes, setShowMailboxes] = useState(false);
  const [showCompose, setShowCompose] = useState(Boolean(params.get("compose_cb")));
  const [notice, setNotice] = useState("");

  const isAll = !businessId || businessId === "all";
  const listPath = useMemo(() => {
    const q = new URLSearchParams();
    if (["unread", "needs_reply", "mine", "archived"].includes(filter)) q.set("filter", filter);
    if (["interested", "question", "not_interested"].includes(filter)) q.set("classification", filter);
    if (search) q.set("search", search);
    return isAll ? `/api/v1/inbox/conversations?${q}`
      : `/api/v1/businesses/${businessId}/inbox/conversations?${q}`;
  }, [businessId, isAll, filter, search]);
  const list = useQuery({
    queryKey: ["inbox-list", listPath],
    queryFn: () => api.get<{ conversations: Conversation[]; unread_count: number }>(listPath),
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

  return <div>
    <div className="flex flex-wrap items-center gap-3 mb-4">
      <div className="flex-1 min-w-[220px]">
        <h1 className="text-2xl font-semibold">Inbox
          {list.data && list.data.unread_count > 0 &&
            <span className="ml-2 align-middle px-2.5 py-1 rounded-full bg-[#00B14F] text-white text-xs font-bold">
              {list.data.unread_count} unread</span>}</h1>
        <p className="text-sm text-[#555]">Unified replies from your campaigns and cold sequences
          {isAll ? " across all businesses" : ""}.</p>
      </div>
      {!isAll && <button className="btn-ghost flex items-center gap-2 text-sm"
        onClick={() => setShowMailboxes(true)}><Settings2 size={16} /> Mailboxes</button>}
      <button className="btn-primary flex items-center gap-2 text-sm"
        onClick={() => setShowCompose(true)}><Plus size={16} /> Compose</button>
    </div>
    {notice && <div className="card p-3 mb-3 text-sm bg-[#E3FAF5] border-[#BDEED3]">{notice}</div>}
    {list.isError && <div className="card p-6 text-sm text-[#B91C1C]">
      Could not load conversations. {(list.error as Error).message}
      <button className="btn-ghost ml-3" onClick={() => list.refetch()}>Retry</button></div>}

    <div className="grid gap-4 xl:grid-cols-[340px_minmax(0,1fr)_320px] lg:grid-cols-[320px_minmax(0,1fr)]">
      {/* Thread list */}
      <section className={`card p-3 h-fit lg:sticky lg:top-24 ${selectedId ? "hidden lg:block" : ""}`}
        aria-label="Threads">
        <div className="flex items-center gap-2 px-1 pb-2">
          <h2 className="font-semibold flex-1">Threads
            <span className="ml-2 text-xs bg-[#F0F2F1] rounded-full px-2 py-0.5">{conversations.length}</span></h2>
        </div>
        <div className="flex flex-wrap gap-1.5 mb-3">
          {FILTERS.map(([id, label]) =>
            <button key={id} onClick={() => { setFilter(id); setSelectedId(null); }}
              className={`px-3 py-1.5 rounded-full text-[13px] font-semibold ${filter === id
                ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}
        </div>
        <div className="relative mb-3">
          <Search size={16} className="absolute left-3 top-3 text-[#777]" />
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
        <div className="space-y-1.5 max-h-[70dvh] overflow-y-auto">
          {conversations.map(c =>
            <button key={c.id} onClick={() => setSelectedId(c.id)}
              className={`w-full text-left rounded-2xl p-3 border ${selected?.id === c.id
                ? "bg-[#E3FAF5] border-[#BDEED3]" : "border-transparent hover:bg-[#F7FAF8]"}`}>
              <div className="flex items-start gap-2.5">
                <span className="w-10 h-10 shrink-0 rounded-full bg-[#2E2E2E] text-white grid place-items-center text-sm font-bold">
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
                  <span className="flex gap-1.5 mt-1.5"><Badge c={c.classification} />
                    {c.needs_reply && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#FEF3C7] text-[#92400E]">Needs reply</span>}
                  </span>
                </span>
              </div>
            </button>)}
        </div>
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
            invalidate={invalidate} setNotice={setNotice} />}
      </section>

      {/* Right panel */}
      {selected && detail.data &&
        <aside className="hidden xl:block space-y-4 h-fit sticky top-24" aria-label="Actions">
          <ActionPanel detail={detail.data} invalidate={invalidate} setNotice={setNotice} />
        </aside>}
    </div>
    {selected && detail.data &&
      <div className="xl:hidden mt-4">
        <ActionPanel detail={detail.data} invalidate={invalidate} setNotice={setNotice} />
      </div>}

    {showMailboxes && !isAll &&
      <Mailboxes businessId={businessId} onClose={() => setShowMailboxes(false)}
        isAdmin={Boolean(me?.memberships.some(m =>
          m.business_id === businessId &&
          (m.role === "owner" || m.role === "admin")))}
        setNotice={setNotice} invalidate={invalidate} />}
    {showCompose &&
      <Compose defaultBusiness={isAll ? (me?.memberships[0]?.business_id ?? "") : businessId}
        memberships={me?.memberships ?? []}
        presetContact={params.get("compose_cb") ?? undefined}
        onClose={() => setShowCompose(false)} invalidate={invalidate}
        setNotice={setNotice} />}
  </div>;
}

function Thread({ detail, onBack, invalidate, setNotice }: {
  detail: Detail; onBack: () => void; invalidate: () => void;
  setNotice: (s: string) => void }) {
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
  useEffect(() => { // preselect default inbox identity once loaded
    if (senderOptions.length && !senderOptions.some(a => a.id === accountId))
      setAccountId((senderOptions.find(a => a.is_default) ??
        senderOptions[0]).id);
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
        <div className="flex gap-1.5 mt-2 flex-wrap"><Badge c={detail.classification} />
          {detail.sequence_id && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1]">via sequence</span>}
          {detail.campaign_id && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1]">via campaign</span>}
          {detail.labels.map(l => <span key={l} className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#DBEAFE] text-[#1D4ED8]">{l}</span>)}
        </div>
      </div>
      <div className="flex gap-1">
        <button aria-label="Star" className="p-2 rounded-full hover:bg-[#F0F2F1]"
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
        <article key={msg.id} className={`rounded-2xl border p-4 ${msg.direction === "internal"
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
          Owner/Admin can assign one in Settings → Email / SMTP.</p>}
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

function ActionPanel({ detail, invalidate, setNotice }: {
  detail: Detail; invalidate: () => void; setNotice: (s: string) => void }) {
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
      </> : <button className="btn-ghost text-sm w-full" disabled={act.isPending}
          onClick={() => act.mutate({ action: "create_deal" })}>
          <Plus size={15} className="inline mr-1" />Create deal from thread</button>}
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
        ? "Mailbox setup moved: add the connection (with IMAP fields), " +
          "create an identity and assign it for Inbox use to a specific " +
          "user in Settings. Existing mailboxes below can still be synced."
        : "Mailboxes are set up by an Owner/Admin in Settings. You only " +
          "see the inbox identities assigned to you — no credentials."} />
      {isAdmin ? <>
        {boxes.isLoading && <p className="text-sm text-[#555]">Loading mailboxes…</p>}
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
    queryFn: () => api.get<{ id: string; name: string; email?: string }[]>(
      `/api/v1/businesses/${businessId}/contacts`),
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
            Owner/Admin can assign one in Settings → Email / SMTP.</span>}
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

