import { createPortal } from "react-dom";
import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, Lock, Monitor, Plus, Search, Smartphone, Trash2, Users, X } from "lucide-react";
import { api, type Paginated } from "../lib/api";
import { errText, errorStatus, useAvailableIdentities } from "../lib/email";
import { EmailBlockEditor, type EditorValue } from "./EmailBlockEditor";

/* Email templates / business footer / my signature / recipient preview.
   Backend contract (per business):
   - CRUD  /businesses/{id}/email/templates
   - GET/PUT /businesses/{id}/email/footer, .../email/my-signature
   - POST /businesses/{id}/email/preview -> rendered as the recipient sees it
   Preview HTML is backend-sanitized and only ever shown in a sandboxed iframe. */

export type TemplatePurpose = "reply" | "campaign" | "general";
export type TemplateVisibility = "private" | "shared";

export type EmailTemplate = {
  id: string; name: string; subject: string; body_html: string;
  body_text: string; category: string;
  design_json?: string | null; preheader?: string | null;
  purpose?: TemplatePurpose; visibility?: TemplateVisibility;
  created_by_user_id?: string | null; created_by_name?: string | null;
  is_mine?: boolean; can_edit?: boolean; source?: string;
};

export type FooterLink = { label: string; url: string };
type FooterLinkInput = string | { label?: string | null; url?: string | null;
  href?: string | null };
export type BusinessFooter = {
  enabled: boolean; body_html: string; body_text: string;
  design_json?: string | null;
  logo_url: string | null; address: string | null;
  links: FooterLinkInput[] | string | null; legal_text: string | null;
  can_edit: boolean;
};
export type MySignature = { enabled: boolean; body_html: string; body_text: string; design_json?: string | null };

export type EmailPreviewRequest = {
  subject: string; body_html: string; body_text: string;
  conversation_id?: string | null; contact_business_id?: string | null;
  identity_id?: string | null; sending_account_id?: string | null;
  purpose: TemplatePurpose; include_signature: boolean; include_footer: boolean;
};
export type EmailPreview = {
  from_name: string | null; from_email: string | null; subject: string;
  html: string; text: string; variables: Record<string, unknown>;
};

export const TEMPLATE_VARIABLES = [
  "first_name", "last_name", "full_name", "email", "company",
  "business_name", "sender_name", "sender_email",
  "city", "country", "job_title",
] as const;

export const templatesKey = (businessId: string) =>
  ["email", "templates", businessId] as const;

export function useEmailTemplates(businessId: string, enabled = true) {
  return useQuery({
    queryKey: templatesKey(businessId),
    queryFn: () => api.get<EmailTemplate[]>(
      `/api/v1/businesses/${businessId}/email/templates`),
    enabled: enabled && Boolean(businessId), retry: false,
  });
}

export const plainToHtml = (text: string) =>
  text.split(/\n{2,}/).map(p => p.trim()).filter(Boolean)
    .map(p => `<p>${p.replace(/&/g, "&amp;").replace(/</g, "&lt;")
      .replace(/>/g, "&gt;").replace(/\n/g, "<br>")}</p>`).join("");

/** Insert at the field's cursor (selection replaced), restoring focus/caret. */
export function insertIntoField(
  el: HTMLTextAreaElement | HTMLInputElement | null,
  current: string, insert: string, set: (v: string) => void,
) {
  const start = el?.selectionStart ?? current.length;
  const end = el?.selectionEnd ?? current.length;
  set(current.slice(0, start) + insert + current.slice(end));
  requestAnimationFrame(() => {
    if (!el) return;
    el.focus();
    const caret = start + insert.length;
    el.setSelectionRange(caret, caret);
  });
}

export function VariableChips({ onInsert }: { onInsert: (token: string) => void }) {
  return <div className="flex flex-wrap items-center gap-1" aria-label="Insert variable">
    {TEMPLATE_VARIABLES.map(v => <button key={v} type="button"
      className="px-2 py-1 rounded-full bg-[#E3FAF5] text-[#007A38] text-xs font-semibold hover:bg-[#CFF5E6]"
      onClick={() => onInsert(`{{${v}}}`)}>{`{{${v}}}`}</button>)}
    <span className="text-xs text-[#777]">Click a field, then a variable to insert it there.
      Fallback: {"{{first_name|there}}"}</span>
  </div>;
}

const pill = "px-2.5 py-1 rounded-full text-xs font-semibold inline-flex items-center gap-1";
export function TemplateBadges({ t }: { t: EmailTemplate }) {
  const visibility = t.visibility ?? "shared";
  return <span className="inline-flex flex-wrap gap-1.5">
    {visibility === "private"
      ? <span className={`${pill} bg-[#F0F0F0] text-[#555]`}><Lock size={12} />Private</span>
      : <span className={`${pill} bg-[#DBEAFE] text-[#1D4ED8]`}><Users size={12} />Shared</span>}
    {t.is_mine && <span className={`${pill} bg-[#E3FAF5] text-[#007A38]`}>Mine</span>}
    <span className={`${pill} bg-[#F7F7F7] text-[#555] capitalize`}>
      {(t.purpose ?? "general")}</span>
    {t.category && <span className={`${pill} bg-[#F7F7F7] text-[#555]`}>{t.category}</span>}
  </span>;
}

