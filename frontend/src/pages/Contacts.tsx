import { PageSkeleton, TableSkeleton, SkeletonBlock } from "../components/PageLoading";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, Plus, Search, Trash2, Upload, X } from "lucide-react";
import { api, type Paginated } from "../lib/api";
import Pagination, { type PageSize } from "../components/Pagination";
import { useAuth } from "../lib/auth";
import { ContactDeals } from "./Pipeline";
import { ContactFinance } from "./Finance";
import { ContactProjects } from "./Projects";
import { ContactAiSummary } from "../components/Ai";
import { CompanyCombobox, MultiCreateSelect } from "../components/ContactPickers";
import ContactBulkBar, { type BulkReport, type BulkSelection } from "../components/ContactBulkBar";
import { CollapsibleSection } from "../components/Collapsible";

export type Contact = {
  id: string; contact_id: string; business_id: string; business_name: string; name: string;
  first_name: string; last_name: string; email?: string; phone?: string; whatsapp?: string;
  job_title?: string; city?: string; country?: string; company_id?: string; company_name?: string;
  company_role?: string; lifecycle_stage: string; lead_score: number; email_status: string;
  consent_status: string; owner_user_id?: string; source?: string;
  tags: { id: string; name: string; color: string }[]; lists: { id: string; name: string }[];
  custom_fields: Record<string, unknown>;
};
type Company = { id: string; business_id: string; business_name: string; name: string; domain?: string;
  industry?: string; country?: string; city?: string; contact_count: number; vat_id?: string; website?: string };
type Tag = { id: string; name: string; color: string; contact_count: number };
type CList = { id: string; name: string; description?: string; contact_count: number };
type CustomField = { id: string; key: string; label: string; field_type: string; options: string[]; required: boolean };
type Segment = { id: string; name: string; rules: { match: string; conditions: { field: string; op: string; value: unknown }[] }; contact_count: number };
type LeadForm = { id: string; name: string; slug: string; public_path: string; double_opt_in: boolean; is_active: boolean };

const LIFECYCLES = ["lead", "mql", "sql", "opportunity", "customer", "churned", "partner"];
const badge = (s: string) => s === "customer" ? "bg-[#E3FAF5] text-[#007A38]" :
  s === "churned" ? "bg-[#FEE2E2] text-[#B91C1C]" : s === "opportunity" ? "bg-[#FEF3C7] text-[#92400E]" : "bg-[#F0F2F1] text-[#555]";

function Modal({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4" role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-2xl max-h-[90dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>{children}
    </div></div>;
}
function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="block"><span className="block text-[13px] font-medium mb-1.5">{label}</span>{children}</label>;
}
function ErrorBox({ error }: { error: unknown }) {
  return error ? <div className="card p-4 text-sm text-[#B91C1C] bg-[#FEF2F2] mb-4">{error instanceof Error ? error.message : "Something went wrong"}</div> : null;
}

