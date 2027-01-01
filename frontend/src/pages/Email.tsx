import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail, Pause, Play, Plus, Send, ShieldCheck, Trash2, X } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { PersonalizeBox } from "../components/Ai";

type Account = { id: string; name: string; host: string; port: number; username?: string;
  has_password: boolean; use_tls: boolean; use_ssl: boolean; from_name: string;
  from_email: string; reply_to?: string; daily_limit: number; effective_daily_cap: number;
  sent_today: number; warmup_enabled: boolean; warmup_start_cap: number;
  warmup_daily_increment: number; health_status: string; health_message?: string;
  is_active: boolean; source?: string };
type Domain = { id: string; domain: string; dkim_selector: string; spf_status: string;
  dkim_status: string; dmarc_status: string; spf_record?: string; dmarc_record?: string;
  last_checked_at?: string };
type Template = { id: string; name: string; subject: string; body_html: string;
  body_text: string; category: string; source?: string };
type Stats = { total: number; sent: number; delivered: number; opened: number;
  clicked: number; replied: number; bounced: number; failed: number; skipped: number };
type Campaign = { id: string; name: string; status: string; sending_account_id?: string;
  subject: string; subject_b?: string; body_html: string; body_text: string;
  audience_type: string; audience_id?: string; scheduled_at?: string; source?: string;
  stats: Stats & { unsubscribed: number } };
type Step = { id: string; delay_days: number; delay_hours: number; subject: string;
  body_html: string; body_text: string; subject_b?: string; body_html_b?: string;
  body_text_b?: string; ab_split_percent: number; stats: Stats;
  variant_a: Stats; variant_b: Stats };
type Sequence = { id: string; name: string; status: string; sending_account_ids: string[];
  window_start_hour: number; window_end_hour: number; window_timezone: string;
  daily_cap?: number; exclude_customers: boolean; source?: string; steps: Step[];
  enrollments: Record<string, number>; stats: Stats };
type Suppression = { id: string; email: string; reason: string; details?: string;
  created_at: string };
type Analytics = { totals: Stats & { open_rate: number; click_rate: number };
  unsubscribed: number;
  campaigns: ({ id: string; name: string; status: string } & Stats)[];
  sequences: ({ id: string; name: string; status: string } & Stats)[];
  accounts: { id: string; name: string; from_email: string; sent_today: number;
    effective_daily_cap: number; sent: number; opened: number; clicked: number;
    bounced: number }[];
  queue: Record<string, number> };
type Named = { id: string; name: string; contact_count?: number };
type ContactOpt = { id: string; name: string; email?: string; email_status: string };

const VARIABLES = ["first_name", "last_name", "full_name", "company", "city", "country", "job_title"];
const badge = (s: string) => ["active", "sent", "ok", "delivered"].includes(s)
  ? "bg-[#E3FAF5] text-[#007A38]"
  : ["error", "missing", "cancelled", "bounced"].includes(s)
    ? "bg-[#FEE2E2] text-[#B91C1C]" : "bg-[#FEF3C7] text-[#92400E]";
