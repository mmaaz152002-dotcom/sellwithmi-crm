import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Trash2 } from "lucide-react";
import { api, type Paginated } from "../lib/api";
import { useAuth } from "../lib/auth";
import { money } from "../lib/money";

/* Shared deal form: Pipeline "New deal", contact-profile deal create and
   Inbox "Add to pipeline" all render this component so the fields, line
   items and auto-selection rules can never drift apart. Every auto-selected
   value (single pipeline, first stage, single product, contact's company,
   current user as owner) stays visible and editable — nothing is locked
   or hidden. */

export type DealStageOption = { id: string; name: string; color?: string;
  probability?: number; is_won: boolean; is_lost: boolean };
export type DealPipelineOption = { id: string; name: string;
  is_default: boolean; stages: DealStageOption[] };
export type DealProductOption = { id: string; name: string;
  description?: string; price_minor: number; currency: string;
  pricing_model: string; setup_fee_minor: number; trial_days: number };
export type DealContactOption = { id: string; name: string; email?: string;
  company_id?: string; company_name?: string };
export type DealCompanyOption = { id: string; name: string };
export type DealOwnerOption = { id: string; name: string; email?: string };
export type DealLineItem = { id?: string; product_id?: string; name: string;
  quantity: number; unit_price_minor: number; currency: string;
  interval: string; discount_percent: number; setup_fee_minor: number;
  trial_days: number };
export type DealFormDefaults = { pipeline_id?: string; stage_id?: string;
  owner_user_id?: string; company_id?: string; contact_business_id?: string;
  title?: string; description?: string; source?: string;
  probability?: number; product_id?: string };
export type DealFormOptions = { pipelines: DealPipelineOption[];
  products: DealProductOption[]; owners: DealOwnerOption[];
  companies: DealCompanyOption[]; contacts: DealContactOption[];
  contact: DealContactOption | null; defaults: DealFormDefaults;
  linkedDeal: { id: string; title: string; stage_name?: string } | null;
  existingDeals: { id: string; title: string; stage_name?: string }[] };

export type DealFormValues = { title: string; description: string;
  contact_business_id: string; company_id: string; pipeline_id: string;
  stage_id: string; owner_user_id: string; probability: number | null;
  expected_close_date: string; next_action: string;
  next_action_date: string; source: string; currency: string;
  line_items: DealLineItem[] };

/* ---------- flexible-key normalization (deal-options contract) ---------- */
const rec = (v: unknown): Record<string, unknown> | null =>
  v && typeof v === "object" && !Array.isArray(v)
    ? v as Record<string, unknown> : null;
const arr = (v: unknown): unknown[] => Array.isArray(v) ? v : [];
const str = (...vs: unknown[]): string | undefined => {
  for (const v of vs) if (typeof v === "string" && v.trim()) return v;
  return undefined;
};
const num = (...vs: unknown[]): number | undefined => {
  for (const v of vs) {
    if (typeof v === "number" && Number.isFinite(v)) return v;
    if (typeof v === "string" && v.trim() && Number.isFinite(Number(v)))
      return Number(v);
  }
  return undefined;
};
const pick = (r: Record<string, unknown> | null, ...keys: string[]) => {
  if (!r) return undefined;
  for (const k of keys) if (r[k] !== undefined && r[k] !== null) return r[k];
  return undefined;
};