function ContactForm({ businessId, initial, onDone }: { businessId: string; initial?: Contact; onDone: () => void }) {
  const qc = useQueryClient();
  const [f, setF] = useState<Record<string, string>>({
    first_name: initial?.first_name || "", last_name: initial?.last_name || "", email: initial?.email || "",
    phone: initial?.phone || "", whatsapp: initial?.whatsapp || "", job_title: initial?.job_title || "",
    city: initial?.city || "", country: initial?.country || "", company_id: initial?.company_id || "",
    company_role: initial?.company_role || "", lifecycle_stage: initial?.lifecycle_stage || "lead",
    lead_score: String(initial?.lead_score ?? 0), email_status: initial?.email_status || "subscribed",
    source: initial?.source || "",
  });
  const [tagIds, setTagIds] = useState<string[]>(initial?.tags.map(t => t.id) || []);
  const [listIds, setListIds] = useState<string[]>(initial?.lists.map(l => l.id) || []);
  const [custom, setCustom] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(initial?.custom_fields || {}).map(([k, v]) => [k, v == null ? "" : String(v)])));
  const companies = useQuery({ queryKey: ["companies", businessId], queryFn: async () => (await api.get<Paginated<Company>>(`/api/v1/businesses/${businessId}/companies?page_size=100`)).items });
  const tags = useQuery({ queryKey: ["tags", businessId], queryFn: () => api.get<Tag[]>(`/api/v1/businesses/${businessId}/tags`) });
  const lists = useQuery({ queryKey: ["lists", businessId], queryFn: () => api.get<CList[]>(`/api/v1/businesses/${businessId}/lists`) });
  const fields = useQuery({ queryKey: ["custom-fields", businessId], queryFn: () => api.get<CustomField[]>(`/api/v1/businesses/${businessId}/custom-fields`) });
  const [pendingCreates, setPendingCreates] = useState(0);
  const trackCreate = async <T,>(fn: () => Promise<T>): Promise<T> => {
    setPendingCreates(n => n + 1);
    try { return await fn(); } finally { setPendingCreates(n => n - 1); }
  };
  // Insert the created/existing record into the query cache immediately so
  // its chip/name renders before the refetch (counts etc.) completes.
  const upsertCache = <T extends { id: string; name: string }>(key: string, item: T) =>
    qc.setQueryData<T[]>([key, businessId], old =>
      [...(old || []).filter(x => x.id !== item.id), item]
        .sort((a, b) => a.name.localeCompare(b.name)));
  const createTag = (name: string) => trackCreate(async () => {
    const t = await api.post<Tag>(`/api/v1/businesses/${businessId}/tags`, { name });
    upsertCache("tags", t);
    qc.invalidateQueries({ queryKey: ["tags", businessId] });
    return t;
  });
  const createList = (name: string) => trackCreate(async () => {
    const l = await api.post<CList>(`/api/v1/businesses/${businessId}/lists`, { name });
    upsertCache("lists", l);
    qc.invalidateQueries({ queryKey: ["lists", businessId] });
    return l;
  });
  const createCompany = (name: string, website: string) => trackCreate(async () => {
    const c = await api.post<Company>(`/api/v1/businesses/${businessId}/companies`,
      { name, website: website || undefined });
    upsertCache("companies", c);
    qc.invalidateQueries({ queryKey: ["companies", businessId] });
    return c;
  });
  const save = useMutation({
    mutationFn: () => {
      const body: Record<string, unknown> = { ...f, lead_score: Number(f.lead_score) || 0, tag_ids: tagIds, list_ids: listIds,
        custom_fields: Object.fromEntries(Object.entries(custom).filter(([, v]) => v !== "")) };
      if (!body.company_id) {
        // Edit: explicit null clears the company; create: omit entirely.
        if (initial) body.company_id = null; else delete body.company_id;
      }
      if (!body.email) delete body.email;
      return initial ? api.patch(`/api/v1/businesses/${businessId}/contacts/${initial.id}`, body)
                     : api.post(`/api/v1/businesses/${businessId}/contacts`, body);
    },
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["contacts"] }); qc.invalidateQueries({ queryKey: ["contact"] });
      qc.invalidateQueries({ queryKey: ["tags", businessId] });
      qc.invalidateQueries({ queryKey: ["lists", businessId] });
      qc.invalidateQueries({ queryKey: ["companies", businessId] });
      onDone();
    },
  });
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });
  return <form onSubmit={e => { e.preventDefault(); save.mutate(); }} className="space-y-4">
    <ErrorBox error={save.error} />
    <div className="grid sm:grid-cols-2 gap-4">
      <Field label="First name"><input className="input" value={f.first_name} onChange={set("first_name")} /></Field>
      <Field label="Last name"><input className="input" value={f.last_name} onChange={set("last_name")} /></Field>
      <Field label="Email"><input className="input" type="email" value={f.email} onChange={set("email")} /></Field>
      <Field label="Phone"><input className="input" value={f.phone} onChange={set("phone")} /></Field>
      <Field label="WhatsApp"><input className="input" value={f.whatsapp} onChange={set("whatsapp")} /></Field>
      <Field label="Job title"><input className="input" value={f.job_title} onChange={set("job_title")} /></Field>
      <Field label="City"><input className="input" value={f.city} onChange={set("city")} /></Field>
      <Field label="Country"><input className="input" value={f.country} onChange={set("country")} /></Field>
      <CompanyCombobox
        options={(companies.data || []).map(c => ({ id: c.id, name: c.name, sublabel: c.domain }))}
        selectedId={f.company_id} selectedName={initial?.company_name}
        onChange={id => setF(prev => ({ ...prev, company_id: id }))}
        onCreate={createCompany}
        loading={companies.isLoading} loadError={companies.error}
        onRetry={() => companies.refetch()} />
      <Field label="Role in company"><input className="input" value={f.company_role} onChange={set("company_role")} placeholder="Decision maker, imam, billing…" /></Field>
      <Field label="Lifecycle stage"><select className="input" value={f.lifecycle_stage} onChange={set("lifecycle_stage")}>
        {LIFECYCLES.map(l => <option key={l} value={l}>{l}</option>)}</select></Field>
      <Field label="Lead score"><input className="input" type="number" min={0} max={1000} value={f.lead_score} onChange={set("lead_score")} /></Field>
      <Field label="Email status"><select className="input" value={f.email_status} onChange={set("email_status")}>
        {["subscribed", "unsubscribed", "bounced", "complained", "suppressed", "pending"].map(s => <option key={s}>{s}</option>)}</select></Field>
      <Field label="Source"><input className="input" value={f.source} onChange={set("source")} placeholder="cold_email, form, referral…" /></Field>
      {fields.data?.map(cf => <Field key={cf.id} label={cf.label}>
        {cf.field_type === "dropdown"
          ? <select className="input" value={custom[cf.key] || ""} onChange={e => setCustom({ ...custom, [cf.key]: e.target.value })}>
              <option value="">—</option>{cf.options.map(o => <option key={o}>{o}</option>)}</select>
          : cf.field_type === "checkbox"
          ? <select className="input" value={custom[cf.key] || ""} onChange={e => setCustom({ ...custom, [cf.key]: e.target.value })}>
              <option value="">—</option><option value="true">Yes</option><option value="false">No</option></select>
          : <input className="input" type={cf.field_type === "number" || cf.field_type === "currency" ? "number" : cf.field_type === "date" ? "date" : "text"}
              value={custom[cf.key] || ""} onChange={e => setCustom({ ...custom, [cf.key]: e.target.value })} />}
      </Field>)}
    </div>
    <div className="grid sm:grid-cols-2 gap-4">
      <MultiCreateSelect label="Tags" singular="tag" chipVariant="green" maxLength={120}
        options={tags.data || []} selectedIds={tagIds} fallbackOptions={initial?.tags || []}
        onChange={setTagIds} onCreate={createTag}
        loading={tags.isLoading} loadError={tags.error} onRetry={() => tags.refetch()} />
      <MultiCreateSelect label="Lists" singular="list" chipVariant="charcoal" maxLength={160}
        options={lists.data || []} selectedIds={listIds} fallbackOptions={initial?.lists || []}
        onChange={setListIds} onCreate={createList}
        loading={lists.isLoading} loadError={lists.error} onRetry={() => lists.refetch()} />
    </div>
    <div className="flex justify-end gap-2 pt-2">
      <button type="button" className="btn-ghost" onClick={onDone}>Cancel</button>
      <button className="btn-primary" disabled={save.isPending || pendingCreates > 0}>
        {save.isPending ? "Saving…" : pendingCreates > 0 ? "Creating…" : initial ? "Save changes" : "Create contact"}</button>
    </div>
  </form>;
}

type ImportJob = { id: string; status: string; total_rows: number | null;
  processed_rows: number; created: number; updated: number; skipped: number;
  error_count: number; errors: string[]; last_error?: string | null };

