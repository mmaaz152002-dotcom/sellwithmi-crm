import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  BarChart3, Check, Copy, Link2, Pencil, Plus, Search, Trash2, X,
} from "lucide-react";
import { api, type Member, type Paginated } from "../lib/api";
import {
  LIFECYCLE_STAGES, SMART_LINK_ACTION_TYPES, actionLabel, cleanAction,
  slugifySmartLink, validateSmartLinkForm, type SmartLinkAction,
} from "../lib/smartLinks";
import { TableSkeleton } from "./PageLoading";

/* Smart Links tab (Email page, single business only): reusable
 * per-business links served at /s/<slug>. In campaigns/sequences/
 * automation emails the {{smart_link:<slug>}} placeholder (or the block
 * editor's Smart link picker) becomes a per-contact signed URL at send
 * time; a human click runs the link's actions for that contact.
 * Backend: routers/smart_links.py (email.view read, email.edit write). */

export type SmartLink = {
  id: string; business_id: string; name: string; slug: string;
  destination_url: string; actions: SmartLinkAction[];
  is_active: boolean; public_url: string; placeholder: string;
  stats: { total_clicks: number; human_clicks: number;
    unique_clicks: number; last_clicked_at: string | null };
};
type SmartLinkStats = {
  smart_link_id: string; slug: string; name: string;
  total_clicks: number; human_clicks: number; bot_clicks: number;
  invalid_token_clicks: number; unique_clicks: number;
  last_clicked_at: string | null;
  by_source: { source_type: string | null; source_id: string | null;
    clicks: number; human_clicks: number; unique_clicks: number }[];
  by_device: { device: string | null; clicks: number }[];
  recent_clicks: {
    id: string; contact_name: string | null;
    contact_email: string | null; source_type: string | null;
    clicked_at: string | null; device: string | null;
    client: string | null; is_bot: boolean; bot_reason: string | null;
    token_valid: boolean; deduped: boolean;
    actions_executed: { type?: string; status?: string;
      detail?: unknown; error?: string }[] }[];
};
type Named = { id: string; name: string };
type Pipeline = Named & { stages: { id: string; name: string;
  is_won?: boolean; is_lost?: boolean }[] };
type CustomField = { id: string; key: string; label: string;
  field_type: string; options?: string[] };

const labelCls = "block text-xs font-semibold text-[#555] mb-1";
const hintCls = "text-xs text-[#777] mt-1";
const errCls = "text-sm text-[#B91C1C]";
const fmtDate = (v: string | null) =>
  v ? new Date(v).toLocaleString() : "—";
const errText = (e: unknown) =>
  e instanceof Error ? e.message : "Something went wrong";

async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
    document.body.appendChild(ta); ta.select();
    let ok = false;
    try { ok = document.execCommand("copy"); } catch { ok = false; }
    ta.remove();
    return ok;
  }
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"" | "ok" | "fail">("");
  return <button type="button" className="btn-ghost !px-2.5 !py-1 text-xs"
    aria-label={`Copy ${label}`}
    onClick={async () => {
      setState(await copyText(text) ? "ok" : "fail");
      window.setTimeout(() => setState(""), 2000);
    }}>
    {state === "ok" ? <Check size={13} /> : <Copy size={13} />}
    {state === "ok" ? "Copied" : state === "fail" ? "Copy failed" : label}
  </button>;
}