const Badge = ({ s }: { s: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${badge(s)}`}>
    {s.replaceAll("_", " ")}</span>;
const Field = ({ label, children }: { label: string; children: React.ReactNode }) =>
  <label className="block text-sm"><span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div></label>;

function Modal({ title, onClose, children }: { title: string; onClose: () => void;
  children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-3xl max-h-[90dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}

function BodyEditor({ subject, setSubject, html, setHtml, text, setText, businessId }: {
  subject: string; setSubject: (v: string) => void; html: string; setHtml: (v: string) => void;
  text: string; setText: (v: string) => void; businessId: string }) {
  const [preview, setPreview] = useState<{ subject: string; body_html: string } | null>(null);
  const [err, setErr] = useState("");
  const doPreview = async () => {
    try {
      setPreview(await api.post(`/api/v1/businesses/${businessId}/email/templates/preview`,
        { subject, body_html: html, body_text: text }));
      setErr("");
    } catch (e) { setErr(e instanceof Error ? e.message : "Preview failed"); }
  };
  return <div className="space-y-3">
    <Field label="Subject">
      <input className="input" value={subject} onChange={e => setSubject(e.target.value)}
        placeholder="Assalamu alaikum {{first_name|there}}" /></Field>
    <div className="flex flex-wrap gap-1">
      {VARIABLES.map(v => <button key={v} type="button"
        className="px-2 py-1 rounded-full bg-[#E3FAF5] text-[#007A38] text-xs font-semibold"
        onClick={() => setHtml(html + `{{${v}}}`)}>{`{{${v}}}`}</button>)}
      <span className="text-xs text-[#777] self-center">Spintax: {"{Hello|Assalamu alaikum}"}</span>
    </div>
    <Field label="HTML body">
      <textarea className="input !h-36 py-2 font-mono text-[13px]" value={html}
        onChange={e => setHtml(e.target.value)} placeholder="<p>Hi {{first_name}},</p>" /></Field>
    <Field label="Plain-text body">
      <textarea className="input !h-20 py-2" value={text}
        onChange={e => setText(e.target.value)} placeholder="Hi {{first_name}}," /></Field>
    <button type="button" className="btn-ghost text-sm" onClick={doPreview}>Preview</button>
    {err && <div className="text-sm text-[#B91C1C]">{err}</div>}
    {preview && <div className="border border-[#E5E7EB] rounded-2xl overflow-hidden">
      <div className="px-4 py-2 bg-[#F7F7F7] text-sm font-semibold">{preview.subject}</div>
      <iframe title="Email preview" sandbox="" srcDoc={preview.body_html}
        className="w-full h-48 bg-white" /></div>}
  </div>;
}

export default function EmailPage() {
  const { businessId } = useAuth();
  const [tab, setTab] = useState("campaigns");
  if (!businessId || businessId === "all")
    return <div className="card p-10 text-center">
      <Mail className="mx-auto text-[#00B14F]" size={36} />
      <h1 className="text-xl font-semibold mt-3">Email</h1>
      <p className="text-sm text-[#555] mt-2">Select a single business in the switcher —
        sending accounts, campaigns, sequences and suppression are per business.</p></div>;
  const tabs = [["campaigns", "Campaigns"], ["sequences", "Cold sequences"],
    ["templates", "Templates"], ["accounts", "Sending accounts"], ["domains", "Domains"],
    ["suppression", "Suppression"], ["analytics", "Analytics"]];
  return <div>
    <div className="flex flex-wrap items-center gap-3 mb-4">
      <h1 className="text-2xl font-semibold flex-1">Email</h1>
      <ProcessQueue businessId={businessId} />
    </div>
    <div className="flex gap-1 mb-4 overflow-x-auto">{tabs.map(([id, label]) =>
      <button key={id} onClick={() => setTab(id)}
        className={`px-4 py-2 rounded-full text-sm font-semibold whitespace-nowrap ${tab === id ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}</div>
    {tab === "campaigns" && <Campaigns businessId={businessId} />}
    {tab === "sequences" && <Sequences businessId={businessId} />}
    {tab === "templates" && <div className="space-y-4"><PersonalizeBox businessId={businessId} /><Templates businessId={businessId} /></div>}
    {tab === "accounts" && <Accounts businessId={businessId} />}
    {tab === "domains" && <Domains businessId={businessId} />}
    {tab === "suppression" && <Suppressions businessId={businessId} />}
    {tab === "analytics" && <AnalyticsTab businessId={businessId} />}
  </div>;
}

function ProcessQueue({ businessId }: { businessId: string }) {
  const qc = useQueryClient(); const [msg, setMsg] = useState("");
  const run = useMutation({
    mutationFn: () => api.post<{ processed: number }>(
      `/api/v1/businesses/${businessId}/email/process-queue`),
    onSuccess: r => { setMsg(`Processed ${r.processed} job(s)`); qc.invalidateQueries(); },
    onError: e => setMsg(e instanceof Error ? e.message : "Failed") });
  return <div className="flex items-center gap-2">
    {msg && <span className="text-xs text-[#555]">{msg}</span>}
    <button className="btn-ghost text-sm" disabled={run.isPending} onClick={() => run.mutate()}>
      Process queue now</button></div>;
}

const useEmail = <T,>(businessId: string, key: string, path: string) =>
  useQuery({ queryKey: ["email", key, businessId],
    queryFn: () => api.get<T>(`/api/v1/businesses/${businessId}/email/${path}`) });

function StatsLine({ s }: { s: Stats }) {
  return <span className="text-xs text-[#555] tabular-nums">
    sent {s.sent} · opened {s.opened} · clicked {s.clicked} · replied {s.replied} ·
    bounced {s.bounced} · skipped {s.skipped}</span>;
}

/* ---------------- Campaigns ---------------- */
function Campaigns({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const campaigns = useEmail<Campaign[]>(businessId, "campaigns", "campaigns");
  const accounts = useEmail<Account[]>(businessId, "accounts", "accounts");
  const lists = useQuery({ queryKey: ["lists", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/lists`) });
  const tags = useQuery({ queryKey: ["tags", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/tags`) });
  const segments = useQuery({ queryKey: ["segments", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/segments`) });
  const [editing, setEditing] = useState<Campaign | "new" | null>(null);
  const [msg, setMsg] = useState("");
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: string }) =>
      api.post(`/api/v1/businesses/${businessId}/email/campaigns/${id}/${action}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] }); setMsg(""); },
    onError: e => setMsg(e instanceof Error ? e.message : "Failed") });
  return <div>
    <div className="flex justify-between items-center mb-3">
      <p className="text-sm text-[#555]">Broadcasts to subscribed contacts only.
        Suppression is always honored.</p>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setEditing("new")}><Plus size={16} /> New campaign</button></div>
    {msg && <div className="card p-3 mb-3 text-sm text-[#B91C1C]">{msg}</div>}
    {campaigns.isLoading ? <div className="card p-8 text-center text-sm text-[#777]">Loading…</div>
    : campaigns.error ? <div className="card p-8 text-center text-sm text-[#B91C1C]">
        {(campaigns.error as Error).message}</div>
    : !campaigns.data?.length ? <div className="card p-10 text-center text-sm text-[#555]">
        No campaigns yet. Create one, pick an audience, preview, then send or schedule.</div>
    : <div className="space-y-3">{campaigns.data.map(c =>
      <div key={c.id} className="card p-4 flex flex-wrap gap-3 items-center">
        <div className="flex-1 min-w-[220px]">
          <div className="font-semibold">{c.name} {c.source === "sample_seed" &&
            <span className="text-xs text-[#777]">(sample)</span>}</div>
          <div className="text-sm text-[#555]">{c.subject || "—"}</div>
          <StatsLine s={c.stats} />
        </div>
        <Badge s={c.status} />
        {["draft", "scheduled"].includes(c.status) && <>
          <button className="btn-ghost text-sm" onClick={() => setEditing(c)}>Edit</button>
          <button className="btn-primary text-sm flex items-center gap-1"
            disabled={act.isPending}
            onClick={() => { if (confirm(`Queue "${c.name}" for sending?`))
              act.mutate({ id: c.id, action: "send" }); }}>
            <Send size={15} /> Send</button></>}
        {["scheduled", "sending"].includes(c.status) &&
          <button className="btn-ghost text-sm" onClick={() => act.mutate({ id: c.id, action: "pause" })}>
            Pause</button>}
      </div>)}</div>}
    {editing && <CampaignForm businessId={businessId}
      initial={editing === "new" ? undefined : editing}
      accounts={accounts.data || []} lists={lists.data || []} tags={tags.data || []}
      segments={segments.data || []} onClose={() => setEditing(null)} />}
  </div>;
}