function ImportModal({ businessId, onDone }: { businessId: string; onDone: () => void }) {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [headers, setHeaders] = useState<string[]>([]);
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [duplicate, setDuplicate] = useState("skip");
  const [preset, setPreset] = useState("");
  const [jobId, setJobId] = useState("");
  const targets = ["first_name", "last_name", "email", "phone", "city", "country", "company_name", "tags", "lifecycle_stage", "source"];
  const pick = async (f: File) => {
    setFile(f);
    // Only the header line is read client-side (large files stay streamed).
    const head = (await f.slice(0, 65536).text()).split(/\r?\n/)[0]
      .split(",").map(h => h.trim().replace(/^"|"$/g, ""));
    setHeaders(head);
    const guess: Record<string, string> = {};
    for (const t of targets) {
      const hit = head.find(h => h.toLowerCase().replace(/[^a-z]/g, "") === t.replace(/_/g, ""));
      if (hit) guess[t] = hit;
    }
    setMapping(guess);
  };
  const run = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      form.append("mapping", JSON.stringify(preset === "fluentcrm" ? {} : mapping));
      form.append("duplicate", duplicate); form.append("preset", preset); form.append("tag_ids", "[]"); form.append("list_ids", "[]");
      return api.upload<ImportJob>(`/api/v1/businesses/${businessId}/contacts/import`, form);
    },
    onSuccess: job => setJobId(job.id),
  });
  const job = useQuery({
    queryKey: ["contact-import", businessId, jobId], enabled: Boolean(jobId),
    queryFn: () => api.get<ImportJob>(
      `/api/v1/businesses/${businessId}/contacts/import/${jobId}`),
    refetchInterval: q => ["queued", "running"].includes(q.state.data?.status ?? "queued")
      ? 1000 : false,
  });
  const status = job.data?.status;
  useEffect(() => {
    if (status === "done") qc.invalidateQueries({ queryKey: ["contacts"] });
  }, [status, qc]);
  const j = job.data;
  const busy = run.isPending || status === "queued" || status === "running";
  return <div className="space-y-4">
    <ErrorBox error={run.error || job.error} />
    <div className="flex flex-wrap gap-2" role="group" aria-label="Import preset">
      <button className={preset === "" ? "btn-primary text-sm" : "btn-ghost text-sm"}
        onClick={() => setPreset("")}>Generic CSV</button>
      <button className={preset === "fluentcrm" ? "btn-primary text-sm" : "btn-ghost text-sm"}
        onClick={() => setPreset("fluentcrm")}>FluentCRM export</button>
    </div>
    {preset === "fluentcrm" && <p className="text-sm bg-[#E3FAF5] rounded-xl px-3 py-2">
      FluentCRM preset: Name, Email, Phone, Status, Tags, Lists, Source and
      address columns are detected automatically. Hungarian names (Ágnes, Béla)
      import as-is. Re-importing the same export updates/skips by email.</p>}
    <p className="text-sm text-[#555]">Large files import in the background in
      chunks — no row limit. Progress and row errors appear here.</p>
    <Field label="CSV file"><input className="input py-2" type="file" accept=".csv" onChange={e => e.target.files?.[0] && pick(e.target.files[0])} /></Field>
    {!!headers.length && preset !== "fluentcrm" && <div className="grid sm:grid-cols-2 gap-3">
      {targets.map(t => <Field key={t} label={t}>
        <select className="input" value={mapping[t] || ""} onChange={e => setMapping({ ...mapping, [t]: e.target.value })}>
          <option value="">— not mapped —</option>{headers.map(h => <option key={h} value={h}>{h}</option>)}
        </select></Field>)}
    </div>}
    <Field label="Duplicates (same email/phone in this business)">
      <select className="input" value={duplicate} onChange={e => setDuplicate(e.target.value)}>
        <option value="skip">Skip duplicates</option><option value="update">Update existing</option>
      </select></Field>
    {j && <div className="card p-3 text-sm bg-[#E3FAF5]" role="status">
      {j.status === "failed"
        ? <>Import failed{j.last_error ? `: ${j.last_error}` : ""}. Processed {j.processed_rows} rows
            (created {j.created}, updated {j.updated}, skipped {j.skipped}).</>
        : <>{j.status === "done" ? "Import complete" : "Importing"}: {j.processed_rows}
            {j.total_rows ? ` of ~${j.total_rows}` : ""} rows processed — created {j.created},
            updated {j.updated}, skipped {j.skipped}
            {j.error_count ? `, ${j.error_count} row error(s)` : ""}.</>}
      {j.errors.length > 0 && <div className="mt-2">
        <div className="text-[#B91C1C]">{j.errors.slice(0, 5).join("; ")}</div>
        <button className="btn-ghost text-sm mt-1" onClick={() => api.download(
          `/api/v1/businesses/${businessId}/contacts/import/${j.id}/errors.csv`,
          "import-errors.csv")}>Download error report</button>
      </div>}
    </div>}
    <div className="flex justify-end gap-2">
      <button className="btn-ghost" onClick={onDone}>Close</button>
      <button className="btn-primary" disabled={!file || busy} onClick={() => run.mutate()}>
        {busy ? "Importing…" : "Import contacts"}</button>
    </div>
  </div>;
}

