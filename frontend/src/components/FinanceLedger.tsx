import { useEffect, useMemo, useRef, useState } from "react";
import {
  useInfiniteQuery, useMutation, useQuery, useQueryClient,
} from "@tanstack/react-query";
import {
  Copy, Pencil, Plus, RefreshCw, Tags, Trash2, Upload, X,
} from "lucide-react";
import { api, type Membership } from "../lib/api";
import { money, signedMoney } from "../lib/money";
import FinanceLedgerSheet from "./FinanceLedgerSheet";

/* ---------------- types (backend finance ledger contract) ---------------- */
export type LedgerEntryType = "income" | "expense";
export type LedgerItem = {
  id: string; record_id: string; record_type: "payment" | "expense";
  entry_type: LedgerEntryType; business_id: string; business_name?: string;
  date: string; month: string; category: string; description?: string | null;
  counterparty?: string | null; account?: string | null;
  amount_minor: number; currency: string; status: string;
  recurring_interval?: string | null;
  origin: "automatic" | "manual" | "sample_seed" | string;
  editable: boolean; annotation_editable: boolean; deletable: boolean;
  method?: string | null;
};
type CurrencyTotals = {
  income_minor: number; expenses_minor: number; net_minor: number;
  pending_income_minor?: number; pending_expenses_minor?: number;
  overdue_expenses_minor?: number;
};
type LedgerResponse = {
  items: LedgerItem[]; total: number;
  totals_by_currency: Record<string, CurrencyTotals>;
  filters: { categories: string[]; accounts: string[]; currencies: string[] };
};
export type FinanceCategory = {
  id: string; business_id: string; business_name?: string; name: string;
  kind: string; color?: string | null; sort_order?: number; is_default?: boolean;
};
type ImportPreviewRow = {
  row_number: number; business_id?: string | null; business_name?: string | null;
  entry_type?: string | null; date?: string | null; month?: string | null;
  category?: string | null; description?: string | null;
  counterparty?: string | null; account?: string | null;
  amount_minor?: number | null; currency?: string | null; status?: string | null;
  recurring_interval?: string | null;
  errors?: string[]; warnings?: string[]; duplicate?: boolean;
};
type ImportPreview = {
  headers: string[]; mapping: Record<string, string | null>;
  rows: ImportPreviewRow[];
  summary: { total: number; valid: number; invalid: number; duplicates: number };
  note?: string | null;
};
type ImportResult = {
  created?: number; imported?: number; skipped?: number;
  errors?: (string | { row_number?: number; message?: string; error?: string })[];
  [key: string]: unknown;
};

const CURRENCIES = ["HUF", "EUR", "USD"];
const PAGE_SIZE = 100;
const today = () => new Date().toISOString().slice(0, 10);
const dateText = (value?: string | null) => value
  ? new Date(`${value.slice(0, 10)}T00:00:00`).toLocaleDateString("en-GB",
      { day: "numeric", month: "short", year: "numeric" }) : "—";
/** Parse "97 650", "97650.50" or "97 650,50" into positive minor units. */
export const parseAmountMinor = (value: string): number => {
  const cleaned = value.replace(/[\s\u00a0]/g, "").replace(",", ".");
  const parsed = Number.parseFloat(cleaned);
  return Number.isFinite(parsed) ? Math.round(Math.abs(parsed) * 100) : 0;
};
const minorToInput = (minor: number) => String(Math.abs(minor) / 100);

const STATUS_LABEL: Record<string, string> = {
  paid: "Paid", succeeded: "Paid", pending: "Pending", overdue: "Overdue",
  refunded: "Refunded", failed: "Failed", sent: "Sent", draft: "Draft",
};
const statusClass = (status: string) =>
  ["paid", "succeeded"].includes(status) ? "bg-[#E3FAF5] text-[#007A38]"
  : ["overdue", "failed"].includes(status) ? "bg-[#FEE2E2] text-[#B91C1C]"
  : status === "pending" ? "bg-[#FEF3C7] text-[#92400E]"
  : "bg-[#F0F2F1] text-[#555]";
const originLabel = (origin: string) =>
  origin === "sample_seed" ? "Sample"
  : origin === "automatic" ? "Automatic" : "Manual";

function Pill({ children, className = "bg-[#F0F2F1] text-[#555]" }: {
  children: React.ReactNode; className?: string }) {
  return <span className={`inline-block px-2.5 py-1 rounded-full text-xs font-semibold ${className}`}>
    {children}</span>;
}
function LField({ label, children, className = "" }: {
  label: string; children: React.ReactNode; className?: string }) {
  return <label className={`block ${className}`}>
    <span className="block text-[13px] font-medium mb-1.5">{label}</span>{children}</label>;
}
function LedgerModal({ title, onClose, children, wide = false }: {
  title: string; onClose: () => void; children: React.ReactNode; wide?: boolean }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}
    onKeyDown={e => { if (e.key === "Escape") onClose(); }}>
    <div className={`bg-white rounded-[20px] w-full ${wide ? "max-w-5xl" : "max-w-2xl"} max-h-[90dvh] overflow-y-auto p-6`}>
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>{children}
    </div></div>;
}
const errText = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong";

type Draft = {
  business_id: string; date: string; entry_type: LedgerEntryType;
  category: string; custom_category: string; description: string;
  counterparty: string; account: string; amount: string; currency: string;
  status: string; recurring_interval: string; method: string;
};
const emptyDraft = (businessId: string, currency = "HUF"): Draft => ({
  business_id: businessId, date: today(), entry_type: "expense",
  category: "__custom", custom_category: "", description: "", counterparty: "",
  account: "", amount: "", currency, status: "paid",
  recurring_interval: "none", method: "",
});
const draftCategory = (d: Draft) =>
  (d.category === "__custom" ? d.custom_category : d.category).trim();
const draftBody = (d: Draft) => ({
  entry_type: d.entry_type, date: d.date, category: draftCategory(d),
  description: d.description.trim() || null,
  counterparty: d.counterparty.trim() || null,
  account: d.account.trim() || null,
  amount_minor: parseAmountMinor(d.amount), currency: d.currency,
  status: d.status, recurring_interval: d.recurring_interval,
  ...(d.method ? { method: d.method } : {}),
});