function CampaignForm({ businessId, initial, accounts, lists, tags, segments, onClose }: {
  businessId: string; initial?: Campaign; accounts: Account[]; lists: Named[];
  tags: Named[]; segments: Named[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(initial?.name || "");
  const [accountId, setAccountId] = useState(initial?.sending_account_id || accounts[0]?.id || "");
  const [subject, setSubject] = useState(initial?.subject || "");
  const [subjectB, setSubjectB] = useState(initial?.subject_b || "");
  const [html, setHtml] = useState(initial?.body_html || "<p>Hi {{first_name|there}},</p>");
  const [text, setText] = useState(initial?.body_text || "");
  const [audienceType, setAudienceType] = useState(initial?.audience_type || "all_subscribed");
  const [audienceId, setAudienceId] = useState(initial?.audience_id || "");
  const [schedule, setSchedule] = useState("");
  const [count, setCount] = useState<number | null>(null);
  const [err, setErr] = useState("");
  const payload = () => ({ name, sending_account_id: accountId || null, subject,
    subject_b: subjectB || null, body_html: html, body_text: text,
    audience_type: audienceType, audience_id: audienceId || null,
    scheduled_at: schedule ? new Date(schedule).toISOString() : null });
  const save = useMutation({
    mutationFn: () => initial
      ? api.patch(`/api/v1/businesses/${businessId}/email/campaigns/${initial.id}`, payload())
      : api.post(`/api/v1/businesses/${businessId}/email/campaigns`, payload()),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] }); onClose(); },
    onError: e => setErr(e instanceof Error ? e.message : "Save failed") });
  const checkCount = async () => {
    try {
      const r = await api.post<{ count: number }>(
        `/api/v1/businesses/${businessId}/email/campaigns/audience-count`, payload());
      setCount(r.count); setErr("");
    } catch (e) { setErr(e instanceof Error ? e.message : "Count failed"); }
  };
  const audienceOptions = audienceType === "list" ? lists
    : audienceType === "tag" ? tags : audienceType === "segment" ? segments : [];
  return <Modal title={initial ? "Edit campaign" : "New campaign"} onClose={onClose}>
    <div className="space-y-3">
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Campaign name"><input className="input" value={name}
          onChange={e => setName(e.target.value)} /></Field>
        <Field label="Sending account"><select className="input" value={accountId}
          onChange={e => setAccountId(e.target.value)}>
          <option value="">Select account…</option>
          {accounts.map(a => <option key={a.id} value={a.id}>
            {a.name} ({a.from_email}){a.is_active ? "" : " — inactive"}</option>)}</select></Field>
        <Field label="Audience"><select className="input" value={audienceType}
          onChange={e => { setAudienceType(e.target.value); setAudienceId(""); }}>
          <option value="all_subscribed">All subscribed</option>
          <option value="list">List</option><option value="tag">Tag</option>
          <option value="segment">Segment</option></select></Field>
        {audienceType !== "all_subscribed" &&
          <Field label="Audience item"><select className="input" value={audienceId}
            onChange={e => setAudienceId(e.target.value)}>
            <option value="">Select…</option>
            {audienceOptions.map(o => <option key={o.id} value={o.id}>{o.name}</option>)}
          </select></Field>}
        <Field label="Schedule (optional)"><input type="datetime-local" className="input"
          value={schedule} onChange={e => setSchedule(e.target.value)} /></Field>
      </div>
      <BodyEditor subject={subject} setSubject={setSubject} html={html} setHtml={setHtml}
        text={text} setText={setText} businessId={businessId} />
      <Field label="A/B subject B (optional)">
        <input className="input" value={subjectB} onChange={e => setSubjectB(e.target.value)}
          placeholder="Alternative subject, 50% of recipients" /></Field>
      <div className="flex flex-wrap items-center gap-2">
        <button className="btn-ghost text-sm" onClick={checkCount}>Check audience</button>
        {count !== null && <span className="text-sm font-semibold">{count} recipient(s)
          after suppression/status filters</span>}
        <div className="flex-1" />
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm" disabled={!name.trim() || save.isPending}
          onClick={() => save.mutate()}>Save campaign</button>
      </div>
      {err && <div className="text-sm text-[#B91C1C]">{err}</div>}
    </div></Modal>;
}

/* ---------------- Sequences ---------------- */
function Sequences({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const sequences = useEmail<Sequence[]>(businessId, "sequences", "sequences");
  const accounts = useEmail<Account[]>(businessId, "accounts", "accounts");
  const [editing, setEditing] = useState<Sequence | "new" | null>(null);
  const [enrolling, setEnrolling] = useState<Sequence | null>(null);
  const [msg, setMsg] = useState("");
  const setStatus = useMutation({
    mutationFn: ({ id, status }: { id: string; status: string }) =>
      api.post(`/api/v1/businesses/${businessId}/email/sequences/${id}/status`, { status }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] }); setMsg(""); },
    onError: e => setMsg(e instanceof Error ? e.message : "Failed") });
  return <div>
    <div className="flex justify-between items-center mb-3">
      <p className="text-sm text-[#555]">Cold outreach: multi-step, rotation across inboxes,
        daily caps, sending window, stop on reply/bounce/unsubscribe.</p>
      <button className="btn-primary text-sm flex items-center gap-1 shrink-0"
        onClick={() => setEditing("new")}><Plus size={16} /> New sequence</button></div>
    {msg && <div className="card p-3 mb-3 text-sm text-[#B91C1C]">{msg}</div>}
    {sequences.isLoading ? <div className="card p-8 text-center text-sm text-[#777]">Loading…</div>
    : !sequences.data?.length ? <div className="card p-10 text-center text-sm text-[#555]">
        No sequences yet.</div>
    : <div className="space-y-3">{sequences.data.map(s =>
      <div key={s.id} className="card p-4">
        <div className="flex flex-wrap gap-3 items-center">
          <div className="flex-1 min-w-[220px]">
            <div className="font-semibold">{s.name} {s.source === "sample_seed" &&
              <span className="text-xs text-[#777]">(sample)</span>}</div>
            <div className="text-sm text-[#555]">{s.steps.length} step(s) · window
              {" "}{s.window_start_hour}:00–{s.window_end_hour}:00 {s.window_timezone}
              {s.daily_cap ? ` · cap ${s.daily_cap}/day` : ""} · enrollments:
              {" "}{Object.entries(s.enrollments).map(([k, v]) => `${k} ${v}`).join(", ") || "none"}</div>
            <StatsLine s={s.stats} />
          </div>
          <Badge s={s.status} />
          <button className="btn-ghost text-sm" onClick={() => setEditing(s)}>Edit</button>
          {s.status !== "active"
            ? <button className="btn-primary text-sm flex items-center gap-1"
                onClick={() => setStatus.mutate({ id: s.id, status: "active" })}>
                <Play size={15} /> Activate</button>
            : <button className="btn-ghost text-sm flex items-center gap-1"
                onClick={() => setStatus.mutate({ id: s.id, status: "paused" })}>
                <Pause size={15} /> Pause</button>}
          {s.status === "active" &&
            <button className="btn-ghost text-sm" onClick={() => setEnrolling(s)}>Enroll contacts</button>}
        </div>
        <div className="mt-3 space-y-1">{s.steps.map((st, i) =>
          <div key={st.id} className="text-sm bg-[#F7F7F7] rounded-xl px-3 py-2 flex flex-wrap gap-2">
            <span className="font-semibold">Step {i + 1}</span>
            <span className="text-[#555]">after {st.delay_days}d {st.delay_hours}h</span>
            <span className="flex-1 min-w-[160px]">{st.subject}</span>
            <StatsLine s={st.stats} />
            {st.subject_b && <span className="text-xs text-[#555]">
              A sent {st.variant_a.sent}/opened {st.variant_a.opened} ·
              B sent {st.variant_b.sent}/opened {st.variant_b.opened}</span>}
          </div>)}</div>
      </div>)}</div>}
    {editing && <SequenceForm businessId={businessId}
      initial={editing === "new" ? undefined : editing} accounts={accounts.data || []}
      onClose={() => setEditing(null)} />}
    {enrolling && <EnrollForm businessId={businessId} sequence={enrolling}
      onClose={() => setEnrolling(null)} />}
  </div>;
}