function Management({ businessId, tab }: { businessId: string; tab: string }) {
  const qc = useQueryClient();
  const [name, setName] = useState(""); const [extra, setExtra] = useState("");
  const [fieldType, setFieldType] = useState("text");
  const [segField, setSegField] = useState("lifecycle_stage"); const [segOp, setSegOp] = useState("eq");
  const [segValue, setSegValue] = useState("customer"); const [preview, setPreview] = useState<number | null>(null);
  const invalidate = () => { qc.invalidateQueries(); };
  const tags = useQuery({ queryKey: ["tags", businessId], queryFn: () => api.get<Tag[]>(`/api/v1/businesses/${businessId}/tags`), enabled: tab === "tags" });
  const lists = useQuery({ queryKey: ["lists", businessId], queryFn: () => api.get<CList[]>(`/api/v1/businesses/${businessId}/lists`), enabled: tab === "lists" });
  const fields = useQuery({ queryKey: ["custom-fields", businessId], queryFn: () => api.get<CustomField[]>(`/api/v1/businesses/${businessId}/custom-fields`), enabled: tab === "fields" });
  const segments = useQuery({ queryKey: ["segments", businessId], queryFn: () => api.get<Segment[]>(`/api/v1/businesses/${businessId}/segments`), enabled: tab === "segments" });
  const forms = useQuery({ queryKey: ["forms", businessId], queryFn: () => api.get<LeadForm[]>(`/api/v1/businesses/${businessId}/forms`), enabled: tab === "forms" });
  const [companyPage, setCompanyPage] = useState(1);
  const [companyPageSize, setCompanyPageSize] = useState<PageSize>(25);
  const companies = useQuery({ queryKey: ["companies", businessId, companyPage, companyPageSize],
    queryFn: () => api.get<Paginated<Company>>(
      `/api/v1/businesses/${businessId}/companies?page=${companyPage}&page_size=${companyPageSize}`),
    enabled: tab === "companies" });
  const create = useMutation({
    mutationFn: async () => {
      if (tab === "tags") return api.post(`/api/v1/businesses/${businessId}/tags`, { name });
      if (tab === "lists") return api.post(`/api/v1/businesses/${businessId}/lists`, { name });
      if (tab === "companies") return api.post(`/api/v1/businesses/${businessId}/companies`, { name, domain: extra || undefined });
      if (tab === "fields") return api.post(`/api/v1/businesses/${businessId}/custom-fields`,
        { key: name.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, ""), label: name, field_type: fieldType,
          options: extra ? extra.split(",").map(s => s.trim()).filter(Boolean) : [] });
      if (tab === "forms") return api.post(`/api/v1/businesses/${businessId}/forms`, { name, double_opt_in: extra === "double" });
      if (tab === "segments") return api.post(`/api/v1/businesses/${businessId}/segments`,
        { name, rules: { match: "all", conditions: [{ field: segField, op: segOp, value: segField === "lead_score" ? Number(segValue) : segValue }] } });
    },
    onSuccess: () => { setName(""); setExtra(""); invalidate(); },
  });
  const del = useMutation({ mutationFn: (path: string) => api.del(path), onSuccess: invalidate });
  const previewSeg = useMutation({
    mutationFn: () => api.post<{ count: number }>(`/api/v1/businesses/${businessId}/segments/preview`,
      { name: "preview", rules: { match: "all", conditions: [{ field: segField, op: segOp, value: segField === "lead_score" ? Number(segValue) : segValue }] } }),
    onSuccess: r => setPreview(r.count),
  });
  const rows: { id: string; title: string; sub: string; delPath: string; link?: string }[] =
    tab === "tags" ? (tags.data || []).map(t => ({ id: t.id, title: t.name, sub: `${t.contact_count} contacts`, delPath: `/api/v1/businesses/${businessId}/tags/${t.id}` }))
    : tab === "lists" ? (lists.data || []).map(l => ({ id: l.id, title: l.name, sub: `${l.contact_count} contacts`, delPath: `/api/v1/businesses/${businessId}/lists/${l.id}` }))
    : tab === "fields" ? (fields.data || []).map(f => ({ id: f.id, title: f.label, sub: `${f.key} · ${f.field_type}${f.options.length ? " · " + f.options.join(", ") : ""}`, delPath: `/api/v1/businesses/${businessId}/custom-fields/${f.id}` }))
    : tab === "segments" ? (segments.data || []).map(s => ({ id: s.id, title: s.name, sub: `${s.contact_count} contacts · ${JSON.stringify(s.rules.conditions)}`, delPath: `/api/v1/businesses/${businessId}/segments/${s.id}` }))
    : tab === "forms" ? (forms.data || []).map(f => ({ id: f.id, title: f.name, sub: `POST ${f.public_path}${f.double_opt_in ? " · double opt-in" : ""}`, delPath: `/api/v1/businesses/${businessId}/forms/${f.id}` }))
    : (companies.data?.items || []).map(c => ({ id: c.id, title: c.name, sub: `${c.domain || ""} ${c.city || ""} · ${c.contact_count} contacts`,
        delPath: `/api/v1/businesses/${businessId}/companies/${c.id}`, link: `/companies/${businessId}/${c.id}` }));
  const loading = [tags, lists, fields, segments, forms, companies].some(q => q.isLoading);
  return <div>
    <ErrorBox error={create.error || del.error} />
    <div className="card p-4 mb-4 flex flex-wrap gap-3 items-end">
      <div className="flex-1 min-w-[200px]"><Field label={tab === "fields" ? "Field label" : "Name"}>
        <input className="input" value={name} onChange={e => setName(e.target.value)} /></Field></div>
      {tab === "companies" && <div className="flex-1 min-w-[180px]"><Field label="Domain (optional)">
        <input className="input" value={extra} onChange={e => setExtra(e.target.value)} placeholder="example.com" /></Field></div>}
      {tab === "fields" && <>
        <Field label="Type"><select className="input" value={fieldType} onChange={e => setFieldType(e.target.value)}>
          {["text", "number", "date", "dropdown", "multi_select", "checkbox", "url", "currency"].map(t => <option key={t}>{t}</option>)}</select></Field>
        <div className="flex-1 min-w-[180px]"><Field label="Options (dropdown, comma separated)">
          <input className="input" value={extra} onChange={e => setExtra(e.target.value)} /></Field></div></>}
      {tab === "forms" && <Field label="Opt-in"><select className="input" value={extra} onChange={e => setExtra(e.target.value)}>
        <option value="">Single opt-in</option><option value="double">Double opt-in</option></select></Field>}
      {tab === "segments" && <>
        <Field label="Field"><select className="input" value={segField} onChange={e => setSegField(e.target.value)}>
          {["lifecycle_stage", "email_status", "lead_score", "source", "country", "city", "language"].map(f => <option key={f}>{f}</option>)}</select></Field>
        <Field label="Operator"><select className="input" value={segOp} onChange={e => setSegOp(e.target.value)}>
          {["eq", "neq", "contains", "gte", "lte"].map(o => <option key={o}>{o}</option>)}</select></Field>
        <Field label="Value"><input className="input" value={segValue} onChange={e => setSegValue(e.target.value)} /></Field>
        <button className="btn-ghost" onClick={() => previewSeg.mutate()}>Preview{preview != null ? `: ${preview}` : ""}</button></>}
      <button className="btn-primary flex items-center gap-1" disabled={!name || create.isPending} onClick={() => create.mutate()}>
        <Plus size={16} /> Create</button>
    </div>
    {loading ? <TableSkeleton label="Loading" />
    : !rows.length ? <div className="card p-8 text-center text-sm text-[#777]">Nothing here yet. Create the first one above.</div>
    : <div className="card divide-y divide-[#E5E7EB]">{rows.map(r =>
        <div key={r.id} className="flex items-center gap-3 px-4 py-3">
          <div className="flex-1 min-w-0">
            {r.link ? <Link className="font-semibold hover:text-[#007A38]" to={r.link}>{r.title}</Link>
                    : <div className="font-semibold">{r.title}</div>}
            <div className="text-xs text-[#777] truncate">{r.sub}</div>
          </div>
          <button aria-label={`Delete ${r.title}`} className="p-2 hover:bg-[#FEF2F2] rounded-full text-[#B91C1C]"
            onClick={() => { if (confirm(`Delete ${r.title}?`)) del.mutate(r.delPath); }}><Trash2 size={16} /></button>
        </div>)}</div>}
    {tab === "companies" && companies.data && <Pagination
      page={companyPage} pageSize={companyPageSize} total={companies.data.total}
      label="companies" fetching={companies.isFetching}
      onPage={setCompanyPage}
      onPageSize={size => { setCompanyPageSize(size); setCompanyPage(1); }} />}
  </div>;
}