function normStage(v: unknown): DealStageOption | null {
  const r = rec(v); const id = str(pick(r, "id", "stage_id"));
  if (!r || !id) return null;
  return { id, name: str(r.name, r.label) ?? "Stage",
    color: str(r.color), probability: num(r.probability),
    is_won: r.is_won === true, is_lost: r.is_lost === true };
}
function normProduct(v: unknown): DealProductOption | null {
  const r = rec(v); const id = str(pick(r, "id", "product_id"));
  if (!r || !id) return null;
  const minor = num(r.price_minor, r.unit_price_minor, r.amount_minor);
  return { id, name: str(r.name, r.label) ?? "Product",
    description: str(r.description),
    price_minor: minor ?? Math.round((num(r.price, r.amount) ?? 0) * 100),
    currency: str(r.currency) ?? "EUR",
    pricing_model: str(r.pricing_model, r.interval, r.billing_interval)
      ?? "one_time",
    setup_fee_minor: num(r.setup_fee_minor) ?? 0,
    trial_days: num(r.trial_days) ?? 0 };
}
function normContact(v: unknown): DealContactOption | null {
  const r = rec(v);
  const id = str(pick(r, "contact_business_id", "id"));
  if (!r || !id) return null;
  const company = rec(r.company);
  return { id,
    name: str(r.name, r.full_name, r.contact_name, r.email) ?? "Contact",
    email: str(r.email, r.contact_email),
    company_id: str(r.company_id, company?.id),
    company_name: str(r.company_name, company?.name) };
}
function normDealRef(v: unknown):
  { id: string; title: string; stage_name?: string } | null {
  const r = rec(v); const id = str(pick(r, "id", "deal_id"));
  if (!r || !id) return null;
  const stage = rec(r.stage);
  return { id, title: str(r.title, r.name) ?? "Existing deal",
    stage_name: str(r.stage_name, stage?.name) };
}

/** Normalize GET .../inbox/conversations/{cid}/deal-options, tolerating
    alias keys so a backend rename never breaks the form. */
export function normalizeDealOptions(raw: unknown): DealFormOptions {
  const root0 = rec(raw);
  const root = rec(root0?.options) ?? root0 ?? {};
  const defaultsRaw = rec(pick(root, "defaults", "default", "prefill")) ?? {};
  const contact = normContact(pick(root, "contact", "contact_business"));
  const pipelines = arr(pick(root, "pipelines", "pipeline_options"))
    .flatMap(v => {
      const r = rec(v); const id = str(pick(r, "id", "pipeline_id"));
      if (!r || !id || r.status === "archived") return [];
      return [{ id, name: str(r.name, r.label) ?? "Pipeline",
        is_default: r.is_default === true,
        stages: arr(r.stages).flatMap(s => {
          const stage = normStage(s); return stage ? [stage] : [];
        }) }];
    });
  const owners = arr(pick(root, "owners", "owner_options", "users", "members"))
    .flatMap(v => {
      const r = rec(v); const id = str(pick(r, "user_id", "id", "owner_user_id"));
      if (!r || !id) return [];
      return [{ id, name: str(r.name, r.full_name, r.email) ?? "Owner",
        email: str(r.email) }];
    });
  const companies = arr(pick(root, "companies", "company_options"))
    .flatMap(v => {
      const r = rec(v); const id = str(pick(r, "id", "company_id"));
      if (!r || !id) return [];
      return [{ id, name: str(r.name, r.label) ?? "Company" }];
    });
  const contacts = arr(pick(root, "contacts", "contact_options"))
    .flatMap(v => { const c = normContact(v); return c ? [c] : []; });
  if (contact && !contacts.some(c => c.id === contact.id))
    contacts.unshift(contact);
  return {
    pipelines,
    products: arr(pick(root, "products", "product_options"))
      .flatMap(v => {
        if (rec(v)?.is_active === false) return [];
        const p = normProduct(v); return p ? [p] : [];
      }),
    owners, companies, contacts, contact,
    defaults: {
      pipeline_id: str(defaultsRaw.pipeline_id, root.default_pipeline_id),
      stage_id: str(defaultsRaw.stage_id, root.default_stage_id),
      owner_user_id: str(defaultsRaw.owner_user_id,
        defaultsRaw.owner_id, root.default_owner_user_id),
      company_id: str(defaultsRaw.company_id, root.default_company_id),
      contact_business_id: str(defaultsRaw.contact_business_id,
        defaultsRaw.contact_id),
      title: str(defaultsRaw.title, root.title),
      description: str(defaultsRaw.description),
      source: str(defaultsRaw.source),
      probability: num(defaultsRaw.probability),
      product_id: str(defaultsRaw.product_id),
    },
    linkedDeal: normDealRef(pick(root, "linked_deal", "deal",
      "existing_deal")),
    existingDeals: arr(pick(root, "existing_deals", "duplicates"))
      .flatMap(v => { const d = normDealRef(v); return d ? [d] : []; }),
  };
}