export function SmartLinksTab({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const [search, setSearch] = useState("");
  const [debounced, setDebounced] = useState("");
  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(search.trim()), 300);
    return () => window.clearTimeout(t);
  }, [search]);
  const [editing, setEditing] = useState<SmartLink | "new" | null>(null);
  const [statsFor, setStatsFor] = useState<SmartLink | null>(null);
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const [actionError, setActionError] = useState("");

  const list = useQuery({
    queryKey: ["smart-links", businessId, debounced],
    queryFn: () => api.get<Paginated<SmartLink>>(
      `/api/v1/businesses/${businessId}/smart-links?page_size=100` +
      (debounced ? `&search=${encodeURIComponent(debounced)}` : "")),
  });
  const invalidate = () =>
    qc.invalidateQueries({ queryKey: ["smart-links", businessId] });
  const toggle = useMutation({
    mutationFn: (link: SmartLink) => api.patch<SmartLink>(
      `/api/v1/businesses/${businessId}/smart-links/${link.id}`,
      { is_active: !link.is_active }),
    onSuccess: () => { setActionError(""); invalidate(); },
    onError: e => setActionError(errText(e)),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.del(
      `/api/v1/businesses/${businessId}/smart-links/${id}`),
    onSuccess: () => {
      setConfirmDelete(null); setActionError(""); invalidate();
    },
    onError: e => setActionError(errText(e)),
  });

  const items = list.data?.items ?? [];
  return <div className="space-y-4">
    <div className="flex flex-wrap items-start gap-3">
      <div className="flex-1 min-w-[240px]">
        <h2 className="text-lg font-semibold">Smart Links</h2>
        <p className="text-sm text-[#555] mt-0.5">
          Reusable links that run actions when a contact clicks — add a
          tag, start an automation, move a deal and more. Insert one in
          an email with the block editor's Smart link picker or the
          placeholder; each recipient gets their own signed URL.</p>
      </div>
      <button type="button" className="btn-primary"
        onClick={() => setEditing("new")}>
        <Plus size={16} /> New smart link</button>
    </div>

    <div className="relative max-w-md">
      <Search size={16}
        className="absolute left-3 top-1/2 -translate-y-1/2 text-[#777]" />
      <input className="input !pl-9" value={search}
        placeholder="Search name, slug or destination…"
        aria-label="Search smart links"
        onChange={e => setSearch(e.target.value)} />
    </div>
    {actionError && <p className={errCls} role="alert">{actionError}</p>}

    {list.isLoading
      ? <TableSkeleton label="Loading smart links" />
      : list.isError
        ? <div className="card p-6 text-center">
            <p className={errCls} role="alert">
              Could not load smart links. {errText(list.error)}</p>
            <button type="button" className="btn-ghost mt-3"
              onClick={() => list.refetch()}>Retry</button>
          </div>
        : items.length === 0
          ? <div className="card p-10 text-center">
              <Link2 className="mx-auto text-[#00B14F]" size={32} />
              <p className="font-semibold mt-3">
                {debounced ? "No smart links match your search"
                  : "No smart links yet"}</p>
              <p className="text-sm text-[#555] mt-1">
                {debounced
                  ? "Try a different name, slug or destination."
                  : "Create one, add click actions, then insert it into a campaign, sequence or automation email."}</p>
              {!debounced && <button type="button"
                className="btn-primary mt-4"
                onClick={() => setEditing("new")}>
                <Plus size={16} /> New smart link</button>}
            </div>
          : <div className="space-y-3">
              {items.map(link => <div key={link.id}
                className="card p-4">
                <div className="flex flex-wrap items-start gap-3">
                  <div className="flex-1 min-w-[220px]">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-semibold">{link.name}</span>
                      <span className={`px-2.5 py-0.5 rounded-full text-xs font-semibold ${link.is_active
                        ? "bg-[#E3FAF5] text-[#007A38]"
                        : "bg-[#F0F2F1] text-[#555]"}`}>
                        {link.is_active ? "Active" : "Paused"}</span>
                      <code className="text-xs text-[#555]">
                        /s/{link.slug}</code>
                    </div>
                    <a href={link.destination_url} target="_blank"
                      rel="noreferrer"
                      className="text-sm text-[#007A38] break-all">
                      {link.destination_url}</a>
                    <p className="text-xs text-[#777] mt-1">
                      {link.actions.length
                        ? link.actions.map(a => actionLabel(a.type))
                            .join(" · ")
                        : "No actions — clicks are only tracked"}
                    </p>
                    <div className="flex flex-wrap items-center gap-2 mt-2">
                      <code className="text-xs bg-[#F7F7F7] border border-[#E5E7EB] rounded-lg px-2 py-1 break-all">
                        {link.placeholder}</code>
                      <CopyButton text={link.placeholder}
                        label="Copy placeholder" />
                      <CopyButton text={link.public_url}
                        label="Copy public URL" />
                    </div>
                  </div>
                  <div className="flex gap-4 text-center tabular-nums">
                    <div><div className="text-lg font-semibold">
                      {link.stats.total_clicks}</div>
                      <div className="text-[11px] text-[#777]">Clicks</div>
                    </div>
                    <div><div className="text-lg font-semibold">
                      {link.stats.human_clicks}</div>
                      <div className="text-[11px] text-[#777]">Human</div>
                    </div>
                    <div><div className="text-lg font-semibold">
                      {link.stats.unique_clicks}</div>
                      <div className="text-[11px] text-[#777]">Unique</div>
                    </div>
                    <div className="hidden sm:block">
                      <div className="text-sm font-medium pt-1">
                        {fmtDate(link.stats.last_clicked_at)}</div>
                      <div className="text-[11px] text-[#777]">
                        Last clicked</div>
                    </div>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-2 mt-3 pt-3 border-t border-[#F0F2F1]">
                  <button type="button" className="btn-ghost !px-3 text-[13px]"
                    onClick={() => setStatsFor(link)}>
                    <BarChart3 size={14} /> Stats</button>
                  <button type="button" className="btn-ghost !px-3 text-[13px]"
                    onClick={() => setEditing(link)}>
                    <Pencil size={14} /> Edit</button>
                  <button type="button" className="btn-ghost !px-3 text-[13px]"
                    aria-pressed={link.is_active}
                    disabled={toggle.isPending}
                    onClick={() => toggle.mutate(link)}>
                    {link.is_active ? "Pause" : "Activate"}</button>
                  <span className="flex-1" />
                  {confirmDelete === link.id
                    ? <>
                        <span className="text-sm text-[#B91C1C]">
                          Delete “{link.name}”? Emails already sent
                          with it will stop working.</span>
                        <button type="button"
                          className="btn-ghost !px-3 text-[13px] !text-[#B91C1C]"
                          disabled={remove.isPending}
                          onClick={() => remove.mutate(link.id)}>
                          Confirm delete</button>
                        <button type="button"
                          className="btn-ghost !px-3 text-[13px]"
                          onClick={() => setConfirmDelete(null)}>
                          Cancel</button>
                      </>
                    : <button type="button"
                        className="btn-ghost !px-3 text-[13px] !text-[#B91C1C]"
                        onClick={() => setConfirmDelete(link.id)}>
                        <Trash2 size={14} /> Delete</button>}
                </div>
              </div>)}
              {(list.data?.total ?? 0) > items.length &&
                <p className="text-sm text-[#777]">
                  Showing {items.length} of {list.data?.total} — search
                  to narrow down.</p>}
            </div>}

    {editing && <SmartLinkForm businessId={businessId}
      initial={editing === "new" ? null : editing}
      onClose={() => setEditing(null)}
      onSaved={() => { setEditing(null); invalidate(); }} />}
    {statsFor && <SmartLinkStatsView businessId={businessId}
      link={statsFor} onClose={() => setStatsFor(null)} />}
  </div>;
}