export default function Contacts() {
  const { me, businessId } = useAuth();
  const qc = useQueryClient(); const nav = useNavigate();
  const [tab, setTab] = useState("contacts");
  const [search, setSearch] = useState(""); const [lifecycle, setLifecycle] = useState("");
  const [tagId, setTagId] = useState(""); const [listId, setListId] = useState(""); const [segmentId, setSegmentId] = useState("");
  const [selected, setSelected] = useState<BulkSelection[]>([]);
  const [selectAllMatching, setSelectAllMatching] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(25);
  const [showCreate, setShowCreate] = useState(false); const [showImport, setShowImport] = useState(false);
  const [createBiz, setCreateBiz] = useState("");
  const isAll = businessId === "all";
  const effectiveBiz = isAll ? (createBiz || me?.memberships[0]?.business_id || "") : businessId;
  const params = new URLSearchParams();
  if (search) params.set("search", search);
  if (lifecycle) params.set("lifecycle", lifecycle);
  if (!isAll && tagId) params.set("tag_id", tagId);
  if (!isAll && listId) params.set("list_id", listId);
  if (!isAll && segmentId) params.set("segment_id", segmentId);
  // Filter payload captured for select-all-matching bulk/export: the
  // server resolves exactly this filter, not just the visible page.
  const selectionFilter = {
    search: search || undefined, lifecycle: lifecycle || undefined,
    tag_id: tagId || undefined, list_id: listId || undefined,
    segment_id: segmentId || undefined,
  };
  const pageParams = new URLSearchParams(params);
  pageParams.set("page", String(page)); pageParams.set("page_size", String(pageSize));
  const contacts = useQuery({
    queryKey: ["contacts", businessId, search, lifecycle, tagId, listId, segmentId, page, pageSize],
    queryFn: () => api.get<Paginated<Contact>>((isAll ? "/api/v1/contacts" : `/api/v1/businesses/${businessId}/contacts`) + `?${pageParams}`),
    enabled: tab === "contacts",
  });
  const contactRows = contacts.data?.items ?? [];
  const contactTotal = contacts.data?.total ?? 0;
  const selectionCount = selectAllMatching ? contactTotal : selected.length;
  const anchorRef = useRef<number | null>(null);
  const headerCheckRef = useRef<HTMLInputElement>(null);
  const clearSelection = () => { setSelected([]); setSelectAllMatching(false); anchorRef.current = null; };
  const pageSelectedCount = contactRows.filter(c => selected.some(x => x.id === c.id)).length;
  useEffect(() => {
    if (headerCheckRef.current)
      headerCheckRef.current.indeterminate = !selectAllMatching &&
        pageSelectedCount > 0 && pageSelectedCount < contactRows.length;
  }, [pageSelectedCount, contactRows.length, selectAllMatching]);
  // Selection is preserved across bulk actions so actions can be chained;
  // after a delete, the deleted contacts drop out of the selection.
  const onBulkResult = (report: BulkReport, action: string) => {
    if (action !== "delete") return;
    if (selectAllMatching) {
      if (report.succeeded >= report.requested) clearSelection();
    } else {
      const gone = new Set(report.succeeded_ids);
      setSelected(prev => prev.filter(x => !gone.has(x.id)));
    }
  };
  useEffect(() => { setPage(1); clearSelection(); },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [businessId, search, lifecycle, tagId, listId, segmentId]);
  const tags = useQuery({ queryKey: ["tags", businessId], queryFn: () => api.get<Tag[]>(`/api/v1/businesses/${businessId}/tags`), enabled: !isAll });
  const lists = useQuery({ queryKey: ["lists", businessId], queryFn: () => api.get<CList[]>(`/api/v1/businesses/${businessId}/lists`), enabled: !isAll });
  const segments = useQuery({ queryKey: ["segments", businessId], queryFn: () => api.get<Segment[]>(`/api/v1/businesses/${businessId}/segments`), enabled: !isAll });
  const tabs = [["contacts", "Contacts"], ["companies", "Companies"], ["tags", "Tags"], ["lists", "Lists"],
                ["fields", "Custom fields"], ["segments", "Segments"], ["forms", "Lead forms"]];
  const asSelection = (c: Contact): BulkSelection =>
    ({ id: c.id, business_id: c.business_id, business_name: c.business_name });
  // Click toggles one contact; shift-click applies the same toggle to the
  // whole range from the last clicked row. In select-all-matching mode a
  // click first materializes the visible page as an explicit selection.
  const toggleSel = (c: Contact, index: number, shift: boolean) => {
    if (selectAllMatching) {
      setSelectAllMatching(false);
      setSelected(contactRows.filter(r => r.id !== c.id).map(asSelection));
      anchorRef.current = index;
      return;
    }
    const turningOn = !selected.some(x => x.id === c.id);
    const range = shift && anchorRef.current != null
      ? contactRows.slice(Math.min(anchorRef.current, index),
                          Math.max(anchorRef.current, index) + 1)
      : [c];
    setSelected(prev => {
      const ids = new Set(range.map(r => r.id));
      return turningOn
        ? [...prev.filter(x => !ids.has(x.id)), ...range.map(asSelection)]
        : prev.filter(x => !ids.has(x.id));
    });
    anchorRef.current = index;
  };
  return <div>
    <div className="flex flex-wrap items-center gap-3 mb-4">
      <div className="flex-1"><h1 className="text-[26px] font-semibold leading-8">Contacts</h1>
        <p className="text-sm text-[#555]">{isAll ? "All businesses you can access" : me?.memberships.find(m => m.business_id === businessId)?.business_name}</p></div>
      {isAll && <button className="btn-ghost flex items-center gap-1 text-sm"
        onClick={() => api.download("/api/v1/contacts-export-selected", "contacts-filtered.csv",
          { select_all_matching: true, filter: selectionFilter, action: "export" })}>
        <Download size={16} /> Export filtered</button>}
      {!isAll && <>
        <button className="btn-ghost flex items-center gap-1 text-sm" onClick={() => setShowImport(true)}><Upload size={16} /> Import CSV</button>
        <button className="btn-ghost flex items-center gap-1 text-sm"
          onClick={() => api.download(`/api/v1/businesses/${businessId}/contacts-export?${params}`, "contacts.csv")}><Download size={16} /> Export</button>
      </>}
      <button className="btn-primary flex items-center gap-1 text-sm" onClick={() => setShowCreate(true)}><Plus size={16} /> New contact</button>
    </div>
    <div className="flex gap-1 mb-4 overflow-x-auto">
      {tabs.map(([id, label]) => <button key={id} onClick={() => setTab(id)}
        className={`px-4 py-2 rounded-full text-sm font-semibold whitespace-nowrap ${tab === id ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}
    </div>
    {tab === "companies" && isAll ? <AllCompanies />
    : tab !== "contacts" ? (isAll
      ? <div className="card p-8 text-center text-sm text-[#555]">Select a single business in the switcher to manage {tab}. Contacts and companies can be viewed across all businesses.</div>
      : <Management businessId={businessId} tab={tab} />)
    : <>
      <ErrorBox error={contacts.error} />
      <div className="card p-3 mb-4 flex flex-wrap gap-2 items-center">
        <div className="flex items-center gap-2 flex-1 min-w-[200px] border border-[#E5E7EB] rounded-full px-3 py-2 bg-white">
          <Search size={16} className="text-[#777]" />
          <input className="flex-1 outline-none text-sm" placeholder="Search name, email, phone…" value={search} onChange={e => setSearch(e.target.value)} />
        </div>
        <select className="input !w-auto" value={lifecycle} onChange={e => setLifecycle(e.target.value)} aria-label="Lifecycle">
          <option value="">All stages</option>{LIFECYCLES.map(l => <option key={l} value={l}>{l}</option>)}</select>
        {!isAll && <>
          <select className="input !w-auto" value={tagId} onChange={e => setTagId(e.target.value)} aria-label="Tag">
            <option value="">All tags</option>{tags.data?.map(t => <option key={t.id} value={t.id}>{t.name}</option>)}</select>
          <select className="input !w-auto" value={listId} onChange={e => setListId(e.target.value)} aria-label="List">
            <option value="">All lists</option>{lists.data?.map(l => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
          <select className="input !w-auto" value={segmentId} onChange={e => setSegmentId(e.target.value)} aria-label="Segment">
            <option value="">All segments</option>{segments.data?.map(s => <option key={s.id} value={s.id}>{s.name} ({s.contact_count})</option>)}</select>
        </>}
      </div>
      {selectionCount > 0 && <ContactBulkBar
        isAll={isAll} businessId={businessId}
        memberships={me?.memberships || []}
        selected={selected} selectAllMatching={selectAllMatching}
        selectionCount={selectionCount} contactTotal={contactTotal}
        pageSelectedCount={pageSelectedCount}
        filter={selectionFilter}
        onClear={clearSelection}
        onSelectAllMatching={() => setSelectAllMatching(true)}
        onResult={onBulkResult} />}
      {contacts.isLoading ? <TableSkeleton label="Loading contacts" />
      : !contactRows.length ? <div className="card p-10 text-center">
          <div className="font-semibold mb-1">No contacts found</div>
          <p className="text-sm text-[#555] mb-4">{search || lifecycle ? "Try clearing filters." : "Create your first contact or import a CSV."}</p>
          <button className="btn-primary text-sm" onClick={() => setShowCreate(true)}>New contact</button></div>
      : <div className="card overflow-x-auto"><table className="w-full text-[13px] min-w-[760px]">
          <thead><tr className="text-left text-xs text-[#555] border-b border-[#E5E7EB]">
            <th className="p-3 w-8"><input type="checkbox" aria-label="Select page"
              ref={headerCheckRef}
              checked={contactRows.length > 0 &&
                (selectAllMatching || contactRows.every(c => selected.some(x => x.id === c.id)))}
              onChange={e => { setSelectAllMatching(false); anchorRef.current = null;
                setSelected(e.target.checked
                  ? [...selected.filter(x => !contactRows.some(c => c.id === x.id)),
                     ...contactRows.map(asSelection)]
                  : selected.filter(x => !contactRows.some(c => c.id === x.id))); }} /></th>
            <th className="p-3">Contact</th><th className="p-3">Company</th>
            {isAll && <th className="p-3">Business</th>}
            <th className="p-3">Stage</th><th className="p-3">Tags</th><th className="p-3 text-right">Score</th><th className="p-3">Email status</th>
          </tr></thead>
          <tbody>{contactRows.map((c, i) => <tr key={c.id} className="border-b border-[#F0F2F1] hover:bg-[#F7FAF8]">
            <td className="p-3"><input type="checkbox" aria-label={`Select ${c.name}`}
              checked={selectAllMatching || selected.some(x => x.id === c.id)}
              onClick={e => toggleSel(c, i, e.shiftKey)}
              onChange={() => {}} /></td>
            <td className="p-3"><button className="font-semibold hover:text-[#007A38] text-left" onClick={() => nav(`/contacts/${c.business_id}/${c.id}`)}>{c.name}</button>
              <div className="text-xs text-[#777]">{c.email || c.phone || ""}{c.city ? ` · ${c.city}` : ""}</div></td>
            <td className="p-3">{c.company_name || "—"}{c.company_role ? <div className="text-xs text-[#777]">{c.company_role}</div> : null}</td>
            {isAll && <td className="p-3">{c.business_name}</td>}
            <td className="p-3"><span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${badge(c.lifecycle_stage)}`}>{c.lifecycle_stage}</span></td>
            <td className="p-3"><div className="flex flex-wrap gap-1">{c.tags.map(t =>
              <span key={t.id} className="px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#E3FAF5] text-[#007A38]">{t.name}</span>)}</div></td>
            <td className="p-3 text-right tabular-nums">{c.lead_score}</td>
            <td className="p-3">{c.email_status}</td>
          </tr>)}</tbody></table>
        <div className="px-3"><Pagination page={page} pageSize={pageSize}
          total={contactTotal} label="contacts" fetching={contacts.isFetching}
          onPage={setPage}
          onPageSize={size => { setPageSize(size); setPage(1); }} /></div>
      </div>}
    </>}
    {showCreate && <Modal title="New contact" onClose={() => setShowCreate(false)}>
      {isAll && <div className="mb-4"><Field label="Business">
        <select className="input" value={effectiveBiz} onChange={e => setCreateBiz(e.target.value)}>
          {me?.memberships.map(m => <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}</select></Field></div>}
      {effectiveBiz && <ContactForm key={effectiveBiz} businessId={effectiveBiz} onDone={() => setShowCreate(false)} />}
    </Modal>}
    {showImport && !isAll && <Modal title="Import contacts from CSV" onClose={() => setShowImport(false)}>
      <ImportModal businessId={businessId} onDone={() => setShowImport(false)} /></Modal>}
  </div>;
}


