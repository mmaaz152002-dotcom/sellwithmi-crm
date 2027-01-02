import { BoardSkeleton, CardGridSkeleton, TableSkeleton, SkeletonBlock } from "../components/PageLoading";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarClock, Check, GripVertical, List, Plus, Search, Settings2, SquareKanban, Trash2, X } from "lucide-react";
import { api, type Member, type Paginated } from "../lib/api";
import { useAuth } from "../lib/auth";
import { BusinessLineItemsEditor, DealForm as SharedDealForm,
  isoOrUndefined, lineItemsPayload, type DealFormValues } from "../components/DealForm";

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
export type PaymentStatus = "unpaid" | "partial" | "paid";
export type PaymentMethod = "bank" | "cash" | "card" | "other";
export type Deal = { id: string; business_id: string; pipeline_id: string; stage_id: string;
  payment_status?: PaymentStatus; payment_method?: string; paid_at?: string;
  amount_due_minor?: number; amount_paid_minor?: number; amount_outstanding_minor?: number;
  stage_name?: string; contact_business_id?: string; contact_name?: string; company_id?: string;
  company_name?: string; company_role?: string; lead_score?: number; owner_user_id?: string;
  owner_name?: string; title: string; description?: string; status: string; currency: string;
  probability: number; expected_close_date?: string; expected_close_at?: string;
  source?: string; next_action?: string; next_action_date?: string; days_in_stage: number;
  is_stale: boolean; exit_category?: string; subscription_status?: string; project_status?: string;
  tags: { id: string; name: string; color: string }[]; line_items: LineItem[];
  one_time_minor: number; setup_fee_minor: number; mrr_minor: number; first_year_minor: number;
  history?: { id: string; from_stage_name?: string; to_stage_name?: string; note?: string; created_at: string }[];
  notes?: { id: string; body: string; created_at: string }[];
  activities?: { id: string; activity_type: string; title: string; due_at?: string; completed_at?: string }[];
  exits?: { id: string; exit_type: string; exit_stage_name?: string; reason_name?: string;
    category: string; note?: string; competitor?: string; created_at: string }[] };
type BoardColumn = Stage & { deals: Deal[]; count: number; total: number;
  page: number; page_size: number; has_more: boolean;
  mrr_minor: number; one_time_minor: number };
type Board = { pipeline: PipelineT; columns: BoardColumn[];
  page: number; page_size: number };
type ExitReason = { id: string; name: string; category: string };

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

/* ---- Won-deal payment tracking -------------------------------------
   Backend contract: deal carries payment_status / payment_method /
   paid_at / amount_{due,paid,outstanding}_minor; payment is recorded
   via POST .../deals/{id}/payment-status, in bulk via
   POST .../deals/bulk-payment-status, or inline on the Won move.
   Fields are optional here so older payloads still render: amounts
   fall back to one-time + setup + first recurring period (MRR). */
const PAYMENT_METHODS: { value: PaymentMethod; label: string }[] = [
  { value: "bank", label: "Bank transfer" }, { value: "cash", label: "Cash" },
  { value: "card", label: "Card" }, { value: "other", label: "Other" }];
const paymentMethodLabel = (m?: string) =>
  PAYMENT_METHODS.find(x => x.value === m)?.label || m || "";
const dueMinor = (d: Deal) => d.amount_due_minor != null ? d.amount_due_minor
  : d.one_time_minor + d.setup_fee_minor + d.mrr_minor;
const paidMinor = (d: Deal) => d.amount_paid_minor ?? 0;
const outstandingMinor = (d: Deal) => d.amount_outstanding_minor != null
  ? d.amount_outstanding_minor : Math.max(dueMinor(d) - paidMinor(d), 0);
const paymentStatusOf = (d: Deal): PaymentStatus => d.payment_status
  ?? (paidMinor(d) > 0 && outstandingMinor(d) <= 0 ? "paid"
    : paidMinor(d) > 0 ? "partial" : "unpaid");
const minorToMajorInput = (minor: number) =>
  String(Math.round(minor) / 100);
