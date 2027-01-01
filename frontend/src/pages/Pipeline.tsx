import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Check, GripVertical, List, Plus, Search, Settings2, SquareKanban, Trash2, X } from "lucide-react";
import { api, type Member } from "../lib/api";
import { useAuth } from "../lib/auth";
import type { Contact } from "./Contacts";

export type Product = { id: string; name: string; description?: string; product_type: string;
  pricing_model: string; price_minor: number; currency: string; setup_fee_minor: number;
  trial_days: number; vat_rate_bps: number; is_active: boolean; external_price_id?: string };
export type Stage = { id: string; name: string; color: string; sort_order: number;
  probability: number; is_won: boolean; is_lost: boolean; stale_after_days?: number; deal_count: number };
export type PipelineT = { id: string; name: string; description?: string; is_default: boolean;
  status: string; stages: Stage[] };
export type LineItem = { id?: string; product_id?: string; name: string; quantity: number;
  unit_price_minor: number; currency: string; interval: string; discount_percent: number;
  setup_fee_minor: number; trial_days: number };
export type Deal = { id: string; business_id: string; pipeline_id: string; stage_id: string;
  stage_name?: string; contact_business_id?: string; contact_name?: string; company_id?: string;
  company_name?: string; company_role?: string; lead_score?: number; owner_user_id?: string;
  owner_name?: string; title: string; status: string; currency: string; probability: number;
  source?: string; next_action?: string; next_action_date?: string; days_in_stage: number;
  is_stale: boolean; exit_category?: string; subscription_status?: string; project_status?: string;
  tags: { id: string; name: string; color: string }[]; line_items: LineItem[];
  one_time_minor: number; setup_fee_minor: number; mrr_minor: number; first_year_minor: number;
  history?: { id: string; from_stage_name?: string; to_stage_name?: string; note?: string; created_at: string }[];
  notes?: { id: string; body: string; created_at: string }[];
  activities?: { id: string; activity_type: string; title: string; due_at?: string; completed_at?: string }[];
  exits?: { id: string; exit_type: string; exit_stage_name?: string; reason_name?: string;
    category: string; note?: string; competitor?: string; created_at: string }[] };
type Board = { pipeline: PipelineT; columns: (Stage & { deals: Deal[]; count: number;
  mrr_minor: number; one_time_minor: number })[] };
type ExitReason = { id: string; name: string; category: string };
type CompanyLite = { id: string; name: string };

export const money = (minor: number, currency = "EUR") =>
  new Intl.NumberFormat(undefined, { style: "currency", currency, maximumFractionDigits: minor % 100 ? 2 : 0 })
    .format(minor / 100);
const initials = (name?: string) => (name || "?").split(" ").map(w => w[0]).slice(0, 2).join("").toUpperCase();
const STAGE_COLORS = ["#9CA3AF", "#3B82F6", "#06B6D4", "#F59E0B", "#8B5CF6", "#14B8A6", "#00B14F", "#DC2626", "#EC4899", "#6366F1"];

function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void;
  children: React.ReactNode; wide?: boolean }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4" role="dialog" aria-modal="true" aria-label={title}>
    <div className={`bg-white rounded-[20px] w-full ${wide ? "max-w-3xl" : "max-w-lg"} max-h-[90dvh] overflow-y-auto p-6`}>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>{children}</div></div>;
}
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block"><span className="block text-[13px] font-medium mb-1.5">{label}</span>{children}</label>;
}
function ErrorBox({ error }: { error: unknown }) {
  return error ? <div className="card p-4 text-sm text-[#B91C1C] bg-[#FEF2F2] mb-4">
    {error instanceof Error ? error.message : "Something went wrong"}</div> : null;
}
const statusBadge = (s: string) => s === "won" ? "bg-[#E3FAF5] text-[#007A38]"
  : s === "lost" || s === "disqualified" ? "bg-[#FEE2E2] text-[#B91C1C]"
  : s === "archived" ? "bg-[#F0F2F1] text-[#555]" : "bg-[#DBEAFE] text-[#1D4ED8]";

function LineItemsEditor({ businessId, items, setItems, currency }: { businessId: string;
  items: LineItem[]; setItems: (v: LineItem[]) => void; currency: string }) {
  const products = useQuery({ queryKey: ["products", businessId],
    queryFn: () => api.get<Product[]>(`/api/v1/businesses/${businessId}/products`) });
  const addProduct = (id: string) => {
    const p = products.data?.find(x => x.id === id); if (!p) return;
    setItems([...items, { product_id: p.id, name: p.name, quantity: 1,
      unit_price_minor: p.price_minor, currency: p.currency, interval: p.pricing_model,
      discount_percent: 0, setup_fee_minor: p.setup_fee_minor, trial_days: p.trial_days }]);
  };
  const patch = (i: number, v: Partial<LineItem>) =>
    setItems(items.map((it, idx) => idx === i ? { ...it, ...v } : it));
  const totals = useMemo(() => {
    let one = 0, setup = 0, mrr = 0;
    for (const it of items) {
      const net = Math.round(it.quantity * it.unit_price_minor * (100 - it.discount_percent) / 100);
      setup += it.quantity * it.setup_fee_minor;
      if (it.interval === "monthly") mrr += net;
      else if (it.interval === "yearly") mrr += Math.round(net / 12);
      else one += net;
    }
    return { one, setup, mrr };
  }, [items]);
  return <div>
    <div className="flex gap-2 mb-2">
      <select aria-label="Add product" className="input flex-1" value=""
        onChange={e => addProduct(e.target.value)}>
        <option value="">Add product / plan…</option>
        {products.data?.map(p => <option key={p.id} value={p.id}>
          {p.name} — {money(p.price_minor, p.currency)}/{p.pricing_model}</option>)}
      </select>
      <button type="button" className="btn-ghost text-sm shrink-0" onClick={() => setItems([...items,
        { name: "", quantity: 1, unit_price_minor: 0, currency, interval: "one_time",
          discount_percent: 0, setup_fee_minor: 0, trial_days: 0 }])}>Custom item</button>
    </div>
    <div className="space-y-2">
      {items.map((it, i) => <div key={i} className="border border-[#E5E7EB] rounded-xl p-3 grid grid-cols-2 sm:grid-cols-6 gap-2 items-end">
        <div className="col-span-2"><Field label="Item">
          <input className="input" value={it.name} onChange={e => patch(i, { name: e.target.value })} /></Field></div>
        <Field label="Qty"><input type="number" min={1} className="input" value={it.quantity}
          onChange={e => patch(i, { quantity: Math.max(1, Number(e.target.value) || 1) })} /></Field>
        <Field label="Price"><input type="number" min={0} step="0.01" className="input"
          value={it.unit_price_minor / 100}
          onChange={e => patch(i, { unit_price_minor: Math.round((Number(e.target.value) || 0) * 100) })} /></Field>
        <Field label="Interval"><select className="input" value={it.interval}
          onChange={e => patch(i, { interval: e.target.value })}>
          {["one_time", "monthly", "yearly", "hourly", "usage"].map(v => <option key={v}>{v}</option>)}
        </select></Field>
        <div className="flex items-end gap-1">
          <Field label="Disc %"><input type="number" min={0} max={100} className="input" value={it.discount_percent}
            onChange={e => patch(i, { discount_percent: Math.min(100, Math.max(0, Number(e.target.value) || 0)) })} /></Field>
          <button type="button" aria-label="Remove item" className="p-2 text-[#B91C1C]"
            onClick={() => setItems(items.filter((_, idx) => idx !== i))}><Trash2 size={16} /></button>
        </div>
        <div className="col-span-full text-xs text-[#777]">Setup {money(it.setup_fee_minor, currency)}
          {it.trial_days ? ` · ${it.trial_days}-day trial` : ""}</div>
      </div>)}
      {!items.length && <div className="text-sm text-[#777]">No line items yet — add a product or custom item.</div>}
    </div>
    <div className="flex flex-wrap gap-2 mt-3 text-sm font-semibold">
      <span className="px-3 py-1.5 rounded-full bg-[#E3FAF5] text-[#007A38]">{money(totals.mrr, currency)} MRR</span>
      <span className="px-3 py-1.5 rounded-full bg-[#F0F2F1]">{money(totals.one + totals.setup, currency)} one-time
        {totals.setup ? ` (incl. ${money(totals.setup, currency)} setup)` : ""}</span>
    </div>
  </div>;
}