function EmailStatusCard({ businessId, contactId }: { businessId: string; contactId: string }) {
  const qc = useQueryClient(); const [err, setErr] = useState("");
  const status = useQuery({ queryKey: ["email-status", businessId, contactId],
    queryFn: () => api.get<{ email?: string; email_status: string; suppressed: boolean;
      suppression_reason?: string; can_manage: boolean }>(
      `/api/v1/businesses/${businessId}/contacts/${contactId}/email-status`) });
  const act = useMutation({
    mutationFn: (action: string) => api.post(
      `/api/v1/businesses/${businessId}/contacts/${contactId}/email-suppression`, { action }),
    onSuccess: () => { setErr(""); qc.invalidateQueries({ queryKey: ["email-status"] });
      qc.invalidateQueries({ queryKey: ["contact"] }); },
    onError: e => setErr(e instanceof Error ? e.message : "Failed") });
  if (!status.data) return null;
  const d = status.data;
  return <div className="card p-5 mt-4 flex flex-wrap gap-3 items-center text-sm">
    <div className="flex-1 min-w-[200px]">
      <div className="font-semibold">Email status: {d.email_status.replaceAll("_", " ")}</div>
      <div className="text-[#555]">{d.suppressed
        ? `On suppression list (${d.suppression_reason}) — will never be emailed by this business.`
        : "Not suppressed for this business."}</div>
      {err && <div className="text-[#B91C1C] mt-1">{err}</div>}
    </div>
    {d.can_manage && d.email && (d.suppressed
      ? <button className="btn-ghost text-sm" disabled={act.isPending}
          onClick={() => act.mutate("unsuppress")}>Remove suppression</button>
      : <button className="btn-ghost text-sm text-[#B91C1C]" disabled={act.isPending}
          onClick={() => { if (confirm("Suppress this contact from all email in this business?"))
            act.mutate("suppress"); }}>Suppress email</button>)}
  </div>;
}