const parseMajorToMinor = (value: string): number | null => {
  const n = Number(value.trim().replace(/\s/g, "").replace(",", "."));
  return value.trim() && Number.isFinite(n) ? Math.round(n * 100) : null;
};
const todayInput = () => {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}` +
    `-${String(now.getDate()).padStart(2, "0")}`;
};
/* Midday local time so the calendar date survives timezone conversion. */
const dateInputToIso = (value: string) => new Date(`${value}T12:00:00`).toISOString();
const paymentValidation = (status: PaymentStatus, amount: string, due: number,
  currency: string): string | null => {
  if (status === "unpaid") return null;
  const minor = parseMajorToMinor(amount);
  if (minor == null) return "Enter the amount received.";
  if (status === "partial") {
    if (due <= 0) return "This deal has nothing due — choose Paid or Unpaid.";
    if (minor <= 0) return "Partial payment must be more than zero.";
    if (minor >= due)
      return `Partial payment must be less than the ${money(due, currency)} due — ` +
        "choose Paid if the full amount arrived.";
  }
  if (status === "paid" && minor < 0) return "Amount cannot be negative.";
  if (status === "paid" && due > 0 && minor <= 0)
    return "Enter the amount received, or choose Unpaid.";
  return null;
};
function invalidatePaymentQueries(qc: ReturnType<typeof useQueryClient>) {
  for (const key of ["deal", "board", "deals", "finance", "ledger-sheet", "analytics"])
    qc.invalidateQueries({ queryKey: [key] });
}

export function PaymentBadge({ deal }: { deal: Deal }) {
  if (deal.status !== "won") return null;
  const status = paymentStatusOf(deal);
  if (status === "paid")
    return <span title={`Paid${deal.paid_at
        ? ` on ${new Date(deal.paid_at).toLocaleDateString()}` : ""}` +
        `${deal.payment_method ? ` · ${paymentMethodLabel(deal.payment_method)}` : ""}`}
      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#E3FAF5] text-[#007A38]">
      <Check size={11} /> Paid</span>;
  if (status === "partial")
    return <span title={`${money(outstandingMinor(deal), deal.currency)} still outstanding`}
      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#FEF3C7] text-[#92400E]">
      Partially paid · {money(paidMinor(deal), deal.currency)} / {money(dueMinor(deal), deal.currency)}</span>;
  return <span title="Won, but no payment recorded yet"
    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#FFFBEB] text-[#B45309] border border-[#F59E0B]">
    Unpaid{outstandingMinor(deal) > 0
      ? ` · ${money(outstandingMinor(deal), deal.currency)}` : ""}</span>;
}

type PaymentFormState = { status: PaymentStatus; amount: string;
  date: string; method: PaymentMethod };
function PaymentFields({ deal, form, setForm, namePrefix }: { deal: Deal;
  form: PaymentFormState; setForm: (f: PaymentFormState) => void; namePrefix: string }) {
  const due = dueMinor(deal);
  const error = paymentValidation(form.status, form.amount, due, deal.currency);
  const options: { value: PaymentStatus; label: string; hint: string }[] = [
    { value: "unpaid", label: "Unpaid", hint: "Won, nothing received yet" },
    { value: "partial", label: "Partially paid", hint: "Part of the amount arrived" },
    { value: "paid", label: "Paid", hint: "Full amount received" }];
  return <div className="space-y-4">
    <div>
      <span className="block text-[13px] font-medium mb-1.5">Payment status</span>
      <div className="grid grid-cols-3 gap-2" role="radiogroup" aria-label="Payment status">
        {options.map(o => <label key={o.value}
          className={`border rounded-xl px-3 py-2.5 cursor-pointer text-sm ${
            form.status === o.value
              ? "border-[#00B14F] bg-[#E3FAF5]" : "border-[#E5E7EB] hover:border-[#C9C9C9]"}`}>
          <span className="flex items-center gap-1.5 font-semibold">
            <input type="radio" name={`${namePrefix}-payment-status`} value={o.value}
              checked={form.status === o.value}
              onChange={() => setForm({ ...form, status: o.value,
                /* Paid defaults to the full amount due; partial must be
                   entered explicitly (never silently the full due). */
                amount: o.value === "paid" ? minorToMajorInput(due)
                  : o.value === "partial"
                    && (parseMajorToMinor(form.amount) ?? 0) >= due && due > 0
                    ? "" : form.amount })} />
            {o.label}</span>
          <span className="block text-xs text-[#555] mt-1">{o.hint}</span>
        </label>)}
      </div>
    </div>
    <p className="text-sm text-[#555]">Amount due:{" "}
      <b className="text-[#2E2E2E] tabular-nums">{money(due, deal.currency)}</b>
      {deal.amount_due_minor == null && due > 0 &&
        " (one-time + setup + first recurring period)"}</p>
    <div className="grid sm:grid-cols-3 gap-4">
      <Field label={`Amount received (${deal.currency})${form.status === "partial" ? " *" : ""}`}>
        <input type="number" min={0} step="0.01" inputMode="decimal" className="input"
          disabled={form.status === "unpaid"} value={form.amount}
          onChange={e => setForm({ ...form, amount: e.target.value })} /></Field>
      <Field label="Paid date">
        <input type="date" className="input" disabled={form.status === "unpaid"}
          value={form.date} onChange={e => setForm({ ...form, date: e.target.value })} /></Field>
      <Field label="Method">
        <select className="input" disabled={form.status === "unpaid"} value={form.method}
          onChange={e => setForm({ ...form, method: e.target.value as PaymentMethod })}>
          {PAYMENT_METHODS.map(m => <option key={m.value} value={m.value}>{m.label}</option>)}
        </select></Field>
    </div>
    {error && <p className="text-sm text-[#B91C1C]" role="alert">{error}</p>}
    {!error && form.status === "paid" && due > 0
      && (parseMajorToMinor(form.amount) ?? 0) < due &&
      <p className="text-sm text-[#92400E]">Less than the amount due — this will be
        recorded as partially paid.</p>}
  </div>;
}
const paymentFormValid = (deal: Deal, form: PaymentFormState) =>
  !paymentValidation(form.status, form.amount, dueMinor(deal), deal.currency)
  && (form.status === "unpaid" || !!form.date);

/** Moving a deal into a Won stage asks about payment first; cancelling
    leaves the deal where it was (no move request is sent). */
function WonModal({ businessId, deal, targetStageId, targetStageName, onClose, onDone }: {
  businessId: string; deal: Deal; targetStageId: string; targetStageName?: string;
  onClose: () => void; onDone: () => void }) {
  const qc = useQueryClient();
  const [form, setForm] = useState<PaymentFormState>({ status: "unpaid",
    amount: minorToMajorInput(dueMinor(deal)), date: todayInput(), method: "bank" });
  const save = useMutation({
    mutationFn: () => api.post<Deal>(
      `/api/v1/businesses/${businessId}/deals/${deal.id}/move`, {
        stage_id: targetStageId,
        payment_status: form.status,
        ...(form.status !== "unpaid" ? {
          payment_amount_minor: parseMajorToMinor(form.amount) ?? undefined,
          payment_paid_at: dateInputToIso(form.date),
          payment_method: form.method } : {}),
      }),
    onSuccess: () => { invalidatePaymentQueries(qc); onDone(); },
  });
  return <Modal title={`Mark won: ${deal.title}`} onClose={onClose}>
    <form onSubmit={e => { e.preventDefault(); save.mutate(); }} className="space-y-4">
      <ErrorBox error={save.error} />
      <p className="text-sm text-[#555]">Moving to{" "}
        <b className="text-[#2E2E2E]">{targetStageName || "Won"}</b>. Has the client paid?
        Recording a payment adds it to Finance as collected revenue; you can change
        this later in the deal.</p>
      <PaymentFields deal={deal} form={form} setForm={setForm} namePrefix="won" />
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button className="btn-primary text-sm"
          disabled={!paymentFormValid(deal, form) || save.isPending}>
          {save.isPending ? "Saving…" : "Mark won"}</button>
      </div>
    </form>
  </Modal>;
}

/** Pipeline/contact create: shared DealForm (components/DealForm.tsx),
    submitted to the standard deal endpoint. */
export function DealForm({ businessId, pipeline, presetContactId, onDone }: { businessId: string;
  pipeline?: PipelineT; presetContactId?: string; onDone: () => void }) {
  const qc = useQueryClient();
  const submit = async (f: DealFormValues) => {
    await api.post(`/api/v1/businesses/${businessId}/deals`, {
      title: f.title, description: f.description.trim() || undefined,
      pipeline_id: f.pipeline_id, stage_id: f.stage_id,
      contact_business_id: f.contact_business_id || undefined,
      company_id: f.company_id || undefined,
      owner_user_id: f.owner_user_id || undefined,
      probability: f.probability ?? undefined,
      expected_close_date: isoOrUndefined(f.expected_close_date),
      source: f.source || undefined,
      next_action: f.next_action || undefined,
      next_action_date: isoOrUndefined(f.next_action_date),
      currency: f.currency,
      line_items: lineItemsPayload(f.line_items),
    });
    qc.invalidateQueries({ queryKey: ["board"] });
    qc.invalidateQueries({ queryKey: ["deals"] });
    onDone();
  };
  return <SharedDealForm businessId={businessId} presetContactId={presetContactId}
    presetPipelineId={pipeline?.id} onSubmit={submit} onCancel={onDone} />;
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

function DealDescriptionField({ description, saving, onSave }: {
  description?: string; saving: boolean; onSave: (v: string) => void }) {
  const [value, setValue] = useState(description ?? "");
  const dirty = value !== (description ?? "");
  return <div>
    <Field label="Description">
      <textarea className="input !h-28 py-2" value={value}
        onChange={e => setValue(e.target.value)}
        placeholder="What do they need, what was discussed, key context…" />
    </Field>
    {dirty && <div className="flex justify-end gap-2 mt-2">
      <button type="button" className="btn-ghost text-sm"
        onClick={() => setValue(description ?? "")}>Discard</button>
      <button type="button" className="btn-primary text-sm" disabled={saving}
        onClick={() => onSave(value.trim())}>
        {saving ? "Saving…" : "Save description"}</button>
    </div>}
  </div>;
}

function DealPaymentSection({ businessId, deal, saved, setSaved }: { businessId: string;
  deal: Deal; saved: string; setSaved: (msg: string) => void }) {
  const qc = useQueryClient();
  const status = paymentStatusOf(deal);
  const [form, setForm] = useState<PaymentFormState>({
    status,
    amount: minorToMajorInput(paidMinor(deal) > 0 ? paidMinor(deal) : dueMinor(deal)),
    date: deal.paid_at ? deal.paid_at.slice(0, 10) : todayInput(),
    method: PAYMENT_METHODS.some(m => m.value === deal.payment_method)
      ? deal.payment_method as PaymentMethod : "bank" });
  const [confirmReverse, setConfirmReverse] = useState(false);
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api.post<Deal>(
      `/api/v1/businesses/${businessId}/deals/${deal.id}/payment-status`, body),
    onSuccess: (_data, body) => { invalidatePaymentQueries(qc);
      setConfirmReverse(false);
      setSaved(body.status === "unpaid" && status !== "unpaid"
        ? "Reversed to unpaid — the linked payment was voided."
        : "Payment updated."); },
  });
  if (deal.status !== "won")
    return deal.status === "open"
      ? <div className="border border-[#E5E7EB] rounded-2xl p-4 text-sm text-[#555]">
          <span className="font-semibold text-[#2E2E2E]">Payment</span> — tracking starts
          when this deal is won. Move it to a Won stage to record whether the client
          has paid.</div>
      : null;
  const submit = () => save.mutate({
    status: form.status,
    ...(form.status !== "unpaid" ? {
      amount_minor: parseMajorToMinor(form.amount) ?? undefined,
      paid_at: dateInputToIso(form.date), method: form.method } : {}),
  });
  return <div className="border border-[#E5E7EB] rounded-2xl p-4 space-y-4">
    <div className="flex flex-wrap items-center gap-2">
      <h3 className="font-semibold text-sm">Payment</h3>
      <PaymentBadge deal={deal} />
      {(deal.payment_method || deal.paid_at) && status !== "unpaid" &&
        <span className="text-xs text-[#555]">
          {[paymentMethodLabel(deal.payment_method),
            deal.paid_at ? new Date(deal.paid_at).toLocaleDateString() : ""]
            .filter(Boolean).join(" · ")}</span>}
    </div>
    <ErrorBox error={save.error} />
    <div className="grid grid-cols-3 gap-3 text-sm">
      {([["Due", dueMinor(deal)], ["Paid", paidMinor(deal)],
        ["Outstanding", outstandingMinor(deal)]] as const).map(([label, minor]) =>
        <div key={label} className="bg-[#F7F7F7] rounded-xl px-3 py-2.5">
          <div className="text-xs text-[#777]">{label}</div>
          <div className={`font-semibold tabular-nums ${
            label === "Outstanding" && minor > 0 ? "text-[#B45309]" : ""}`}>
            {money(minor, deal.currency)}</div>
        </div>)}
    </div>
    <PaymentFields deal={deal} form={form} setForm={setForm} namePrefix="drawer" />
    {saved && <p className="text-sm text-[#007A38]" role="status">{saved}</p>}
    <div className="flex flex-wrap items-center gap-2">
      <button className="btn-primary text-sm"
        disabled={!paymentFormValid(deal, form) || save.isPending}
        onClick={submit}>{save.isPending ? "Saving…" : "Save payment"}</button>
      {status !== "unpaid" && !confirmReverse &&
        <button className="btn-ghost text-sm text-[#B91C1C]"
          onClick={() => setConfirmReverse(true)}>Reverse to unpaid</button>}
    </div>
    {confirmReverse && <div className="bg-[#FEF2F2] border border-[#FEE2E2] rounded-xl p-3.5 text-sm">
      <p className="text-[#555]">Reverse this deal to <b className="text-[#2E2E2E]">unpaid</b>?
        The linked payment in Finance will be voided and removed from collected
        revenue (payments recorded separately, e.g. via an invoice, are not
        affected). The deal stays won.</p>
      <div className="flex gap-2 mt-3">
        <button className="btn-primary text-sm !bg-[#DC2626] hover:!bg-[#B91C1C]"
          disabled={save.isPending}
          onClick={() => save.mutate({ status: "unpaid" })}>
          {save.isPending ? "Reversing…" : "Yes, reverse to unpaid"}</button>
        <button className="btn-ghost text-sm" onClick={() => setConfirmReverse(false)}>
          Keep payment</button>
      </div>
    </div>}
  </div>;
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
  const [wonStage, setWonStage] = useState<Stage | null>(null);
  /* Kept in the drawer so it survives the payment section remounting
     with fresh amounts after a save. */
  const [paymentMsg, setPaymentMsg] = useState("");
  useEffect(() => { setPaymentMsg(""); }, [dealId]);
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
      {deal.isLoading && <div className="space-y-2" role="status" aria-busy="true" aria-label="Loading deal"><SkeletonBlock className="h-4 w-2/3" /><SkeletonBlock className="h-4 w-1/2" /><SkeletonBlock className="h-20 w-full" /></div>}
      {d && <div className="space-y-5">
        <div className="flex flex-wrap gap-2 items-center">
          <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${statusBadge(d.status)}`}>{d.status}</span>
          <PaymentBadge deal={d} />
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
        <DealPaymentSection
          key={`${d.id}-${d.status}-${paymentStatusOf(d)}-${paidMinor(d)}-` +
            `${d.paid_at ?? ""}-${d.payment_method ?? ""}`}
          businessId={businessId} deal={d} saved={paymentMsg} setSaved={setPaymentMsg} />
        <DealDescriptionField key={d.id + (d.description ?? "")} description={d.description}
          saving={patch.isPending}
          onSave={description => patch.mutate({ description })} />
        <div className="grid grid-cols-2 gap-3">
          <Field label="Stage"><select className="input" value={d.stage_id}
            onChange={e => { const s = pipeline?.stages.find(x => x.id === e.target.value);
              if (s?.is_lost) setExitType("lost");
              else if (s?.is_won && d.status !== "won") setWonStage(s);
              else move.mutate(e.target.value); }}>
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
          <Field label="Probability %"><input type="number" min={0} max={100} className="input"
            defaultValue={d.probability} key={`prob-${d.probability}`}
            onBlur={e => Number(e.target.value) !== d.probability && patch.mutate({
              probability: Math.min(100, Math.max(0, Number(e.target.value) || 0)) })} /></Field>
          <Field label="Expected close"><input type="date" className="input"
            defaultValue={(d.expected_close_date || d.expected_close_at || "").slice(0, 10)}
            key={`close-${d.expected_close_date || d.expected_close_at || ""}`}
            onBlur={e => e.target.value && patch.mutate({
              expected_close_date: new Date(e.target.value).toISOString() })} /></Field>
          <Field label="Source"><input className="input" defaultValue={d.source || ""}
            key={`src-${d.source || ""}`}
            onBlur={e => e.target.value !== (d.source || "") &&
              patch.mutate({ source: e.target.value })} /></Field>
        </div>
        <div>
          <div className="text-[13px] font-medium mb-1.5">Line items (price snapshots)</div>
          <BusinessLineItemsEditor businessId={businessId} items={items ?? d.line_items}
            setItems={setItems} currency={d.currency} />
          {items && <button className="btn-primary text-sm mt-3" disabled={patch.isPending}
            onClick={() => patch.mutate({ line_items: lineItemsPayload(items) })}>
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
      {wonStage && d && <WonModal businessId={businessId} deal={d}
        targetStageId={wonStage.id} targetStageName={wonStage.name}
        onClose={() => setWonStage(null)} onDone={() => setWonStage(null)} />}
    </div>
  </div>;
}