export function DealForm({ businessId, pipeline, presetContactId, onDone }: { businessId: string;
  pipeline?: PipelineT; presetContactId?: string; onDone: () => void }) {
  const qc = useQueryClient();
  const pipelines = useQuery({ queryKey: ["pipelines", businessId],
    queryFn: () => api.get<PipelineT[]>(`/api/v1/businesses/${businessId}/pipelines`) });
  const contacts = useQuery({ queryKey: ["contacts", businessId],
    queryFn: () => api.get<Contact[]>(`/api/v1/businesses/${businessId}/contacts`) });
  const companies = useQuery({ queryKey: ["companies", businessId],
    queryFn: () => api.get<CompanyLite[]>(`/api/v1/businesses/${businessId}/companies`) });
  const [pipelineId, setPipelineId] = useState(pipeline?.id || "");
  const activePipeline = pipelines.data?.find(p => p.id === (pipelineId || pipeline?.id))
    || pipelines.data?.find(p => p.is_default) || pipelines.data?.[0];
  const [f, setF] = useState({ title: "", stage_id: "", contact_business_id: presetContactId || "",
    company_id: "", source: "", next_action: "", next_action_date: "", expected_close_date: "" });
  const [items, setItems] = useState<LineItem[]>([]);
  const save = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/deals`, {
      title: f.title, pipeline_id: activePipeline!.id,
      stage_id: f.stage_id || activePipeline!.stages[0]?.id,
      contact_business_id: f.contact_business_id || undefined,
      company_id: f.company_id || undefined, source: f.source || undefined,
      next_action: f.next_action || undefined,
      next_action_date: f.next_action_date ? new Date(f.next_action_date).toISOString() : undefined,
      expected_close_date: f.expected_close_date ? new Date(f.expected_close_date).toISOString() : undefined,
      currency: "EUR",
      line_items: items.map(({ id, currency, ...rest }) => rest),
    }),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["board"] });
      qc.invalidateQueries({ queryKey: ["deals"] }); onDone(); },
  });
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.value });
  if (pipelines.isLoading) return <div className="text-sm text-[#777]">Loading pipelines…</div>;
  if (!activePipeline) return <div className="text-sm text-[#555]">
    No pipeline yet. Create one from the Pipeline page first.</div>;
  return <form onSubmit={e => { e.preventDefault(); save.mutate(); }} className="space-y-4">
    <ErrorBox error={save.error} />
    <Field label="Deal title *"><input required className="input" value={f.title} onChange={set("title")}
      placeholder="Al-Noor Mosque — Majlis" /></Field>
    <div className="grid sm:grid-cols-2 gap-4">
      <Field label="Pipeline"><select className="input" value={activePipeline.id}
        onChange={e => { setPipelineId(e.target.value); setF({ ...f, stage_id: "" }); }}>
        {pipelines.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}</select></Field>
      <Field label="Stage"><select className="input" value={f.stage_id || activePipeline.stages[0]?.id || ""}
        onChange={set("stage_id")}>
        {activePipeline.stages.filter(s => !s.is_lost).map(s =>
          <option key={s.id} value={s.id}>{s.name}</option>)}</select></Field>
      <Field label="Contact"><select className="input" value={f.contact_business_id} onChange={set("contact_business_id")}>
        <option value="">No contact</option>
        {contacts.data?.map(c => <option key={c.id} value={c.id}>
          {c.name}{c.company_name ? ` · ${c.company_name}` : ""}</option>)}</select></Field>
      <Field label="Company"><select className="input" value={f.company_id} onChange={set("company_id")}>
        <option value="">No company</option>
        {companies.data?.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
      <Field label="Source"><input className="input" value={f.source} onChange={set("source")}
        placeholder="cold_email" /></Field>
      <Field label="Expected close"><input type="date" className="input"
        value={f.expected_close_date} onChange={set("expected_close_date")} /></Field>
      <Field label="Next action"><input className="input" value={f.next_action} onChange={set("next_action")} /></Field>
      <Field label="Next action date"><input type="datetime-local" className="input"
        value={f.next_action_date} onChange={set("next_action_date")} /></Field>
    </div>
    <div><div className="text-[13px] font-medium mb-1.5">Products / line items</div>
      <LineItemsEditor businessId={businessId} items={items} setItems={setItems} currency="EUR" /></div>
    <div className="flex justify-end gap-2">
      <button type="button" className="btn-ghost text-sm" onClick={onDone}>Cancel</button>
      <button className="btn-primary text-sm" disabled={save.isPending || !f.title.trim()}>
        {save.isPending ? "Creating…" : "Create deal"}</button>
    </div>
  </form>;
}

function ExitModal({ businessId, deal, exitType, targetStageId, onClose, onDone }: {
  businessId: string; deal: Deal; exitType: string; targetStageId?: string;
  onClose: () => void; onDone: () => void }) {
  const qc = useQueryClient();
  const reasons = useQuery({ queryKey: ["exit-reasons", businessId],
    queryFn: () => api.get<ExitReason[]>(`/api/v1/businesses/${businessId}/exit-reasons`) });
  const [reasonId, setReasonId] = useState("");
  const [note, setNote] = useState(""); const [competitor, setCompetitor] = useState("");
  const [followUp, setFollowUp] = useState("");
  const save = useMutation({
    mutationFn: () => {
      const exit = { exit_type: exitType, reason_id: reasonId || undefined,
        note: note || undefined, competitor: competitor || undefined,
        follow_up_date: followUp ? new Date(followUp).toISOString() : undefined };
      return targetStageId
        ? api.post(`/api/v1/businesses/${businessId}/deals/${deal.id}/move`,
            { stage_id: targetStageId, exit })
        : api.post(`/api/v1/businesses/${businessId}/deals/${deal.id}/exit`, exit);
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["board"] });
      qc.invalidateQueries({ queryKey: ["deals"] }); qc.invalidateQueries({ queryKey: ["deal"] }); onDone(); },
  });
  return <Modal title={`Mark ${exitType}: ${deal.title}`} onClose={onClose}>
    <form onSubmit={e => { e.preventDefault(); save.mutate(); }} className="space-y-4">
      <ErrorBox error={save.error} />
      <p className="text-sm text-[#555]">A reason is required — it feeds the funnel
        lost-reason analysis and AI rejection summary.</p>
      <Field label="Reason *"><select required className="input" value={reasonId}
        onChange={e => setReasonId(e.target.value)}>
        <option value="">Select a reason…</option>
        {reasons.data?.map(r => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select></Field>
      <Field label="Note"><textarea className="input !h-20 py-2" value={note}
        onChange={e => setNote(e.target.value)} placeholder="What did they say?" /></Field>
      <div className="grid sm:grid-cols-2 gap-4">
        <Field label="Competitor"><input className="input" value={competitor}
          onChange={e => setCompetitor(e.target.value)} /></Field>
        <Field label="Follow-up / retry date"><input type="date" className="input"
          value={followUp} onChange={e => setFollowUp(e.target.value)} /></Field>
      </div>
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm !bg-[#DC2626] hover:!bg-[#B91C1C]"
          disabled={!reasonId || save.isPending}>Mark {exitType}</button>
      </div>
    </form>
  </Modal>;
}

function DealDrawer({ businessId, dealId, pipeline, onClose }: { businessId: string;
  dealId: string; pipeline?: PipelineT; onClose: () => void }) {
  const qc = useQueryClient();
  const deal = useQuery({ queryKey: ["deal", businessId, dealId],
    queryFn: () => api.get<Deal>(`/api/v1/businesses/${businessId}/deals/${dealId}`) });
  const members = useQuery({ queryKey: ["members", businessId],
    queryFn: () => api.members(businessId) });
  const [items, setItems] = useState<LineItem[] | null>(null);
  const [note, setNote] = useState(""); const [activity, setActivity] = useState("");
  const [exitType, setExitType] = useState<string | null>(null);
  const invalidate = () => { qc.invalidateQueries({ queryKey: ["deal"] });
    qc.invalidateQueries({ queryKey: ["board"] }); qc.invalidateQueries({ queryKey: ["deals"] }); };
  const patch = useMutation({ mutationFn: (body: Record<string, unknown>) =>
      api.patch<Deal>(`/api/v1/businesses/${businessId}/deals/${dealId}`, body),
    onSuccess: () => { setItems(null); invalidate(); } });
  const move = useMutation({ mutationFn: (stageId: string) =>
      api.post(`/api/v1/businesses/${businessId}/deals/${dealId}/move`, { stage_id: stageId }),
    onSuccess: invalidate });
  const reopen = useMutation({ mutationFn: () =>
      api.post(`/api/v1/businesses/${businessId}/deals/${dealId}/reopen`, {}),
    onSuccess: invalidate });
  const addNote = useMutation({ mutationFn: () =>
      api.post(`/api/v1/businesses/${businessId}/deals/${dealId}/notes`, { body: note }),
    onSuccess: () => { setNote(""); invalidate(); } });
  const addActivity = useMutation({ mutationFn: () =>
      api.post(`/api/v1/businesses/${businessId}/deals/${dealId}/activities`,
        { activity_type: "follow_up", title: activity }),
    onSuccess: () => { setActivity(""); invalidate(); } });
  const [projectMsg, setProjectMsg] = useState("");
  const createProject = useMutation({
    mutationFn: () => api.post<any>(
      `/api/v1/businesses/${businessId}/projects/from-deal/${dealId}`, {}),
    onSuccess: (proj) => { setProjectMsg(`Project created: ${proj.name}`);
      qc.invalidateQueries({ queryKey: ["projects"] }); invalidate(); },
    onError: (e) => setProjectMsg(e instanceof Error ? e.message : "Failed") });
  const complete = useMutation({ mutationFn: (id: string) =>
      api.post(`/api/v1/businesses/${businessId}/deals/${dealId}/activities/${id}/complete`),
    onSuccess: invalidate });
  const d = deal.data;
  return <div className="fixed inset-0 z-30 bg-black/45" role="dialog" aria-modal="true" aria-label="Deal detail">
    <div className="absolute right-0 top-0 h-full w-full sm:w-[560px] bg-white overflow-y-auto p-6">
      <div className="flex items-start justify-between gap-3 mb-4">
        <div><h2 className="text-lg font-semibold">{d?.title || "Loading…"}</h2>
          {d && <div className="text-sm text-[#555]">{[d.company_name, d.contact_name].filter(Boolean).join(" · ")}</div>}</div>
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>
      <ErrorBox error={deal.error || patch.error || move.error} />
      {deal.isLoading && <div className="text-sm text-[#777]">Loading deal…</div>}
      {d && <div className="space-y-5">
        <div className="flex flex-wrap gap-2 items-center">
          <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${statusBadge(d.status)}`}>{d.status}</span>
          <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">
            {money(d.mrr_minor, d.currency)} MRR</span>
          <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#F0F2F1]">
            {money(d.one_time_minor + d.setup_fee_minor, d.currency)} one-time</span>
          <span className="text-xs text-[#777]">First year {money(d.first_year_minor, d.currency)} ·
            {" "}{d.days_in_stage}d in stage{d.is_stale ? " · stale" : ""}</span>
          {d.subscription_status && <span className="text-xs text-[#555]">
            Subscription: {d.subscription_status.replace("_", " ")}</span>}
          {d.project_status && <span className="text-xs text-[#555]">
            Project: {d.project_status.replace("_", " ")}</span>}
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Field label="Stage"><select className="input" value={d.stage_id}
            onChange={e => { const s = pipeline?.stages.find(x => x.id === e.target.value);
              if (s?.is_lost) setExitType("lost"); else move.mutate(e.target.value); }}>
            {pipeline?.stages.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select></Field>
          <Field label="Owner"><select className="input" value={d.owner_user_id || ""}
            onChange={e => patch.mutate({ owner_user_id: e.target.value || undefined })}>
            <option value="">Unassigned</option>
            {members.data?.map((m: Member) => <option key={m.user_id} value={m.user_id}>{m.name}</option>)}
          </select></Field>
          <Field label="Next action"><input className="input" defaultValue={d.next_action || ""}
            onBlur={e => e.target.value !== (d.next_action || "") &&
              patch.mutate({ next_action: e.target.value })} /></Field>
          <Field label="Next action date"><input type="datetime-local" className="input"
            defaultValue={d.next_action_date ? d.next_action_date.slice(0, 16) : ""}
            onBlur={e => e.target.value && patch.mutate({
              next_action_date: new Date(e.target.value).toISOString() })} /></Field>
        </div>
        <div>
          <div className="text-[13px] font-medium mb-1.5">Line items (price snapshots)</div>
          <LineItemsEditor businessId={businessId} items={items ?? d.line_items}
            setItems={setItems} currency={d.currency} />
          {items && <button className="btn-primary text-sm mt-3" disabled={patch.isPending}
            onClick={() => patch.mutate({ line_items: items.map(({ id, currency, ...rest }) => rest) })}>
            Save line items</button>}
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <button className="btn-primary text-sm" disabled={createProject.isPending}
            onClick={() => createProject.mutate()}>
            Create project from deal</button>
          {projectMsg && <span className="text-sm text-[#007A38]">{projectMsg}</span>}
        </div>
        <div className="flex flex-wrap gap-2">
          {d.status === "open" && <>
            <button className="btn-ghost text-sm text-[#B91C1C]" onClick={() => setExitType("lost")}>Mark lost</button>
            <button className="btn-ghost text-sm" onClick={() => setExitType("disqualified")}>Disqualify</button>
            <button className="btn-ghost text-sm" onClick={() => setExitType("archived")}>Archive</button>
            <button className="btn-ghost text-sm text-[#B91C1C]" onClick={() => setExitType("deleted")}>Delete</button>
          </>}
          {d.status !== "open" && <button className="btn-primary text-sm"
            onClick={() => reopen.mutate()}>Reopen deal</button>}
        </div>
        {!!d.exits?.length && <div><h3 className="font-semibold text-sm mb-2">Exit history</h3>
          <div className="space-y-2">{d.exits.map(e => <div key={e.id}
            className="border border-[#E5E7EB] rounded-xl p-3 text-sm">
            <span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${statusBadge(e.exit_type)}`}>{e.exit_type}</span>
            {" "}<b>{e.reason_name}</b> <span className="text-[#777]">from {e.exit_stage_name} ·
            {" "}{new Date(e.created_at).toLocaleDateString()}</span>
            {e.note && <div className="text-[#555] mt-1">{e.note}</div>}
            {e.competitor && <div className="text-[#555]">Competitor: {e.competitor}</div>}
          </div>)}</div></div>}
        <div><h3 className="font-semibold text-sm mb-2">Activities</h3>
          <div className="flex gap-2 mb-2">
            <input className="input flex-1" placeholder="Add follow-up…" value={activity}
              onChange={e => setActivity(e.target.value)} />
            <button className="btn-ghost text-sm" disabled={!activity.trim()}
              onClick={() => addActivity.mutate()}>Add</button>
          </div>
          {d.activities?.map(a => <div key={a.id} className="flex items-center gap-2 text-sm py-1">
            <button aria-label="Complete activity" disabled={!!a.completed_at}
              className={`w-5 h-5 rounded-full border grid place-items-center ${a.completed_at ? "bg-[#00B14F] text-white border-[#00B14F]" : "border-[#C9C9C9]"}`}
              onClick={() => complete.mutate(a.id)}>{a.completed_at && <Check size={12} />}</button>
            <span className={a.completed_at ? "line-through text-[#777]" : ""}>{a.title}</span>
            {a.due_at && <span className="text-xs text-[#777]">{new Date(a.due_at).toLocaleString()}</span>}
          </div>)}
        </div>
        <div><h3 className="font-semibold text-sm mb-2">Notes</h3>
          <textarea className="input !h-20 py-2" placeholder="Add a note…" value={note}
            onChange={e => setNote(e.target.value)} />
          <div className="flex justify-end mt-2"><button className="btn-ghost text-sm"
            disabled={!note.trim()} onClick={() => addNote.mutate()}>Add note</button></div>
          {d.notes?.map(n => <div key={n.id} className="border border-[#E5E7EB] rounded-xl p-3 text-sm mt-2">
            {n.body}<div className="text-xs text-[#777] mt-1">{new Date(n.created_at).toLocaleString()}</div></div>)}
        </div>
        <div><h3 className="font-semibold text-sm mb-2">Stage history</h3>
          <div className="space-y-1.5 text-sm">
            {d.history?.map(h => <div key={h.id} className="flex gap-2">
              <span className="w-2 h-2 rounded-full bg-[#00B14F] mt-1.5 shrink-0" />
              <span>{h.from_stage_name ? `${h.from_stage_name} → ` : ""}{h.to_stage_name}
                {h.note ? ` · ${h.note}` : ""}
                <span className="text-xs text-[#777]"> · {new Date(h.created_at).toLocaleString()}</span></span>
            </div>)}
          </div></div>
      </div>}
      {exitType && d && <ExitModal businessId={businessId} deal={d} exitType={exitType}
        targetStageId={exitType === "lost" ? pipeline?.stages.find(s => s.is_lost)?.id : undefined}
        onClose={() => setExitType(null)} onDone={() => setExitType(null)} />}
    </div>
  </div>;
}

function DealCard({ deal, onOpen }: { deal: Deal; onOpen: () => void }) {
  const overdue = deal.next_action_date && deal.status === "open" &&
    new Date(deal.next_action_date) < new Date();
  return <div draggable onDragStart={e => e.dataTransfer.setData("text/deal-id", deal.id)}
    onClick={onOpen} role="button" tabIndex={0}
    onKeyDown={e => e.key === "Enter" && onOpen()}
    className="bg-white border border-[#E5E7EB] rounded-2xl p-3.5 mb-2.5 cursor-grab hover:border-[#00B14F] shadow-[0_1px_2px_rgba(15,23,42,.05)]">
    <div className="flex items-start gap-1.5">
      <GripVertical size={14} className="text-[#C9C9C9] mt-0.5 shrink-0" />
      <div className="flex-1 min-w-0">
        <div className="font-semibold text-sm truncate">{deal.company_name || deal.title}</div>
        {deal.contact_name && <div className="text-xs text-[#555] truncate">
          {deal.contact_name}{deal.company_role ? ` · ${deal.company_role}` : ""}</div>}
      </div>
      {deal.status !== "open" && <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${statusBadge(deal.status)}`}>
        {deal.status}</span>}
    </div>
    <div className="flex flex-wrap gap-1 mt-2">
      {deal.line_items.slice(0, 3).map((li, i) => <span key={i}
        className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#E3FAF5] text-[#007A38]">
        {li.name} {money(li.unit_price_minor, deal.currency)}
        {li.interval === "monthly" ? "/mo" : li.interval === "yearly" ? "/yr" : ""}</span>)}
      {(deal.one_time_minor + deal.setup_fee_minor) > 0 && <span
        className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#F0F2F1] text-[#555]">
        {money(deal.one_time_minor + deal.setup_fee_minor, deal.currency)} one-time</span>}
    </div>
    <div className="flex items-center gap-2 mt-2.5 text-xs text-[#555]">
      <span className="w-6 h-6 rounded-full bg-[#2E2E2E] text-white grid place-items-center text-[10px] font-bold shrink-0">
        {initials(deal.owner_name)}</span>
      {deal.next_action && <span className={`truncate ${overdue ? "text-[#B91C1C] font-semibold" : ""}`}>
        <CalendarClock size={12} className="inline mr-1" />{deal.next_action}
        {deal.next_action_date ? ` · ${new Date(deal.next_action_date).toLocaleDateString()}` : ""}</span>}
      <span className="ml-auto shrink-0">{deal.days_in_stage}d{deal.is_stale ? " · stale" : ""}</span>
      {deal.lead_score != null && <span className="px-2 py-0.5 rounded-full bg-[#E3FAF5] text-[#007A38] font-semibold shrink-0">
        Lead {deal.lead_score}</span>}
    </div>
  </div>;
}

function StageManager({ businessId, pipeline, onClose }: { businessId: string;
  pipeline: PipelineT; onClose: () => void }) {
  const qc = useQueryClient();
  const [newStage, setNewStage] = useState("");
  const [moveTargets, setMoveTargets] = useState<Record<string, string>>({});
  const reasons = useQuery({ queryKey: ["exit-reasons", businessId],
    queryFn: () => api.get<ExitReason[]>(`/api/v1/businesses/${businessId}/exit-reasons`) });
  const [newReason, setNewReason] = useState(""); const [newCategory, setNewCategory] = useState("other");
  const invalidate = () => { qc.invalidateQueries({ queryKey: ["pipelines"] });
    qc.invalidateQueries({ queryKey: ["board"] }); qc.invalidateQueries({ queryKey: ["exit-reasons"] }); };
  const mut = useMutation({ mutationFn: (fn: () => Promise<unknown>) => fn(), onSuccess: invalidate });
  const stages = pipeline.stages;
  const reorder = (idx: number, dir: number) => {
    const ids = stages.map(s => s.id);
    const j = idx + dir; if (j < 0 || j >= ids.length) return;
    [ids[idx], ids[j]] = [ids[j], ids[idx]];
    mut.mutate(() => api.post(
      `/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/stages/reorder`, { stage_ids: ids }));
  };
  return <Modal title={`Manage stages — ${pipeline.name}`} onClose={onClose} wide>
    <ErrorBox error={mut.error} />
    <div className="space-y-2 mb-5">
      {stages.map((s, idx) => <div key={s.id}
        className="flex flex-wrap items-center gap-2 border border-[#E5E7EB] rounded-xl p-2.5">
        <span className="w-3 h-3 rounded-full shrink-0" style={{ background: s.color }} />
        <input className="input !w-44" defaultValue={s.name} aria-label="Stage name"
          onBlur={e => e.target.value && e.target.value !== s.name && mut.mutate(() =>
            api.patch(`/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/stages/${s.id}`,
              { name: e.target.value }))} />
        <select aria-label="Stage color" className="input !w-28" value={s.color}
          onChange={e => mut.mutate(() => api.patch(
            `/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/stages/${s.id}`,
            { color: e.target.value }))}>
          {STAGE_COLORS.map(c => <option key={c} value={c}>{c}</option>)}
        </select>
        <label className="text-xs text-[#555]">Prob %
          <input type="number" min={0} max={100} className="input !w-20 ml-1" defaultValue={s.probability}
            onBlur={e => mut.mutate(() => api.patch(
              `/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/stages/${s.id}`,
              { probability: Math.min(100, Math.max(0, Number(e.target.value) || 0)) }))} /></label>
        <span className="text-xs text-[#777]">{s.deal_count} deals
          {s.is_won ? " · won" : ""}{s.is_lost ? " · lost" : ""}</span>
        <span className="ml-auto flex items-center gap-1">
          <button className="btn-ghost !px-2 text-sm" aria-label="Move stage up"
            onClick={() => reorder(idx, -1)}>↑</button>
          <button className="btn-ghost !px-2 text-sm" aria-label="Move stage down"
            onClick={() => reorder(idx, 1)}>↓</button>
          {s.deal_count > 0 && <select aria-label="Move deals to" className="input !w-36"
            value={moveTargets[s.id] || ""}
            onChange={e => setMoveTargets({ ...moveTargets, [s.id]: e.target.value })}>
            <option value="">Move deals to…</option>
            {stages.filter(x => x.id !== s.id).map(x =>
              <option key={x.id} value={x.id}>{x.name}</option>)}
          </select>}
          <button className="p-2 text-[#B91C1C]" aria-label={`Delete stage ${s.name}`}
            onClick={() => mut.mutate(() => api.del(
              `/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/stages/${s.id}` +
              (moveTargets[s.id] ? `?move_to_stage_id=${moveTargets[s.id]}` : "")))}>
            <Trash2 size={16} /></button>
        </span>
      </div>)}
    </div>
    <div className="flex gap-2 mb-6">
      <input className="input flex-1" placeholder="New stage name…" value={newStage}
        onChange={e => setNewStage(e.target.value)} />
      <button className="btn-primary text-sm" disabled={!newStage.trim()}
        onClick={() => mut.mutate(async () => {
          await api.post(`/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/stages`,
            { name: newStage, color: "#3B82F6", probability: 25 }); setNewStage(""); })}>
        Add stage</button>
    </div>
    <h3 className="font-semibold text-sm mb-2">Exit / rejection reasons</h3>
    <div className="flex flex-wrap gap-1.5 mb-3">
      {reasons.data?.map(r => <span key={r.id}
        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-full bg-[#F0F2F1] text-xs font-semibold">
        {r.name}
        <button aria-label={`Remove reason ${r.name}`} className="text-[#B91C1C]"
          onClick={() => mut.mutate(() =>
            api.del(`/api/v1/businesses/${businessId}/exit-reasons/${r.id}`))}><X size={12} /></button>
      </span>)}
    </div>
    <div className="flex flex-wrap gap-2">
      <input className="input flex-1 min-w-[180px]" placeholder="New reason…" value={newReason}
        onChange={e => setNewReason(e.target.value)} />
      <select className="input !w-44" value={newCategory} onChange={e => setNewCategory(e.target.value)}>
        {["price", "no_budget", "no_need", "timing", "competitor", "chose_alternative",
          "missing_feature", "no_reply", "not_interested", "wrong_fit", "trust_concern", "other"]
          .map(c => <option key={c} value={c}>{c.replace("_", " ")}</option>)}
      </select>
      <button className="btn-ghost text-sm" disabled={!newReason.trim()}
        onClick={() => mut.mutate(async () => {
          await api.post(`/api/v1/businesses/${businessId}/exit-reasons`,
            { name: newReason, category: newCategory }); setNewReason(""); })}>
        Add reason</button>
    </div>
  </Modal>;
}

export default function PipelinePage() {
  const { businessId, me } = useAuth();
  const qc = useQueryClient();
  const [params] = useSearchParams();
  const [pipelineId, setPipelineId] = useState(params.get("pipeline_id") || "");
  const stageFilter = params.get("stage_id") || "";
  const [view, setView] = useState<"board" | "list">("board");
  const [search, setSearch] = useState(""); const [owner, setOwner] = useState("");
  const [source, setSource] = useState(""); const [overdue, setOverdue] = useState(false);
  const [showCreate, setShowCreate] = useState(params.get("new") === "1");
  const [showStages, setShowStages] = useState(false);
  const [openDealId, setOpenDealId] = useState<string | null>(params.get("deal_id"));
  const [lostDrop, setLostDrop] = useState<{ deal: Deal; stageId: string } | null>(null);
  const [dropError, setDropError] = useState<unknown>(null);
  const isAll = businessId === "all";
  const pipelines = useQuery({ queryKey: ["pipelines", businessId], enabled: !isAll,
    queryFn: () => api.get<PipelineT[]>(`/api/v1/businesses/${businessId}/pipelines`) });
  const pipeline = pipelines.data?.find(p => p.id === pipelineId)
    || pipelines.data?.find(p => p.is_default) || pipelines.data?.[0];
  const members = useQuery({ queryKey: ["members", businessId], enabled: !isAll,
    queryFn: () => api.members(businessId) });
  const filterQs = new URLSearchParams({ ...(owner ? { owner_user_id: owner } : {}),
    ...(search ? { search } : {}), ...(source ? { source } : {}),
    ...(overdue ? { overdue: "true" } : {}) }).toString();
  const board = useQuery({ queryKey: ["board", businessId, pipeline?.id, filterQs],
    enabled: !isAll && !!pipeline,
    queryFn: () => api.get<Board>(
      `/api/v1/businesses/${businessId}/pipelines/${pipeline!.id}/board?${filterQs}`) });
  const createPipeline = useMutation({ mutationFn: (name: string) =>
      api.post<PipelineT>(`/api/v1/businesses/${businessId}/pipelines`, { name, stages: [
        { name: "New Lead", color: "#9CA3AF", probability: 10 },
        { name: "Contacted", color: "#3B82F6", probability: 20 },
        { name: "Replied", color: "#06B6D4", probability: 35 },
        { name: "Interested", color: "#F59E0B", probability: 50 },
        { name: "Demo Booked", color: "#8B5CF6", probability: 65 },
        { name: "Trial", color: "#14B8A6", probability: 80 },
        { name: "Proposal Sent", color: "#6366F1", probability: 85 },
        { name: "Negotiation", color: "#EC4899", probability: 90 },
        { name: "Won", color: "#00B14F", probability: 100, is_won: true },
        { name: "Lost", color: "#DC2626", probability: 0, is_lost: true }] }),
    onSuccess: p => { setPipelineId(p.id); qc.invalidateQueries({ queryKey: ["pipelines"] }); } });
  const moveDeal = async (dealId: string, stage: Stage) => {
    const key = ["board", businessId, pipeline?.id, filterQs];
    const snapshot = qc.getQueryData<Board>(key);
    const deal = snapshot?.columns.flatMap(c => c.deals).find(d => d.id === dealId);
    if (!deal || deal.stage_id === stage.id) return;
    if (stage.is_lost) { setLostDrop({ deal, stageId: stage.id }); return; }
    setDropError(null);
    // optimistic move with rollback on failure
    qc.setQueryData<Board>(key, old => old && { ...old, columns: old.columns.map(c => ({
      ...c, deals: c.id === stage.id ? [...c.deals, { ...deal, stage_id: stage.id }]
        : c.deals.filter(d => d.id !== dealId),
      count: c.id === stage.id ? c.count + 1 : c.deals.some(d => d.id === dealId) ? c.count - 1 : c.count })) });
    try {
      await api.post(`/api/v1/businesses/${businessId}/deals/${dealId}/move`, { stage_id: stage.id });
      qc.invalidateQueries({ queryKey: ["board"] }); qc.invalidateQueries({ queryKey: ["deals"] });
    } catch (e) { qc.setQueryData(key, snapshot); setDropError(e); }
  };
  const businessName = me?.memberships.find(m => m.business_id === businessId)?.business_name;
  if (isAll) return <div>
    <h1 className="text-[26px] font-semibold mb-1">Pipeline</h1>
    <div className="card p-10 text-center text-sm text-[#555]">
      Pipelines belong to a business. Select Khutbif AI, Sellwithmi, or Agency Services
      in the business switcher to see its Kanban board.</div></div>;
  const allDeals = (board.data?.columns.flatMap(c => c.deals) || [])
    .filter(d => !stageFilter || d.stage_id === stageFilter);
  return <div>
    <div className="flex flex-wrap items-start gap-3 mb-4">
      <div className="flex-1 min-w-[220px]">
        <div className="text-xs text-[#777]">Pipelines / {businessName}</div>
        <h1 className="text-[26px] font-semibold">{pipeline ? `${pipeline.name} Pipeline` : "Pipeline"}</h1>
        <div className="text-sm text-[#555]">Track deals from first contact to won</div>
      </div>
      <button className="btn-primary text-sm flex items-center gap-1" disabled={!pipeline}
        onClick={() => setShowCreate(true)}><Plus size={16} /> New Deal</button>
    </div>
    <ErrorBox error={pipelines.error || board.error || dropError || createPipeline.error} />
    {stageFilter && <div className="card px-4 py-2.5 mb-3 flex items-center gap-3 text-sm">
      <span>Showing stage: <b>{pipeline?.stages.find(s => s.id === stageFilter)?.name || "selected"}</b>
        {" "}(from funnel)</span>
      <a className="btn-ghost text-sm ml-auto" href="/pipeline">Show all stages</a></div>}
    <div className="flex flex-wrap items-center gap-2 mb-4">
      <select aria-label="Pipeline" className="input !w-52 font-semibold" value={pipeline?.id || ""}
        onChange={e => setPipelineId(e.target.value)}>
        {pipelines.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      <button className="btn-ghost text-sm" onClick={() => {
        const name = prompt("New pipeline name"); if (name) createPipeline.mutate(name); }}>
        + Pipeline</button>
      <button className="btn-ghost text-sm flex items-center gap-1" disabled={!pipeline}
        onClick={() => setShowStages(true)}><Settings2 size={15} /> Stages & reasons</button>
      <span className="flex-1" />
      <label className="flex items-center gap-2 bg-white border border-[#E5E7EB] rounded-full px-3 py-2 text-sm">
        <Search size={15} className="text-[#777]" />
        <input aria-label="Search deals" className="outline-none w-36" placeholder="Search deals…"
          value={search} onChange={e => setSearch(e.target.value)} /></label>
      <select aria-label="Owner filter" className="input !w-36" value={owner}
        onChange={e => setOwner(e.target.value)}>
        <option value="">Owner: All</option>
        {members.data?.map(m => <option key={m.user_id} value={m.user_id}>{m.name}</option>)}
      </select>
      <input aria-label="Source filter" className="input !w-36" placeholder="Source"
        value={source} onChange={e => setSource(e.target.value)} />
      <label className="flex items-center gap-1.5 text-sm font-medium">
        <input type="checkbox" checked={overdue} onChange={e => setOverdue(e.target.checked)} />
        Overdue</label>
      <div className="flex bg-white border border-[#E5E7EB] rounded-full p-1">
        <button aria-label="Board view" onClick={() => setView("board")}
          className={`p-1.5 rounded-full ${view === "board" ? "bg-[#00B14F] text-white" : ""}`}>
          <SquareKanban size={16} /></button>
        <button aria-label="List view" onClick={() => setView("list")}
          className={`p-1.5 rounded-full ${view === "list" ? "bg-[#00B14F] text-white" : ""}`}>
          <List size={16} /></button>
      </div>
    </div>
    {pipelines.isLoading || board.isLoading
      ? <div className="card p-10 text-center text-sm text-[#777]">Loading pipeline…</div>
      : !pipeline
      ? <div className="card p-10 text-center text-sm text-[#555]">
          No pipeline for this business yet.
          <div className="mt-3"><button className="btn-primary text-sm"
            onClick={() => createPipeline.mutate("Sales Pipeline")}>Create sales pipeline</button></div>
        </div>
      : view === "list"
      ? <div className="card overflow-x-auto"><table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
            {["Deal", "Company / contact", "Stage", "Status", "MRR", "One-time", "Owner", "Next action"]
              .map(h => <th key={h} className="px-4 py-3 font-semibold">{h}</th>)}</tr></thead>
          <tbody>{allDeals.map(d => <tr key={d.id} className="border-b border-[#F0F2F1] hover:bg-[#F7FAF8] cursor-pointer"
            onClick={() => setOpenDealId(d.id)}>
            <td className="px-4 py-3 font-semibold">{d.title}</td>
            <td className="px-4 py-3">{d.company_name || d.contact_name || "—"}</td>
            <td className="px-4 py-3">{d.stage_name}</td>
            <td className="px-4 py-3"><span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${statusBadge(d.status)}`}>{d.status}</span></td>
            <td className="px-4 py-3 text-right tabular-nums">{money(d.mrr_minor, d.currency)}</td>
            <td className="px-4 py-3 text-right tabular-nums">{money(d.one_time_minor + d.setup_fee_minor, d.currency)}</td>
            <td className="px-4 py-3">{d.owner_name || "—"}</td>
            <td className="px-4 py-3">{d.next_action || "—"}</td></tr>)}
            {!allDeals.length && <tr><td colSpan={8} className="px-4 py-8 text-center text-[#777]">
              No deals match. Create the first deal.</td></tr>}
          </tbody></table></div>
      : <div className="flex gap-3 overflow-x-auto pb-4 items-start">
          {board.data?.columns.filter(col => !stageFilter || col.id === stageFilter).map(col => <section key={col.id}
            aria-label={`${col.name} column`}
            onDragOver={e => e.preventDefault()}
            onDrop={e => { e.preventDefault();
              const id = e.dataTransfer.getData("text/deal-id"); if (id) moveDeal(id, col); }}
            className={`w-[280px] shrink-0 rounded-[20px] p-3 ${col.is_won ? "bg-[#E3FAF5]" : "bg-[#F0F2F1]/70"}`}>
            <header className="px-1 pb-2">
              <div className="flex items-center gap-2">
                <span className="w-2.5 h-2.5 rounded-full" style={{ background: col.color }} />
                <h2 className="font-semibold text-sm">{col.name}</h2>
                <span className="text-xs font-semibold bg-white rounded-full px-2 py-0.5">{col.count}</span>
              </div>
              <div className="text-xs text-[#555] mt-1 tabular-nums">
                {money(col.mrr_minor)} MRR · {money(col.one_time_minor)} one-time</div>
            </header>
            {col.deals.map(d => <DealCard key={d.id} deal={d} onOpen={() => setOpenDealId(d.id)} />)}
            {!col.deals.length && <div className="text-xs text-[#777] text-center py-4">No deals</div>}
            <button className="w-full border border-dashed border-[#C9C9C9] rounded-2xl py-2.5 text-sm text-[#555] hover:border-[#00B14F]"
              onClick={() => setShowCreate(true)}>+ Add deal</button>
          </section>)}
        </div>}
    {showCreate && pipeline && <Modal title="New deal" wide onClose={() => setShowCreate(false)}>
      <DealForm businessId={businessId} pipeline={pipeline} onDone={() => setShowCreate(false)} />
    </Modal>}
    {showStages && pipeline && <StageManager businessId={businessId} pipeline={pipeline}
      onClose={() => setShowStages(false)} />}
    {openDealId && <DealDrawer businessId={businessId} dealId={openDealId} pipeline={pipeline}
      onClose={() => setOpenDealId(null)} />}
    {lostDrop && <ExitModal businessId={businessId} deal={lostDrop.deal} exitType="lost"
      targetStageId={lostDrop.stageId} onClose={() => setLostDrop(null)}
      onDone={() => setLostDrop(null)} />}
  </div>;
}

export function ContactDeals({ businessId, contactId }: { businessId: string; contactId: string }) {
  const [showCreate, setShowCreate] = useState(false);
  const [openDealId, setOpenDealId] = useState<string | null>(null);
  const deals = useQuery({ queryKey: ["deals", businessId, "contact", contactId],
    queryFn: () => api.get<Deal[]>(
      `/api/v1/businesses/${businessId}/deals?contact_business_id=${contactId}`) });
  const pipelines = useQuery({ queryKey: ["pipelines", businessId],
    queryFn: () => api.get<PipelineT[]>(`/api/v1/businesses/${businessId}/pipelines`) });
  return <div>
    <div className="flex items-center justify-between mb-3">
      <h2 className="font-semibold">Deals</h2>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setShowCreate(true)}><Plus size={15} /> New deal</button>
    </div>
    <ErrorBox error={deals.error} />
    {deals.isLoading ? <div className="card p-6 text-center text-sm text-[#777]">Loading deals…</div>
      : !deals.data?.length ? <div className="card p-8 text-center text-sm text-[#555]">
          No deals for this contact yet.</div>
      : <div className="card divide-y divide-[#F0F2F1]">{deals.data.map(d =>
          <button key={d.id} onClick={() => setOpenDealId(d.id)}
            className="w-full px-4 py-3 flex flex-wrap items-center gap-3 text-sm text-left hover:bg-[#F7FAF8]">
            <span className="flex-1 min-w-[180px]"><span className="font-semibold">{d.title}</span>
              <span className="block text-xs text-[#777]">{d.stage_name} · {d.days_in_stage}d in stage</span></span>
            <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${statusBadge(d.status)}`}>{d.status}</span>
            <span className="font-semibold tabular-nums">{money(d.mrr_minor, d.currency)} MRR</span>
            <span className="text-[#555] tabular-nums">
              {money(d.one_time_minor + d.setup_fee_minor, d.currency)} one-time</span>
          </button>)}</div>}
    {showCreate && <Modal title="New deal" wide onClose={() => setShowCreate(false)}>
      <DealForm businessId={businessId} presetContactId={contactId}
        onDone={() => setShowCreate(false)} /></Modal>}
    {openDealId && <DealDrawer businessId={businessId} dealId={openDealId}
      pipeline={pipelines.data?.find(p => p.id ===
        deals.data?.find(d => d.id === openDealId)?.pipeline_id)}
      onClose={() => setOpenDealId(null)} />}
  </div>;
}

export function ProductsPage() {
  const { businessId, me } = useAuth();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<Product | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const isAll = businessId === "all";
  const products = useQuery({ queryKey: ["products", businessId, "all"], enabled: !isAll,
    queryFn: () => api.get<Product[]>(
      `/api/v1/businesses/${businessId}/products?include_inactive=true`) });
  const archive = useMutation({ mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/products/${id}`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["products"] }) });
  const businessName = me?.memberships.find(m => m.business_id === businessId)?.business_name;
  if (isAll) return <div><h1 className="text-[26px] font-semibold mb-1">Products</h1>
    <div className="card p-10 text-center text-sm text-[#555]">
      Products belong to a business. Select a business in the switcher.</div></div>;
  return <div>
    <div className="flex flex-wrap items-start gap-3 mb-4">
      <div className="flex-1"><h1 className="text-[26px] font-semibold">Products</h1>
        <div className="text-sm text-[#555]">{businessName} catalog — prices snapshot onto deals</div></div>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setShowCreate(true)}><Plus size={16} /> New product</button>
    </div>
    <ErrorBox error={products.error || archive.error} />
    {products.isLoading ? <div className="card p-10 text-center text-sm text-[#777]">Loading products…</div>
      : !products.data?.length ? <div className="card p-10 text-center text-sm text-[#555]">
          No products yet. Add your first plan or service.</div>
      : <div className="card overflow-x-auto"><table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
            {["Product", "Type", "Price", "Setup", "Trial", "VAT", "Status", ""]
              .map(h => <th key={h} className="px-4 py-3 font-semibold">{h}</th>)}</tr></thead>
          <tbody>{products.data.map(p => <tr key={p.id} className="border-b border-[#F0F2F1]">
            <td className="px-4 py-3"><span className="font-semibold">{p.name}</span>
              {p.description && <span className="block text-xs text-[#777]">{p.description}</span>}</td>
            <td className="px-4 py-3">{p.product_type.replace("_", " ")}</td>
            <td className="px-4 py-3 tabular-nums">{money(p.price_minor, p.currency)} / {p.pricing_model}</td>
            <td className="px-4 py-3 tabular-nums">{money(p.setup_fee_minor, p.currency)}</td>
            <td className="px-4 py-3">{p.trial_days ? `${p.trial_days} days` : "—"}</td>
            <td className="px-4 py-3">{p.vat_rate_bps ? `${p.vat_rate_bps / 100}%` : "—"}</td>
            <td className="px-4 py-3"><span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${
              p.is_active ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#F0F2F1] text-[#555]"}`}>
              {p.is_active ? "active" : "archived"}</span></td>
            <td className="px-4 py-3 whitespace-nowrap">
              <button className="btn-ghost text-sm mr-2" onClick={() => setEditing(p)}>Edit</button>
              {p.is_active && <button className="btn-ghost text-sm text-[#B91C1C]"
                onClick={() => confirm(`Archive ${p.name}?`) && archive.mutate(p.id)}>Archive</button>}
            </td></tr>)}</tbody></table></div>}
    {(showCreate || editing) && <Modal title={editing ? "Edit product" : "New product"}
      onClose={() => { setShowCreate(false); setEditing(null); }}>
      <ProductForm businessId={businessId} initial={editing || undefined}
        onDone={() => { setShowCreate(false); setEditing(null); }} /></Modal>}
  </div>;
}