export default function FinanceLedger({ businessId, memberships,
  onSheetDirtyChange }: {
  businessId: string; memberships: Membership[];
  onSheetDirtyChange?: (dirty: boolean) => void }) {
  const [viewMode, setViewMode] = useState<"professional" | "sheet">(
    "professional");
  const [sheetDirty, setSheetDirty] = useState(false);
  const qc = useQueryClient();
  const isAll = businessId === "all";
  const defaultBusiness = isAll ? (memberships[0]?.business_id || "") : businessId;
  const defaultCurrency = memberships.find(m => m.business_id === defaultBusiness)
    ?.currency;
  const startCurrency = defaultCurrency && CURRENCIES.includes(defaultCurrency)
    ? defaultCurrency : "HUF";

  /* filters */
  const [search, setSearch] = useState("");
  const [month, setMonth] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [type, setType] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("");
  const [accountFilter, setAccountFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [currencyFilter, setCurrencyFilter] = useState("");
  const [businessFilter, setBusinessFilter] = useState("");

  const [draft, setDraft] = useState<Draft>(() => emptyDraft(defaultBusiness, startCurrency));
  const [draftError, setDraftError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<LedgerItem | null>(null);
  const [editDraft, setEditDraft] = useState<Draft>(() => emptyDraft(defaultBusiness));
  const [debouncedSearch, setDebouncedSearch] = useState("");
  useEffect(() => {
    const t = setTimeout(() => setDebouncedSearch(search), 300);
    return () => clearTimeout(t);
  }, [search]);
  /* Keep the add row pointed at the currently selected business. */
  useEffect(() => {
    setEditing(null); setBusinessFilter("");
    setDraft(prev => ({ ...prev,
      business_id: isAll
        ? (memberships.some(m => m.business_id === prev.business_id)
            ? prev.business_id : defaultBusiness)
        : businessId }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [businessId, memberships.length]);
  const [showImport, setShowImport] = useState(false);
  const [showCategories, setShowCategories] = useState(false);
  const addRef = useRef<HTMLFormElement>(null);

  const filterKey = [debouncedSearch, month, dateFrom, dateTo, type, categoryFilter,
    accountFilter, statusFilter, currencyFilter, businessFilter].join("|");
  const ledger = useInfiniteQuery({
    queryKey: ["finance", "ledger", businessId, filterKey],
    enabled: viewMode === "professional",
    initialPageParam: 0,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams();
      if (isAll && businessFilter) params.set("business_id", businessFilter);
      if (month) params.set("month", month);
      if (dateFrom) params.set("date_from", dateFrom);
      if (dateTo) params.set("date_to", dateTo);
      if (type) params.set("type", type);
      if (categoryFilter) params.set("category", categoryFilter);
      if (accountFilter) params.set("account", accountFilter);
      if (statusFilter) params.set("status", statusFilter);
      if (currencyFilter) params.set("currency", currencyFilter);
      if (debouncedSearch.trim()) params.set("search", debouncedSearch.trim());
      params.set("limit", String(PAGE_SIZE));
      params.set("offset", String(pageParam));
      const path = isAll ? `/api/v1/finance/ledger?${params}`
        : `/api/v1/businesses/${businessId}/finance/ledger?${params}`;
      return api.get<LedgerResponse>(path);
    },
    getNextPageParam: (last, pages) => {
      const loaded = pages.reduce((n, p) => n + p.items.length, 0);
      return loaded < last.total ? loaded : undefined;
    },
  });
  const items = useMemo(
    () => ledger.data?.pages.flatMap(p => p.items) || [], [ledger.data]);
  const firstPage = ledger.data?.pages[0];
  const totals = firstPage?.totals_by_currency || {};
  const filterOptions = firstPage?.filters;

  const categories = useQuery({
    queryKey: ["finance", "categories", businessId],
    queryFn: async () => {
      const path = isAll ? "/api/v1/finance/categories"
        : `/api/v1/businesses/${businessId}/finance/categories`;
      const data = await api.get<FinanceCategory[] | { items: FinanceCategory[] }>(path);
      return Array.isArray(data) ? data : data.items || [];
    },
  });
  const categoryOptions = (forBusiness: string, kind: string) =>
    (categories.data || [])
      .filter(c => (!forBusiness || c.business_id === forBusiness)
        && (c.kind === kind || c.kind === "both"))
      .sort((a, b) => (a.sort_order || 0) - (b.sort_order || 0)
        || a.name.localeCompare(b.name));

  const invalidateFinance = () => {
    qc.invalidateQueries({ queryKey: ["finance"] });
    qc.invalidateQueries({ queryKey: ["analytics"] });
  };

  const createEntry = useMutation({
    mutationFn: (d: Draft) => api.post(
      `/api/v1/businesses/${d.business_id}/finance/ledger`, draftBody(d)),
    onSuccess: () => {
      invalidateFinance(); setDraftError("");
      setDraft(prev => ({ ...emptyDraft(prev.business_id, prev.currency),
        entry_type: prev.entry_type, date: prev.date, account: prev.account }));
      setNotice("Entry added.");
    },
    onError: e => setDraftError(errText(e)),
  });
  const updateEntry = useMutation({
    mutationFn: ({ item, body }: { item: LedgerItem; body: Record<string, unknown> }) =>
      api.patch(`/api/v1/businesses/${item.business_id}/finance/ledger/${item.record_type}/${item.record_id}`, body),
    onSuccess: () => { invalidateFinance(); setEditing(null); setNotice("Entry saved."); },
  });
  const deleteEntry = useMutation({
    mutationFn: (item: LedgerItem) => api.del(
      `/api/v1/businesses/${item.business_id}/finance/ledger/${item.record_type}/${item.record_id}`),
    onSuccess: () => { invalidateFinance(); setNotice("Entry deleted."); },
  });

  const submitDraft = (e: React.FormEvent) => {
    e.preventDefault();
    if (!draft.business_id) { setDraftError("Select a business first."); return; }
    if (!draft.date) { setDraftError("Date is required."); return; }
    if (!draftCategory(draft)) { setDraftError("Category is required."); return; }
    if (parseAmountMinor(draft.amount) <= 0) {
      setDraftError("Amount must be greater than zero."); return; }
    createEntry.mutate(draft);
  };

  const startEdit = (item: LedgerItem) => {
    const known = categoryOptions(item.business_id, item.entry_type)
      .some(c => c.name === item.category);
    setEditing(item);
    setEditDraft({
      business_id: item.business_id, date: item.date.slice(0, 10),
      entry_type: item.entry_type,
      category: known ? item.category : "__custom",
      custom_category: known ? "" : item.category,
      description: item.description || "", counterparty: item.counterparty || "",
      account: item.account || "", amount: minorToInput(item.amount_minor),
      currency: item.currency, status: item.status,
      recurring_interval: item.recurring_interval || "none",
      method: item.method || "",
    });
  };
  const saveEdit = () => {
    if (!editing) return;
    if (editing.editable) {
      if (!draftCategory(editDraft) || parseAmountMinor(editDraft.amount) <= 0) return;
      updateEntry.mutate({ item: editing, body: draftBody(editDraft) });
    } else {
      /* automatic rows: annotation fields only */
      updateEntry.mutate({ item: editing, body: {
        category: draftCategory(editDraft) || editing.category,
        account: editDraft.account.trim() || null,
        description: editDraft.description.trim() || null,
      }});
    }
  };
  const duplicate = (item: LedgerItem) => {
    const known = categoryOptions(item.business_id, item.entry_type)
      .some(c => c.name === item.category);
    setDraft({
      business_id: item.business_id, date: today(), entry_type: item.entry_type,
      category: known ? item.category : "__custom",
      custom_category: known ? "" : item.category,
      description: item.description || "", counterparty: item.counterparty || "",
      account: item.account || "", amount: minorToInput(item.amount_minor),
      currency: item.currency, status: item.status === "refunded" ? "paid" : item.status,
      recurring_interval: item.recurring_interval || "none",
      method: item.method || "",
    });
    setNotice("Copied into the add row — check the date, then press Add.");
    addRef.current?.scrollIntoView({ behavior: "smooth", block: "center" });
  };

  const clearFilters = () => {
    setSearch(""); setMonth(""); setDateFrom(""); setDateTo(""); setType("");
    setCategoryFilter(""); setAccountFilter(""); setStatusFilter("");
    setCurrencyFilter(""); setBusinessFilter("");
  };
  const hasFilters = filterKey.replaceAll("|", "") !== "";
  const categoryFilterOptions = [...new Set([
    ...(filterOptions?.categories || []),
    ...(categories.data || []).map(c => c.name),
    ...(categoryFilter ? [categoryFilter] : []),
  ])].sort();
  const accountOptions = [...new Set([
    ...(filterOptions?.accounts || []),
    ...(accountFilter ? [accountFilter] : []),
  ])].sort();
  const currencyOptions = [...new Set([
    ...CURRENCIES, ...(filterOptions?.currencies || []),
  ])];

  const draftFields = (
    value: Draft, setValue: (d: Draft) => void,
    opts: { annotationOnly?: boolean; hideBusiness?: boolean } = {},
  ) => {
    const set = (patch: Partial<Draft>) => setValue({ ...value, ...patch });
    const cats = categoryOptions(value.business_id, value.entry_type);
    const inputCls = "input !h-9 !px-2 text-[13px]";
    return <>
      {isAll && !opts.annotationOnly && !opts.hideBusiness && <LField label="Business">
        <select aria-label="Business" className={inputCls} value={value.business_id}
          onChange={e => set({ business_id: e.target.value, category: "__custom" })}>
          {memberships.map(m => <option key={m.business_id} value={m.business_id}>
            {m.business_name}</option>)}
        </select></LField>}
      {!opts.annotationOnly && <>
        <LField label="Date"><input aria-label="Date" type="date" className={inputCls}
          value={value.date} onChange={e => set({ date: e.target.value })} /></LField>
        <LField label="Type"><select aria-label="Type" className={inputCls}
          value={value.entry_type}
          onChange={e => set({ entry_type: e.target.value as LedgerEntryType,
            category: "__custom",
            status: value.status === "overdue" && e.target.value === "income"
              ? "pending" : value.status })}>
          <option value="income">Income</option>
          <option value="expense">Expense</option></select></LField>
      </>}
      <LField label="Category">
        <select aria-label="Category" className={inputCls} value={value.category}
          onChange={e => set({ category: e.target.value })}>
          <option value="__custom">Custom category…</option>
          {cats.map(c => <option key={c.id} value={c.name}>{c.name}</option>)}
        </select></LField>
      {value.category === "__custom" && <LField label="Custom category">
        <input aria-label="Custom category" className={inputCls}
          value={value.custom_category} placeholder="e.g. Hosting"
          onChange={e => set({ custom_category: e.target.value })} /></LField>}
      <LField label="Description"><input aria-label="Description" className={inputCls}
        value={value.description} placeholder="What was it for?"
        onChange={e => set({ description: e.target.value })} /></LField>
      {!opts.annotationOnly && <LField label="Counterparty">
        <input aria-label="Counterparty" className={inputCls} value={value.counterparty}
          placeholder="Customer / vendor"
          onChange={e => set({ counterparty: e.target.value })} /></LField>}
      <LField label="Account / source">
        <input aria-label="Account" className={inputCls} value={value.account}
          placeholder="Bank, cash, Stripe…" list="ledger-accounts"
          onChange={e => set({ account: e.target.value })} /></LField>
      {!opts.annotationOnly && <>
        <LField label={`Amount (${value.currency})`}>
          <input aria-label="Amount" className={`${inputCls} text-right tabular-nums`}
            inputMode="decimal" value={value.amount} placeholder="0"
            onChange={e => set({ amount: e.target.value })} /></LField>
        <LField label="Currency"><select aria-label="Currency" className={inputCls}
          value={value.currency} onChange={e => set({ currency: e.target.value })}>
          {CURRENCIES.map(c => <option key={c} value={c}>{c}</option>)}
        </select></LField>
        <LField label="Status"><select aria-label="Status" className={inputCls}
          value={value.status} onChange={e => set({ status: e.target.value })}>
          <option value="paid">Paid</option>
          <option value="pending">Pending</option>
          {value.entry_type === "expense" && <option value="overdue">Overdue</option>}
          {value.entry_type === "income" && <option value="refunded">Refunded</option>}
        </select></LField>
        <LField label="Recurring"><select aria-label="Recurring" className={inputCls}
          value={value.recurring_interval}
          onChange={e => set({ recurring_interval: e.target.value })}>
          <option value="none">One-time</option>
          <option value="monthly">Monthly</option>
          <option value="yearly">Yearly</option></select></LField>
        <LField label="Method (optional)"><select aria-label="Method" className={inputCls}
          value={value.method} onChange={e => set({ method: e.target.value })}>
          <option value="">—</option>
          <option value="bank_transfer">Bank transfer</option>
          <option value="card">Card</option><option value="cash">Cash</option>
          <option value="stripe">Stripe</option>
          <option value="manual">Manual</option></select></LField>
      </>}
    </>;
  };

  const viewToggle = <div className="flex flex-wrap items-center gap-2"
    role="group" aria-label="Ledger view">
    <div className="inline-flex rounded-full border border-[#E5E7EB] bg-white p-1">
      <button type="button" aria-pressed={viewMode === "professional"}
        className={`px-4 py-1.5 rounded-full text-sm font-semibold ${
          viewMode === "professional"
            ? "bg-[#2E2E2E] text-white" : "text-[#555] hover:bg-[#F0F2F1]"}`}
        onClick={() => {
          if (viewMode === "sheet" && sheetDirty
            && !confirm("You have unsaved sheet changes. "
              + "Discard them and return to Professional view?")) return;
          setViewMode("professional");
        }}>
        Professional view</button>
      <button type="button" aria-pressed={viewMode === "sheet"}
        className={`px-4 py-1.5 rounded-full text-sm font-semibold ${
          viewMode === "sheet"
            ? "bg-[#00B14F] text-white" : "text-[#555] hover:bg-[#F0F2F1]"}`}
        onClick={() => setViewMode("sheet")}>
        Sheet mode{sheetDirty ? " ●" : ""}</button>
    </div>
    <span className="text-xs text-[#777]">
      {viewMode === "sheet"
        ? "Excel-style grid for fast typing. Save returns you here."
        : "Use Sheet mode for fast manual typing, then Save & Close."}
    </span>
  </div>;

  if (viewMode === "sheet")
    return <div className="space-y-4">
      {viewToggle}
      <FinanceLedgerSheet key={businessId} businessId={businessId}
        memberships={memberships}
        onClose={() => setViewMode("professional")}
        onDirtyChange={dirty => {
          setSheetDirty(dirty);
          onSheetDirtyChange?.(dirty);
        }} />
    </div>;

  return <div className="space-y-4">
    {viewToggle}
    <datalist id="ledger-accounts">
      {accountOptions.map(a => <option key={a} value={a} />)}
    </datalist>

    {/* totals per currency */}
    {Object.keys(totals).length > 0 && <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
      {Object.entries(totals).map(([cur, t]) =>
        <div key={cur} className="card p-5" aria-label={`Ledger totals ${cur}`}>
          <div className="flex items-baseline justify-between">
            <span className="text-sm font-medium text-[#555]">Net ({cur})</span>
            <span className={`text-[24px] font-semibold tabular-nums ${
              t.net_minor < 0 ? "text-[#B91C1C]" : "text-[#007A38]"}`}>
              {signedMoney(t.net_minor, cur)}</span>
          </div>
          <div className="grid grid-cols-2 gap-x-4 gap-y-1 mt-2 text-[13px] tabular-nums">
            <span className="text-[#555]">Income</span>
            <span className="text-right font-semibold text-[#007A38]">
              {signedMoney(Math.abs(t.income_minor), cur)}</span>
            <span className="text-[#555]">Expenses</span>
            <span className="text-right font-semibold text-[#B91C1C]">
              {signedMoney(-Math.abs(t.expenses_minor), cur)}</span>
            {!!t.pending_income_minor && <>
              <span className="text-[#555]">Pending income</span>
              <span className="text-right">{money(t.pending_income_minor, cur)}</span></>}
            {!!t.pending_expenses_minor && <>
              <span className="text-[#555]">Pending expenses</span>
              <span className="text-right">{money(t.pending_expenses_minor, cur)}</span></>}
            {!!t.overdue_expenses_minor && <>
              <span className="text-[#B91C1C]">Overdue expenses</span>
              <span className="text-right font-semibold text-[#B91C1C]">
                {money(t.overdue_expenses_minor, cur)}</span></>}
          </div>
        </div>)}
    </div>}

    {/* filters + actions */}
    <section className="card p-4" aria-label="Ledger filters">
      <div className="flex flex-wrap items-center gap-2 mb-3">
        <h2 className="font-semibold flex-1">Ledger
          {firstPage ? <span className="text-sm font-normal text-[#777]">
            {" "}· {firstPage.total} entr{firstPage.total === 1 ? "y" : "ies"}
            {hasFilters ? " (filtered)" : ""}</span> : null}</h2>
        <button className="btn-ghost text-sm flex items-center gap-1.5"
          onClick={() => setShowCategories(true)}>
          <Tags size={15} /> Categories</button>
        <button className="btn-ghost text-sm flex items-center gap-1.5"
          onClick={() => setShowImport(true)}>
          <Upload size={15} /> Import CSV/XLSX</button>
        <button className="btn-ghost text-sm flex items-center gap-1.5"
          onClick={() => ledger.refetch()} disabled={ledger.isFetching}>
          <RefreshCw size={15} /> Refresh</button>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-3">
        <LField label="Search" className="col-span-2">
          <input aria-label="Search ledger" className="input !h-9" value={search}
            placeholder="Description, counterparty, category…"
            onChange={e => setSearch(e.target.value)} /></LField>
        <LField label="Month"><input aria-label="Month" type="month"
          className="input !h-9" value={month}
          onChange={e => setMonth(e.target.value)} /></LField>
        <LField label="From"><input aria-label="Date from" type="date"
          className="input !h-9" value={dateFrom}
          onChange={e => setDateFrom(e.target.value)} /></LField>
        <LField label="To"><input aria-label="Date to" type="date"
          className="input !h-9" value={dateTo}
          onChange={e => setDateTo(e.target.value)} /></LField>
        {isAll && <LField label="Business">
          <select aria-label="Business filter" className="input !h-9"
            value={businessFilter} onChange={e => setBusinessFilter(e.target.value)}>
            <option value="">All businesses</option>
            {memberships.map(m => <option key={m.business_id} value={m.business_id}>
              {m.business_name}</option>)}
          </select></LField>}
        <LField label="Type"><select aria-label="Type filter" className="input !h-9"
          value={type} onChange={e => setType(e.target.value)}>
          <option value="">Income + expenses</option>
          <option value="income">Income only</option>
          <option value="expense">Expenses only</option></select></LField>
        <LField label="Category"><select aria-label="Category filter"
          className="input !h-9" value={categoryFilter}
          onChange={e => setCategoryFilter(e.target.value)}>
          <option value="">All categories</option>
          {categoryFilterOptions.map(c => <option key={c} value={c}>{c}</option>)}
        </select></LField>
        <LField label="Account"><select aria-label="Account filter"
          className="input !h-9" value={accountFilter}
          onChange={e => setAccountFilter(e.target.value)}>
          <option value="">All accounts</option>
          {accountOptions.map(a => <option key={a} value={a}>{a}</option>)}
        </select></LField>
        <LField label="Status"><select aria-label="Status filter" className="input !h-9"
          value={statusFilter} onChange={e => setStatusFilter(e.target.value)}>
          <option value="">All statuses</option>
          <option value="paid">Paid</option><option value="pending">Pending</option>
          <option value="overdue">Overdue</option>
          <option value="refunded">Refunded</option></select></LField>
        <LField label="Currency"><select aria-label="Currency filter"
          className="input !h-9" value={currencyFilter}
          onChange={e => setCurrencyFilter(e.target.value)}>
          <option value="">All currencies</option>
          {currencyOptions.map(c => <option key={c} value={c}>{c}</option>)}
        </select></LField>
        {hasFilters && <div className="flex items-end">
          <button className="btn-ghost text-sm !h-9" onClick={clearFilters}>
            Clear filters</button></div>}
      </div>
    </section>

    {notice && <div className="card p-3 text-sm bg-[#E3FAF5] text-[#007A38]"
      role="status">{notice}
      <button className="float-right" aria-label="Dismiss" onClick={() => setNotice("")}>
        <X size={15} /></button></div>}
    {(deleteEntry.error || updateEntry.error) &&
      <div className="card p-3 text-sm bg-[#FEF2F2] text-[#B91C1C]" role="alert">
        {errText(deleteEntry.error || updateEntry.error)}</div>}

    {/* inline add row (Excel-style) */}
    <form ref={addRef} onSubmit={submitDraft} className="card p-4"
      aria-label="Add ledger entry">
      <div className="flex items-center gap-2 mb-3">
        <h3 className="font-semibold text-sm flex-1">Add entry
          <span className="font-normal text-[#777]"> — fill the row, press Enter or Add</span>
        </h3>
      </div>
      <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-3 items-end">
        {draftFields(draft, setDraft)}
        <button type="submit" className="btn-primary text-sm flex items-center
          justify-center gap-1 !h-9" disabled={createEntry.isPending}>
          <Plus size={15} /> {createEntry.isPending ? "Adding…" : "Add"}</button>
      </div>
      {draftError && <p className="text-sm text-[#B91C1C] mt-2" role="alert">{draftError}</p>}
    </form>

    {/* edit panel */}
    {editing && <section className="card p-4 !border-[#00B14F]" aria-label="Edit entry">
      <h3 className="font-semibold text-sm mb-1">
        {editing.editable ? "Edit entry" : "Annotate automatic entry"}</h3>
      {!editing.editable && <p className="text-xs text-[#777] mb-3">
        This row comes from a payment/subscription, so amount, date and status stay
        as recorded — you can set its category, account and description.</p>}
      <div className="grid grid-cols-2 md:grid-cols-4 xl:grid-cols-6 gap-3 items-end">
        {draftFields(editDraft, setEditDraft,
          { annotationOnly: !editing.editable, hideBusiness: true })}
        <div className="flex gap-2">
          <button className="btn-primary text-sm !h-9" onClick={saveEdit}
            disabled={updateEntry.isPending}>
            {updateEntry.isPending ? "Saving…" : "Save"}</button>
          <button className="btn-ghost text-sm !h-9"
            onClick={() => setEditing(null)}>Cancel</button>
        </div>
      </div>
    </section>}

    {/* table */}
    <section className="card overflow-x-auto" aria-label="Ledger entries">
      {ledger.isLoading
        ? <div className="p-8 space-y-2" aria-label="Loading ledger">
            {[0, 1, 2, 3, 4].map(i =>
              <div key={i} className="h-9 rounded-lg bg-[#F0F2F1] animate-pulse" />)}
          </div>
        : ledger.error
        ? <div className="p-8 text-center text-sm">
            <p className="text-[#B91C1C] mb-3">{errText(ledger.error)}</p>
            <button className="btn-ghost text-sm" onClick={() => ledger.refetch()}>
              Retry</button></div>
        : !items.length
        ? <div className="p-8 text-center text-sm text-[#777]">
            {hasFilters
              ? "No entries match these filters. Clear filters or widen the month/date range."
              : "No ledger entries yet. Add one in the row above, or import your spreadsheet (CSV/XLSX)."}
          </div>
        : <table className="w-full text-[13px] min-w-[980px]">
          <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
            <th className="px-3 py-2.5">Date</th>
            {isAll && <th className="px-3 py-2.5">Business</th>}
            <th className="px-3 py-2.5">Category</th>
            <th className="px-3 py-2.5">Description</th>
            <th className="px-3 py-2.5">Counterparty</th>
            <th className="px-3 py-2.5">Account</th>
            <th className="px-3 py-2.5 text-right">Amount</th>
            <th className="px-3 py-2.5">Status</th>
            <th className="px-3 py-2.5">Source</th>
            <th className="px-3 py-2.5"><span className="sr-only">Actions</span></th>
          </tr></thead>
          <tbody>{items.map(item =>
            <tr key={`${item.record_type}-${item.record_id}-${item.id}`}
              className="border-b border-[#F0F2F1] hover:bg-[#F7FAF8]">
              <td className="px-3 py-2 whitespace-nowrap tabular-nums">
                {dateText(item.date)}
                {item.recurring_interval && item.recurring_interval !== "none" &&
                  <div className="text-[11px] text-[#777] capitalize">
                    {item.recurring_interval}</div>}</td>
              {isAll && <td className="px-3 py-2 whitespace-nowrap">
                {item.business_name || "—"}</td>}
              <td className="px-3 py-2 font-medium">{item.category || "—"}</td>
              <td className="px-3 py-2 max-w-[260px]">
                <span className="block truncate" title={item.description || ""}>
                  {item.description || "—"}</span></td>
              <td className="px-3 py-2 max-w-[180px]">
                <span className="block truncate" title={item.counterparty || ""}>
                  {item.counterparty || "—"}</span></td>
              <td className="px-3 py-2">{item.account || "—"}</td>
              <td className={`px-3 py-2 text-right font-semibold tabular-nums whitespace-nowrap ${
                item.amount_minor < 0 ? "text-[#B91C1C]" : "text-[#007A38]"}`}>
                {signedMoney(item.amount_minor, item.currency)}</td>
              <td className="px-3 py-2"><Pill className={statusClass(item.status)}>
                {STATUS_LABEL[item.status] || item.status}</Pill></td>
              <td className="px-3 py-2"><Pill>{originLabel(item.origin)}</Pill></td>
              <td className="px-3 py-2"><div className="flex gap-1 justify-end">
                {(item.editable || item.annotation_editable) &&
                  <button className="btn-ghost !px-2 !py-1 text-xs flex items-center gap-1"
                    aria-label={`Edit ${item.category} entry`}
                    onClick={() => startEdit(item)}><Pencil size={13} /> Edit</button>}
                {(item.origin === "manual" || item.record_type === "expense") &&
                  <button className="btn-ghost !px-2 !py-1 text-xs flex items-center gap-1"
                    aria-label={`Duplicate ${item.category} entry`}
                    onClick={() => duplicate(item)}><Copy size={13} /> Duplicate</button>}
                {item.deletable &&
                  <button className="btn-ghost !px-2 !py-1 text-xs text-[#B91C1C]"
                    aria-label={`Delete ${item.category} entry`}
                    disabled={deleteEntry.isPending}
                    onClick={() => {
                      if (confirm(`Delete this ${item.entry_type} entry (${signedMoney(item.amount_minor, item.currency)})?`))
                        deleteEntry.mutate(item);
                    }}><Trash2 size={13} /></button>}
              </div></td>
            </tr>)}
          </tbody>
          {Object.keys(totals).length > 0 && <tfoot>
            {Object.entries(totals).map(([cur, t]) =>
              <tr key={cur} className="border-t-2 border-[#E5E7EB] font-semibold">
                <td className="px-3 py-2.5" colSpan={isAll ? 6 : 5}>
                  Totals ({cur}){hasFilters ? " for current filters" : ""}</td>
                <td className="px-3 py-2.5 text-right tabular-nums whitespace-nowrap">
                  <span className="text-[#007A38]">
                    {signedMoney(Math.abs(t.income_minor), cur)}</span>{" "}
                  <span className="text-[#B91C1C]">
                    {signedMoney(-Math.abs(t.expenses_minor), cur)}</span>{" = "}
                  <span className={t.net_minor < 0 ? "text-[#B91C1C]" : "text-[#007A38]"}>
                    {signedMoney(t.net_minor, cur)}</span></td>
                <td colSpan={3} /></tr>)}
          </tfoot>}
        </table>}
      {firstPage && items.length < firstPage.total && <div
        className="p-4 flex items-center justify-center gap-3 text-sm">
        <span className="text-[#777] tabular-nums">
          Showing {items.length} of {firstPage.total}</span>
        <button className="btn-ghost text-sm" disabled={ledger.isFetchingNextPage}
          onClick={() => ledger.fetchNextPage()}>
          {ledger.isFetchingNextPage ? "Loading…" : "Load more"}</button>
      </div>}
    </section>

    {showImport && <ImportModal businessId={businessId} memberships={memberships}
      onClose={() => setShowImport(false)}
      onImported={() => { invalidateFinance(); setNotice("Import finished."); }} />}
    {showCategories && <CategoryManager businessId={businessId}
      memberships={memberships} categories={categories.data || []}
      loading={categories.isLoading} error={categories.error}
      onClose={() => setShowCategories(false)}
      onChanged={() => qc.invalidateQueries({ queryKey: ["finance", "categories"] })} />}
  </div>;
}

/* ---------------- import ---------------- */
const FALLBACK_MAPPING_FIELDS = ["date", "month", "entry_type", "amount",
  "currency", "category", "description", "counterparty", "account", "status",
  "recurring_interval", "business", "method"];
const humanize = (key: string) => key.replaceAll("_", " ")
  .replace(/\b\w/g, c => c.toUpperCase());

function ImportModal({ businessId, memberships, onClose, onImported }: {
  businessId: string; memberships: Membership[];
  onClose: () => void; onImported: () => void }) {
  const isAll = businessId === "all";
  const [file, setFile] = useState<File | null>(null);
  const [defaultBusinessId, setDefaultBusinessId] = useState(
    isAll ? (memberships[0]?.business_id || "") : businessId);
  const [defaultCurrency, setDefaultCurrency] = useState("HUF");
  const [skipDuplicates, setSkipDuplicates] = useState(true);
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [result, setResult] = useState<ImportResult | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState<"preview" | "import" | null>(null);

  const buildForm = (withMapping: boolean) => {
    const form = new FormData();
    if (file) form.append("file", file);
    form.append("mapping", JSON.stringify(withMapping
      ? Object.fromEntries(Object.entries(mapping)
          .map(([k, v]) => [k, v || null])) : {}));
    form.append("options", JSON.stringify({
      skip_duplicates: skipDuplicates,
      default_currency: defaultCurrency,
      default_business_id: defaultBusinessId || null,
    }));
    return form;
  };
  const path = (kind: "preview" | "import") => {
    const suffix = kind === "preview" ? "import/preview" : "import";
    return isAll ? `/api/v1/finance/ledger/${suffix}`
      : `/api/v1/businesses/${businessId}/finance/ledger/${suffix}`;
  };
  const runPreview = async (withMapping: boolean) => {
    if (!file) { setError("Choose a CSV or XLSX file first."); return; }
    if (isAll && !defaultBusinessId) {
      setError("Choose a default business (used when the sheet has no business column).");
      return; }
    setBusy("preview"); setError(""); setResult(null);
    try {
      const data = await api.upload<ImportPreview>(path("preview"), buildForm(withMapping));
      setPreview(data);
      setMapping(Object.fromEntries(Object.entries(data.mapping || {})
        .map(([k, v]) => [k, v || ""])));
    } catch (e) { setError(errText(e)); }
    finally { setBusy(null); }
  };
  const runImport = async () => {
    if (!file || !preview) return;
    setBusy("import"); setError("");
    try {
      const data = await api.upload<ImportResult>(path("import"), buildForm(true));
      setResult(data); onImported();
    } catch (e) { setError(errText(e)); }
    finally { setBusy(null); }
  };
  const mappingFields = preview && Object.keys(preview.mapping || {}).length
    ? Object.keys(preview.mapping) : FALLBACK_MAPPING_FIELDS;
  const created = result?.created ?? result?.imported;

  return <LedgerModal title="Import ledger entries" onClose={onClose} wide>
    <div className="space-y-4">
      <p className="text-sm text-[#555]">
        Upload the spreadsheet you keep today (CSV or XLSX). We preview every row
        first — nothing is imported until you confirm. If your sheet only has a
        month column, check the preview note for how those rows are dated.</p>
      <div className="grid sm:grid-cols-3 gap-3">
        <LField label="File (CSV/XLSX)">
          <input aria-label="Import file" type="file" accept=".csv,.xlsx,.xls"
            className="input !h-10 pt-2 text-sm"
            onChange={e => { setFile(e.target.files?.[0] || null);
              setPreview(null); setResult(null); }} /></LField>
        {isAll && <LField label="Default business (required)">
          <select aria-label="Default business" className="input" value={defaultBusinessId}
            onChange={e => setDefaultBusinessId(e.target.value)}>
            <option value="">Select business…</option>
            {memberships.map(m => <option key={m.business_id} value={m.business_id}>
              {m.business_name}</option>)}
          </select></LField>}
        <LField label="Default currency">
          <select aria-label="Default currency" className="input" value={defaultCurrency}
            onChange={e => setDefaultCurrency(e.target.value)}>
            {CURRENCIES.map(c => <option key={c} value={c}>{c}</option>)}
          </select></LField>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={skipDuplicates}
          onChange={e => setSkipDuplicates(e.target.checked)} />
        Skip duplicate rows (already in the ledger or repeated in the file)
      </label>
      {error && <div className="card p-3 text-sm bg-[#FEF2F2] text-[#B91C1C]"
        role="alert">{error}</div>}
      <div className="flex flex-wrap gap-2">
        <button className="btn-primary text-sm" disabled={!file || busy !== null}
          onClick={() => runPreview(false)}>
          {busy === "preview" ? "Reading file…" : "Preview import"}</button>
        {preview && <button className="btn-ghost text-sm" disabled={busy !== null}
          onClick={() => runPreview(true)}>
          Re-preview with mapping below</button>}
      </div>

      {preview && <>
        <div className="flex flex-wrap gap-2 text-sm" role="status">
          <Pill>{preview.summary.total} rows</Pill>
          <Pill className="bg-[#E3FAF5] text-[#007A38]">{preview.summary.valid} valid</Pill>
          {!!preview.summary.invalid &&
            <Pill className="bg-[#FEE2E2] text-[#B91C1C]">{preview.summary.invalid} invalid</Pill>}
          {!!preview.summary.duplicates &&
            <Pill className="bg-[#FEF3C7] text-[#92400E]">{preview.summary.duplicates} duplicates</Pill>}
        </div>
        {preview.note && <p className="text-sm text-[#555] bg-[#F7F7F7] rounded-xl p-3">
          {preview.note}</p>}
        <section aria-label="Column mapping">
          <h3 className="font-semibold text-sm mb-2">Column mapping</h3>
          <p className="text-xs text-[#777] mb-2">
            Detected from your headers. Change any field, then re-preview.</p>
          <div className="grid grid-cols-2 md:grid-cols-3 xl:grid-cols-4 gap-3">
            {mappingFields.map(field =>
              <LField key={field} label={humanize(field)}>
                <select aria-label={`Map ${field}`} className="input !h-9"
                  value={mapping[field] || ""}
                  onChange={e => setMapping(prev =>
                    ({ ...prev, [field]: e.target.value }))}>
                  <option value="">— not mapped —</option>
                  {preview.headers.map(h =>
                    <option key={h} value={h}>{h}</option>)}
                </select></LField>)}
          </div>
        </section>
        <section aria-label="Import preview rows" className="overflow-x-auto">
          <h3 className="font-semibold text-sm mb-2">
            Preview{preview.rows.length > 50
              ? ` (first 50 of ${preview.rows.length} rows)` : ""}</h3>
          <table className="w-full text-[13px] min-w-[860px]">
            <thead><tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
              <th className="px-2 py-2">#</th><th className="px-2 py-2">Business</th>
              <th className="px-2 py-2">Date</th><th className="px-2 py-2">Type</th>
              <th className="px-2 py-2">Category</th>
              <th className="px-2 py-2">Description</th>
              <th className="px-2 py-2">Counterparty</th>
              <th className="px-2 py-2 text-right">Amount</th>
              <th className="px-2 py-2">Status</th><th className="px-2 py-2">Issues</th>
            </tr></thead>
            <tbody>{preview.rows.slice(0, 50).map(row =>
              <tr key={row.row_number}
                className={`border-b border-[#F0F2F1] ${row.errors?.length ? "bg-[#FEF2F2]" : ""}`}>
                <td className="px-2 py-2 tabular-nums">{row.row_number}</td>
                <td className="px-2 py-2">{row.business_name || "—"}</td>
                <td className="px-2 py-2 whitespace-nowrap">
                  {row.date ? dateText(row.date) : row.month || "—"}</td>
                <td className="px-2 py-2 capitalize">{row.entry_type || "—"}</td>
                <td className="px-2 py-2">{row.category || "—"}</td>
                <td className="px-2 py-2 max-w-[200px]">
                  <span className="block truncate" title={row.description || ""}>
                    {row.description || "—"}</span></td>
                <td className="px-2 py-2">{row.counterparty || "—"}</td>
                <td className="px-2 py-2 text-right tabular-nums font-semibold whitespace-nowrap">
                  {row.amount_minor === null || row.amount_minor === undefined
                    ? "—" : signedMoney(row.amount_minor, row.currency || defaultCurrency)}</td>
                <td className="px-2 py-2">{row.status
                  ? STATUS_LABEL[row.status] || row.status : "—"}</td>
                <td className="px-2 py-2">
                  {row.duplicate && <Pill className="bg-[#FEF3C7] text-[#92400E]">
                    Duplicate</Pill>}
                  {row.errors?.map((msg, i) =>
                    <div key={`e${i}`} className="text-[#B91C1C]">{msg}</div>)}
                  {row.warnings?.map((msg, i) =>
                    <div key={`w${i}`} className="text-[#92400E]">{msg}</div>)}
                </td>
              </tr>)}
            </tbody>
          </table>
        </section>
      </>}

      {result && <div className="card p-4 bg-[#E3FAF5]" role="status">
        <p className="font-semibold text-sm text-[#007A38]">Import finished</p>
        <p className="text-sm mt-1 tabular-nums">
          {created !== undefined ? `${created} created` : "Rows imported"}
          {result.skipped !== undefined ? ` · ${result.skipped} skipped` : ""}
          {result.errors?.length ? ` · ${result.errors.length} error(s)` : ""}</p>
        {!!result.errors?.length && <ul className="text-sm text-[#B91C1C] mt-2 space-y-1">
          {result.errors.slice(0, 10).map((e, i) =>
            <li key={i}>{typeof e === "string" ? e
              : `${e.row_number ? `Row ${e.row_number}: ` : ""}${e.message || e.error || "Error"}`}</li>)}
        </ul>}
      </div>}

      <div className="flex justify-end gap-2">
        <button className="btn-ghost text-sm" onClick={onClose}>Close</button>
        <button className="btn-primary text-sm"
          disabled={!preview || preview.summary.valid === 0 || busy !== null}
          onClick={runImport}>
          {busy === "import" ? "Importing…"
            : preview ? `Import ${preview.summary.valid} valid rows` : "Import"}</button>
      </div>
    </div>
  </LedgerModal>;
}

/* ---------------- category manager ---------------- */
function CategoryManager({ businessId, memberships, categories, loading, error,
  onClose, onChanged }: {
  businessId: string; memberships: Membership[]; categories: FinanceCategory[];
  loading: boolean; error: unknown; onClose: () => void; onChanged: () => void }) {
  const isAll = businessId === "all";
  const [newBusiness, setNewBusiness] = useState(
    isAll ? (memberships[0]?.business_id || "") : businessId);
  const [name, setName] = useState("");
  const [kind, setKind] = useState("expense");
  const [color, setColor] = useState("#00B14F");
  const [editingId, setEditingId] = useState("");
  const [editName, setEditName] = useState("");
  const [localError, setLocalError] = useState("");

  const act = useMutation({
    mutationFn: ({ method, path, body }: {
      method: string; path: string; body?: unknown }) =>
      method === "DELETE" ? api.del(path)
      : method === "PATCH" ? api.patch(path, body) : api.post(path, body),
    onSuccess: () => { onChanged(); setName(""); setEditingId(""); setLocalError(""); },
    onError: e => setLocalError(errText(e)),
  });
  const sorted = [...categories].sort((a, b) =>
    a.kind.localeCompare(b.kind) || (a.sort_order || 0) - (b.sort_order || 0)
    || a.name.localeCompare(b.name));

  return <LedgerModal title="Finance categories" onClose={onClose}>
    <div className="space-y-4">
      {!!(localError || error) && <div className="card p-3 text-sm bg-[#FEF2F2] text-[#B91C1C]"
        role="alert">{localError || errText(error)}</div>}
      <form className="grid grid-cols-2 md:grid-cols-4 gap-3 items-end"
        onSubmit={e => { e.preventDefault();
          if (!name.trim() || !newBusiness) return;
          act.mutate({ method: "POST",
            path: `/api/v1/businesses/${newBusiness}/finance/categories`,
            body: { name: name.trim(), kind, color, sort_order: 0 } }); }}>
        {isAll && <LField label="Business">
          <select aria-label="Category business" className="input !h-9" value={newBusiness}
            onChange={e => setNewBusiness(e.target.value)}>
            {memberships.map(m => <option key={m.business_id} value={m.business_id}>
              {m.business_name}</option>)}
          </select></LField>}
        <LField label="New category"><input aria-label="New category name"
          className="input !h-9" value={name} placeholder="e.g. Software"
          onChange={e => setName(e.target.value)} /></LField>
        <LField label="Kind"><select aria-label="Category kind" className="input !h-9"
          value={kind} onChange={e => setKind(e.target.value)}>
          <option value="income">Income</option>
          <option value="expense">Expense</option></select></LField>
        <LField label="Color"><input aria-label="Category color" type="color"
          className="input !h-9 !p-1" value={color}
          onChange={e => setColor(e.target.value)} /></LField>
        <button type="submit" className="btn-primary text-sm !h-9"
          disabled={act.isPending || !name.trim()}>Add category</button>
      </form>
      {loading ? <p className="text-sm text-[#777]">Loading categories…</p>
      : !sorted.length ? <p className="text-sm text-[#777]">
          No categories yet — add your first one above, or type a custom category
          in the ledger add row.</p>
      : (["income", "expense", "both"] as const).map(k => {
          const rows = sorted.filter(c => c.kind === k);
          if (!rows.length) return null;
          return <section key={k} aria-label={`${k} categories`}>
            <h3 className="font-semibold text-sm capitalize mb-2">{k}</h3>
            <ul className="divide-y divide-[#F0F2F1]">{rows.map(c =>
              <li key={c.id} className="py-2 flex items-center gap-2 text-sm">
                <span className="w-3 h-3 rounded-full shrink-0 border border-[#E5E7EB]"
                  style={{ background: c.color || "#E3FAF5" }} aria-hidden />
                {editingId === c.id
                  ? <input aria-label="Rename category" className="input !h-8 flex-1"
                      value={editName} autoFocus
                      onChange={e => setEditName(e.target.value)} />
                  : <span className="flex-1 font-medium">{c.name}
                      {isAll && c.business_name &&
                        <span className="text-[#777] font-normal"> · {c.business_name}</span>}
                      {c.is_default && <span className="text-[#777] font-normal"> · default</span>}
                    </span>}
                {editingId === c.id
                  ? <>
                      <button className="btn-primary text-xs !px-3 !py-1.5"
                        disabled={act.isPending || !editName.trim()}
                        onClick={() => act.mutate({ method: "PATCH",
                          path: `/api/v1/businesses/${c.business_id}/finance/categories/${c.id}`,
                          body: { name: editName.trim() } })}>Save</button>
                      <button className="btn-ghost text-xs !px-3 !py-1.5"
                        onClick={() => setEditingId("")}>Cancel</button>
                    </>
                  : <>
                      <button className="btn-ghost text-xs !px-2.5 !py-1"
                        aria-label={`Rename ${c.name}`}
                        onClick={() => { setEditingId(c.id); setEditName(c.name); }}>
                        Rename</button>
                      <button className="btn-ghost text-xs !px-2.5 !py-1 text-[#B91C1C]"
                        aria-label={`Delete ${c.name}`} disabled={act.isPending}
                        onClick={() => { if (confirm(`Delete category “${c.name}”? Existing entries keep their label.`))
                          act.mutate({ method: "DELETE",
                            path: `/api/v1/businesses/${c.business_id}/finance/categories/${c.id}` }); }}>
                        <Trash2 size={13} /></button>
                    </>}
              </li>)}
            </ul>
          </section>;
        })}
      <div className="flex justify-end">
        <button className="btn-ghost text-sm" onClick={onClose}>Done</button></div>
    </div>
  </LedgerModal>;
}