export function ContactProfile() {
  const { businessId = "", id = "" } = useParams();
  const nav = useNavigate(); const qc = useQueryClient();
  const [tab, setTab] = useState("overview"); const [editing, setEditing] = useState(false);
  const [note, setNote] = useState("");
  const contact = useQuery({ queryKey: ["contact", businessId, id], queryFn: () => api.get<Contact>(`/api/v1/businesses/${businessId}/contacts/${id}`) });
  const timeline = useQuery({ queryKey: ["timeline", businessId, id], enabled: tab === "timeline",
    queryFn: () => api.get<{ id: string; event_type: string; title: string; created_at: string }[]>(`/api/v1/businesses/${businessId}/contacts/${id}/timeline`) });
  const notes = useQuery({ queryKey: ["notes", businessId, id], enabled: tab === "notes",
    queryFn: () => api.get<{ id: string; body: string; pinned: boolean; created_at: string }[]>(`/api/v1/businesses/${businessId}/contacts/${id}/notes`) });
  const addNote = useMutation({ mutationFn: () => api.post(`/api/v1/businesses/${businessId}/contacts/${id}/notes`, { body: note }),
    onSuccess: () => { setNote(""); qc.invalidateQueries({ queryKey: ["notes"] }); } });
  const del = useMutation({ mutationFn: () => api.del(`/api/v1/businesses/${businessId}/contacts/${id}`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["contacts"] }); nav("/contacts"); } });
  if (contact.isLoading) return <PageSkeleton variant="detail" label="Loading contact" />;
  if (contact.error || !contact.data) return <ErrorBox error={contact.error || new Error("Contact not found")} />;
  const c = contact.data;
  const tabs = [["overview", "Overview"], ["finance", "Finance"], ["deals", "Deals"], ["projects", "Projects"], ["timeline", "Timeline"], ["notes", "Notes"]];
  return <div>
    <button className="text-sm font-semibold text-[#007A38] mb-3" onClick={() => nav("/contacts")}>← Contacts</button>
    <div className="card p-5 mb-4 flex flex-wrap gap-4 items-center">
      <div className="w-16 h-16 rounded-full bg-[#2E2E2E] text-white grid place-items-center text-xl font-bold">
        {(c.first_name[0] || "") + (c.last_name[0] || "") || "?"}</div>
      <div className="flex-1 min-w-[220px]">
        <h1 className="text-2xl font-semibold">{c.name}</h1>
        <div className="text-sm text-[#555]">{c.company_name || ""}{c.city ? ` · ${c.city}` : ""}{c.country ? `, ${c.country}` : ""}</div>
        <div className="text-sm text-[#555]">{c.email || ""}{c.phone ? ` · ${c.phone}` : ""}</div>
        <div className="flex flex-wrap gap-1 mt-2">
          <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${badge(c.lifecycle_stage)}`}>{c.lifecycle_stage}</span>
          {c.tags.map(t => <span key={t.id} className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">{t.name}</span>)}
        </div>
      </div>
      <div className="flex gap-2">
        <button className="btn-primary text-sm" onClick={() => nav(`/inbox?compose_cb=${c.id}`)}>Send email</button>
        <button className="btn-ghost text-sm" onClick={() => setEditing(true)}>Edit</button>
        <button className="btn-ghost text-sm text-[#B91C1C]" onClick={() => { if (confirm("Delete this contact?")) del.mutate(); }}>Delete</button>
      </div>
    </div>
    <div className="flex gap-1 mb-4 overflow-x-auto">{tabs.map(([id2, label]) =>
      <button key={id2} onClick={() => setTab(id2)}
        className={`px-4 py-2 rounded-full text-sm font-semibold ${tab === id2 ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}</div>
    {tab === "overview" &&
    <CollapsibleSection id="contact-details" title="Contact details" className="card p-4">
      <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm">
      {[["Business", c.business_name], ["Email", c.email], ["Phone", c.phone], ["WhatsApp", c.whatsapp],
        ["Job title", c.job_title], ["Company", c.company_name], ["Company role", c.company_role],
        ["City", c.city], ["Country", c.country], ["Lead score", c.lead_score], ["Email status", c.email_status],
        ["Consent", c.consent_status], ["Source", c.source],
        ...Object.entries(c.custom_fields).map(([k, v]) => [k, v == null ? null : String(v)] as [string, string | null]),
      ].map(([k, v]) => <div key={String(k)}><div className="text-xs text-[#777] font-semibold uppercase tracking-wide">{k}</div>
        <div className="font-medium mt-0.5">{v ?? "—"}</div></div>)}
      </div>
    </CollapsibleSection>}
    {tab === "overview" && <EmailStatusCard businessId={businessId} contactId={c.id} />}
    {tab === "overview" && <ContactAiSummary businessId={businessId} contactId={c.id} />}
    {tab === "overview" && <EnrollAutomation businessId={businessId} contactId={c.id} />}
    {tab === "deals" && <ContactDeals businessId={businessId} contactId={c.id} />}
    {tab === "finance" && <ContactFinance businessId={businessId} contactId={c.id} />}
    {tab === "projects" && <ContactProjects businessId={businessId} contactId={c.id} />}
    {tab === "timeline" && <div className="card divide-y divide-[#F0F2F1]">
      {timeline.isLoading ? <div className="p-6 space-y-3" role="status" aria-busy="true" aria-label="Loading timeline"><SkeletonBlock className="h-4 w-2/3" /><SkeletonBlock className="h-4 w-1/2" /><SkeletonBlock className="h-4 w-3/5" /></div>
       : !timeline.data?.length ? <div className="p-6 text-sm text-[#777]">No activity yet.</div>
       : timeline.data.map(e => <div key={e.id} className="px-4 py-3 flex gap-3 text-sm">
           <span className="w-2 h-2 rounded-full bg-[#00B14F] mt-1.5 shrink-0" />
           <div className="flex-1">{e.title}<div className="text-xs text-[#777]">{e.event_type} · {new Date(e.created_at).toLocaleString()}</div></div>
         </div>)}
    </div>}
    {tab === "notes" && <div>
      <div className="card p-4 mb-4">
        <textarea className="input !h-24 py-2" placeholder="Add a note…" value={note} onChange={e => setNote(e.target.value)} />
        <div className="flex justify-end mt-2"><button className="btn-primary text-sm" disabled={!note.trim() || addNote.isPending}
          onClick={() => addNote.mutate()}>Add note</button></div>
      </div>
      <div className="space-y-3">{notes.data?.map(n =>
        <div key={n.id} className="card p-4 text-sm">{n.body}
          <div className="text-xs text-[#777] mt-2">{new Date(n.created_at).toLocaleString()}</div></div>)}
        {notes.data && !notes.data.length && <div className="card p-6 text-center text-sm text-[#777]">No notes yet.</div>}
      </div></div>}
    {editing && <Modal title="Edit contact" onClose={() => setEditing(false)}>
      <ContactForm businessId={businessId} initial={c} onDone={() => setEditing(false)} /></Modal>}
  </div>;
}