type StepDraft = { delay_days: number; delay_hours: number; subject: string;
  body_html: string; body_text: string; subject_b: string };
function SequenceForm({ businessId, initial, accounts, onClose }: {
  businessId: string; initial?: Sequence; accounts: Account[]; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(initial?.name || "");
  const [accountIds, setAccountIds] = useState<string[]>(initial?.sending_account_ids || []);
  const [startHour, setStartHour] = useState(initial?.window_start_hour ?? 9);
  const [endHour, setEndHour] = useState(initial?.window_end_hour ?? 17);
  const [dailyCap, setDailyCap] = useState(initial?.daily_cap ? String(initial.daily_cap) : "");
  const [excludeCustomers, setExcludeCustomers] = useState(initial?.exclude_customers ?? true);
  const [steps, setSteps] = useState<StepDraft[]>(initial?.steps.length
    ? initial.steps.map(s => ({ delay_days: s.delay_days, delay_hours: s.delay_hours,
        subject: s.subject, body_html: s.body_html, body_text: s.body_text,
        subject_b: s.subject_b || "" }))
    : [{ delay_days: 0, delay_hours: 0, subject: "", body_html: "<p>Hi {{first_name|there}},</p>",
         body_text: "", subject_b: "" }]);
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => {
      const payload = { name, sending_account_ids: accountIds,
        window_start_hour: startHour, window_end_hour: endHour,
        daily_cap: dailyCap ? parseInt(dailyCap) : null,
        exclude_customers: excludeCustomers,
        steps: steps.map(s => ({ ...s, subject_b: s.subject_b || null })) };
      return initial
        ? api.patch(`/api/v1/businesses/${businessId}/email/sequences/${initial.id}`, payload)
        : api.post(`/api/v1/businesses/${businessId}/email/sequences`, payload);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] }); onClose(); },
    onError: e => setErr(e instanceof Error ? e.message : "Save failed") });
  const setStep = (i: number, patch: Partial<StepDraft>) =>
    setSteps(steps.map((s, j) => j === i ? { ...s, ...patch } : s));
  return <Modal title={initial ? "Edit sequence" : "New sequence"} onClose={onClose}>
    <div className="space-y-4">
      <Field label="Sequence name"><input className="input" value={name}
        onChange={e => setName(e.target.value)} /></Field>
      <Field label="Sending accounts (rotation pool)">
        <div className="flex flex-wrap gap-2">{accounts.map(a =>
          <label key={a.id} className="flex items-center gap-1.5 text-sm bg-[#F7F7F7] rounded-full px-3 py-1.5">
            <input type="checkbox" checked={accountIds.includes(a.id)}
              onChange={e => setAccountIds(e.target.checked
                ? [...accountIds, a.id] : accountIds.filter(x => x !== a.id))} />
            {a.name} ({a.sent_today}/{a.effective_daily_cap} today)</label>)}
          {!accounts.length && <span className="text-sm text-[#B91C1C]">
            Add a sending account first (Sending accounts tab).</span>}</div></Field>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <Field label="Window start"><input type="number" min={0} max={23} className="input"
          value={startHour} onChange={e => setStartHour(parseInt(e.target.value) || 0)} /></Field>
        <Field label="Window end"><input type="number" min={1} max={24} className="input"
          value={endHour} onChange={e => setEndHour(parseInt(e.target.value) || 17)} /></Field>
        <Field label="Daily cap (optional)"><input type="number" min={1} className="input"
          value={dailyCap} onChange={e => setDailyCap(e.target.value)} /></Field>
        <label className="flex items-end gap-2 text-sm pb-2">
          <input type="checkbox" checked={excludeCustomers}
            onChange={e => setExcludeCustomers(e.target.checked)} />
          Exclude existing customers</label>
      </div>
      {steps.map((s, i) => <div key={i} className="border border-[#E5E7EB] rounded-2xl p-4 space-y-3">
        <div className="flex items-center gap-3">
          <span className="font-semibold">Step {i + 1}</span>
          <label className="text-sm">Wait <input type="number" min={0} className="input !w-20 inline-block"
            value={s.delay_days} onChange={e => setStep(i, { delay_days: parseInt(e.target.value) || 0 })} /> days
            {" "}<input type="number" min={0} className="input !w-20 inline-block"
            value={s.delay_hours} onChange={e => setStep(i, { delay_hours: parseInt(e.target.value) || 0 })} /> hours</label>
          <div className="flex-1" />
          {steps.length > 1 && <button className="text-[#B91C1C]" aria-label="Remove step"
            onClick={() => setSteps(steps.filter((_, j) => j !== i))}><Trash2 size={17} /></button>}
        </div>
        <BodyEditor subject={s.subject} setSubject={v => setStep(i, { subject: v })}
          html={s.body_html} setHtml={v => setStep(i, { body_html: v })}
          text={s.body_text} setText={v => setStep(i, { body_text: v })} businessId={businessId} />
        <Field label="A/B subject B (optional)"><input className="input" value={s.subject_b}
          onChange={e => setStep(i, { subject_b: e.target.value })} /></Field>
      </div>)}
      <button className="btn-ghost text-sm" onClick={() => setSteps([...steps,
        { delay_days: 3, delay_hours: 0, subject: "", body_html: "<p>Following up…</p>",
          body_text: "", subject_b: "" }])}>+ Add step</button>
      {err && <div className="text-sm text-[#B91C1C]">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm" disabled={!name.trim() || save.isPending}
          onClick={() => save.mutate()}>Save sequence</button></div>
    </div></Modal>;
}