function DealCard({ deal, onOpen, selected, onToggleSelect }: { deal: Deal;
  onOpen: () => void; selected?: boolean; onToggleSelect?: () => void }) {
  const overdue = deal.next_action_date && deal.status === "open" &&
    new Date(deal.next_action_date) < new Date();
  const alreadyPaid = deal.status === "won" && paymentStatusOf(deal) === "paid";
  return <div draggable onDragStart={e => e.dataTransfer.setData("text/deal-id", deal.id)}
    onClick={onOpen} role="button" tabIndex={0}
    onKeyDown={e => e.key === "Enter" && onOpen()}
    className={`bg-white border rounded-2xl p-3.5 mb-2.5 cursor-grab hover:border-[#00B14F] shadow-[0_1px_2px_rgba(15,23,42,.05)] ${
      selected ? "border-[#00B14F] ring-1 ring-[#00B14F] bg-[#F7FAF8]" : "border-[#E5E7EB]"}`}>
    <div className="flex items-start gap-1.5">
      {deal.status === "won" && onToggleSelect &&
        <input type="checkbox" draggable={false} checked={!!selected}
          disabled={alreadyPaid}
          aria-label={alreadyPaid ? `${deal.title} already paid`
            : `Select ${deal.title} for bulk mark paid`}
          title={alreadyPaid ? "Already paid" : "Select for bulk mark paid"}
          className="mt-0.5 shrink-0 accent-[#00B14F] disabled:opacity-40"
          onClick={e => e.stopPropagation()}
          onMouseDown={e => e.stopPropagation()}
          onKeyDown={e => e.stopPropagation()}
          onChange={onToggleSelect} />}
      <GripVertical size={14} className="text-[#C9C9C9] mt-0.5 shrink-0" />
      <div className="flex-1 min-w-0">
        <div className="font-semibold text-sm truncate">{deal.company_name || deal.title}</div>
        {deal.contact_name && <div className="text-xs text-[#555] truncate">
          {deal.contact_name}{deal.company_role ? ` · ${deal.company_role}` : ""}</div>}
      </div>
      {deal.status !== "open" && <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold ${statusBadge(deal.status)}`}>
        {deal.status}</span>}
    </div>
    {deal.description?.trim() && <p title={deal.description}
      className="text-xs text-[#555] leading-snug mt-1.5 line-clamp-2">
      {deal.description}</p>}
    {deal.status === "won" && <div className="mt-2"><PaymentBadge deal={deal} /></div>}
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
  const [wonUnpaid, setWonUnpaid] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [bulkMethod, setBulkMethod] = useState<PaymentMethod>("bank");
  const [bulkDate, setBulkDate] = useState(todayInput());
  const [bulkMsg, setBulkMsg] = useState("");
  const [showCreate, setShowCreate] = useState(params.get("new") === "1");
  const [showStages, setShowStages] = useState(false);
  const [openDealId, setOpenDealId] = useState<string | null>(params.get("deal_id"));
  const [lostDrop, setLostDrop] = useState<{ deal: Deal; stageId: string } | null>(null);
  const [wonDrop, setWonDrop] = useState<{ deal: Deal; stage: Stage } | null>(null);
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
    ...(overdue ? { overdue: "true" } : {}),
    ...(wonUnpaid ? { payment_status: "outstanding" } : {}) }).toString();
  const board = useQuery({ queryKey: ["board", businessId, pipeline?.id, filterQs],
    enabled: !isAll && !!pipeline,
    queryFn: () => api.get<Board>(
      `/api/v1/businesses/${businessId}/pipelines/${pipeline!.id}/board?${filterQs}`) });
  // Per-stage extra pages appended by "Load more" (board returns page 1
  // per stage plus full-stage count/totals).
  const [extraDeals, setExtraDeals] = useState<Record<string, Deal[]>>({});
  const [stagePages, setStagePages] = useState<Record<string, number>>({});
  const [loadingStage, setLoadingStage] = useState("");
  useEffect(() => { setExtraDeals({}); setStagePages({});
      setSelectedIds(new Set()); setBulkMsg(""); },
    [businessId, pipeline?.id, filterQs]);
  const loadMoreStage = async (col: BoardColumn) => {
    if (!pipeline || loadingStage) return;
    const next = (stagePages[col.id] ?? col.page) + 1;
    setLoadingStage(col.id);
    try {
      const qs = new URLSearchParams(filterQs);
      qs.set("stage_id", col.id); qs.set("page", String(next));
      qs.set("page_size", String(col.page_size));
      const data = await api.get<Board>(
        `/api/v1/businesses/${businessId}/pipelines/${pipeline.id}/board?${qs}`);
      const more = data.columns[0]?.deals ?? [];
      setExtraDeals(prev => ({ ...prev,
        [col.id]: [...(prev[col.id] ?? []), ...more] }));
      setStagePages(prev => ({ ...prev, [col.id]: next }));
    } finally { setLoadingStage(""); }
  };
  const columnDeals = (col: BoardColumn) => {
    const seen = new Set(col.deals.map(d => d.id));
    return [...col.deals,
      ...(extraDeals[col.id] ?? []).filter(d => !seen.has(d.id))];
  };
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
    const deal = snapshot?.columns.flatMap(c => c.deals).find(d => d.id === dealId)
      ?? Object.values(extraDeals).flat().find(d => d.id === dealId);
    if (!deal || deal.stage_id === stage.id) return;
    if (stage.is_lost) { setLostDrop({ deal, stageId: stage.id }); return; }
    /* Won asks about payment first; no optimistic move, so cancelling
       the modal leaves the card exactly where it was. */
    if (stage.is_won && deal.status !== "won") { setWonDrop({ deal, stage }); return; }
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
  const toggleSelected = (dealId: string) => setSelectedIds(prev => {
    const next = new Set(prev);
    if (next.has(dealId)) next.delete(dealId); else next.add(dealId);
    return next;
  });
  const bulkMarkPaid = useMutation({
    mutationFn: () => api.post<{ results?: Record<string, unknown>[];
      updated?: number; skipped?: number }>(
      `/api/v1/businesses/${businessId}/deals/bulk-payment-status`, {
        deal_ids: [...selectedIds], status: "paid",
        paid_at: dateInputToIso(bulkDate), method: bulkMethod }),
    onSuccess: data => {
      const results = data?.results ?? [];
      const failed = data?.skipped ?? results.filter(r =>
        r && (r.error || r.ok === false || r.success === false)).length;
      const count = selectedIds.size;
      invalidatePaymentQueries(qc);
      /* Appended load-more pages may now be stale (e.g. outstanding
         filter) — drop them so the refetched board is the truth. */
      setExtraDeals({}); setStagePages({});
      if (failed) setBulkMsg(`Marked ${count - failed} of ${count} deal(s) as paid; ` +
        `${failed} could not be updated — refresh and try those again.`);
      else { setBulkMsg(`Marked ${count} deal(s) as paid.`); setSelectedIds(new Set()); }
    },
  });
  const businessName = me?.memberships.find(m => m.business_id === businessId)?.business_name;
  if (isAll) return <div>
    <h1 className="text-[26px] font-semibold mb-1">Pipeline</h1>
    <div className="card p-10 text-center text-sm text-[#555]">
      Pipelines belong to a business. Select Khutbif AI, Sellwithmi, or Agency Services
      in the business switcher to see its Kanban board.</div></div>;
  const allDeals = (board.data?.columns.flatMap(c => columnDeals(c)) || [])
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
    <ErrorBox error={pipelines.error || board.error || dropError || createPipeline.error
      || bulkMarkPaid.error} />
    {bulkMsg && <div className="card px-4 py-2.5 mb-3 flex items-center gap-3 text-sm"
      role="status">
      <span className="text-[#007A38] font-medium">{bulkMsg}</span>
      <button className="btn-ghost text-sm ml-auto" onClick={() => setBulkMsg("")}>Dismiss</button>
    </div>}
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
      <label className="flex items-center gap-1.5 text-sm font-medium"
        title="Show only won deals with money still outstanding">
        <input type="checkbox" className="accent-[#00B14F]" checked={wonUnpaid}
          onChange={e => setWonUnpaid(e.target.checked)} />
        Won but unpaid</label>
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
      ? <BoardSkeleton label="Loading pipeline" />
      : !pipeline
      ? <div className="card p-10 text-center text-sm text-[#555]">
          No pipeline for this business yet.
          <div className="mt-3"><button className="btn-primary text-sm"
            onClick={() => createPipeline.mutate("Sales Pipeline")}>Create sales pipeline</button></div>
        </div>
      : view === "list"
      ? <div className="card overflow-x-auto"><table className="w-full text-sm">
          <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
            {["Deal", "Company / contact", "Stage", "Status", "Payment", "MRR", "One-time", "Owner", "Next action"]
              .map(h => <th key={h} className="px-4 py-3 font-semibold">{h}</th>)}</tr></thead>
          <tbody>{allDeals.map(d => <tr key={d.id} className="border-b border-[#F0F2F1] hover:bg-[#F7FAF8] cursor-pointer"
            onClick={() => setOpenDealId(d.id)}>
            <td className="px-4 py-3 font-semibold">{d.title}
              {d.description?.trim() && <span title={d.description}
                className="block text-xs font-normal text-[#777] line-clamp-1 max-w-[320px]">
                {d.description}</span>}</td>
            <td className="px-4 py-3">{d.company_name || d.contact_name || "—"}</td>
            <td className="px-4 py-3">{d.stage_name}</td>
            <td className="px-4 py-3"><span className={`px-2 py-0.5 rounded-full text-xs font-semibold ${statusBadge(d.status)}`}>{d.status}</span></td>
            <td className="px-4 py-3">{d.status === "won"
              ? <PaymentBadge deal={d} /> : <span className="text-[#777]">—</span>}</td>
            <td className="px-4 py-3 text-right tabular-nums">{money(d.mrr_minor, d.currency)}</td>
            <td className="px-4 py-3 text-right tabular-nums">{money(d.one_time_minor + d.setup_fee_minor, d.currency)}</td>
            <td className="px-4 py-3">{d.owner_name || "—"}</td>
            <td className="px-4 py-3">{d.next_action || "—"}</td></tr>)}
            {!allDeals.length && <tr><td colSpan={9} className="px-4 py-8 text-center text-[#777]">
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
            {columnDeals(col).map(d => <DealCard key={d.id} deal={d}
              onOpen={() => setOpenDealId(d.id)}
              selected={selectedIds.has(d.id)}
              onToggleSelect={() => toggleSelected(d.id)} />)}
            {!col.deals.length && <div className="text-xs text-[#777] text-center py-4">No deals</div>}
            {columnDeals(col).length < col.total &&
              <button className="w-full btn-ghost text-sm mb-2" disabled={loadingStage === col.id}
                onClick={() => loadMoreStage(col)}>
                {loadingStage === col.id ? "Loading…"
                  : `Load more (${columnDeals(col).length} of ${col.total})`}</button>}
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
    {wonDrop && <WonModal businessId={businessId} deal={wonDrop.deal}
      targetStageId={wonDrop.stage.id} targetStageName={wonDrop.stage.name}
      onClose={() => setWonDrop(null)}
      onDone={() => { setWonDrop(null); setExtraDeals({}); setStagePages({}); }} />}
    {selectedIds.size > 0 && <div role="region" aria-label="Bulk payment actions"
      className="fixed bottom-20 md:bottom-4 left-1/2 -translate-x-1/2 z-20 flex flex-wrap items-center gap-2 bg-white border border-[#E5E7EB] rounded-[24px] md:rounded-full shadow-[0_12px_32px_rgba(15,23,42,.12)] px-4 py-2.5 max-w-[calc(100vw-2rem)]">
      <span className="text-sm font-semibold whitespace-nowrap">
        {selectedIds.size} won deal{selectedIds.size === 1 ? "" : "s"} selected</span>
      <select aria-label="Bulk payment method" className="input !w-36 !h-9"
        value={bulkMethod} onChange={e => setBulkMethod(e.target.value as PaymentMethod)}>
        {PAYMENT_METHODS.map(m => <option key={m.value} value={m.value}>{m.label}</option>)}
      </select>
      <input type="date" aria-label="Bulk paid date" className="input !w-40 !h-9"
        value={bulkDate} onChange={e => setBulkDate(e.target.value)} />
      <button className="btn-primary text-sm whitespace-nowrap"
        disabled={bulkMarkPaid.isPending || !bulkDate}
        onClick={() => bulkMarkPaid.mutate()}>
        {bulkMarkPaid.isPending ? "Marking…" : "Mark paid"}</button>
      <button className="btn-ghost text-sm" onClick={() => setSelectedIds(new Set())}>
        Clear</button>
    </div>}
  </div>;
}

export function ContactDeals({ businessId, contactId }: { businessId: string; contactId: string }) {
  const [showCreate, setShowCreate] = useState(false);
  const [openDealId, setOpenDealId] = useState<string | null>(null);
  const deals = useQuery({ queryKey: ["deals", businessId, "contact", contactId],
    queryFn: async () => (await api.get<Paginated<Deal>>(
      `/api/v1/businesses/${businessId}/deals?contact_business_id=${contactId}&page_size=100`)).items });
  const pipelines = useQuery({ queryKey: ["pipelines", businessId],
    queryFn: () => api.get<PipelineT[]>(`/api/v1/businesses/${businessId}/pipelines`) });
  return <div>
    <div className="flex items-center justify-between mb-3">
      <h2 className="font-semibold">Deals</h2>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setShowCreate(true)}><Plus size={15} /> New deal</button>
    </div>
    <ErrorBox error={deals.error} />
    {deals.isLoading ? <TableSkeleton label="Loading deals" />
      : !deals.data?.length ? <div className="card p-8 text-center text-sm text-[#555]">
          No deals for this contact yet.</div>
      : <div className="card divide-y divide-[#F0F2F1]">{deals.data.map(d =>
          <button key={d.id} onClick={() => setOpenDealId(d.id)}
            className="w-full px-4 py-3 flex flex-wrap items-center gap-3 text-sm text-left hover:bg-[#F7FAF8]">
            <span className="flex-1 min-w-[180px]"><span className="font-semibold">{d.title}</span>
              {d.description?.trim() && <span title={d.description}
                className="block text-xs text-[#555] line-clamp-2">{d.description}</span>}
              <span className="block text-xs text-[#777]">{d.stage_name} · {d.days_in_stage}d in stage</span></span>
            <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${statusBadge(d.status)}`}>{d.status}</span>
            <PaymentBadge deal={d} />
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
    {products.isLoading ? <CardGridSkeleton cards={8} label="Loading products" />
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