export function CompanyProfile() {
  const { businessId = "", id = "" } = useParams();
  const nav = useNavigate();
  const company = useQuery({ queryKey: ["company", businessId, id],
    queryFn: () => api.get<Company & { contacts: Contact[] }>(`/api/v1/businesses/${businessId}/companies/${id}`) });
  if (company.isLoading) return <PageSkeleton variant="detail" label="Loading company" />;
  if (company.error || !company.data) return <ErrorBox error={company.error || new Error("Company not found")} />;
  const c = company.data;
  return <div>
    <button className="text-sm font-semibold text-[#007A38] mb-3" onClick={() => nav("/contacts")}>← Contacts</button>
    <div className="card p-5 mb-4">
      <h1 className="text-2xl font-semibold">{c.name}</h1>
      <div className="text-sm text-[#555]">{[c.domain, c.industry, c.city, c.country].filter(Boolean).join(" · ")}</div>
      <div className="text-sm text-[#555] mt-1">{c.contact_count} contacts · {c.business_name}</div>
    </div>
    <div className="card divide-y divide-[#F0F2F1]">
      {!c.contacts.length ? <div className="p-6 text-sm text-[#777]">No contacts linked to this company yet.</div>
       : c.contacts.map(ct => <div key={ct.id} className="px-4 py-3 flex items-center gap-3 text-sm">
           <div className="flex-1"><Link className="font-semibold hover:text-[#007A38]" to={`/contacts/${businessId}/${ct.id}`}>{ct.name}</Link>
             <div className="text-xs text-[#777]">{ct.email || ""}{ct.company_role ? ` · ${ct.company_role}` : ""}</div></div>
           <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${badge(ct.lifecycle_stage)}`}>{ct.lifecycle_stage}</span>
         </div>)}
    </div>
  </div>;
}

function AllCompanies() {
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState<PageSize>(25);
  const q = useQuery({ queryKey: ["companies", "all", page, pageSize],
    queryFn: () => api.get<Paginated<Company>>(`/api/v1/companies?page=${page}&page_size=${pageSize}`) });
  if (q.isLoading) return <TableSkeleton label="Loading companies" />;
  if (q.error) return <ErrorBox error={q.error} />;
  if (!q.data?.items.length) return <div className="card p-8 text-center text-sm text-[#777]">No companies yet. Select a business to create one.</div>;
  return <div>
    <div className="card divide-y divide-[#F0F2F1]">{q.data.items.map(c =>
      <div key={c.id} className="px-4 py-3 flex items-center gap-3 text-sm">
        <div className="flex-1"><Link className="font-semibold hover:text-[#007A38]" to={`/companies/${c.business_id}/${c.id}`}>{c.name}</Link>
          <div className="text-xs text-[#777]">{[c.domain, c.city, c.country].filter(Boolean).join(" · ")}</div></div>
        <span className="text-xs font-semibold bg-[#E3FAF5] text-[#007A38] px-2.5 py-1 rounded-full">{c.business_name}</span>
        <span className="text-[#555]">{c.contact_count} contacts</span>
      </div>)}</div>
    <Pagination page={page} pageSize={pageSize} total={q.data.total}
      label="companies" fetching={q.isFetching} onPage={setPage}
      onPageSize={size => { setPageSize(size); setPage(1); }} />
  </div>;
}

function EnrollAutomation({ businessId, contactId }: { businessId: string; contactId: string }) {
  const [automationId, setAutomationId] = useState("");
  const [msg, setMsg] = useState("");
  const list = useQuery({ queryKey: ["automations", "list", businessId],
    queryFn: () => api.get<{ id: string; name: string; status: string }[]>(
      `/api/v1/businesses/${businessId}/automations`) });
  const enroll = useMutation({
    mutationFn: (dry: boolean) => api.post<any>(
      `/api/v1/businesses/${businessId}/automations/${automationId}/${dry ? "test-run" : "enroll"}`,
      { contact_business_id: contactId, dry_run: dry }),
    onSuccess: (r) => setMsg(`Run ${r.status}`),
    onError: (e) => setMsg(e instanceof Error ? e.message : "Failed") });
  if (!list.data?.length) return null;
  return <div className="card p-5 mt-4">
    <p className="font-semibold text-sm">Automations</p>
    <div className="flex flex-wrap gap-2 mt-3">
      <select className="input !w-72" value={automationId}
        onChange={e => setAutomationId(e.target.value)} aria-label="Automation">
        <option value="">Choose automation…</option>
        {list.data.map(a => <option key={a.id} value={a.id}>{a.name} ({a.status})</option>)}
      </select>
      <button className="btn-ghost" disabled={!automationId || enroll.isPending}
        onClick={() => enroll.mutate(true)}>Dry-run</button>
      <button className="btn-primary" disabled={!automationId || enroll.isPending}
        onClick={() => enroll.mutate(false)}>Enroll contact</button>
    </div>
    {msg && <p className="text-sm mt-2">{msg}</p>}
  </div>;
}