/* ------------------------------------------------------------ form */
function Modal({ title, onClose, children }: { title: string;
  onClose: () => void; children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-3 sm:p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-3xl max-h-[92dvh] overflow-y-auto p-5 sm:p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button type="button" onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}

function usePickers(businessId: string) {
  const base = `/api/v1/businesses/${businessId}`;
  const opts = { retry: false as const, staleTime: 60_000 };
  const tags = useQuery({ queryKey: ["tags", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/tags`) });
  const lists = useQuery({ queryKey: ["lists", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/lists`) });
  const automations = useQuery({
    queryKey: ["automations", "list", businessId], ...opts,
    queryFn: () => api.get<(Named & { status?: string })[]>(
      `${base}/automations`) });
  const sequences = useQuery({
    queryKey: ["sequences", businessId], ...opts,
    queryFn: () => api.get<(Named & { status?: string })[]>(
      `${base}/email/sequences`) });
  const pipelines = useQuery({ queryKey: ["pipelines", businessId], ...opts,
    queryFn: () => api.get<Pipeline[]>(`${base}/pipelines`) });
  const customFields = useQuery({
    queryKey: ["custom-fields", businessId], ...opts,
    queryFn: () => api.get<CustomField[]>(`${base}/custom-fields`) });
  const members = useQuery({ queryKey: ["members", businessId], ...opts,
    queryFn: () => api.members(businessId) });
  return { tags, lists, automations, sequences, pipelines,
    customFields, members };
}
type Pickers = ReturnType<typeof usePickers>;

function NamedSelect({ label, items, value, onChange, emptyLabel,
    loading, failed, nameValue, onNameChange, allowNewName }: {
  label: string; items?: Named[]; value: string;
  onChange: (id: string) => void; emptyLabel: string;
  loading?: boolean; failed?: boolean;
  nameValue?: string; onNameChange?: (name: string) => void;
  allowNewName?: boolean;
}) {
  return <div>
    <span className={labelCls}>{label}</span>
    {loading
      ? <p className="text-sm text-[#777]">Loading…</p>
      : failed
        ? <>
            <input className="input" value={nameValue ?? ""}
              placeholder={`${label} name`}
              aria-label={`${label} name`}
              onChange={e => onNameChange?.(e.target.value)} />
            <p className={hintCls}>Could not load the list — type the
              exact name instead.</p>
          </>
        : <>
            <select className="input" value={value} aria-label={label}
              onChange={e => onChange(e.target.value)}>
              <option value="">{emptyLabel}</option>
              {(items ?? []).map(i =>
                <option key={i.id} value={i.id}>{i.name}</option>)}
            </select>
            {allowNewName && <>
              <input className="input mt-2" value={nameValue ?? ""}
                placeholder="…or a new name (created on first click)"
                aria-label={`New ${label} name`}
                onChange={e => onNameChange?.(e.target.value)} />
            </>}
            {(items ?? []).length === 0 && !allowNewName &&
              <p className={hintCls}>None in this business yet.</p>}
          </>}
  </div>;
}

function MemberSelect({ label, members, value, onChange, emptyLabel }: {
  label: string; members?: Member[]; value: string;
  onChange: (id: string) => void; emptyLabel: string;
}) {
  return <div>
    <span className={labelCls}>{label}</span>
    <select className="input" value={value} aria-label={label}
      onChange={e => onChange(e.target.value)}>
      <option value="">{emptyLabel}</option>
      {(members ?? []).map(m =>
        <option key={m.user_id} value={m.user_id}>
          {m.name} ({m.email})</option>)}
    </select>
  </div>;
}

function PipelineStageFields({ pickers, cfg, set, stageOptional }: {
  pickers: Pickers; cfg: Record<string, unknown>;
  set: (patch: Record<string, unknown>) => void;
  stageOptional?: boolean;
}) {
  const pipelines = pickers.pipelines.data ?? [];
  const stageId = String(cfg.stage_id ?? "");
  const pipelineId = String(cfg.pipeline_id ?? "")
    || pipelines.find(p => p.stages.some(s => s.id === stageId))?.id
    || "";
  const pipeline = pipelines.find(p => p.id === pipelineId);
  const stages = (pipeline?.stages ?? []).filter(s => !s.is_lost);
  if (pickers.pipelines.isLoading)
    return <p className="text-sm text-[#777]">Loading pipelines…</p>;
  if (!pipelines.length)
    return <p className="text-sm text-[#777]">
      No pipelines in this business yet — create one in Pipeline first.</p>;
  return <>
    <div>
      <span className={labelCls}>Pipeline</span>
      <select className="input" value={pipelineId} aria-label="Pipeline"
        onChange={e => set({ pipeline_id: e.target.value || undefined,
          stage_id: undefined })}>
        <option value="">Choose a pipeline…</option>
        {pipelines.map(p =>
          <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </div>
    <div>
      <span className={labelCls}>Stage{stageOptional ? " (optional)" : ""}</span>
      <select className="input" value={stageId} aria-label="Stage"
        disabled={!pipeline}
        onChange={e => set({ stage_id: e.target.value || undefined,
          pipeline_id: pipelineId || undefined })}>
        <option value="">{pipeline
          ? (stageOptional ? "First stage" : "Choose a stage…")
          : "Pick a pipeline first"}</option>
        {stages.map(s =>
          <option key={s.id} value={s.id}>{s.name}</option>)}
      </select>
      <p className={hintCls}>Lost stages can't be used (an exit reason
        is required there).</p>
    </div>
  </>;
}

function ActionFields({ action, pickers, set }: {
  action: SmartLinkAction; pickers: Pickers;
  set: (patch: Record<string, unknown>) => void;
}) {
  const cfg = action.config;
  const str = (key: string) => String(cfg[key] ?? "");
  const text = (key: string, label: string, placeholder = "") =>
    <div><span className={labelCls}>{label}</span>
      <input className="input" value={str(key)} placeholder={placeholder}
        aria-label={label}
        onChange={e => set({ [key]: e.target.value })} /></div>;

  switch (action.type) {
    case "add_tag": case "remove_tag":
      return <NamedSelect label="Tag" items={pickers.tags.data}
        loading={pickers.tags.isLoading} failed={pickers.tags.isError}
        value={str("tag_id")} nameValue={str("tag_name")}
        emptyLabel="Choose a tag…"
        allowNewName={action.type === "add_tag"}
        onChange={id => set({ tag_id: id || undefined,
          tag_name: id ? undefined : cfg.tag_name })}
        onNameChange={name => set({ tag_name: name || undefined,
          tag_id: name ? undefined : cfg.tag_id })} />;
    case "add_list": case "remove_list":
      return <NamedSelect label="List" items={pickers.lists.data}
        loading={pickers.lists.isLoading} failed={pickers.lists.isError}
        value={str("list_id")} nameValue={str("list_name")}
        emptyLabel="Choose a list…"
        allowNewName={action.type === "add_list"}
        onChange={id => set({ list_id: id || undefined,
          list_name: id ? undefined : cfg.list_name })}
        onNameChange={name => set({ list_name: name || undefined,
          list_id: name ? undefined : cfg.list_id })} />;
    case "start_automation": case "stop_automation":
      return <NamedSelect label="Automation"
        items={pickers.automations.data}
        loading={pickers.automations.isLoading}
        failed={pickers.automations.isError}
        value={str("automation_id")} nameValue={str("automation_name")}
        emptyLabel="Choose an automation…"
        onChange={id => set({ automation_id: id || undefined,
          automation_name: id ? undefined : cfg.automation_name })}
        onNameChange={name => set({ automation_name: name || undefined,
          automation_id: name ? undefined : cfg.automation_id })} />;
    case "start_sequence": case "stop_sequence":
      return <NamedSelect label="Sequence" items={pickers.sequences.data}
        loading={pickers.sequences.isLoading}
        failed={pickers.sequences.isError}
        value={str("sequence_id")} nameValue={str("sequence_name")}
        emptyLabel={action.type === "stop_sequence"
          ? "All sequences (stop every enrollment)"
          : "Choose a sequence…"}
        onChange={id => set({ sequence_id: id || undefined,
          sequence_name: id ? undefined : cfg.sequence_name })}
        onNameChange={name => set({ sequence_name: name || undefined,
          sequence_id: name ? undefined : cfg.sequence_id })} />;
    case "move_deal_stage":
      return <div className="space-y-3">
        <div className="grid sm:grid-cols-2 gap-3">
          <PipelineStageFields pickers={pickers} cfg={cfg} set={set} />
        </div>
        {text("title", "Deal title match (optional)",
          "Only move deals whose title contains…")}
        <MemberSelect label="Owner for a created deal (optional)"
          members={pickers.members.data} value={str("owner_user_id")}
          emptyLabel="Contact owner"
          onChange={id => set({ owner_user_id: id || undefined })} />
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={Boolean(cfg.create_if_missing)}
            onChange={e => set({ create_if_missing: e.target.checked })} />
          Create a deal if the contact has none in this pipeline
        </label>
      </div>;
    case "create_deal":
      return <div className="space-y-3">
        <div className="grid sm:grid-cols-2 gap-3">
          <PipelineStageFields pickers={pickers} cfg={cfg} set={set}
            stageOptional />
        </div>
        {text("title", "Deal title (optional)",
          "Default: Smart link: <link name>")}
        <MemberSelect label="Deal owner (optional)"
          members={pickers.members.data} value={str("owner_user_id")}
          emptyLabel="Contact owner"
          onChange={id => set({ owner_user_id: id || undefined })} />
        <p className={hintCls}>Runs once per contact for this link.</p>
      </div>;
    case "set_custom_field": {
      const fields = pickers.customFields.data ?? [];
      const field = fields.find(f => f.id === str("custom_field_id"))
        || fields.find(f => f.key === str("key"));
      return <div className="space-y-3">
        <NamedSelect label="Custom field" items={fields.map(f =>
            ({ id: f.id, name: `${f.label} (${f.key})` }))}
          loading={pickers.customFields.isLoading}
          failed={pickers.customFields.isError}
          value={field?.id ?? ""} nameValue={str("key")}
          emptyLabel="Choose a custom field…"
          onChange={id => set({ custom_field_id: id || undefined,
            key: id ? undefined : cfg.key })}
          onNameChange={name => set({ key: name || undefined,
            custom_field_id: name ? undefined : cfg.custom_field_id })} />
        {field?.options?.length
          ? <div><span className={labelCls}>Value</span>
              <select className="input" value={str("value")}
                aria-label="Value"
                onChange={e => set({ value: e.target.value })}>
                <option value="">Choose a value…</option>
                {field.options.map(o =>
                  <option key={o} value={o}>{o}</option>)}
              </select></div>
          : text("value", "Value")}
      </div>;
    }
    case "set_lifecycle":
      return <div>
        <span className={labelCls}>Lifecycle stage</span>
        <select className="input" value={str("lifecycle_stage")}
          aria-label="Lifecycle stage"
          onChange={e => set({ lifecycle_stage: e.target.value })}>
          <option value="">Choose a stage…</option>
          {LIFECYCLE_STAGES.map(s =>
            <option key={s} value={s}>{s}</option>)}
        </select>
      </div>;
    case "notify_owner":
      return <div className="space-y-3">
        <MemberSelect label="Notify (optional)"
          members={pickers.members.data} value={str("user_id")}
          emptyLabel="Contact owner"
          onChange={id => set({ user_id: id || undefined })} />
        {text("title", "Notification title (optional)")}
        <div><span className={labelCls}>Notification body (optional)</span>
          <textarea className="input !h-16 py-2" value={str("body")}
            aria-label="Notification body"
            onChange={e => set({ body: e.target.value })} /></div>
        <p className={hintCls}>Runs once per contact for this link.</p>
      </div>;
    case "create_task":
      return <div className="space-y-3">
        {text("title", "Task title (optional)",
          "Default: Follow up smart link click")}
        <div><span className={labelCls}>Description (optional)</span>
          <textarea className="input !h-16 py-2" value={str("description")}
            aria-label="Description"
            onChange={e => set({ description: e.target.value })} /></div>
        <div className="grid sm:grid-cols-3 gap-3">
          <div><span className={labelCls}>Due in days</span>
            <input type="number" min={0} max={365} className="input"
              value={cfg.due_in_days === undefined
                ? "" : String(cfg.due_in_days)}
              aria-label="Due in days"
              onChange={e => set({ due_in_days: e.target.value === ""
                ? undefined : Number(e.target.value) })} /></div>
          <div><span className={labelCls}>Priority</span>
            <select className="input" value={str("priority")}
              aria-label="Priority"
              onChange={e => set({
                priority: e.target.value || undefined })}>
              <option value="">Normal</option>
              {["low", "normal", "high", "urgent"].map(p =>
                <option key={p} value={p}>{p}</option>)}
            </select></div>
          <MemberSelect label="Assignee (optional)"
            members={pickers.members.data}
            value={str("assignee_user_id")} emptyLabel="Contact owner"
            onChange={id => set({ assignee_user_id: id || undefined })} />
        </div>
        <p className={hintCls}>Runs once per contact for this link.</p>
      </div>;
    case "webhook": {
      const masked = cfg.secret === "***";
      return <div className="space-y-3">
        {text("url", "Webhook URL", "https://example.com/hook")}
        <div>
          <span className={labelCls}>Secret (optional, write-only)</span>
          <input type="password" className="input"
            value={masked ? "" : str("secret")}
            placeholder={masked
              ? "Saved secret — leave blank to keep it"
              : "Sent as a signature header"}
            aria-label="Webhook secret" autoComplete="new-password"
            onChange={e => set({ secret: e.target.value
              || (masked ? "***" : undefined) })} />
          {masked && <label className="flex items-center gap-2 text-sm mt-2">
            <input type="checkbox"
              checked={cfg.has_secret === false}
              onChange={e => set(e.target.checked
                ? { secret: undefined, has_secret: false }
                : { secret: "***", has_secret: true })} />
            Remove the saved secret
          </label>}
        </div>
        <p className={hintCls}>POSTed once per contact for this link,
          with the contact and click details.</p>
      </div>;
    }
    default:
      return <p className="text-sm text-[#777]">
        Unknown action type “{action.type}” — remove it or keep it as
        is; the server will validate on save.</p>;
  }
}

function SmartLinkForm({ businessId, initial, onClose, onSaved }: {
  businessId: string; initial: SmartLink | null;
  onClose: () => void; onSaved: () => void;
}) {
  const pickers = usePickers(businessId);
  const [name, setName] = useState(initial?.name ?? "");
  const [slug, setSlug] = useState(initial?.slug ?? "");
  const [slugTouched, setSlugTouched] = useState(Boolean(initial));
  const [destinationUrl, setDestinationUrl] =
    useState(initial?.destination_url ?? "");
  const [isActive, setIsActive] = useState(initial?.is_active ?? true);
  const [actions, setActions] = useState<SmartLinkAction[]>(
    () => (initial?.actions ?? []).map(a =>
      ({ type: a.type, config: { ...(a.config || {}) } })));
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [saveError, setSaveError] = useState("");

  const save = useMutation({
    mutationFn: () => {
      const payload = {
        name: name.trim(), slug: slug.trim().toLowerCase(),
        destination_url: destinationUrl.trim(),
        actions: actions.map(cleanAction), is_active: isActive,
      };
      return initial
        ? api.patch<SmartLink>(
            `/api/v1/businesses/${businessId}/smart-links/${initial.id}`,
            payload)
        : api.post<SmartLink>(
            `/api/v1/businesses/${businessId}/smart-links`, payload);
    },
    onSuccess: onSaved,
    onError: e => setSaveError(errText(e)),
  });

  const setAction = (i: number, next: SmartLinkAction) =>
    setActions(actions.map((a, j) => j === i ? next : a));

  return <Modal title={initial ? `Edit smart link` : "New smart link"}
    onClose={onClose}>
    <form className="space-y-4" onSubmit={e => {
      e.preventDefault();
      const errs = validateSmartLinkForm({ name, slug, destinationUrl });
      setErrors(errs); setSaveError("");
      if (!Object.keys(errs).length) save.mutate();
    }}>
      <div className="grid sm:grid-cols-2 gap-4">
        <div>
          <span className={labelCls}>Name *</span>
          <input className="input" value={name} autoFocus
            placeholder="Book a demo" aria-label="Name"
            onChange={e => {
              setName(e.target.value);
              if (!slugTouched) setSlug(slugifySmartLink(e.target.value));
            }} />
          {errors.name && <p className={`${errCls} text-xs mt-1`}>
            {errors.name}</p>}
        </div>
        <div>
          <span className={labelCls}>Slug *</span>
          <input className="input" value={slug} placeholder="book-a-demo"
            aria-label="Slug"
            onChange={e => { setSlug(e.target.value);
              setSlugTouched(true); }} />
          <p className={hintCls}>Public path /s/{slug || "…"} ·
            placeholder {"{{smart_link:"}{slug || "slug"}{"}}"}</p>
          {errors.slug && <p className={`${errCls} text-xs mt-1`}>
            {errors.slug}</p>}
        </div>
      </div>
      <div>
        <span className={labelCls}>Destination URL *</span>
        <input className="input" value={destinationUrl}
          placeholder="https://example.com/book" aria-label="Destination URL"
          inputMode="url"
          onChange={e => setDestinationUrl(e.target.value)} />
        <p className={hintCls}>Where the click lands. Only this stored
          URL is ever used — never a query parameter.</p>
        {errors.destinationUrl &&
          <p className={`${errCls} text-xs mt-1`}>
            {errors.destinationUrl}</p>}
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={isActive}
          onChange={e => setIsActive(e.target.checked)} />
        Active (paused links return “not found” when clicked)
      </label>

      <div className="space-y-3">
        <div className="flex items-center gap-3">
          <h3 className="font-semibold flex-1">Click actions</h3>
          <button type="button" className="btn-ghost !px-3 text-[13px]"
            disabled={actions.length >= 20}
            onClick={() => setActions([...actions,
              { type: "add_tag", config: {} }])}>
            <Plus size={14} /> Add action</button>
        </div>
        <p className="text-sm text-[#555]">Run for the contact when
          they click a signed link from an email. Bot/scanner clicks
          and unsigned public clicks run nothing.</p>
        {actions.length === 0 &&
          <p className="text-sm text-[#777] border border-dashed border-[#E5E7EB] rounded-xl p-4 text-center">
            No actions — clicks are only tracked.</p>}
        {actions.map((action, i) => <div key={i}
          className="border border-[#E5E7EB] rounded-2xl p-3 space-y-3">
          <div className="flex items-center gap-2">
            <select className="input !w-auto flex-1 min-w-0"
              value={action.type} aria-label={`Action ${i + 1} type`}
              onChange={e => setAction(i,
                { type: e.target.value, config: {} })}>
              {SMART_LINK_ACTION_TYPES.map(a =>
                <option key={a.type} value={a.type}>{a.label}</option>)}
              {!SMART_LINK_ACTION_TYPES.some(a => a.type === action.type) &&
                <option value={action.type}>{action.type}</option>}
            </select>
            <button type="button"
              className="btn-ghost !px-2.5 text-[13px] !text-[#B91C1C]"
              aria-label={`Remove action ${i + 1}`}
              onClick={() => setActions(
                actions.filter((_, j) => j !== i))}>
              <Trash2 size={14} /></button>
          </div>
          <ActionFields action={action} pickers={pickers}
            set={patch => setAction(i, { type: action.type,
              config: { ...action.config, ...patch } })} />
        </div>)}
      </div>

      {saveError && <p className={errCls} role="alert">{saveError}</p>}
      <div className="flex flex-wrap justify-end gap-2 pt-1">
        <button type="button" className="btn-ghost" onClick={onClose}>
          Cancel</button>
        <button type="submit" className="btn-primary"
          disabled={save.isPending}>
          {save.isPending ? "Saving…"
            : initial ? "Save changes" : "Create smart link"}</button>
      </div>
    </form>
  </Modal>;
}

/* ------------------------------------------------------------ stats */
function SmartLinkStatsView({ businessId, link, onClose }: {
  businessId: string; link: SmartLink; onClose: () => void;
}) {
  const stats = useQuery({
    queryKey: ["smart-link-stats", businessId, link.id],
    queryFn: () => api.get<SmartLinkStats>(
      `/api/v1/businesses/${businessId}/smart-links/${link.id}/stats`),
  });
  const d = stats.data;
  const kpis = d ? [
    ["Total clicks", d.total_clicks], ["Human", d.human_clicks],
    ["Unique contacts", d.unique_clicks], ["Bots/scanners", d.bot_clicks],
    ["Invalid token", d.invalid_token_clicks],
  ] as const : [];
  return <Modal title={`Stats — ${link.name}`} onClose={onClose}>
    {stats.isLoading
      ? <TableSkeleton label="Loading smart link stats" rows={4} />
      : stats.isError
        ? <div className="text-center py-6">
            <p className={errCls} role="alert">
              Could not load stats. {errText(stats.error)}</p>
            <button type="button" className="btn-ghost mt-3"
              onClick={() => stats.refetch()}>Retry</button>
          </div>
        : d && <div className="space-y-5">
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3">
              {kpis.map(([label, value]) =>
                <div key={label}
                  className="bg-[#F7F7F7] rounded-2xl p-3 text-center">
                  <div className="text-xl font-semibold tabular-nums">
                    {value}</div>
                  <div className="text-[11px] text-[#777]">{label}</div>
                </div>)}
            </div>
            <p className="text-sm text-[#555]">
              Last clicked: {fmtDate(d.last_clicked_at)} ·{" "}
              <code className="text-xs">{link.placeholder}</code></p>

            <div className="grid sm:grid-cols-2 gap-4">
              <div>
                <h3 className="font-semibold text-sm mb-2">By source</h3>
                {d.by_source.length === 0
                  ? <p className="text-sm text-[#777]">No clicks yet.</p>
                  : <ul className="text-sm space-y-1 tabular-nums">
                      {d.by_source.map((row, i) =>
                        <li key={i} className="flex gap-2">
                          <span className="flex-1 capitalize">
                            {row.source_type || "public / unsigned"}</span>
                          <span>{row.clicks} clicks ·{" "}
                            {row.human_clicks} human ·{" "}
                            {row.unique_clicks} unique</span>
                        </li>)}
                    </ul>}
              </div>
              <div>
                <h3 className="font-semibold text-sm mb-2">
                  By device (human)</h3>
                {d.by_device.length === 0
                  ? <p className="text-sm text-[#777]">
                      No human clicks yet.</p>
                  : <ul className="text-sm space-y-1 tabular-nums">
                      {d.by_device.map((row, i) =>
                        <li key={i} className="flex gap-2">
                          <span className="flex-1 capitalize">
                            {row.device || "unknown"}</span>
                          <span>{row.clicks}</span>
                        </li>)}
                    </ul>}
              </div>
            </div>

            <div>
              <h3 className="font-semibold text-sm mb-2">Recent clicks</h3>
              {d.recent_clicks.length === 0
                ? <p className="text-sm text-[#777]">
                    No clicks yet — send an email with this link or
                    share the public URL.</p>
                : <div className="overflow-x-auto">
                    <table className="w-full text-[13px] min-w-[640px]">
                      <thead><tr className="text-left text-[#555]">
                        <th className="py-1.5 pr-3">Who</th>
                        <th className="py-1.5 pr-3">When</th>
                        <th className="py-1.5 pr-3">Source</th>
                        <th className="py-1.5 pr-3">Device</th>
                        <th className="py-1.5 pr-3">Type</th>
                        <th className="py-1.5">Actions</th>
                      </tr></thead>
                      <tbody>
                        {d.recent_clicks.map(click =>
                          <tr key={click.id}
                            className="border-t border-[#F0F2F1] align-top">
                            <td className="py-2 pr-3">
                              {click.contact_name || click.contact_email
                                ? <>{click.contact_name}
                                    {click.contact_email &&
                                      <span className="block text-xs text-[#777]">
                                        {click.contact_email}</span>}</>
                                : <span className="text-[#777]">
                                    Anonymous</span>}
                            </td>
                            <td className="py-2 pr-3 whitespace-nowrap">
                              {fmtDate(click.clicked_at)}</td>
                            <td className="py-2 pr-3 capitalize">
                              {click.source_type || "public"}</td>
                            <td className="py-2 pr-3 capitalize">
                              {click.device || "—"}
                              {click.client &&
                                <span className="block text-xs text-[#777]">
                                  {click.client}</span>}</td>
                            <td className="py-2 pr-3">
                              {click.is_bot
                                ? <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-[#FEF3C7] text-[#92400E]">
                                    Bot{click.bot_reason
                                      ? ` · ${click.bot_reason}` : ""}</span>
                                : click.token_valid
                                  ? <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-[#E3FAF5] text-[#007A38]">
                                      Human</span>
                                  : <span className="px-2 py-0.5 rounded-full text-xs font-semibold bg-[#F0F2F1] text-[#555]">
                                      Unsigned</span>}
                              {click.deduped &&
                                <span className="block text-xs text-[#777] mt-0.5">
                                  deduped</span>}
                            </td>
                            <td className="py-2">
                              {click.actions_executed.length
                                ? click.actions_executed.map((a, i) =>
                                    <span key={i} className="block">
                                      {actionLabel(a.type || "")}
                                      {a.status ? ` — ${a.status}` : ""}
                                      {(a.error || a.detail != null) &&
                                        <span className="text-[#777] break-all">
                                          {" "}({a.error
                                            ?? (typeof a.detail === "string"
                                              ? a.detail
                                              : JSON.stringify(a.detail))})
                                        </span>}
                                    </span>)
                                : <span className="text-[#777]">—</span>}
                            </td>
                          </tr>)}
                      </tbody>
                    </table>
                  </div>}
            </div>
          </div>}
  </Modal>;
}

/* ------------------------------------------------- block editor picker */
/** Smart link picker for EmailBlockEditor link fields (button/image/
 * product href + rich-text link). Choosing a link sets the href to the
 * {{smart_link:<slug>}} placeholder — the form the design compiler and
 * canvas sanitizer accept; send-time substitution replaces it with the
 * per-contact signed URL. Only active links are offered (paused links
 * 404 on click); a current placeholder for a paused/deleted link stays
 * visible as its own option so it is never silently dropped. */
export function SmartLinkPicker({ businessId, value, onPick }: {
  businessId: string; value: string;
  onPick: (placeholder: string) => void;
}) {
  const links = useQuery({
    queryKey: ["smart-links", businessId, "picker"],
    queryFn: () => api.get<Paginated<SmartLink>>(
      `/api/v1/businesses/${businessId}/smart-links` +
      `?page_size=100&is_active=true`),
    enabled: Boolean(businessId), retry: false, staleTime: 60_000,
  });
  const currentSlug = value.match(
    /^\{\{\s*smart_link:([a-z0-9][a-z0-9-]*)\s*\}\}$/)?.[1]
    ?? value.match(/^smartlink:([a-z0-9][a-z0-9-]*)$/)?.[1] ?? "";
  const items = links.data?.items ?? [];
  const currentMissing = currentSlug
    && !items.some(l => l.slug === currentSlug);
  return <div>
    <span className={labelCls}>Smart link</span>
    {links.isLoading
      ? <p className="text-sm text-[#777]">Loading smart links…</p>
      : links.isError
        ? <p className="text-sm text-[#777]">
            Could not load smart links. You can still type
            {" {{smart_link:slug}} "}as the link.</p>
        : <>
            <select className="input !h-9" value={currentSlug}
              aria-label="Smart link"
              onChange={e => {
                const link = items.find(l => l.slug === e.target.value);
                if (link) onPick(link.placeholder);
              }}>
              <option value="">Choose a smart link…</option>
              {currentMissing &&
                <option value={currentSlug}>
                  {currentSlug} (paused or deleted)</option>}
              {items.map(l =>
                <option key={l.id} value={l.slug}>
                  {l.name} (/s/{l.slug})</option>)}
            </select>
            {items.length === 0 && !currentSlug &&
              <p className={hintCls}>No active smart links yet —
                create one in Email → Smart Links.</p>}
            {currentSlug &&
              <p className={hintCls}>Each recipient gets their own
                signed URL; click actions run for that contact.</p>}
          </>}
  </div>;
}
