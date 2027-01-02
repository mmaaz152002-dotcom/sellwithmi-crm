import { CardGridSkeleton, TableSkeletonRows } from "../components/PageLoading";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Pause, Play, Plus, RefreshCw, Trash2, X } from "lucide-react";
import { api, type Paginated } from "../lib/api";
import { useAuth } from "../lib/auth";
import FinanceLedger from "../components/FinanceLedger";
import { CURRENCY_OPTIONS, money } from "../lib/money";
export { money, signedMoney, CURRENCY_OPTIONS } from "../lib/money";

export type Subscription = {
  id: string; business_id: string; business_name?: string;
  contact_business_id?: string; contact_name?: string; company_name?: string;
  owner_name?: string; name: string; status: string; interval: string;
  unit_price_minor: number; quantity: number; discount_percent: number;
  currency: string; period_amount_minor: number; mrr_minor: number;
  start_at?: string; trial_end_at?: string; next_billing_at?: string;
  cancel_at_period_end: boolean; source?: string;
};
export type Invoice = {
  id: string; business_id: string; business_name?: string;
  contact_business_id?: string; contact_name?: string; company_name?: string;
  subscription_id?: string; number: string; status: string; currency: string;
  issue_date: string; due_date?: string; is_overdue: boolean;
  subtotal_minor: number; vat_minor: number; total_minor: number;
  amount_paid_minor: number; balance_minor: number; notes?: string; source?: string;
  line_items: { id: string; name: string; quantity: number; unit_price_minor: number;
    discount_percent: number; vat_rate_bps: number; line_total_minor: number }[];
  payments?: Payment[];
};
export type Payment = {
  id: string; business_id: string; business_name?: string; invoice_id?: string;
  invoice_number?: string; subscription_name?: string; contact_name?: string;
  company_name?: string; owner_name?: string; amount_minor: number; currency: string;
  method: string; status: string; paid_at: string; description?: string; source?: string;
  category?: string; account?: string; counterparty?: string; origin?: string;
};
export type Expense = {
  id: string; business_id: string; business_name?: string; category: string;
  vendor?: string; amount_minor: number; currency: string; expense_date: string;
  recurring_interval: string; receipt_note?: string; source?: string;
  title?: string; description?: string; status?: string; account?: string;
  counterparty?: string; origin?: string;
};
export type FinanceSummary = {
  primary_currency: string; mrr_minor: number; arr_minor: number;
  collected_total_minor: number; collected_month_minor: number;
  outstanding_minor: number; overdue_minor: number;
  expenses_month_minor: number; profit_month_minor: number; profit_total_minor: number;
  active_subscriptions: number; trial_subscriptions: number;
  past_due_subscriptions: number; churn_rate_percent: number;
  sample_data_present: boolean; note: string;
  currencies: Record<string, { mrr_minor: number; collected_month_minor: number }>;
  monthly_series: { month: string; collected_minor: number; expenses_minor?: number;
    net_minor?: number; income_minor?: number; currency?: string }[];
  revenue_by_product: { product_id?: string; name: string; currency: string; amount_minor: number }[];
  revenue_by_person: { user_id?: string; name: string; currency: string; amount_minor: number }[];
  revenue_by_business: { business_id: string; business_name?: string; currency: string;
    amount_minor: number; mrr_minor: number }[];
  revenue_per_contact: { contact_business_id: string; business_id: string;
    contact_name?: string; company_name?: string; currency: string;
    ltv_minor: number; mrr_minor: number }[];
};
type ContactFinanceData = {
  primary_currency: string; ltv_minor: number; total_paid_minor: number;
  mrr_minor: number; outstanding_minor: number; last_payment_at?: string;
  next_billing_at?: string; customer_since?: string;
  subscriptions: Subscription[]; invoices: Invoice[]; payments: Payment[];
};
type ContactOption = { id: string; name: string; company_name?: string };
type ProductOption = { id: string; name: string; pricing_model: string;
  price_minor: number; currency: string };

const dateText = (value?: string) =>
  value ? new Date(value).toLocaleDateString("en-GB",
    { day: "numeric", month: "short", year: "numeric" }) : "—";
const toMinor = (value: string) => Math.round((parseFloat(value) || 0) * 100);
export const statusBadge = (status: string) =>
  ["active", "paid", "succeeded"].includes(status) ? "bg-[#E3FAF5] text-[#007A38]"
  : ["past_due", "overdue", "failed", "cancelled"].includes(status)
    ? "bg-[#FEE2E2] text-[#B91C1C]"
  : ["trial", "pending", "partially_paid", "sent"].includes(status)
    ? "bg-[#FEF3C7] text-[#92400E]" : "bg-[#F0F2F1] text-[#555]";