function EnrollForm({ businessId, sequence, onClose }: {
  businessId: string; sequence: Sequence; onClose: () => void }) {
  const qc = useQueryClient();
  const contacts = useQuery({ queryKey: ["contacts", businessId],
    queryFn: () => api.get<ContactOpt[]>(`/api/v1/businesses/${businessId}/contacts`) });
  const lists = useQuery({ queryKey: ["lists", businessId],
    queryFn: () => api.get<Named[]>(`/api/v1/businesses/${businessId}/lists`) });
  const [selected, setSelected] = useState<string[]>([]);
  const [listId, setListId] = useState("");
  const [result, setResult] = useState("");
  const enroll = useMutation({
    mutationFn: () => api.post<{ enrolled: number; skipped_customers: number;
      skipped_existing: number }>(
      `/api/v1/businesses/${businessId}/email/sequences/${sequence.id}/enroll`,
      listId ? { list_id: listId } : { contact_business_ids: selected }),
    onSuccess: r => { setResult(`Enrolled ${r.enrolled}, skipped customers ` +
      `${r.skipped_customers}, already enrolled ${r.skipped_existing}.`);
      qc.invalidateQueries({ queryKey: ["email"] }); },
    onError: e => setResult(e instanceof Error ? e.message : "Enroll failed") });
  return <Modal title={`Enroll in "${sequence.name}"`} onClose={onClose}>
    <div className="space-y-3">
      <Field label="Enroll a whole list"><select className="input" value={listId}
        onChange={e => setListId(e.target.value)}>
        <option value="">— or pick contacts below —</option>
        {(lists.data || []).map(l => <option key={l.id} value={l.id}>{l.name}</option>)}
      </select></Field>
      {!listId && <div className="max-h-64 overflow-y-auto space-y-1">
        {(contacts.data || []).filter(c => c.email).map(c =>
          <label key={c.id} className="flex items-center gap-2 text-sm bg-[#F7F7F7] rounded-xl px-3 py-2">
            <input type="checkbox" checked={selected.includes(c.id)}
              onChange={e => setSelected(e.target.checked
                ? [...selected, c.id] : selected.filter(x => x !== c.id))} />
            <span className="flex-1">{c.name} · {c.email}</span><Badge s={c.email_status} />
          </label>)}</div>}
      {result && <div className="text-sm font-semibold">{result}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Close</button>
        <button className="btn-primary text-sm"
          disabled={enroll.isPending || (!listId && !selected.length)}
          onClick={() => enroll.mutate()}>Enroll</button></div>
    </div></Modal>;
}

/* ---------------- Templates ---------------- */
function Templates({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const templates = useEmail<Template[]>(businessId, "templates", "templates");
  const accounts = useEmail<Account[]>(businessId, "accounts", "accounts");
  const [editing, setEditing] = useState<Template | "new" | null>(null);
  const [testTo, setTestTo] = useState(""); const [msg, setMsg] = useState("");
  const del = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/businesses/${businessId}/email/templates/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email"] }) });
  const testSend = useMutation({
    mutationFn: (t: Template) => api.post(`/api/v1/businesses/${businessId}/email/test-send`, {
      sending_account_id: accounts.data?.find(a => a.is_active)?.id,
      to_email: testTo, subject: t.subject, body_html: t.body_html, body_text: t.body_text }),
    onSuccess: () => setMsg(`Test sent to ${testTo}`),
    onError: e => setMsg(e instanceof Error ? e.message : "Test send failed") });
  return <div>
    <div className="flex flex-wrap justify-between items-center gap-2 mb-3">
      <div className="flex items-center gap-2">
        <input className="input !w-64" placeholder="Test recipient email" value={testTo}
          onChange={e => setTestTo(e.target.value)} />
        {msg && <span className="text-sm">{msg}</span>}</div>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setEditing("new")}><Plus size={16} /> New template</button></div>
    {!templates.data?.length
      ? <div className="card p-10 text-center text-sm text-[#555]">No templates yet.</div>
      : <div className="space-y-3">{templates.data.map(t =>
        <div key={t.id} className="card p-4 flex flex-wrap gap-3 items-center">
          <div className="flex-1 min-w-[220px]">
            <div className="font-semibold">{t.name} {t.source === "sample_seed" &&
              <span className="text-xs text-[#777]">(sample)</span>}</div>
            <div className="text-sm text-[#555]">{t.subject} · {t.category}</div></div>
          <button className="btn-ghost text-sm" disabled={!testTo || testSend.isPending}
            onClick={() => testSend.mutate(t)}>Send test</button>
          <button className="btn-ghost text-sm" onClick={() => setEditing(t)}>Edit</button>
          <button className="text-[#B91C1C]" aria-label="Delete template"
            onClick={() => { if (confirm("Delete template?")) del.mutate(t.id); }}>
            <Trash2 size={17} /></button>
        </div>)}</div>}
    {editing && <TemplateForm businessId={businessId}
      initial={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
  </div>;
}

function TemplateForm({ businessId, initial, onClose }: {
  businessId: string; initial?: Template; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(initial?.name || "");
  const [subject, setSubject] = useState(initial?.subject || "");
  const [html, setHtml] = useState(initial?.body_html || "<p>Hi {{first_name|there}},</p>");
  const [text, setText] = useState(initial?.body_text || "");
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: () => initial
      ? api.patch(`/api/v1/businesses/${businessId}/email/templates/${initial.id}`,
          { name, subject, body_html: html, body_text: text })
      : api.post(`/api/v1/businesses/${businessId}/email/templates`,
          { name, subject, body_html: html, body_text: text }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] }); onClose(); },
    onError: e => setErr(e instanceof Error ? e.message : "Save failed") });
  return <Modal title={initial ? "Edit template" : "New template"} onClose={onClose}>
    <div className="space-y-3">
      <Field label="Template name"><input className="input" value={name}
        onChange={e => setName(e.target.value)} /></Field>
      <BodyEditor subject={subject} setSubject={setSubject} html={html} setHtml={setHtml}
        text={text} setText={setText} businessId={businessId} />
      {err && <div className="text-sm text-[#B91C1C]">{err}</div>}
      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm" disabled={!name.trim() || save.isPending}
          onClick={() => save.mutate()}>Save template</button></div>
    </div></Modal>;
}