function ProductForm({ businessId, initial, onDone }: { businessId: string;
  initial?: Product; onDone: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState({ name: initial?.name || "", description: initial?.description || "",
    product_type: initial?.product_type || "saas_plan",
    pricing_model: initial?.pricing_model || "monthly",
    price: String((initial?.price_minor ?? 0) / 100), currency: initial?.currency || "EUR",
    setup: String((initial?.setup_fee_minor ?? 0) / 100),
    trial_days: String(initial?.trial_days ?? 0), vat: String((initial?.vat_rate_bps ?? 0) / 100),
    is_active: initial?.is_active ?? true, external_price_id: initial?.external_price_id || "" });
  const save = useMutation({ mutationFn: () => {
      const body = { name: f.name, description: f.description || undefined,
        product_type: f.product_type, pricing_model: f.pricing_model,
        price_minor: Math.round((Number(f.price) || 0) * 100), currency: f.currency,
        setup_fee_minor: Math.round((Number(f.setup) || 0) * 100),
        trial_days: Number(f.trial_days) || 0,
        vat_rate_bps: Math.round((Number(f.vat) || 0) * 100), is_active: f.is_active,
        external_price_id: f.external_price_id || undefined };
      return initial ? api.patch(`/api/v1/businesses/${businessId}/products/${initial.id}`, body)
                     : api.post(`/api/v1/businesses/${businessId}/products`, body);
    }, onSuccess: () => { qc.invalidateQueries({ queryKey: ["products"] }); onDone(); } });
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setF({ ...f, [k]: e.target.value });
  return <form onSubmit={e => { e.preventDefault(); save.mutate(); }} className="space-y-4">
    <ErrorBox error={save.error} />
    <Field label="Name *"><input required className="input" value={f.name} onChange={set("name")} /></Field>
    <Field label="Description"><input className="input" value={f.description} onChange={set("description")} /></Field>
    <div className="grid grid-cols-2 gap-4">
      <Field label="Type"><select className="input" value={f.product_type} onChange={set("product_type")}>
        {["saas_plan", "service", "one_time", "retainer", "hourly", "add_on"]
          .map(v => <option key={v} value={v}>{v.replace("_", " ")}</option>)}</select></Field>
      <Field label="Pricing model"><select className="input" value={f.pricing_model} onChange={set("pricing_model")}>
        {["one_time", "monthly", "yearly", "hourly", "usage"].map(v => <option key={v}>{v}</option>)}</select></Field>
      <Field label="Price"><input type="number" min={0} step="0.01" className="input" value={f.price} onChange={set("price")} /></Field>
      <Field label="Currency"><select className="input" value={f.currency} onChange={set("currency")}>
        {["EUR", "HUF", "USD"].map(v => <option key={v}>{v}</option>)}</select></Field>
      <Field label="Setup fee"><input type="number" min={0} step="0.01" className="input" value={f.setup} onChange={set("setup")} /></Field>
      <Field label="Trial days"><input type="number" min={0} max={365} className="input" value={f.trial_days} onChange={set("trial_days")} /></Field>
      <Field label="VAT %"><input type="number" min={0} max={100} step="0.1" className="input" value={f.vat} onChange={set("vat")} /></Field>
      <Field label="External price ID"><input className="input" value={f.external_price_id}
        onChange={set("external_price_id")} placeholder="Stripe price id (later)" /></Field>
    </div>
    <label className="flex items-center gap-2 text-sm font-medium">
      <input type="checkbox" checked={f.is_active}
        onChange={e => setF({ ...f, is_active: e.target.checked })} /> Active</label>
    <div className="flex justify-end gap-2">
      <button type="button" className="btn-ghost text-sm" onClick={onDone}>Cancel</button>
      <button className="btn-primary text-sm" disabled={save.isPending || !f.name.trim()}>
        {save.isPending ? "Saving…" : "Save product"}</button>
    </div>
  </form>;
}