const Field = ({ label, children }: { label: string; children: React.ReactNode }) =>
  <label className="block text-sm"><span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div></label>;

function Modal({ title, onClose, children }: { title: string; onClose: () => void;
  children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-5xl max-h-[92dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button type="button" onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}

function VisibilityToggle({ value, onChange }: {
  value: TemplateVisibility; onChange: (v: TemplateVisibility) => void }) {
  return <div>
    <div className="flex gap-1" role="group" aria-label="Template visibility">
      {([["private", "Private — only me"], ["shared", "Shared — whole business"]] as const)
        .map(([id, label]) =>
          <button key={id} type="button" aria-pressed={value === id}
            onClick={() => onChange(id)}
            className={`px-3 py-1.5 rounded-full text-[13px] font-semibold ${value === id
              ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{label}</button>)}
    </div>
    <p className="text-xs text-[#777] mt-1">{value === "private"
      ? "Only you can see and use this template in this business."
      : "Everyone with access to this business can see and use it. Only you (or an admin) can edit it."}</p>
  </div>;
}

/* ---------------- Recipient preview (debounced, backend-rendered) ---------------- */

export function EmailPreviewPanel({ businessId, subject, bodyHtml, bodyText,
  conversationId, contactBusinessId, identityId, sendingAccountId,
  purpose = "general", includeSignature = true, includeFooter = true,
  note }: {
  businessId: string; subject: string; bodyHtml: string; bodyText: string;
  conversationId?: string | null; contactBusinessId?: string | null;
  identityId?: string | null; sendingAccountId?: string | null;
  purpose?: TemplatePurpose; includeSignature?: boolean; includeFooter?: boolean;
  note?: string;
}) {
  const [width, setWidth] = useState<"desktop" | "mobile">("desktop");
  const [format, setFormat] = useState<"html" | "text">("html");
  const [withSignature, setWithSignature] = useState(includeSignature);
  const [withFooter, setWithFooter] = useState(includeFooter);
  const payload = useMemo<EmailPreviewRequest>(() => ({
    subject, body_html: bodyHtml, body_text: bodyText,
    conversation_id: conversationId ?? null,
    contact_business_id: contactBusinessId ?? null,
    identity_id: identityId ?? null,
    sending_account_id: sendingAccountId ?? null,
    purpose, include_signature: withSignature, include_footer: withFooter,
  }), [subject, bodyHtml, bodyText, conversationId, contactBusinessId,
    identityId, sendingAccountId, purpose, withSignature, withFooter]);
  const [debounced, setDebounced] = useState(payload);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(payload), 500);
    return () => clearTimeout(t);
  }, [payload]);
  const preview = useQuery({
    queryKey: ["email-preview", businessId, debounced],
    queryFn: () => api.post<EmailPreview>(
      `/api/v1/businesses/${businessId}/email/preview`, debounced),
    enabled: Boolean(businessId), retry: false,
  });
  const data = preview.data;
  const variables = data ? Object.entries(data.variables ?? {})
    .filter(([, v]) => typeof v === "string" || typeof v === "number") : [];
  return <section aria-label="Recipient preview"
    className="border border-[#E5E7EB] rounded-2xl overflow-hidden bg-white">
    <div className="flex flex-wrap items-center gap-2 px-4 py-2.5 bg-[#F7F7F7] border-b border-[#E5E7EB]">
      <Eye size={16} className="text-[#007A38]" />
      <span className="text-sm font-semibold flex-1">Recipient preview</span>
      <div className="flex gap-1" role="group" aria-label="Preview width">
        <button type="button" aria-pressed={width === "desktop"} onClick={() => setWidth("desktop")}
          className={`px-2.5 py-1 rounded-full text-xs font-semibold inline-flex items-center gap-1 ${width === "desktop" ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
          <Monitor size={13} />Desktop</button>
        <button type="button" aria-pressed={width === "mobile"} onClick={() => setWidth("mobile")}
          className={`px-2.5 py-1 rounded-full text-xs font-semibold inline-flex items-center gap-1 ${width === "mobile" ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>
          <Smartphone size={13} />Mobile</button>
      </div>
      <div className="flex gap-1" role="group" aria-label="Preview format">
        {(["html", "text"] as const).map(f =>
          <button key={f} type="button" aria-pressed={format === f} onClick={() => setFormat(f)}
            className={`px-2.5 py-1 rounded-full text-xs font-semibold uppercase ${format === f ? "bg-[#2E2E2E] text-white" : "bg-white border border-[#E5E7EB]"}`}>{f}</button>)}
      </div>
      <label className="text-xs text-[#555] flex items-center gap-1">
        <input type="checkbox" checked={withSignature}
          onChange={e => setWithSignature(e.target.checked)} />Signature</label>
      <label className="text-xs text-[#555] flex items-center gap-1">
        <input type="checkbox" checked={withFooter}
          onChange={e => setWithFooter(e.target.checked)} />Business footer</label>
    </div>
    {note && <p className="px-4 py-2 text-xs text-[#777] border-b border-[#F0F2F1]">{note}</p>}
    {preview.isLoading
      ? <div className="p-4 space-y-2" aria-label="Loading preview">
          <div className="h-4 w-1/2 rounded bg-[#F0F2F1] animate-pulse" />
          <div className="h-40 rounded-xl bg-[#F0F2F1] animate-pulse" /></div>
      : preview.isError
        ? <div className="p-4 text-sm text-[#B91C1C]">
            Preview unavailable. {errText(preview.error, "The preview request failed.")}
            <button type="button" className="btn-ghost text-sm ml-3"
              onClick={() => preview.refetch()}>Retry</button></div>
        : data && <div className="p-4 bg-[#F7F7F7]">
            <div className={`mx-auto bg-white border border-[#E5E7EB] rounded-xl overflow-hidden transition-all ${width === "mobile" ? "max-w-[375px]" : "max-w-full"}`}>
              <div className="px-4 py-3 border-b border-[#E5E7EB] text-sm">
                <div className="text-[#555]">From: <span className="font-semibold text-[#2E2E2E]">
                  {data.from_name ? `${data.from_name} <${data.from_email ?? ""}>`
                    : data.from_email || "— (no sending identity selected)"}</span></div>
                <div className="font-semibold mt-0.5 break-words">{data.subject || "(no subject)"}</div>
              </div>
              {format === "html"
                ? <iframe title="Email preview" sandbox="" srcDoc={data.html}
                    className={`w-full bg-white ${width === "mobile" ? "h-80" : "h-64"}`} />
                : <pre className="whitespace-pre-wrap break-words text-sm p-4 max-h-80 overflow-y-auto font-sans">{data.text || "(empty text version)"}</pre>}
            </div>
            {variables.length > 0 && <div className="flex flex-wrap gap-1.5 mt-3">
              {variables.map(([k, v]) =>
                <span key={k} className="px-2 py-0.5 rounded-full bg-white border border-[#E5E7EB] text-xs text-[#555]">
                  {k}: <span className="font-semibold text-[#2E2E2E]">{String(v) || "—"}</span></span>)}
            </div>}
            {preview.isFetching && <p className="text-xs text-[#777] mt-2">Updating preview…</p>}
          </div>}
  </section>;
}

/* ---------------- Templates manager (Email page) ---------------- */

type ContactOpt = { id: string; name: string; email?: string };

export function TemplatesManager({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const templates = useEmailTemplates(businessId);
  const available = useAvailableIdentities(businessId, "campaign");
  const contacts = useQuery({
    queryKey: ["contacts", businessId],
    queryFn: async () => (await api.get<Paginated<ContactOpt>>(`/api/v1/businesses/${businessId}/contacts?page_size=100`)).items,
    retry: false,
  });
  const [editing, setEditing] = useState<EmailTemplate | "new" | null>(null);
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [contactId, setContactId] = useState("");
  const [search, setSearch] = useState("");
  const [purposeFilter, setPurposeFilter] = useState<"all" | TemplatePurpose>("all");
  const [testTo, setTestTo] = useState("");
  const [msg, setMsg] = useState("");
  const [pendingId, setPendingId] = useState<string | null>(null);
  const del = useMutation({
    mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/email/templates/${id}`),
    onMutate: id => setPendingId(id),
    onSettled: () => setPendingId(null),
    onSuccess: () => { setMsg("Template deleted.");
      qc.invalidateQueries({ queryKey: templatesKey(businessId) }); },
    onError: e => setMsg(errText(e, "Delete failed")),
  });
  const testSend = useMutation({
    mutationFn: (t: EmailTemplate) => {
      const senders = (available.data?.items ?? []).filter(i => i.sending_account_id);
      const sender = senders.find(i => i.is_default) ?? senders[0];
      return api.post(`/api/v1/businesses/${businessId}/email/test-send`, {
        sending_account_id: sender?.sending_account_id,
        to_email: testTo, subject: t.subject,
        body_html: t.body_html, body_text: t.body_text });
    },
    onMutate: t => setPendingId(t.id),
    onSettled: () => setPendingId(null),
    onSuccess: () => setMsg(`Test sent to ${testTo}`),
    onError: e => setMsg(errText(e, "Test send failed")),
  });
  const rows = (templates.data ?? []).filter(t =>
    (purposeFilter === "all" || (t.purpose ?? "general") === purposeFilter) &&
    (!search || `${t.name} ${t.subject} ${t.category}`.toLowerCase()
      .includes(search.toLowerCase())));
  const canEdit = (t: EmailTemplate) => t.can_edit ?? t.is_mine ?? true;

  return <div>
    <div className="flex flex-wrap items-center gap-2 mb-3">
      <p className="text-sm text-[#555] flex-1 min-w-[220px]">
        Your own templates for this business — keep them private or share them
        with the team. Everyone with access to this business can create one.</p>
      <button className="btn-primary text-sm flex items-center gap-1"
        onClick={() => setEditing("new")}><Plus size={16} /> New template</button>
    </div>
    <div className="flex flex-wrap items-center gap-2 mb-3">
      <div className="relative">
        <Search size={16} className="absolute left-3 top-3 text-[#777]" />
        <input className="input !pl-9 !w-60" placeholder="Search templates…" value={search}
          onChange={e => setSearch(e.target.value)} aria-label="Search templates" />
      </div>
      <select className="input !w-auto" value={purposeFilter} aria-label="Filter by purpose"
        onChange={e => setPurposeFilter(e.target.value as "all" | TemplatePurpose)}>
        <option value="all">All purposes</option>
        <option value="reply">Reply</option>
        <option value="campaign">Campaign</option>
        <option value="general">General</option>
      </select>
      <select className="input !w-auto max-w-[260px]" value={contactId}
        aria-label="Preview as contact" onChange={e => setContactId(e.target.value)}>
        <option value="">Preview with sample data</option>
        {(contacts.data ?? []).filter(c => c.email).map(c =>
          <option key={c.id} value={c.id}>Preview as {c.name} ({c.email})</option>)}
      </select>
      <input className="input !w-56" placeholder="Test recipient email" value={testTo}
        onChange={e => setTestTo(e.target.value)} aria-label="Test recipient email" />
    </div>
    {msg && <div className="card p-3 mb-3 text-sm">{msg}</div>}
    {templates.isLoading
      ? <div className="space-y-3">{[1, 2, 3].map(i =>
          <div key={i} className="card p-4 h-[76px] animate-pulse bg-[#F0F2F1]" />)}</div>
      : templates.isError
        ? <div className="card p-8 text-center text-sm text-[#B91C1C]">
            Could not load templates. {errText(templates.error, "")}
            <button className="btn-ghost text-sm ml-3" onClick={() => templates.refetch()}>
              Retry</button></div>
        : rows.length === 0
          ? <div className="card p-10 text-center text-sm text-[#555]">
              {(templates.data?.length ?? 0) === 0
                ? "No templates yet for this business. Create your first one — private to you, or shared with the team."
                : "No templates match your search/filter."}</div>
          : <div className="space-y-3">{rows.map(t =>
            <div key={t.id} className="card p-4">
              <div className="flex flex-wrap gap-3 items-center">
                <div className="flex-1 min-w-[220px]">
                  <div className="font-semibold">{t.name}
                    {t.source === "sample_seed" &&
                      <span className="text-xs text-[#777] font-normal"> (sample)</span>}</div>
                  <div className="text-sm text-[#555] break-words">{t.subject || "—"}</div>
                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    <TemplateBadges t={t} />
                    {t.created_by_name && !t.is_mine &&
                      <span className="text-xs text-[#777]">by {t.created_by_name}</span>}
                  </div>
                </div>
                <button className="btn-ghost text-sm" aria-expanded={previewId === t.id}
                  onClick={() => setPreviewId(previewId === t.id ? null : t.id)}>
                  {previewId === t.id ? "Hide preview" : "Preview"}</button>
                <button className="btn-ghost text-sm"
                  disabled={!testTo || pendingId === t.id}
                  title={testTo ? undefined : "Enter a test recipient email above first"}
                  onClick={() => testSend.mutate(t)}>
                  {pendingId === t.id && testSend.isPending ? "Sending…" : "Send test"}</button>
                {canEdit(t) ? <>
                  <button className="btn-ghost text-sm" disabled={pendingId === t.id}
                    onClick={() => setEditing(t)}>Edit</button>
                  <button className="text-[#B91C1C] p-1 disabled:opacity-40" aria-label={`Delete ${t.name}`}
                    disabled={pendingId === t.id}
                    onClick={() => { if (confirm(`Delete template "${t.name}"?`)) del.mutate(t.id); }}>
                    <Trash2 size={17} /></button>
                </> : <span className="text-xs text-[#777]">Shared with you — view only</span>}
              </div>
              {previewId === t.id && <div className="mt-3">
                <EmailPreviewPanel businessId={businessId} subject={t.subject}
                  bodyHtml={t.body_html} bodyText={t.body_text}
                  contactBusinessId={contactId || null}
                  purpose={t.purpose ?? "general"} /></div>}
            </div>)}</div>}
    {editing && <TemplateForm businessId={businessId} contactBusinessId={contactId || null}
      initial={editing === "new" ? undefined : editing}
      onClose={() => setEditing(null)} />}
  </div>;
}

function TemplateForm({ businessId, initial, contactBusinessId, onClose }: {
  businessId: string; initial?: EmailTemplate;
  contactBusinessId: string | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState(initial?.name || "");
  const [subject, setSubject] = useState(initial?.subject || "");
  const [editorValue, setEditorValue] = useState<EditorValue | null>(null);
  const html = editorValue?.bodyHtml ?? initial?.body_html ?? "";
  const text = editorValue?.bodyText ?? initial?.body_text ?? "";
  const [category, setCategory] = useState(initial?.category || "General");
  const [purpose, setPurpose] = useState<TemplatePurpose>(initial?.purpose ?? "general");
  const [visibility, setVisibility] =
    useState<TemplateVisibility>(initial?.visibility ?? "private");
  const [err, setErr] = useState("");
  const save = useMutation({
    mutationFn: (closeAfter: boolean) => {
      const payload = { name: name.trim(), subject, body_html: html, body_text: text,
        design_json: editorValue?.designJson ?? initial?.design_json ?? null,
        // Cleared preheader must stay cleared (null), not fall back.
        preheader: editorValue ? editorValue.preheader || null
          : initial?.preheader ?? null,
        category: category.trim() || "General", purpose, visibility };
      const request = initial
        ? api.patch<EmailTemplate>(
            `/api/v1/businesses/${businessId}/email/templates/${initial.id}`, payload)
        : api.post<EmailTemplate>(
            `/api/v1/businesses/${businessId}/email/templates`, payload);
      return request.then(saved => ({ saved, closeAfter }));
    },
    onSuccess: ({ closeAfter }) => {
      qc.invalidateQueries({ queryKey: templatesKey(businessId) });
      setErr("");
      if (closeAfter) onClose();
    },
    onError: e => setErr(errorStatus(e) === 403
      ? `You don't have permission to ${initial ? "edit this template" : "create templates"} in this business. ${errText(e, "")}`
      : errText(e, "Save failed")),
  });
  const details = <div className="space-y-3">
    <Field label="Template name"><input className="input" value={name}
      onChange={e => setName(e.target.value)} placeholder="e.g. Friendly follow-up" /></Field>
    <Field label="Category"><input className="input" value={category}
      onChange={e => setCategory(e.target.value)} list="template-categories" />
      <datalist id="template-categories">
        {["General", "Replies", "Sales", "Onboarding", "Support", "Follow-up"]
          .map(c => <option key={c} value={c} />)}
      </datalist></Field>
    <Field label="Purpose"><select className="input" value={purpose}
      onChange={e => setPurpose(e.target.value as TemplatePurpose)}>
      <option value="reply">Reply (inbox)</option>
      <option value="campaign">Campaign</option>
      <option value="general">General</option>
    </select></Field>
    <Field label="Visibility">
      <VisibilityToggle value={visibility} onChange={setVisibility} /></Field>
    {err && <div className="text-sm text-[#B91C1C]" role="alert">{err}</div>}
  </div>;
  return createPortal(<div className="fixed inset-0 z-40 bg-white flex flex-col"
    role="dialog" aria-modal="true"
    aria-label={initial ? "Edit template" : "New template"}>
    <EmailBlockEditor businessId={businessId} layout="fill"
      initialDesignJson={initial?.design_json}
      initialHtml={initial?.body_html}
      subject={subject} onSubjectChange={setSubject}
      onChange={setEditorValue}
      entityType="template" entityId={initial?.id}
      draftKey={initial ? undefined : `template:${businessId}`}
      purpose={purpose === "reply" ? "reply" : "campaign"}
      inspectorExtra={details} inspectorExtraLabel="Template"
      previewExtra={<EmailPreviewPanel businessId={businessId} subject={subject}
        bodyHtml={html} bodyText={text} contactBusinessId={contactBusinessId}
        purpose={purpose}
        note={contactBusinessId
          ? "Rendered for the selected contact, with your signature and the business footer."
          : "Rendered with sample data, with your signature and the business footer."} />}
      header={{
        onBack: onClose, backLabel: "Templates",
        title: <input className="input !border-transparent hover:!border-[#E5E7EB] focus:!border-[#00B14F] font-semibold !text-[15px] max-w-md"
          value={name} onChange={e => setName(e.target.value)}
          placeholder="Template name" aria-label="Template name" />,
        meta: <select className="input !w-auto !h-9 text-sm" value={visibility}
          aria-label="Template visibility"
          onChange={e => setVisibility(e.target.value as TemplateVisibility)}>
          <option value="private">Private — only me</option>
          <option value="shared">Shared — whole business</option>
        </select>,
        onSave: () => save.mutate(false),
        onSaveAndClose: () => save.mutate(true),
        saving: save.isPending,
        saveDisabled: !name.trim(),
      }}
      onAutosave={initial ? async value => {
        await api.patch(`/api/v1/businesses/${businessId}/email/templates/${initial.id}`,
          { subject, design_json: value.designJson,
            preheader: value.preheader || null,
            body_html: value.bodyHtml, body_text: value.bodyText });
        qc.invalidateQueries({ queryKey: templatesKey(businessId) });
      } : undefined} />
    {err && <div className="px-4 py-2 text-sm text-[#B91C1C] bg-[#FEE2E2] shrink-0"
      role="alert">{err}</div>}
  </div>, document.body);
}

/* ---------------- Save draft as template (inbox reply composer) ---------------- */

export function SaveAsTemplateModal({ businessId, initialSubject, initialBodyText,
  purpose = "reply", onClose, onSaved }: {
  businessId: string; initialSubject: string; initialBodyText: string;
  purpose?: TemplatePurpose;
  onClose: () => void; onSaved: (message: string) => void;
}) {
  const qc = useQueryClient();
  const [name, setName] = useState(
    initialSubject.replace(/^re:\s*/i, "").slice(0, 60) || "Reply template");
  const [subject, setSubject] = useState(initialSubject);
  const [bodyText, setBodyText] = useState(initialBodyText);
  const [category, setCategory] = useState("Replies");
  const [visibility, setVisibility] = useState<TemplateVisibility>("private");
  const [err, setErr] = useState("");
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const save = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/email/templates`, {
      name: name.trim(), subject, body_text: bodyText,
      body_html: plainToHtml(bodyText), category: category.trim() || "Replies",
      purpose, visibility }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: templatesKey(businessId) });
      onSaved(`Saved as ${visibility} template "${name.trim()}".`);
      onClose();
    },
    onError: e => setErr(errorStatus(e) === 403
      ? `You don't have permission to create templates in this business. ${errText(e, "")}`
      : errText(e, "Save failed")),
  });
  return <Modal title={purpose === "reply" ? "Save reply as template" : "Save as template"} onClose={onClose}>
    <div className="space-y-3">
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Template name"><input className="input" value={name}
          onChange={e => setName(e.target.value)} /></Field>
        <Field label="Category"><input className="input" value={category}
          onChange={e => setCategory(e.target.value)} /></Field>
      </div>
      <Field label="Visibility">
        <VisibilityToggle value={visibility} onChange={setVisibility} /></Field>
      <Field label="Subject"><input className="input" value={subject}
        onChange={e => setSubject(e.target.value)} /></Field>
      <VariableChips onInsert={token =>
        insertIntoField(bodyRef.current, bodyText, token, setBodyText)} />
      <Field label="Body (plain text — HTML is generated from it)">
        <textarea ref={bodyRef} className="input !h-36 py-2" value={bodyText}
          onChange={e => setBodyText(e.target.value)} /></Field>
      <p className="text-xs text-[#777]">Tip: replace the recipient's name with
        {" {{first_name}} "}so the template personalizes for every contact.
        Your signature and the business footer are added when sending — don't
        include them here.</p>
      {err && <div className="text-sm text-[#B91C1C]" role="alert">{err}</div>}
      <div className="flex justify-end gap-2">
        <button type="button" className="btn-ghost text-sm" onClick={onClose}>Cancel</button>
        <button type="button" className="btn-primary text-sm"
          disabled={!name.trim() || !bodyText.trim() || save.isPending}
          onClick={() => save.mutate()}>
          {save.isPending ? "Saving…" : "Save template"}</button>
      </div>
    </div>
  </Modal>;
}

/* ---------------- Template picker (inbox reply / compose) ---------------- */

export type RenderedTemplate = { template: EmailTemplate; subject: string;
  text: string; html: string };

export function TemplatePicker({ businessId, conversationId, contactBusinessId,
  identityId, sendingAccountId, purpose = "reply", onInsert }: {
  businessId: string; conversationId?: string | null;
  contactBusinessId?: string | null; identityId?: string | null;
  sendingAccountId?: string | null; purpose?: TemplatePurpose;
  onInsert: (rendered: RenderedTemplate) => void;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [err, setErr] = useState("");
  const templates = useEmailTemplates(businessId, open);
  const insert = useMutation({
    mutationFn: async (t: EmailTemplate): Promise<RenderedTemplate> => {
      const rendered = await api.post<EmailPreview>(
        `/api/v1/businesses/${businessId}/email/preview`, {
          subject: t.subject, body_html: t.body_html, body_text: t.body_text,
          conversation_id: conversationId ?? null,
          contact_business_id: contactBusinessId ?? null,
          identity_id: identityId ?? null,
          sending_account_id: sendingAccountId ?? null,
          purpose, include_signature: false, include_footer: false,
        } satisfies EmailPreviewRequest);
      return { template: t, subject: rendered.subject,
        text: rendered.text, html: rendered.html };
    },
    onSuccess: rendered => { setErr(""); setOpen(false); onInsert(rendered); },
    onError: e => setErr(errText(e, "Could not render this template for the recipient.")),
  });
  const rows = (templates.data ?? []).filter(t => !search ||
    `${t.name} ${t.subject} ${t.category}`.toLowerCase().includes(search.toLowerCase()));
  return <div className="relative">
    <button type="button" className="btn-ghost text-sm !h-9" aria-expanded={open}
      onClick={() => setOpen(!open)}>Insert template…</button>
    {open && <div className="absolute z-20 mt-2 w-[min(420px,90vw)] bg-white border border-[#E5E7EB] rounded-2xl shadow-lg p-3"
      role="dialog" aria-label="Choose a template">
      <div className="relative mb-2">
        <Search size={15} className="absolute left-3 top-2.5 text-[#777]" />
        <input className="input !pl-9 !h-9" placeholder="Search templates…" value={search}
          onChange={e => setSearch(e.target.value)} aria-label="Search templates" />
      </div>
      {err && <p className="text-sm text-[#B91C1C] mb-2" role="alert">{err}</p>}
      {templates.isLoading
        ? <div className="space-y-2">{[1, 2].map(i =>
            <div key={i} className="h-14 rounded-xl bg-[#F0F2F1] animate-pulse" />)}</div>
        : templates.isError
          ? <p className="text-sm text-[#B91C1C]">Could not load templates.{" "}
              {errText(templates.error, "")}
              <button type="button" className="btn-ghost text-sm ml-2"
                onClick={() => templates.refetch()}>Retry</button></p>
          : rows.length === 0
            ? <p className="text-sm text-[#555] py-3 text-center">
                {(templates.data?.length ?? 0) === 0
                  ? "No templates yet — write a reply and use “Save as template”, or create one in Email → Templates."
                  : "No templates match your search."}</p>
            : <div className="max-h-72 overflow-y-auto space-y-1.5">{rows.map(t =>
              <button key={t.id} type="button" disabled={insert.isPending}
                onClick={() => insert.mutate(t)}
                className="w-full text-left rounded-xl border border-[#E5E7EB] px-3 py-2 hover:bg-[#F7FAF8] disabled:opacity-60">
                <span className="block font-semibold text-sm">{t.name}</span>
                <span className="block text-[13px] text-[#555] truncate">{t.subject || "—"}</span>
                <span className="block mt-1"><TemplateBadges t={t} /></span>
              </button>)}</div>}
      <p className="text-xs text-[#777] mt-2">Variables are filled in for this
        recipient. Your typed text is kept — the template is inserted at your cursor.</p>
    </div>}
  </div>;
}

/* ---------------- Business footer + my signature ---------------- */

const linksToText = (links: BusinessFooter["links"]): string => {
  if (!links) return "";
  if (typeof links === "string") return links;
  return links.map(l => typeof l === "string" ? l
    : `${l.label ?? ""} | ${l.url ?? l.href ?? ""}`.replace(/^\s*\|\s*/, "")).join("\n");
};
const textToLinks = (text: string): FooterLink[] =>
  text.split("\n").map(line => line.trim()).filter(Boolean).map(line => {
    const [label, ...rest] = line.split("|").map(s => s.trim());
    return rest.length ? { label, url: rest.join("|") } : { label: line, url: line };
  });
const isHttpUrl = (v: string) => /^https?:\/\/\S+$/i.test(v.trim());

export function FooterSignatureSettings({ businessId, businessName }: {
  businessId: string; businessName?: string }) {
  const footer = useQuery({
    queryKey: ["email-footer", businessId],
    queryFn: () => api.get<BusinessFooter>(
      `/api/v1/businesses/${businessId}/email/footer`),
    enabled: Boolean(businessId), retry: false,
  });
  const signature = useQuery({
    queryKey: ["email-my-signature", businessId],
    queryFn: () => api.get<MySignature>(
      `/api/v1/businesses/${businessId}/email/my-signature`),
    enabled: Boolean(businessId), retry: false,
  });
  return <div className="space-y-4">
    <p className="text-sm text-[#555]">
      The business footer is added to emails sent for
      {businessName ? ` ${businessName}` : " this business"}; your signature is
      yours alone, per business. Both appear in the recipient preview before
      you send. Campaign unsubscribe links are added automatically — don't
      repeat unsubscribe wording in the footer.</p>
    <div className="grid lg:grid-cols-2 gap-4 items-start">
      {footer.isLoading
        ? <div className="card p-4 h-72 animate-pulse bg-[#F0F2F1]" aria-label="Loading footer" />
        : footer.isError || !footer.data
          ? <div className="card p-6 text-sm text-[#B91C1C]">
              Could not load the business footer. {errText(footer.error, "")}
              <button className="btn-ghost text-sm ml-3" onClick={() => footer.refetch()}>
                Retry</button></div>
          : <FooterForm key={businessId} businessId={businessId} initial={footer.data} />}
      {signature.isLoading
        ? <div className="card p-4 h-72 animate-pulse bg-[#F0F2F1]" aria-label="Loading signature" />
        : signature.isError || !signature.data
          ? <div className="card p-6 text-sm text-[#B91C1C]">
              Could not load your signature. {errText(signature.error, "")}
              <button className="btn-ghost text-sm ml-3" onClick={() => signature.refetch()}>
                Retry</button></div>
          : <SignatureForm key={businessId} businessId={businessId} initial={signature.data} />}
    </div>
    <EmailPreviewPanel businessId={businessId}
      subject="Preview: signature + business footer"
      bodyHtml="<p>Hi {{first_name|there}},</p><p>This is how your email looks to the recipient, with your saved signature and the business footer below.</p>"
      bodyText={"Hi {{first_name|there}},\n\nThis is how your email looks to the recipient, with your saved signature and the business footer below."}
      purpose="general"
      note="Preview uses the saved signature/footer — save your changes above to see them here." />
  </div>;
}

function FooterForm({ businessId, initial }: {
  businessId: string; initial: BusinessFooter }) {
  const qc = useQueryClient();
  const [enabled, setEnabled] = useState(initial.enabled);
  const [editorValue, setEditorValue] = useState<EditorValue | null>(null);
  const html = editorValue?.bodyHtml ?? initial.body_html ?? "";
  const text = editorValue?.bodyText ?? initial.body_text ?? "";
  const [logoUrl, setLogoUrl] = useState(initial.logo_url || "");
  const [address, setAddress] = useState(initial.address || "");
  const [links, setLinks] = useState(linksToText(initial.links));
  const [legal, setLegal] = useState(initial.legal_text || "");
  const [dirty, setDirty] = useState(false);
  const [msg, setMsg] = useState("");
  const readOnly = !initial.can_edit;
  const touch = <T,>(set: (v: T) => void) => (v: T) => { set(v); setDirty(true); setMsg(""); };
  const save = useMutation({
    mutationFn: () => {
      if (logoUrl.trim() && !isHttpUrl(logoUrl))
        throw new Error("Logo URL must start with http:// or https://");
      const parsed = textToLinks(links);
      const bad = parsed.find(l => !isHttpUrl(l.url));
      if (bad) throw new Error(`Link "${bad.label}" needs a full http(s) URL.`);
      return api.put<BusinessFooter>(`/api/v1/businesses/${businessId}/email/footer`, {
        enabled, body_html: html, body_text: text,
        design_json: editorValue?.designJson ?? initial.design_json ?? null,
        logo_url: logoUrl.trim() || null, address: address.trim() || null,
        links: parsed, legal_text: legal.trim() || null });
    },
    onSuccess: data => {
      setDirty(false); setMsg("Business footer saved.");
      qc.setQueryData(["email-footer", businessId], data);
      qc.invalidateQueries({ queryKey: ["email-preview", businessId] });
    },
    onError: e => setMsg(errorStatus(e) === 403
      ? `Only an Owner/Admin can change the business footer. ${errText(e, "")}`
      : errText(e, "Save failed")),
  });
  return <section className="card p-5 space-y-3" aria-label="Business footer">
    <div className="flex items-center gap-2">
      <h3 className="font-semibold flex-1">Business footer</h3>
      {readOnly && <span className={`${pill} bg-[#F0F0F0] text-[#555]`}>Read-only</span>}
      <label className="text-sm flex items-center gap-2">
        <input type="checkbox" checked={enabled} disabled={readOnly}
          onChange={e => touch(setEnabled)(e.target.checked)} />Enabled</label>
    </div>
    {readOnly && <p className="text-sm text-[#555]">You can view this footer, but
      only an Owner/Admin of this business can change it.</p>}
    <fieldset disabled={readOnly} className="space-y-3">
      <EmailBlockEditor businessId={businessId} lite
        initialDesignJson={initial.design_json}
        initialHtml={initial.body_html}
        onChange={value => { setEditorValue(prev => {
          if (prev) { setDirty(true); setMsg(""); } return value; }); }}
        entityType="footer" purpose="general" />
      <Field label="Logo URL"><input className="input" value={logoUrl} inputMode="url"
        onChange={e => touch(setLogoUrl)(e.target.value)}
        placeholder="https://example.com/logo.png" /></Field>
      {isHttpUrl(logoUrl) && <img src={logoUrl} alt="Footer logo preview"
        className="max-h-16 max-w-[220px] object-contain" />}
      <Field label="Address"><textarea className="input !h-16 py-2" value={address}
        onChange={e => touch(setAddress)(e.target.value)}
        placeholder="Company name, street, city, country" /></Field>
      <Field label="Links (one per line: Label | https://…)">
        <textarea className="input !h-20 py-2" value={links}
          onChange={e => touch(setLinks)(e.target.value)}
          placeholder={"Website | https://example.com\nSupport | https://example.com/support"} /></Field>
      <Field label="Legal text"><textarea className="input !h-16 py-2" value={legal}
        onChange={e => touch(setLegal)(e.target.value)}
        placeholder="Company registration, VAT, privacy note…" /></Field>
    </fieldset>
    {msg && <p className="text-sm" role="status">{msg}</p>}
    {!readOnly && <div className="flex items-center justify-end gap-2">
      {dirty && <span className="text-xs text-[#92400E]">Unsaved changes</span>}
      <button className="btn-primary text-sm" disabled={!dirty || save.isPending}
        onClick={() => save.mutate()}>{save.isPending ? "Saving…" : "Save footer"}</button>
    </div>}
  </section>;
}

function SignatureForm({ businessId, initial }: {
  businessId: string; initial: MySignature }) {
  const qc = useQueryClient();
  const [enabled, setEnabled] = useState(initial.enabled);
  const [editorValue, setEditorValue] = useState<EditorValue | null>(null);
  const html = editorValue?.bodyHtml ?? initial.body_html ?? "";
  const text = editorValue?.bodyText ?? initial.body_text ?? "";
  const [dirty, setDirty] = useState(false);
  const [msg, setMsg] = useState("");
  const htmlRef = useRef<HTMLTextAreaElement>(null);
  const textRef = useRef<HTMLTextAreaElement>(null);
  const active = useRef<"html" | "text">("html");
  const touch = <T,>(set: (v: T) => void) => (v: T) => { set(v); setDirty(true); setMsg(""); };
  const save = useMutation({
    mutationFn: () => api.put<MySignature>(
      `/api/v1/businesses/${businessId}/email/my-signature`,
      { enabled, body_html: html, body_text: text,
        design_json: editorValue?.designJson ?? initial.design_json ?? null }),
    onSuccess: data => {
      setDirty(false); setMsg("Your signature is saved for this business.");
      qc.setQueryData(["email-my-signature", businessId], data);
      qc.invalidateQueries({ queryKey: ["email-preview", businessId] });
    },
    onError: e => setMsg(errText(e, "Save failed")),
  });
  return <section className="card p-5 space-y-3" aria-label="My signature">
    <div className="flex items-center gap-2">
      <h3 className="font-semibold flex-1">My signature</h3>
      <label className="text-sm flex items-center gap-2">
        <input type="checkbox" checked={enabled}
          onChange={e => touch(setEnabled)(e.target.checked)} />Enabled</label>
    </div>
    <p className="text-sm text-[#555]">Only yours, for this business — added
      above the business footer when you send.</p>
    <EmailBlockEditor businessId={businessId} lite
      initialDesignJson={initial.design_json}
      initialHtml={initial.body_html}
      onChange={value => { setEditorValue(prev => {
        if (prev) { setDirty(true); setMsg(""); } return value; }); }}
      entityType="signature" purpose="reply" />
    {msg && <p className="text-sm" role="status">{msg}</p>}
    <div className="flex items-center justify-end gap-2">
      {dirty && <span className="text-xs text-[#92400E]">Unsaved changes</span>}
      <button className="btn-primary text-sm" disabled={!dirty || save.isPending}
        onClick={() => save.mutate()}>{save.isPending ? "Saving…" : "Save signature"}</button>
    </div>
  </section>;
}