export const Badge = ({ status }: { status: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${statusBadge(status)}`}>
    {status.replaceAll("_", " ")}</span>;

function Modal({ title, onClose, children }: {
  title: string; onClose: () => void; children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-2xl max-h-[90dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>{children}
    </div></div>;
}
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block">
    <span className="block text-[13px] font-medium mb-1.5">{label}</span>{children}</label>;
}
function CurrencyField({ value, onChange }: {
  value: string; onChange: (e: React.ChangeEvent<HTMLSelectElement>) => void }) {
  return <Field label="Currency">
    <select className="input" value={value || "HUF"} onChange={onChange}>
      {CURRENCY_OPTIONS.map(c => <option key={c} value={c}>{c}</option>)}
    </select></Field>;
}
function ErrorBox({ error }: { error: unknown }) {
  return error ? <div className="card p-4 text-sm text-[#B91C1C] bg-[#FEF2F2] mb-4">
    {error instanceof Error ? error.message : "Something went wrong"}</div> : null;
}
function EmptyRow({ text }: { text: string }) {
  return <div className="p-8 text-center text-sm text-[#777]">{text}</div>;
}
function Kpi({ label, value, note }: { label: string; value: string; note: string }) {
  return <div className="card p-5">
    <div className="text-sm font-medium text-[#555]">{label}</div>
    <div className="text-[30px] font-semibold tabular-nums mt-1">{value}</div>
    <div className="text-xs text-[#777] mt-1">{note}</div></div>;
}

const summaryPath = (businessId: string) => businessId === "all"
  ? "/api/v1/finance/summary" : `/api/v1/businesses/${businessId}/finance/summary`;
const collectionPath = (businessId: string, name: string) => businessId === "all"
  ? `/api/v1/finance/${name}` : `/api/v1/businesses/${businessId}/${name}`;

export function useFinanceSummary(businessId: string) {
  return useQuery({ queryKey: ["finance", "summary", businessId],
    queryFn: () => api.get<FinanceSummary>(summaryPath(businessId)) });
}

export function ContactFinance({ businessId, contactId }: {
  businessId: string; contactId: string }) {
  const q = useQuery({ queryKey: ["finance", "contact", businessId, contactId],
    queryFn: () => api.get<ContactFinanceData>(
      `/api/v1/businesses/${businessId}/contacts/${contactId}/finance`) });
  if (q.isLoading) return <CardGridSkeleton label="Loading finance" />;
  if (q.error || !q.data) return <div className="card p-8 text-center text-sm text-[#555]">
    {q.error instanceof Error && q.error.message.includes("finance.view")
      ? "You don't have finance permission for this business."
      : "Finance could not be loaded."}</div>;
  const f = q.data;
  const active = f.subscriptions.filter(s =>
    ["active", "trial", "past_due"].includes(s.status));
  return <div className="space-y-4">
    <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
      <Kpi label="Lifetime Value" value={money(f.ltv_minor, f.primary_currency)}
        note={`Last payment ${dateText(f.last_payment_at)}`} />
      <Kpi label="MRR" value={`${money(f.mrr_minor, f.primary_currency)} / month`}
        note={active.length ? active.map(s => s.name).join(", ") : "No active subscription"} />
      <Kpi label="Outstanding" value={money(f.outstanding_minor, f.primary_currency)}
        note={f.outstanding_minor ? "Open invoice balance" : "All invoices paid"} />
      <Kpi label="Customer Since" value={dateText(f.customer_since)}
        note={`Next billing ${dateText(f.next_billing_at)}`} />
    </div>
    <div className="grid lg:grid-cols-2 gap-4">
      <div className="card p-5">
        <h2 className="font-semibold mb-3">Subscriptions</h2>
        {!f.subscriptions.length ? <EmptyRow text="No subscriptions yet." />
        : <div className="space-y-3">{f.subscriptions.map(s =>
          <div key={s.id} className="flex items-center gap-3 text-sm">
            <div className="flex-1 min-w-0">
              <div className="font-semibold truncate">{s.name}</div>
              <div className="text-xs text-[#777]">
                {s.interval} · next billing {dateText(s.next_billing_at)}
                {s.source === "sample_seed" ? " · sample" : ""}</div></div>
            <span className="font-semibold tabular-nums">
              {money(s.period_amount_minor, s.currency)}/{s.interval === "yearly" ? "yr" : "mo"}</span>
            <Badge status={s.status} /></div>)}</div>}
      </div>
      <div className="card p-5">
        <h2 className="font-semibold mb-3">Payments</h2>
        {!f.payments.length ? <EmptyRow text="No payments yet." />
        : <div className="space-y-2">{f.payments.slice(0, 8).map(p =>
          <div key={p.id} className="flex items-center gap-3 text-sm">
            <span className="text-[#777] w-24 shrink-0">{dateText(p.paid_at)}</span>
            <span className="flex-1 truncate">{p.description || p.invoice_number ||
              p.subscription_name || p.method}</span>
            <span className="font-semibold tabular-nums">{money(p.amount_minor, p.currency)}</span>
            <Badge status={p.status} /></div>)}</div>}
      </div>
    </div>
    <div className="card p-5">
      <h2 className="font-semibold mb-3">Invoices</h2>
      {!f.invoices.length ? <EmptyRow text="No invoices yet." />
      : <div className="overflow-x-auto"><table className="w-full text-sm">
        <thead><tr className="text-left text-xs text-[#777]">
          <th className="py-2 pr-3">Number</th><th className="py-2 pr-3">Issued</th>
          <th className="py-2 pr-3">Due</th><th className="py-2 pr-3 text-right">Total</th>
          <th className="py-2 pr-3 text-right">Balance</th><th className="py-2">Status</th></tr></thead>
        <tbody>{f.invoices.map(inv => <tr key={inv.id} className="border-t border-[#F0F2F1]">
          <td className="py-2.5 pr-3 font-semibold">{inv.number}</td>
          <td className="py-2.5 pr-3">{dateText(inv.issue_date)}</td>
          <td className="py-2.5 pr-3">{dateText(inv.due_date)}</td>
          <td className="py-2.5 pr-3 text-right tabular-nums">{money(inv.total_minor, inv.currency)}</td>
          <td className="py-2.5 pr-3 text-right tabular-nums">{money(inv.balance_minor, inv.currency)}</td>
          <td className="py-2.5"><Badge status={inv.is_overdue ? "overdue" : inv.status} /></td>
        </tr>)}</tbody></table></div>}
    </div>
  </div>;
}

export default function FinancePage() {
  const { me, businessId } = useAuth();
  const qc = useQueryClient();
  const isAll = businessId === "all";
  const [tab, setTab] = useState("ledger");
  const [ledgerSheetDirty, setLedgerSheetDirty] = useState(false);
  const [modal, setModal] = useState<string | null>(null);
  const [invoiceDetail, setInvoiceDetail] = useState<Invoice | null>(null);
  const [changePlanSub, setChangePlanSub] = useState<Subscription | null>(null);
  const [editExpense, setEditExpense] = useState<Expense | null>(null);
  const [form, setForm] = useState<Record<string, string>>({});
  const set = (key: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm(prev => ({ ...prev, [key]: e.target.value }));

  const summary = useFinanceSummary(businessId);
  const subs = useQuery({ queryKey: ["finance", "subscriptions", businessId],
    queryFn: () => api.get<Subscription[]>(collectionPath(businessId, "subscriptions")) });
  const invoices = useQuery({ queryKey: ["finance", "invoices", businessId],
    queryFn: () => api.get<Invoice[]>(collectionPath(businessId, "invoices")) });
  const payments = useQuery({ queryKey: ["finance", "payments", businessId],
    queryFn: () => api.get<Payment[]>(collectionPath(businessId, "payments")) });
  const expenses = useQuery({ queryKey: ["finance", "expenses", businessId],
    queryFn: () => api.get<Expense[]>(collectionPath(businessId, "expenses")) });
  const contacts = useQuery({ queryKey: ["contacts", businessId], enabled: !isAll,
    queryFn: async () => (await api.get<Paginated<ContactOption>>(`/api/v1/businesses/${businessId}/contacts?page_size=100`)).items });
  const products = useQuery({ queryKey: ["products", businessId], enabled: !isAll,
    queryFn: () => api.get<ProductOption[]>(`/api/v1/businesses/${businessId}/products`) });

  const invalidate = () => qc.invalidateQueries({ queryKey: ["finance"] });
  const act = useMutation({
    mutationFn: ({ path, body, method }: { path: string; body?: unknown; method?: string }) =>
      method === "DELETE" ? api.del(path) : api.post(path, body),
    onSuccess: () => { invalidate(); setModal(null); setChangePlanSub(null);
      setEditExpense(null); setInvoiceDetail(null); },
  });
  const bizPath = (rowBusinessId: string, rest: string) =>
    `/api/v1/businesses/${rowBusinessId}/${rest}`;

  const submitCreate = () => {
    if (modal === "subscription") {
      act.mutate({ path: bizPath(businessId, "subscriptions"), body: {
        contact_business_id: form.contact_id || null,
        product_id: form.product_id || null,
        name: form.name || null, interval: form.interval || "monthly",
        unit_price_minor: form.price ? toMinor(form.price) : null,
        trial_days: form.trial_days ? parseInt(form.trial_days) : null,
        create_invoice: form.create_invoice === "yes",
      }});
    } else if (modal === "invoice") {
      act.mutate({ path: bizPath(businessId, "invoices"), body: {
        contact_business_id: form.contact_id || null,
        currency: form.currency || "HUF",
        line_items: [{ name: form.line_name || "Service",
          quantity: parseInt(form.quantity || "1"),
          unit_price_minor: toMinor(form.price || "0"),
          vat_rate_bps: Math.round((parseFloat(form.vat || "0")) * 100) }],
      }});
    } else if (modal === "payment") {
      act.mutate({ path: bizPath(businessId, "payments"), body: {
        invoice_id: form.invoice_id || null,
        contact_business_id: form.contact_id || null,
        amount_minor: toMinor(form.amount || "0"),
        currency: form.currency || "HUF",
        method: form.method || "bank_transfer", status: form.status || "succeeded",
        ...(form.category ? { category: form.category } : {}),
        ...(form.account ? { account: form.account } : {}),
        ...(form.date ? { paid_at: form.date } : {}),
        ...(form.description ? { description: form.description } : {}),
      }});
    } else if (modal === "expense") {
      const body = { category: form.category || "Other", vendor: form.vendor || null,
        title: form.title || null, status: form.status || "paid",
        account: form.account || null,
        ...(form.date ? { expense_date: form.date } : {}),
        amount_minor: toMinor(form.amount || "0"),
        currency: form.currency || "HUF",
        recurring_interval: form.recurring || "none",
        receipt_note: form.receipt_note || null };
      if (editExpense) {
        api.patch(bizPath(editExpense.business_id, `expenses/${editExpense.id}`), body)
          .then(() => { invalidate(); setModal(null); setEditExpense(null); })
          .catch(err => alert(err instanceof Error ? err.message : "Failed"));
      } else {
        act.mutate({ path: bizPath(businessId, "expenses"), body });
      }
    }
  };

  const s = summary.data;
  const tabs = [["ledger", "Ledger"], ["subscriptions", "Subscriptions"],
    ["invoices", "Invoices"], ["payments", "Payments"], ["expenses", "Expenses"],
    ["revenue", "Revenue"]];
  const businessCurrency = me?.memberships.find(m => m.business_id === businessId)
    ?.currency;
  const defaultCurrency = businessCurrency
    && (CURRENCY_OPTIONS as readonly string[]).includes(businessCurrency)
    ? businessCurrency : "HUF";
  const openCreate = (kind: string) => {
    setForm({ currency: defaultCurrency, date: new Date().toISOString().slice(0, 10),
      status: kind === "payment" ? "succeeded" : "paid" });
    setEditExpense(null); setModal(kind); };

  return <div className="space-y-4">
    <div className="flex flex-wrap items-end gap-3">
      <div className="flex-1 min-w-[240px]">
        <h1 className="text-[26px] font-semibold">Finance</h1>
        <p className="text-sm text-[#555]">
          Ledger, subscriptions, invoices, payments and revenue
          {isAll ? " across all businesses you can access" : ""}.
          {s?.sample_data_present ? " Includes labeled sample data." : ""}</p>
      </div>
      {!isAll && <button className="btn-ghost text-sm flex items-center gap-2"
        disabled={act.isPending}
        onClick={() => act.mutate({ path: bizPath(businessId, "finance/run-renewals") })}>
        <RefreshCw size={16} /> Run renewals</button>}
    </div>
    <ErrorBox error={summary.error || act.error} />
    {summary.isLoading || !s
      ? <CardGridSkeleton label="Loading finance" />
      : <>
        <div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
          <Kpi label="MRR" value={money(s.mrr_minor, s.primary_currency)}
            note={`${s.active_subscriptions} active · ${s.trial_subscriptions} trial · ARR ${money(s.arr_minor, s.primary_currency)}`} />
          <Kpi label="Collected this month"
            value={money(s.collected_month_minor, s.primary_currency)}
            note={`Total collected ${money(s.collected_total_minor, s.primary_currency)}`} />
          <Kpi label="Outstanding" value={money(s.outstanding_minor, s.primary_currency)}
            note={s.overdue_minor
              ? `${money(s.overdue_minor, s.primary_currency)} overdue` : "Nothing overdue"} />
          <Kpi label="Profit this month" value={money(s.profit_month_minor, s.primary_currency)}
            note={`Expenses ${money(s.expenses_month_minor, s.primary_currency)} · churn ${s.churn_rate_percent}%`} />
        </div>
        {Object.keys(s.currencies).length > 1 &&
          <p className="text-xs text-[#777]">{s.note} Currencies: {
            Object.entries(s.currencies).map(([cur, v]) =>
              `${cur} MRR ${money(v.mrr_minor, cur)}`).join(" · ")}</p>}
      </>}
    <div className="flex flex-wrap gap-2 items-center">
      {tabs.map(([id, label]) =>
        <button key={id} onClick={() => {
          if (tab === "ledger" && id !== "ledger" && ledgerSheetDirty
            && !confirm("You have unsaved sheet changes. "
              + "Discard them and leave the Ledger?")) return;
          setTab(id);
        }}
          className={`px-4 py-2 rounded-full text-sm font-semibold ${
            tab === id ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
          {label}</button>)}
      <div className="flex-1" />
      {tab !== "revenue" && tab !== "ledger" && (isAll
        ? <span className="text-xs text-[#777]">Select a business to create records</span>
        : <button className="btn-primary text-sm flex items-center gap-1"
            onClick={() => openCreate(tab.slice(0, -1))}>
            <Plus size={16} /> New {tab.slice(0, -1)}</button>)}
    </div>

    {tab === "ledger" &&
      <FinanceLedger businessId={businessId} memberships={me?.memberships || []}
        onSheetDirtyChange={setLedgerSheetDirty} />}

    {tab === "subscriptions" && <div className="card overflow-x-auto">
      {subs.isLoading ? <TableSkeletonRows label="Loading subscriptions" />
      : !subs.data?.length ? <EmptyRow text="No subscriptions yet. Win a deal or create one." />
      : <table className="w-full text-sm min-w-[760px]">
        <thead><tr className="text-left text-xs text-[#777]">
          <th className="px-4 py-3">Plan</th><th className="px-4 py-3">Customer</th>
          <th className="px-4 py-3 text-right">Price</th>
          <th className="px-4 py-3 text-right">MRR</th>
          <th className="px-4 py-3">Next billing</th><th className="px-4 py-3">Status</th>
          <th className="px-4 py-3">Actions</th></tr></thead>
        <tbody>{subs.data.map(sub => <tr key={sub.id} className="border-t border-[#F0F2F1]">
          <td className="px-4 py-3"><div className="font-semibold">{sub.name}</div>
            <div className="text-xs text-[#777]">{sub.interval}
              {isAll && sub.business_name ? ` · ${sub.business_name}` : ""}
              {sub.source === "sample_seed" ? " · sample" : ""}
              {sub.cancel_at_period_end ? " · cancels at period end" : ""}</div></td>
          <td className="px-4 py-3">{sub.company_name || sub.contact_name || "—"}
            <div className="text-xs text-[#777]">{sub.contact_name || ""}</div></td>
          <td className="px-4 py-3 text-right tabular-nums">
            {money(sub.period_amount_minor, sub.currency)}</td>
          <td className="px-4 py-3 text-right tabular-nums font-semibold">
            {money(sub.mrr_minor, sub.currency)}</td>
          <td className="px-4 py-3">{dateText(sub.next_billing_at)}</td>
          <td className="px-4 py-3"><Badge status={sub.status} /></td>
          <td className="px-4 py-3"><div className="flex gap-1">
            {["active", "past_due", "trial"].includes(sub.status) &&
              <button className="btn-ghost !px-2.5 !py-1 text-xs flex items-center gap-1"
                onClick={() => act.mutate({ path: bizPath(sub.business_id,
                  `subscriptions/${sub.id}/pause`) })}><Pause size={13} /> Pause</button>}
            {sub.status === "paused" &&
              <button className="btn-ghost !px-2.5 !py-1 text-xs flex items-center gap-1"
                onClick={() => act.mutate({ path: bizPath(sub.business_id,
                  `subscriptions/${sub.id}/resume`) })}><Play size={13} /> Resume</button>}
            {sub.status !== "cancelled" && <>
              <button className="btn-ghost !px-2.5 !py-1 text-xs"
                onClick={() => { setForm({ name: sub.name,
                  price: String(sub.unit_price_minor / 100) });
                  setChangePlanSub(sub); }}>Change plan</button>
              <button className="btn-ghost !px-2.5 !py-1 text-xs text-[#B91C1C]"
                onClick={() => { if (confirm(`Cancel ${sub.name} now?`))
                  act.mutate({ path: bizPath(sub.business_id,
                    `subscriptions/${sub.id}/cancel`), body: {} }); }}>Cancel</button>
            </>}
          </div></td></tr>)}</tbody></table>}
    </div>}

    {tab === "invoices" && <div className="card overflow-x-auto">
      {invoices.isLoading ? <TableSkeletonRows label="Loading invoices" />
      : !invoices.data?.length ? <EmptyRow text="No invoices yet." />
      : <table className="w-full text-sm min-w-[760px]">
        <thead><tr className="text-left text-xs text-[#777]">
          <th className="px-4 py-3">Number</th><th className="px-4 py-3">Customer</th>
          <th className="px-4 py-3">Issued</th><th className="px-4 py-3">Due</th>
          <th className="px-4 py-3 text-right">Total</th>
          <th className="px-4 py-3 text-right">Balance</th>
          <th className="px-4 py-3">Status</th><th className="px-4 py-3">Actions</th></tr></thead>
        <tbody>{invoices.data.map(inv => <tr key={inv.id} className="border-t border-[#F0F2F1]">
          <td className="px-4 py-3 font-semibold">{inv.number}
            {inv.source === "sample_seed" &&
              <span className="text-xs text-[#777] font-normal"> sample</span>}</td>
          <td className="px-4 py-3">{inv.company_name || inv.contact_name || "—"}
            {isAll && inv.business_name &&
              <div className="text-xs text-[#777]">{inv.business_name}</div>}</td>
          <td className="px-4 py-3">{dateText(inv.issue_date)}</td>
          <td className="px-4 py-3">{dateText(inv.due_date)}</td>
          <td className="px-4 py-3 text-right tabular-nums font-semibold">
            {money(inv.total_minor, inv.currency)}</td>
          <td className="px-4 py-3 text-right tabular-nums">
            {money(inv.balance_minor, inv.currency)}</td>
          <td className="px-4 py-3"><Badge status={inv.is_overdue ? "overdue" : inv.status} /></td>
          <td className="px-4 py-3"><div className="flex gap-1">
            <button className="btn-ghost !px-2.5 !py-1 text-xs"
              onClick={() => api.get<Invoice>(bizPath(inv.business_id, `invoices/${inv.id}`))
                .then(setInvoiceDetail).catch(err => alert(String(err)))}>View</button>
            {inv.status === "draft" &&
              <button className="btn-ghost !px-2.5 !py-1 text-xs"
                onClick={() => act.mutate({ path: bizPath(inv.business_id,
                  `invoices/${inv.id}/send`) })}>Mark sent</button>}
            <button className="btn-ghost !px-2.5 !py-1 text-xs flex items-center gap-1"
              onClick={() => api.download(
                bizPath(inv.business_id, `invoices/${inv.id}/pdf`), `${inv.number}.pdf`)}>
              <Download size={13} /> PDF</button>
          </div></td></tr>)}</tbody></table>}
    </div>}

    {tab === "payments" && <div className="card overflow-x-auto">
      {payments.isLoading ? <TableSkeletonRows label="Loading payments" />
      : !payments.data?.length ? <EmptyRow text="No payments yet." />
      : <table className="w-full text-sm min-w-[760px]">
        <thead><tr className="text-left text-xs text-[#777]">
          <th className="px-4 py-3">Date</th><th className="px-4 py-3">Customer</th>
          <th className="px-4 py-3">For</th><th className="px-4 py-3">Category</th><th className="px-4 py-3">Method</th>
          <th className="px-4 py-3 text-right">Amount</th>
          <th className="px-4 py-3">Status</th><th className="px-4 py-3">Actions</th></tr></thead>
        <tbody>{payments.data.map(p => <tr key={p.id} className="border-t border-[#F0F2F1]">
          <td className="px-4 py-3">{dateText(p.paid_at)}</td>
          <td className="px-4 py-3">{p.company_name || p.contact_name || "—"}
            {isAll && p.business_name &&
              <div className="text-xs text-[#777]">{p.business_name}</div>}</td>
          <td className="px-4 py-3">{p.invoice_number || p.subscription_name ||
            p.description || "—"}{p.source === "sample_seed" ? " (sample)" : ""}</td>
          <td className="px-4 py-3">{p.category || "—"}</td>
          <td className="px-4 py-3 capitalize">{p.method.replaceAll("_", " ")}
            {p.account && <div className="text-xs text-[#777] normal-case">{p.account}</div>}</td>
          <td className="px-4 py-3 text-right tabular-nums font-semibold">
            {p.status === "refunded" ? "−" : ""}{money(p.amount_minor, p.currency)}</td>
          <td className="px-4 py-3"><Badge status={p.status} /></td>
          <td className="px-4 py-3">{p.status === "succeeded" &&
            <button className="btn-ghost !px-2.5 !py-1 text-xs"
              onClick={() => { const amount = prompt(`Refund amount in ${p.currency} (blank = full):`);
                if (amount !== null) act.mutate({ path: bizPath(p.business_id,
                  `payments/${p.id}/refund`),
                  body: amount ? { amount_minor: toMinor(amount) } : {} }); }}>
              Refund</button>}</td></tr>)}</tbody></table>}
    </div>}

    {tab === "expenses" && <div className="card overflow-x-auto">
      {expenses.isLoading ? <TableSkeletonRows label="Loading expenses" />
      : !expenses.data?.length ? <EmptyRow text="No expenses yet." />
      : <table className="w-full text-sm min-w-[700px]">
        <thead><tr className="text-left text-xs text-[#777]">
          <th className="px-4 py-3">Date</th><th className="px-4 py-3">Title / category</th>
          <th className="px-4 py-3">Vendor</th><th className="px-4 py-3">Account</th>
          <th className="px-4 py-3">Status</th><th className="px-4 py-3">Recurring</th>
          <th className="px-4 py-3 text-right">Amount</th>
          <th className="px-4 py-3">Actions</th></tr></thead>
        <tbody>{expenses.data.map(exp => <tr key={exp.id} className="border-t border-[#F0F2F1]">
          <td className="px-4 py-3">{dateText(exp.expense_date)}</td>
          <td className="px-4 py-3"><span className="font-semibold">
            {exp.title || exp.category}</span>
            {exp.title && <div className="text-xs text-[#777]">{exp.category}</div>}
            {exp.source === "sample_seed" &&
              <span className="text-xs text-[#777]"> sample</span>}</td>
          <td className="px-4 py-3">{exp.vendor || "—"}
            {isAll && exp.business_name &&
              <div className="text-xs text-[#777]">{exp.business_name}</div>}</td>
          <td className="px-4 py-3">{exp.account || "—"}</td>
          <td className="px-4 py-3">{exp.status
            ? <Badge status={exp.status} /> : "—"}</td>
          <td className="px-4 py-3 capitalize">{exp.recurring_interval}</td>
          <td className="px-4 py-3 text-right tabular-nums font-semibold">
            {money(exp.amount_minor, exp.currency)}</td>
          <td className="px-4 py-3"><div className="flex gap-1">
            <button className="btn-ghost !px-2.5 !py-1 text-xs" onClick={() => {
              setEditExpense(exp);
              setForm({ category: exp.category, vendor: exp.vendor || "",
                title: exp.title || "", status: exp.status || "paid",
                account: exp.account || "", currency: exp.currency,
                date: (exp.expense_date || "").slice(0, 10),
                amount: String(exp.amount_minor / 100),
                recurring: exp.recurring_interval,
                receipt_note: exp.receipt_note || "" });
              setModal("expense"); }}>Edit</button>
            <button className="btn-ghost !px-2.5 !py-1 text-xs text-[#B91C1C]"
              aria-label="Delete expense"
              onClick={() => { if (confirm("Delete this expense?"))
                act.mutate({ path: bizPath(exp.business_id, `expenses/${exp.id}`),
                  method: "DELETE" }); }}><Trash2 size={13} /></button>
          </div></td></tr>)}</tbody></table>}
    </div>}

    {tab === "revenue" && s && <div className="grid lg:grid-cols-2 gap-4">
      {([["Revenue by product", s.revenue_by_product.map(r =>
            [r.name, money(r.amount_minor, r.currency)] as [string, string])],
         ["Revenue by person", s.revenue_by_person.map(r =>
            [r.name, money(r.amount_minor, r.currency)] as [string, string])],
         ["Revenue by business", s.revenue_by_business.map(r =>
            [r.business_name || r.business_id,
             `${money(r.amount_minor, r.currency)} · MRR ${money(r.mrr_minor, r.currency)}`] as [string, string])],
         ["Revenue per contact (LTV)", s.revenue_per_contact.map(r =>
            [`${r.contact_name || "—"}${r.company_name ? ` · ${r.company_name}` : ""}`,
             `LTV ${money(r.ltv_minor, r.currency)} · MRR ${money(r.mrr_minor, r.currency)}`] as [string, string])],
        ] as [string, [string, string][]][]).map(([title, rows]) =>
        <div key={title} className="card p-5">
          <h2 className="font-semibold mb-3">{title}</h2>
          {!rows.length ? <EmptyRow text="No collected revenue yet." />
          : <div className="space-y-2">{rows.map(([name, value], idx) =>
            <div key={idx} className="flex justify-between gap-3 text-sm">
              <span className="truncate">{name}</span>
              <span className="font-semibold tabular-nums shrink-0">{value}</span>
            </div>)}</div>}
        </div>)}
    </div>}

    {modal && <Modal title={`${editExpense ? "Edit" : "New"} ${modal}`}
      onClose={() => { setModal(null); setEditExpense(null); }}>
      <div className="space-y-4">
        {(modal === "subscription" || modal === "invoice" || modal === "payment") &&
          <Field label="Contact">
            <select className="input" value={form.contact_id || ""} onChange={set("contact_id")}>
              <option value="">Select contact…</option>
              {contacts.data?.map(c => <option key={c.id} value={c.id}>
                {c.name}{c.company_name ? ` · ${c.company_name}` : ""}</option>)}
            </select></Field>}
        {modal === "subscription" && <>
          <Field label="Product / plan">
            <select className="input" value={form.product_id || ""} onChange={set("product_id")}>
              <option value="">Custom plan…</option>
              {products.data?.filter(p => ["monthly", "yearly"].includes(p.pricing_model))
                .map(p => <option key={p.id} value={p.id}>
                  {p.name} — {money(p.price_minor, p.currency)}/{p.pricing_model}</option>)}
            </select></Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label="Custom name"><input className="input" value={form.name || ""}
              onChange={set("name")} placeholder="e.g. Majlis" /></Field>
            <Field label="Price"><input className="input" type="number" min="0"
              step="0.01" value={form.price || ""} onChange={set("price")} /></Field>
            <Field label="Interval"><select className="input"
              value={form.interval || "monthly"} onChange={set("interval")}>
              <option value="monthly">Monthly</option>
              <option value="yearly">Yearly</option></select></Field>
            <Field label="Trial days"><input className="input" type="number" min="0"
              value={form.trial_days || ""} onChange={set("trial_days")} /></Field>
          </div>
          <Field label="Create first invoice now?">
            <select className="input" value={form.create_invoice || "no"}
              onChange={set("create_invoice")}>
              <option value="no">No</option><option value="yes">Yes</option></select></Field>
        </>}
        {modal === "invoice" && <div className="grid grid-cols-2 gap-4">
          <Field label="Line description"><input className="input"
            value={form.line_name || ""} onChange={set("line_name")} /></Field>
          <CurrencyField value={form.currency || "HUF"} onChange={set("currency")} />
          <Field label={`Amount (${form.currency || "HUF"}, net)`}>
            <input className="input" type="number" min="0"
            step="0.01" value={form.price || ""} onChange={set("price")} /></Field>
          <Field label="Quantity"><input className="input" type="number" min="1"
            value={form.quantity || "1"} onChange={set("quantity")} /></Field>
          <Field label="VAT %"><input className="input" type="number" min="0" step="0.1"
            value={form.vat || "0"} onChange={set("vat")} /></Field>
        </div>}
        {modal === "payment" && <>
          <Field label="Invoice (optional)">
            <select className="input" value={form.invoice_id || ""} onChange={set("invoice_id")}>
              <option value="">No invoice…</option>
              {invoices.data?.filter(i => i.balance_minor > 0).map(i =>
                <option key={i.id} value={i.id}>
                  {i.number} — {money(i.balance_minor, i.currency)} open</option>)}
            </select></Field>
          <div className="grid grid-cols-2 gap-4">
            <Field label={`Amount (${form.currency || "HUF"})`}>
              <input className="input" type="number" min="0"
              step="0.01" value={form.amount || ""} onChange={set("amount")} /></Field>
            <CurrencyField value={form.currency || "HUF"} onChange={set("currency")} />
            <Field label="Date"><input className="input" type="date"
              value={form.date || ""} onChange={set("date")} /></Field>
            <Field label="Category"><input className="input" value={form.category || ""}
              onChange={set("category")} placeholder="e.g. Subscriptions, Services" /></Field>
            <Field label="Account / source"><input className="input"
              value={form.account || ""} onChange={set("account")}
              placeholder="Bank, Stripe, cash…" /></Field>
            <Field label="Description"><input className="input"
              value={form.description || ""} onChange={set("description")} /></Field>
            <Field label="Method"><select className="input"
              value={form.method || "bank_transfer"} onChange={set("method")}>
              <option value="bank_transfer">Bank transfer</option>
              <option value="card">Card</option><option value="cash">Cash</option>
              <option value="stripe">Stripe</option>
              <option value="manual">Manual</option></select></Field>
            <Field label="Status"><select className="input"
              value={form.status || "succeeded"} onChange={set("status")}>
              <option value="succeeded">Succeeded</option>
              <option value="pending">Pending</option>
              <option value="failed">Failed</option></select></Field>
          </div>
        </>}
        {modal === "expense" && <div className="grid grid-cols-2 gap-4">
          <Field label="Title"><input className="input" value={form.title || ""}
            onChange={set("title")} placeholder="e.g. Hetzner server — January" /></Field>
          <Field label="Category"><input className="input" value={form.category || ""}
            onChange={set("category")} placeholder="Hosting, Tools, Ads…" /></Field>
          <Field label="Vendor"><input className="input" value={form.vendor || ""}
            onChange={set("vendor")} /></Field>
          <Field label="Account / source"><input className="input"
            value={form.account || ""} onChange={set("account")}
            placeholder="Bank, card, cash…" /></Field>
          <Field label={`Amount (${form.currency || "HUF"})`}>
            <input className="input" type="number" min="0"
            step="0.01" value={form.amount || ""} onChange={set("amount")} /></Field>
          <CurrencyField value={form.currency || "HUF"} onChange={set("currency")} />
          <Field label="Date"><input className="input" type="date"
            value={form.date || ""} onChange={set("date")} /></Field>
          <Field label="Status"><select className="input"
            value={form.status || "paid"} onChange={set("status")}>
            <option value="paid">Paid</option><option value="pending">Pending</option>
            <option value="overdue">Overdue</option></select></Field>
          <Field label="Recurring"><select className="input"
            value={form.recurring || "none"} onChange={set("recurring")}>
            <option value="none">One-time</option><option value="monthly">Monthly</option>
            <option value="yearly">Yearly</option></select></Field>
          <Field label="Receipt note"><input className="input"
            value={form.receipt_note || ""} onChange={set("receipt_note")} /></Field>
        </div>}
        <ErrorBox error={act.error} />
        <div className="flex justify-end gap-2">
          <button className="btn-ghost text-sm"
            onClick={() => { setModal(null); setEditExpense(null); }}>Cancel</button>
          <button className="btn-primary text-sm" disabled={act.isPending}
            onClick={submitCreate}>{editExpense ? "Save changes" : `Create ${modal}`}</button>
        </div>
      </div>
    </Modal>}

    {changePlanSub && <Modal title={`Change plan — ${changePlanSub.name}`}
      onClose={() => setChangePlanSub(null)}>
      <div className="space-y-4">
        <Field label="New plan name"><input className="input" value={form.name || ""}
          onChange={set("name")} /></Field>
        <Field label={`New price (${changePlanSub.currency} / ${changePlanSub.interval})`}>
          <input className="input" type="number" min="0" step="0.01"
            value={form.price || ""} onChange={set("price")} /></Field>
        <div className="flex justify-end gap-2">
          <button className="btn-ghost text-sm" onClick={() => setChangePlanSub(null)}>
            Cancel</button>
          <button className="btn-primary text-sm" disabled={act.isPending}
            onClick={() => act.mutate({ path: bizPath(changePlanSub.business_id,
              `subscriptions/${changePlanSub.id}/change-plan`),
              body: { name: form.name || null,
                unit_price_minor: form.price ? toMinor(form.price) : null } })}>
            Change plan</button>
        </div>
      </div>
    </Modal>}

    {invoiceDetail && <Modal title={`Invoice ${invoiceDetail.number}`}
      onClose={() => setInvoiceDetail(null)}>
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap gap-2 items-center">
          <Badge status={invoiceDetail.is_overdue ? "overdue" : invoiceDetail.status} />
          <span>{invoiceDetail.company_name || invoiceDetail.contact_name || ""}</span>
          <span className="text-[#777]">Issued {dateText(invoiceDetail.issue_date)} ·
            due {dateText(invoiceDetail.due_date)}</span>
        </div>
        <div className="divide-y divide-[#F0F2F1]">
          {invoiceDetail.line_items.map(li =>
            <div key={li.id} className="py-2.5 flex justify-between gap-3">
              <span>{li.name} <span className="text-[#777]">× {li.quantity}</span></span>
              <span className="font-semibold tabular-nums">
                {money(li.line_total_minor, invoiceDetail.currency)}</span></div>)}
        </div>
        <div className="space-y-1 text-right tabular-nums">
          <div>Subtotal {money(invoiceDetail.subtotal_minor, invoiceDetail.currency)}</div>
          <div>VAT {money(invoiceDetail.vat_minor, invoiceDetail.currency)}</div>
          <div className="font-semibold">Total {money(invoiceDetail.total_minor, invoiceDetail.currency)}</div>
          <div>Paid {money(invoiceDetail.amount_paid_minor, invoiceDetail.currency)}</div>
          <div className="font-semibold">Balance {money(invoiceDetail.balance_minor, invoiceDetail.currency)}</div>
        </div>
        {!!invoiceDetail.payments?.length && <div>
          <h3 className="font-semibold mb-2">Payments</h3>
          {invoiceDetail.payments.map(p =>
            <div key={p.id} className="flex justify-between py-1">
              <span>{dateText(p.paid_at)} · {p.method.replaceAll("_", " ")}</span>
              <span className="tabular-nums">{p.status === "refunded" ? "−" : ""}
                {money(p.amount_minor, p.currency)} <Badge status={p.status} /></span></div>)}
        </div>}
        <div className="flex flex-wrap justify-end gap-2">
          {invoiceDetail.status === "draft" &&
            <button className="btn-ghost text-sm" onClick={() => act.mutate({
              path: bizPath(invoiceDetail.business_id,
                `invoices/${invoiceDetail.id}/send`) })}>Mark sent</button>}
          {invoiceDetail.balance_minor > 0 && invoiceDetail.status !== "void" &&
            <button className="btn-primary text-sm" onClick={() => {
              const amount = prompt(`Payment amount in ${invoiceDetail.currency}:`,
                String(invoiceDetail.balance_minor / 100));
              if (amount) act.mutate({ path: bizPath(invoiceDetail.business_id, "payments"),
                body: { invoice_id: invoiceDetail.id, amount_minor: toMinor(amount),
                  currency: invoiceDetail.currency, method: "bank_transfer" } });
            }}>Record payment</button>}
          <button className="btn-ghost text-sm flex items-center gap-1"
            onClick={() => api.download(bizPath(invoiceDetail.business_id,
              `invoices/${invoiceDetail.id}/pdf`), `${invoiceDetail.number}.pdf`)}>
            <Download size={15} /> PDF</button>
          {invoiceDetail.amount_paid_minor === 0 && invoiceDetail.status !== "void" &&
            <button className="btn-ghost text-sm text-[#B91C1C]"
              onClick={() => { if (confirm("Void this invoice?"))
                act.mutate({ path: bizPath(invoiceDetail.business_id,
                  `invoices/${invoiceDetail.id}/void`) }); }}>Void</button>}
        </div>
        <p className="text-xs text-[#777]">
          Emailing invoices arrives with the Phase 7 email engine; “Mark sent” records
          that you sent it yourself.</p>
      </div>
    </Modal>}
  </div>;
}