/* ---------------- Accounts & domains ---------------- */
function Accounts({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const accounts = useEmail<Account[]>(businessId, "accounts", "accounts");
  const [editing, setEditing] = useState<Account | "new" | null>(null);
  const [msg, setMsg] = useState("");
  const test = useMutation({
    mutationFn: (id: string) =>
      api.post<Account>(`/api/v1/businesses/${businessId}/email/accounts/${id}/test-connection`),
    onSuccess: a => { setMsg(`${a.name}: ${a.health_status} — ${a.health_message || ""}`);
      qc.invalidateQueries({ queryKey: ["email"] }); },
    onError: e => setMsg(e instanceof Error ? e.message : "Test failed") });
  const del = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/businesses/${businessId}/email/accounts/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email"] }) });
  return <div>
    <div className="flex justify-between items-center mb-3">
      <p className="text-sm text-[#555]">SMTP inboxes per business. Cold outreach should use
        separate domains/inboxes, never your main domain. Passwords are encrypted and never shown.</p>
      <button className="btn-primary text-sm flex items-center gap-1 shrink-0"
        onClick={() => setEditing("new")}><Plus size={16} /> Add account</button></div>
    {msg && <div className="card p-3 mb-3 text-sm">{msg}</div>}
    {!accounts.data?.length
      ? <div className="card p-10 text-center text-sm text-[#555]">
          No sending accounts. Add an SMTP inbox (Mailpit locally: host mailpit, port 1025).</div>
      : <div className="space-y-3">{accounts.data.map(a =>
        <div key={a.id} className="card p-4 flex flex-wrap gap-3 items-center">
          <div className="flex-1 min-w-[240px]">
            <div className="font-semibold">{a.name} {a.source === "sample_seed" &&
              <span className="text-xs text-[#777]">(sample)</span>}</div>
            <div className="text-sm text-[#555]">{a.from_name} &lt;{a.from_email}&gt; ·
              {" "}{a.host}:{a.port}{a.use_tls ? " TLS" : ""}{a.use_ssl ? " SSL" : ""} ·
              password {a.has_password ? "set (encrypted)" : "not set"}</div>
            <div className="text-xs text-[#555]">Today {a.sent_today}/{a.effective_daily_cap}
              {" "}(limit {a.daily_limit}{a.warmup_enabled
                ? `, warmup from ${a.warmup_start_cap} +${a.warmup_daily_increment}/day` : ""})
              {a.health_message ? ` · ${a.health_message}` : ""}</div>
          </div>
          <Badge s={a.is_active ? a.health_status : "inactive"} />
          <button className="btn-ghost text-sm" disabled={test.isPending}
            onClick={() => test.mutate(a.id)}>Test connection</button>
          <button className="btn-ghost text-sm" onClick={() => setEditing(a)}>Edit</button>
          <button className="text-[#B91C1C]" aria-label="Delete account"
            onClick={() => { if (confirm("Delete sending account?")) del.mutate(a.id); }}>
            <Trash2 size={17} /></button>
        </div>)}</div>}
    {editing && <AccountForm businessId={businessId}
      initial={editing === "new" ? undefined : editing} onClose={() => setEditing(null)} />}
  </div>;
}

function AccountForm({ businessId, initial, onClose }: {
  businessId: string; initial?: Account; onClose: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ name: initial?.name || "", host: initial?.host || "mailpit",
    port: initial?.port || 1025, username: initial?.username || "", password: "",
    use_tls: initial?.use_tls || false, use_ssl: initial?.use_ssl || false,
    from_name: initial?.from_name || "", from_email: initial?.from_email || "",
    reply_to: initial?.reply_to || "", daily_limit: initial?.daily_limit || 30,
    warmup_enabled: initial?.warmup_enabled || false,
    warmup_start_cap: initial?.warmup_start_cap || 10,
    warmup_daily_increment: initial?.warmup_daily_increment || 5,
    is_active: initial?.is_active ?? true });
  const [err, setErr] = useState("");
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked
      : e.target.type === "number" ? parseInt(e.target.value) || 0 : e.target.value });
  const save = useMutation({
    mutationFn: () => {
      const payload: Record<string, unknown> = { ...f, reply_to: f.reply_to || null,
        username: f.username || null };
      if (!f.password) delete payload.password;
      return initial
        ? api.patch(`/api/v1/businesses/${businessId}/email/accounts/${initial.id}`, payload)
        : api.post(`/api/v1/businesses/${businessId}/email/accounts`, payload);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["email"] }); onClose(); },
    onError: e => setErr(e instanceof Error ? e.message : "Save failed") });
  return <Modal title={initial ? "Edit sending account" : "Add sending account"} onClose={onClose}>
    <div className="grid sm:grid-cols-2 gap-3">
      <Field label="Name"><input className="input" value={f.name} onChange={set("name")} /></Field>
      <Field label="From email"><input className="input" value={f.from_email}
        onChange={set("from_email")} placeholder="outreach@yourdomain.example" /></Field>
      <Field label="From name"><input className="input" value={f.from_name}
        onChange={set("from_name")} /></Field>
      <Field label="Reply-to"><input className="input" value={f.reply_to}
        onChange={set("reply_to")} /></Field>
      <Field label="SMTP host"><input className="input" value={f.host} onChange={set("host")} /></Field>
      <Field label="Port"><input type="number" className="input" value={f.port}
        onChange={set("port")} /></Field>
      <Field label="Username"><input className="input" value={f.username}
        onChange={set("username")} autoComplete="off" /></Field>
      <Field label={initial?.has_password ? "Password (blank = keep current)" : "Password"}>
        <input type="password" className="input" value={f.password}
          onChange={set("password")} autoComplete="new-password" /></Field>
      <Field label="Daily limit"><input type="number" className="input" value={f.daily_limit}
        onChange={set("daily_limit")} /></Field>
      <div className="flex flex-wrap gap-4 items-end pb-2 text-sm">
        <label className="flex gap-1.5"><input type="checkbox" checked={f.use_tls}
          onChange={set("use_tls")} /> STARTTLS</label>
        <label className="flex gap-1.5"><input type="checkbox" checked={f.use_ssl}
          onChange={set("use_ssl")} /> SSL</label>
        <label className="flex gap-1.5"><input type="checkbox" checked={f.is_active}
          onChange={set("is_active")} /> Active</label>
        <label className="flex gap-1.5"><input type="checkbox" checked={f.warmup_enabled}
          onChange={set("warmup_enabled")} /> Warmup ramp</label>
      </div>
      {f.warmup_enabled && <>
        <Field label="Warmup start cap"><input type="number" className="input"
          value={f.warmup_start_cap} onChange={set("warmup_start_cap")} /></Field>
        <Field label="Warmup +per day"><input type="number" className="input"
          value={f.warmup_daily_increment} onChange={set("warmup_daily_increment")} /></Field>
      </>}
    </div>
    {err && <div className="text-sm text-[#B91C1C] mt-3">{err}</div>}
    <div className="flex justify-end gap-2 mt-4">
      <button className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
      <button className="btn-primary text-sm"
        disabled={!f.name.trim() || !f.from_email.includes("@") || save.isPending}
        onClick={() => save.mutate()}>Save account</button></div>
  </Modal>;
}