/** Line items in the existing deal-create shape (price snapshots). */
export const lineItemsPayload = (items: DealLineItem[]) =>
  items.map(it => ({ product_id: it.product_id || undefined,
    name: it.name.trim(), quantity: it.quantity,
    unit_price_minor: it.unit_price_minor, interval: it.interval,
    discount_percent: it.discount_percent,
    setup_fee_minor: it.setup_fee_minor, trial_days: it.trial_days }));

export const isoOrUndefined = (local: string) =>
  local ? new Date(local).toISOString() : undefined;

const itemFromProduct = (p: DealProductOption): DealLineItem => ({
  product_id: p.id, name: p.name, quantity: 1,
  unit_price_minor: p.price_minor, currency: p.currency,
  interval: p.pricing_model, discount_percent: 0,
  setup_fee_minor: p.setup_fee_minor, trial_days: p.trial_days });

function PriceInput({ minor, onChange }: { minor: number;
  onChange: (minor: number) => void }) {
  const [text, setText] = useState(String(minor / 100));
  useEffect(() => {
    if (Math.round((Number(text) || 0) * 100) !== minor)
      setText(String(minor / 100));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [minor]);
  return <input type="number" min={0} step="0.01" className="input"
    value={text} onChange={e => { setText(e.target.value);
      onChange(Math.round((Number(e.target.value) || 0) * 100)); }} />;
}

/* ---------- line items editor (also used by the deal drawer) ---------- */
export function LineItemsEditor({ items, setItems, products, currency }: {
  items: DealLineItem[]; setItems: (v: DealLineItem[]) => void;
  products: DealProductOption[]; currency: string }) {
  const addProduct = (id: string) => {
    const p = products.find(x => x.id === id);
    if (p) setItems([...items, itemFromProduct(p)]);
  };
  const patch = (i: number, v: Partial<DealLineItem>) =>
    setItems(items.map((it, idx) => idx === i ? { ...it, ...v } : it));
  const totals = useMemo(() => {
    let one = 0, setup = 0, mrr = 0;
    for (const it of items) {
      const net = Math.round(
        it.quantity * it.unit_price_minor * (100 - it.discount_percent) / 100);
      setup += it.quantity * it.setup_fee_minor;
      if (it.interval === "monthly") mrr += net;
      else if (it.interval === "yearly") mrr += Math.round(net / 12);
      else one += net;
    }
    return { one, setup, mrr };
  }, [items]);
  const priceField = (label: string, minor: number,
    onChange: (minor: number) => void) => (
    <label className="block"><span className="block text-[13px] font-medium mb-1.5">
      {label} ({currency})</span>
      <PriceInput minor={minor} onChange={onChange} /></label>);
  return <div>
    <div className="flex flex-col sm:flex-row gap-2 mb-2">
      <select aria-label="Add product" className="input flex-1" value=""
        onChange={e => addProduct(e.target.value)}>
        <option value="">{products.length
          ? "Add product / plan…" : "No products in this business"}</option>
        {products.map(p => <option key={p.id} value={p.id}>
          {p.name} — {money(p.price_minor, p.currency)}/{p.pricing_model}
        </option>)}
      </select>
      <button type="button" className="btn-ghost text-sm shrink-0"
        onClick={() => setItems([...items, { name: "", quantity: 1,
          unit_price_minor: 0, currency, interval: "one_time",
          discount_percent: 0, setup_fee_minor: 0, trial_days: 0 }])}>
        Custom item</button>
    </div>
    <div className="space-y-2">
      {items.map((it, i) => <div key={i}
        className="border border-[#E5E7EB] rounded-xl p-3 grid grid-cols-2 sm:grid-cols-4 gap-2 items-end">
        <div className="col-span-2">
          <label className="block"><span className="block text-[13px] font-medium mb-1.5">Item</span>
            <input className="input" value={it.name} required
              onChange={e => patch(i, { name: e.target.value })} /></label></div>
        <label className="block"><span className="block text-[13px] font-medium mb-1.5">Qty</span>
          <input type="number" min={1} className="input" value={it.quantity}
            onChange={e => patch(i, {
              quantity: Math.max(1, Number(e.target.value) || 1) })} /></label>
        {priceField("Price", it.unit_price_minor,
          v => patch(i, { unit_price_minor: v }))}
        <label className="block"><span className="block text-[13px] font-medium mb-1.5">Interval</span>
          <select className="input" value={it.interval}
            onChange={e => patch(i, { interval: e.target.value })}>
            {["one_time", "monthly", "yearly", "hourly", "usage"]
              .map(v => <option key={v} value={v}>{v}</option>)}
          </select></label>
        <label className="block"><span className="block text-[13px] font-medium mb-1.5">Discount %</span>
          <input type="number" min={0} max={100} className="input"
            value={it.discount_percent}
            onChange={e => patch(i, { discount_percent:
              Math.min(100, Math.max(0, Number(e.target.value) || 0)) })} />
        </label>
        {priceField("Setup fee", it.setup_fee_minor,
          v => patch(i, { setup_fee_minor: v }))}
        <div className="flex items-end gap-1">
          <label className="block flex-1"><span className="block text-[13px] font-medium mb-1.5">Trial days</span>
            <input type="number" min={0} max={365} className="input"
              value={it.trial_days}
              onChange={e => patch(i, {
                trial_days: Math.max(0, Number(e.target.value) || 0) })} />
          </label>
          <button type="button" aria-label={`Remove ${it.name || "item"}`}
            className="p-2 text-[#B91C1C]"
            onClick={() => setItems(items.filter((_, idx) => idx !== i))}>
            <Trash2 size={16} /></button>
        </div>
      </div>)}
      {!items.length && <div className="text-sm text-[#777]">
        No line items yet — add a product or a custom item (optional).</div>}
    </div>
    <div className="flex flex-wrap gap-2 mt-3 text-sm font-semibold">
      <span className="px-3 py-1.5 rounded-full bg-[#E3FAF5] text-[#007A38]">
        {money(totals.mrr, currency)} MRR</span>
      <span className="px-3 py-1.5 rounded-full bg-[#F0F2F1]">
        {money(totals.one + totals.setup, currency)} one-time
        {totals.setup ? ` (incl. ${money(totals.setup, currency)} setup)` : ""}
      </span>
    </div>
  </div>;
}

/** Drawer variant: fetches the business catalog itself. */
export function BusinessLineItemsEditor({ businessId, items, setItems,
  currency }: { businessId: string; items: DealLineItem[];
  setItems: (v: DealLineItem[]) => void; currency: string }) {
  const products = useQuery({ queryKey: ["products", businessId],
    queryFn: () => api.get<unknown[]>(
      `/api/v1/businesses/${businessId}/products`) });
  return <LineItemsEditor items={items} setItems={setItems}
    currency={currency}
    products={(products.data ?? []).flatMap(v => {
      const p = normProduct(v); return p ? [p] : [];
    })} />;
}

/* ---------- the shared form ---------- */
export type DealFormProps = {
  businessId: string;
  /** Preloaded options (Inbox deal-options). When omitted the form loads
      pipelines/products/companies/members itself (Pipeline, contact). */
  options?: DealFormOptions;
  initial?: Partial<DealFormValues>;
  presetContactId?: string;
  presetPipelineId?: string;
  defaultSource?: string;
  submitLabel?: string;
  onSubmit: (values: DealFormValues) => Promise<void>;
  /** Return true when the caller handled the error (e.g. duplicate modal)
      so the form does not also show it inline. Form input is preserved. */
  onSubmitError?: (error: unknown) => boolean;
  onCancel: () => void;
  /** Extra block under the description (Inbox AI summary). Receives the
      live description + setter so generated text stays editable. */
  descriptionExtra?: (helpers: { description: string;
    setDescription: (v: string) => void }) => React.ReactNode;
};

export function DealForm(props: DealFormProps) {
  const { businessId, options } = props;
  const pipelinesQ = useQuery({ queryKey: ["pipelines", businessId],
    enabled: !options,
    queryFn: () => api.get<unknown[]>(
      `/api/v1/businesses/${businessId}/pipelines`) });
  const productsQ = useQuery({ queryKey: ["products", businessId],
    enabled: !options,
    queryFn: () => api.get<unknown[]>(
      `/api/v1/businesses/${businessId}/products`) });
  const companiesQ = useQuery({ queryKey: ["companies", businessId],
    enabled: !options,
    queryFn: async () => (await api.get<Paginated<unknown>>(
      `/api/v1/businesses/${businessId}/companies?page_size=100`)).items });
  const membersQ = useQuery({ queryKey: ["members", businessId],
    enabled: !options, queryFn: () => api.members(businessId) });
  // Contacts always load so the contact picker stays fully editable even
  // when deal-options only carries the conversation's contact.
  const contactsQ = useQuery({ queryKey: ["contacts", businessId],
    queryFn: async () => (await api.get<Paginated<unknown>>(
      `/api/v1/businesses/${businessId}/contacts?page_size=100`)).items });

  const fetched = useMemo<DealFormOptions | null>(() => {
    if (options) return options;
    if (!pipelinesQ.data || !productsQ.data) return null;
    return normalizeDealOptions({
      pipelines: pipelinesQ.data, products: productsQ.data,
      companies: companiesQ.data ?? [],
      owners: (membersQ.data ?? []).map(m => ({
        user_id: m.user_id, name: m.name, email: m.email })),
    });
  }, [options, pipelinesQ.data, productsQ.data, companiesQ.data,
    membersQ.data]);

  const contacts = useMemo(() => {
    const byId = new Map<string, DealContactOption>();
    for (const c of fetched?.contacts ?? []) byId.set(c.id, c);
    for (const raw of contactsQ.data ?? []) {
      const c = normContact(raw);
      if (c && !byId.has(c.id)) byId.set(c.id, c);
      else if (c) byId.set(c.id, { ...c, ...byId.get(c.id),
        company_id: byId.get(c.id)?.company_id ?? c.company_id,
        company_name: byId.get(c.id)?.company_name ?? c.company_name });
    }
    return [...byId.values()];
  }, [fetched, contactsQ.data]);

  if (!fetched) {
    if (pipelinesQ.isError || productsQ.isError)
      return <div className="text-sm">
        <div className="card p-4 text-[#B91C1C] bg-[#FEF2F2] mb-3">
          Could not load pipelines/products for this business.</div>
        <button className="btn-ghost text-sm"
          onClick={() => { pipelinesQ.refetch(); productsQ.refetch(); }}>
          Retry</button></div>;
    return <div className="space-y-3" aria-label="Loading deal form">
      {[1, 2, 3].map(i => <div key={i}
        className="h-12 rounded-xl bg-[#F0F2F1] animate-pulse" />)}</div>;
  }
  if (!fetched.pipelines.length)
    return <div className="text-sm text-[#555]">
      No pipeline yet for this business. Create one from the Pipeline page
      first, then add this deal.</div>;
  return <DealFormFields {...props} options={fetched} contacts={contacts}
    contactsLoading={contactsQ.isLoading} />;
}

function DealFormFields({ businessId, options, contacts, contactsLoading,
  initial, presetContactId, presetPipelineId, defaultSource, submitLabel,
  onSubmit, onSubmitError, onCancel, descriptionExtra }:
  DealFormProps & { options: DealFormOptions;
    contacts: DealContactOption[]; contactsLoading: boolean }) {
  const { me } = useAuth();
  const defaults = options.defaults;
  const businessCurrency = me?.memberships
    .find(m => m.business_id === businessId)?.currency ?? "EUR";

  const initialPipeline =
    options.pipelines.find(p => p.id ===
      (initial?.pipeline_id ?? presetPipelineId ?? defaults.pipeline_id))
    ?? (options.pipelines.length === 1 ? options.pipelines[0] : undefined)
    ?? options.pipelines.find(p => p.is_default)
    ?? options.pipelines[0];
  const initialStage =
    initialPipeline.stages.find(s => s.id ===
      (initial?.stage_id ?? defaults.stage_id))
    ?? initialPipeline.stages[0];
  const initialContactId = initial?.contact_business_id ?? presetContactId
    ?? defaults.contact_business_id ?? options.contact?.id ?? "";
  const initialContact = contacts.find(c => c.id === initialContactId)
    ?? options.contact ?? undefined;
  const owners = useMemo(() => {
    const list = [...options.owners];
    if (me && !list.some(o => o.id === me.user.id))
      list.unshift({ id: me.user.id, name: me.user.name,
        email: me.user.email });
    return list;
  }, [options.owners, me]);
  const initialItems = initial?.line_items
    ?? (defaults.product_id
      ? options.products.filter(p => p.id === defaults.product_id)
          .map(itemFromProduct)
      : options.products.length === 1
        ? [itemFromProduct(options.products[0])] : []);

  const [f, setF] = useState<DealFormValues>({
    title: initial?.title ?? defaults.title ?? "",
    description: initial?.description ?? defaults.description ?? "",
    contact_business_id: initialContactId,
    company_id: initial?.company_id ?? defaults.company_id
      ?? initialContact?.company_id ?? "",
    pipeline_id: initialPipeline.id,
    stage_id: initialStage?.id ?? "",
    owner_user_id: initial?.owner_user_id ?? defaults.owner_user_id
      ?? me?.user.id ?? "",
    probability: initial?.probability ?? defaults.probability
      ?? initialStage?.probability ?? null,
    expected_close_date: initial?.expected_close_date ?? "",
    next_action: initial?.next_action ?? "",
    next_action_date: initial?.next_action_date ?? "",
    source: initial?.source ?? defaults.source ?? defaultSource ?? "",
    currency: initial?.currency ?? initialItems[0]?.currency
      ?? businessCurrency,
    line_items: initialItems,
  });
  const sourceListId = useId();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const set = <K extends keyof DealFormValues>(k: K, v: DealFormValues[K]) =>
    setF(prev => ({ ...prev, [k]: v }));

  const companyTouched = useRef(false);
  useEffect(() => {
    if (companyTouched.current || f.company_id || !f.contact_business_id)
      return;
    const contact = contacts.find(c => c.id === f.contact_business_id);
    if (contact?.company_id)
      setF(prev => prev.company_id ? prev
        : { ...prev, company_id: contact.company_id ?? "" });
  }, [contacts, f.contact_business_id, f.company_id]);
  const pipeline = options.pipelines.find(p => p.id === f.pipeline_id)
    ?? options.pipelines[0];
  const stage = pipeline.stages.find(s => s.id === f.stage_id);
  const companies = useMemo(() => {
    const list = [...options.companies];
    const known = contacts.find(c => c.id === f.contact_business_id);
    if (known?.company_id && known.company_name
        && !list.some(c => c.id === known.company_id))
      list.unshift({ id: known.company_id, name: known.company_name });
    if (f.company_id && !list.some(c => c.id === f.company_id))
      list.unshift({ id: f.company_id, name: known?.company_name ?? "Company" });
    return list;
  }, [options.companies, contacts, f.contact_business_id, f.company_id]);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submitting || !f.title.trim() || !pipeline || !f.stage_id) return;
    setSubmitting(true); setError(null);
    try {
      await onSubmit({ ...f, title: f.title.trim(),
        pipeline_id: pipeline.id });
    } catch (err) {
      if (!onSubmitError?.(err)) setError(err);
    } finally { setSubmitting(false); }
  };

  const field = (label: string, children: React.ReactNode) => (
    <label className="block">
      <span className="block text-[13px] font-medium mb-1.5">{label}</span>
      {children}</label>);

  return <form onSubmit={submit} className="space-y-4">
    {error != null && <div role="alert"
      className="card p-4 text-sm text-[#B91C1C] bg-[#FEF2F2]">
      {error instanceof Error ? error.message : "Could not create the deal"}
      <span className="block text-[#555] mt-1">
        Your entries are kept — fix the issue and try again.</span></div>}
    {field("Deal title *",
      <input required className="input" value={f.title}
        onChange={e => set("title", e.target.value)}
        placeholder="Al-Noor Mosque — Majlis" />)}
    <div>
      {field("Description",
        <textarea className="input !h-28 py-2" value={f.description}
          onChange={e => set("description", e.target.value)}
          placeholder="What do they need, what was discussed, key context…" />)}
      {descriptionExtra?.({ description: f.description,
        setDescription: v => set("description", v) })}
    </div>
    <div className="grid sm:grid-cols-2 gap-4">
      {field("Contact",
        <select className="input" value={f.contact_business_id}
          onChange={e => {
            const contact = contacts.find(c => c.id === e.target.value);
            setF(prev => ({ ...prev, contact_business_id: e.target.value,
              company_id: contact?.company_id ?? prev.company_id }));
          }}>
          <option value="">{contactsLoading
            ? "Loading contacts…" : "No contact"}</option>
          {contacts.map(c => <option key={c.id} value={c.id}>
            {c.name}{c.company_name ? ` · ${c.company_name}` : ""}
            {c.email ? ` (${c.email})` : ""}</option>)}
          {f.contact_business_id
            && !contacts.some(c => c.id === f.contact_business_id)
            && <option value={f.contact_business_id}>
              {initialContact?.name ?? "Selected contact"}</option>}
        </select>)}
      {field("Company",
        <select className="input" value={f.company_id}
          onChange={e => { companyTouched.current = true;
            set("company_id", e.target.value); }}>
          <option value="">No company</option>
          {companies.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>)}
      {field("Pipeline *",
        <select className="input" required value={pipeline.id}
          onChange={e => {
            const next = options.pipelines.find(p => p.id === e.target.value);
            const first = next?.stages[0];
            setF(prev => ({ ...prev, pipeline_id: e.target.value,
              stage_id: first?.id ?? "",
              probability: first?.probability ?? prev.probability }));
          }}>
          {options.pipelines.map(p =>
            <option key={p.id} value={p.id}>{p.name}
              {p.is_default ? " (default)" : ""}</option>)}
        </select>)}
      {field("Stage *",
        <select className="input" required value={f.stage_id}
          onChange={e => {
            const next = pipeline.stages.find(s => s.id === e.target.value);
            setF(prev => ({ ...prev, stage_id: e.target.value,
              probability: next?.probability ?? prev.probability }));
          }}>
          {!pipeline.stages.length &&
            <option value="">No stages in this pipeline</option>}
          {pipeline.stages.map(s => <option key={s.id} value={s.id}>
            {s.name}{s.is_won ? " (won)" : s.is_lost ? " (lost)" : ""}
          </option>)}
        </select>)}
      {field("Owner",
        <select className="input" value={f.owner_user_id}
          onChange={e => set("owner_user_id", e.target.value)}>
          <option value="">Unassigned</option>
          {owners.map(o => <option key={o.id} value={o.id}>
            {o.name}{me && o.id === me.user.id ? " (you)" : ""}</option>)}
        </select>)}
      {field("Probability %",
        <input type="number" min={0} max={100} className="input"
          value={f.probability ?? ""}
          placeholder={stage?.probability != null
            ? String(stage.probability) : "e.g. 40"}
          onChange={e => set("probability", e.target.value === ""
            ? null
            : Math.min(100, Math.max(0, Number(e.target.value) || 0)))} />)}
      {field("Expected close",
        <input type="date" className="input" value={f.expected_close_date}
          onChange={e => set("expected_close_date", e.target.value)} />)}
      {field("Source",
        <input className="input" value={f.source} list={sourceListId}
          onChange={e => set("source", e.target.value)}
          placeholder="inbox" />)}
      <datalist id={sourceListId}>
        {["inbox", "cold_email", "website", "referral", "manual"]
          .map(s => <option key={s} value={s} />)}
      </datalist>
      {field("Next action",
        <input className="input" value={f.next_action}
          onChange={e => set("next_action", e.target.value)}
          placeholder="Book a demo call" />)}
      {field("Next action date",
        <input type="datetime-local" className="input"
          value={f.next_action_date}
          onChange={e => set("next_action_date", e.target.value)} />)}
    </div>
    <div>
      <div className="text-[13px] font-medium mb-1.5">
        Products / line items</div>
      <LineItemsEditor items={f.line_items} products={options.products}
        currency={f.currency}
        setItems={items => setF(prev => ({ ...prev, line_items: items,
          currency: items[0]?.currency ?? prev.currency }))} />
    </div>
    <div className="flex flex-wrap justify-end gap-2 pt-1">
      <button type="button" className="btn-ghost text-sm" onClick={onCancel}>
        Cancel</button>
      <button className="btn-primary text-sm"
        disabled={submitting || !f.title.trim() || !f.stage_id}>
        {submitting ? "Creating…" : submitLabel ?? "Create deal"}</button>
    </div>
  </form>;
}