function Domains({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const domains = useEmail<Domain[]>(businessId, "domains", "domains");
  const [domain, setDomain] = useState(""); const [selector, setSelector] = useState("default");
  const [err, setErr] = useState("");
  const add = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/email/domains`,
      { domain, dkim_selector: selector }),
    onSuccess: () => { setDomain(""); qc.invalidateQueries({ queryKey: ["email"] }); },
    onError: e => setErr(e instanceof Error ? e.message : "Failed") });
  const check = useMutation({
    mutationFn: (id: string) =>
      api.post(`/api/v1/businesses/${businessId}/email/domains/${id}/check-dns`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email"] }) });
  const del = useMutation({
    mutationFn: (id: string) => api.del(`/api/v1/businesses/${businessId}/email/domains/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email"] }) });
  return <div>
    <p className="text-sm text-[#555] mb-3">SPF / DKIM / DMARC checklist for sending domains.
      Run the DNS check after publishing records with your provider.</p>
    <div className="card p-4 mb-3 flex flex-wrap gap-2 items-end">
      <Field label="Domain"><input className="input !w-64" value={domain}
        onChange={e => setDomain(e.target.value)} placeholder="outreach.example.com" /></Field>
      <Field label="DKIM selector"><input className="input !w-36" value={selector}
        onChange={e => setSelector(e.target.value)} /></Field>
      <button className="btn-primary text-sm" disabled={!domain || add.isPending}
        onClick={() => add.mutate()}>Add domain</button>
      {err && <span className="text-sm text-[#B91C1C]">{err}</span>}
    </div>
    {!domains.data?.length
      ? <div className="card p-10 text-center text-sm text-[#555]">No domains yet.</div>
      : <div className="space-y-3">{domains.data.map(d =>
        <div key={d.id} className="card p-4">
          <div className="flex flex-wrap gap-3 items-center">
            <ShieldCheck className="text-[#00B14F]" size={20} />
            <div className="flex-1 min-w-[200px] font-semibold">{d.domain}
              <span className="text-xs text-[#777] font-normal"> · selector {d.dkim_selector}
              {d.last_checked_at ? ` · checked ${new Date(d.last_checked_at).toLocaleString()}` : ""}</span></div>
            <span className="text-xs font-semibold">SPF <Badge s={d.spf_status} /></span>
            <span className="text-xs font-semibold">DKIM <Badge s={d.dkim_status} /></span>
            <span className="text-xs font-semibold">DMARC <Badge s={d.dmarc_status} /></span>
            <button className="btn-ghost text-sm" disabled={check.isPending}
              onClick={() => check.mutate(d.id)}>Check DNS</button>
            <button className="text-[#B91C1C]" aria-label="Delete domain"
              onClick={() => del.mutate(d.id)}><Trash2 size={17} /></button>
          </div>
          {(d.spf_record || d.dmarc_record) &&
            <div className="text-xs text-[#555] mt-2 break-all">
              {d.spf_record && <div>SPF: {d.spf_record}</div>}
              {d.dmarc_record && <div>DMARC: {d.dmarc_record}</div>}</div>}
        </div>)}</div>}
  </div>;
}

/* ---------------- Suppression & analytics ---------------- */
function Suppressions({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const rows = useEmail<Suppression[]>(businessId, "suppressions", "suppressions");
  const [email, setEmail] = useState(""); const [err, setErr] = useState("");
  const add = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/email/suppressions`,
      { email, reason: "manual" }),
    onSuccess: () => { setEmail(""); qc.invalidateQueries({ queryKey: ["email"] }); },
    onError: e => setErr(e instanceof Error ? e.message : "Failed") });
  const del = useMutation({
    mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/email/suppressions/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["email"] }),
    onError: e => setErr(e instanceof Error ? e.message : "Failed") });
  return <div>
    <p className="text-sm text-[#555] mb-3">Checked before every send. Unsubscribe and
      complaint entries cannot be removed.</p>
    <div className="card p-4 mb-3 flex flex-wrap gap-2 items-end">
      <Field label="Suppress email"><input className="input !w-72" value={email}
        onChange={e => setEmail(e.target.value)} placeholder="person@example.com" /></Field>
      <button className="btn-primary text-sm" disabled={!email.includes("@") || add.isPending}
        onClick={() => add.mutate()}>Suppress</button>
      {err && <span className="text-sm text-[#B91C1C]">{err}</span>}
    </div>
    {!rows.data?.length
      ? <div className="card p-10 text-center text-sm text-[#555]">Suppression list is empty.</div>
      : <div className="card overflow-x-auto"><table className="w-full text-[13px] min-w-[640px]">
          <thead><tr className="text-left text-[#777] border-b border-[#E5E7EB]">
            <th className="p-3">Email</th><th className="p-3">Reason</th>
            <th className="p-3">Since</th><th className="p-3" /></tr></thead>
          <tbody>{rows.data.map(r => <tr key={r.id} className="border-b border-[#F0F2F1]">
            <td className="p-3 font-medium">{r.email}</td>
            <td className="p-3"><Badge s={r.reason} /></td>
            <td className="p-3">{new Date(r.created_at).toLocaleDateString()}</td>
            <td className="p-3 text-right">
              {!["unsubscribe", "complaint"].includes(r.reason) &&
                <button className="text-[#B91C1C]" aria-label="Remove suppression"
                  onClick={() => del.mutate(r.id)}><Trash2 size={16} /></button>}</td>
          </tr>)}</tbody></table></div>}
  </div>;
}

function AnalyticsTab({ businessId }: { businessId: string }) {
  const data = useEmail<Analytics>(businessId, "analytics", "analytics");
  const queue = useEmail<{ stats: Record<string, number>;
    jobs: { id: string; type: string; status: string; run_at: string;
      attempts: number; last_error?: string }[] }>(businessId, "queue", "queue");
  if (data.isLoading) return <div className="card p-8 text-center text-sm text-[#777]">Loading…</div>;
  if (data.error || !data.data) return <div className="card p-8 text-center text-sm text-[#B91C1C]">
    {(data.error as Error)?.message || "Analytics unavailable"}</div>;
  const t = data.data.totals;
  const kpis = [["Sent", t.sent], ["Delivered", t.delivered],
    ["Opened", `${t.opened} (${t.open_rate}%)`], ["Clicked", `${t.clicked} (${t.click_rate}%)`],
    ["Replied", `${t.replied} (Phase 8)`], ["Bounced", t.bounced],
    ["Unsubscribed", data.data.unsubscribed], ["Skipped (suppression)", t.skipped]];
  return <div className="space-y-4">
    <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">{kpis.map(([k, v]) =>
      <div key={String(k)} className="card p-4">
        <div className="text-xs font-semibold uppercase tracking-wide text-[#777]">{k}</div>
        <div className="text-2xl font-semibold mt-1 tabular-nums">{v}</div></div>)}</div>
    <div className="grid lg:grid-cols-2 gap-4">
      <div className="card p-4"><h3 className="font-semibold mb-2">Campaigns</h3>
        {data.data.campaigns.length ? data.data.campaigns.map(c =>
          <div key={c.id} className="py-2 border-b border-[#F0F2F1] text-sm">
            <span className="font-medium">{c.name}</span> <Badge s={c.status} />
            <div><StatsLine s={c} /></div></div>)
          : <p className="text-sm text-[#777]">No campaigns yet.</p>}</div>
      <div className="card p-4"><h3 className="font-semibold mb-2">Sequences</h3>
        {data.data.sequences.length ? data.data.sequences.map(s =>
          <div key={s.id} className="py-2 border-b border-[#F0F2F1] text-sm">
            <span className="font-medium">{s.name}</span> <Badge s={s.status} />
            <div><StatsLine s={s} /></div></div>)
          : <p className="text-sm text-[#777]">No sequences yet.</p>}</div>
      <div className="card p-4"><h3 className="font-semibold mb-2">Sending accounts</h3>
        {data.data.accounts.map(a =>
          <div key={a.id} className="py-2 border-b border-[#F0F2F1] text-sm">
            <span className="font-medium">{a.name}</span> · {a.from_email}
            <div className="text-xs text-[#555]">today {a.sent_today}/{a.effective_daily_cap} ·
              sent {a.sent} · opened {a.opened} · clicked {a.clicked} · bounced {a.bounced}</div>
          </div>)}</div>
      <div className="card p-4"><h3 className="font-semibold mb-2">Queue</h3>
        <div className="text-sm mb-2">{Object.entries(data.data.queue)
          .map(([k, v]) => `${k} ${v}`).join(" · ")}</div>
        {(queue.data?.jobs || []).slice(0, 8).map(j =>
          <div key={j.id} className="py-1.5 border-b border-[#F0F2F1] text-[13px] flex gap-2">
            <Badge s={j.status} /><span className="flex-1">{j.type}</span>
            <span className="text-[#777]">{new Date(j.run_at).toLocaleString()}
              {j.last_error ? ` · ${j.last_error}` : ""}</span></div>)}
      </div>
    </div>
  </div>;
}
