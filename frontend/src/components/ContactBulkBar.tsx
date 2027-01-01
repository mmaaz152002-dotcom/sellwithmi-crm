import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ChevronDown, Download, Loader2, Tag as TagIcon, Trash2, X,
} from "lucide-react";
import { api } from "../lib/api";

/* Sticky bulk-action bar for the contacts table (single business and
   All Businesses). In All mode the selection is grouped by business
   server-side; universal actions (tags/lists by name, lifecycle, email
   status, consent, export, delete) apply per group, while
   business-specific targets (owner, pipeline, automation, sequence)
   need a selection from a single business. */

export type BulkSelection = { id: string; business_id: string; business_name: string };
export type BulkGroupReport = {
  business_id: string; business_name?: string; requested: number;
  succeeded: number; skipped: number; failed: number;
  reasons: Record<string, number>; errors: { id: string; reason: string }[];
};
export type BulkReport = {
  ok: boolean; action: string; count: number; requested: number;
  succeeded: number; skipped: number; failed: number;
  reasons: Record<string, number>; groups: BulkGroupReport[];
  succeeded_ids: string[]; succeeded_ids_truncated: boolean;
};
export type BulkFilter = {
  search?: string; lifecycle?: string; tag_id?: string; list_id?: string;
  segment_id?: string;
};

const LIFECYCLES = ["lead", "mql", "sql", "opportunity", "customer", "churned", "partner"];
const EMAIL_STATUSES = ["subscribed", "pending", "unsubscribed", "suppressed"];
const CONSENT_STATUSES = ["granted", "pending", "withdrawn", "denied", "unknown"];
export const DELETE_CONFIRM_THRESHOLD = 50;

type DialogKind =
  | "add_tag" | "remove_tag" | "add_list" | "remove_list" | "set_lifecycle"
  | "set_email_status" | "set_consent" | "assign_owner" | "add_to_pipeline"
  | "enroll_automation" | "enroll_sequence" | "stop_sequence" | "delete";

const DIALOG_TITLES: Record<DialogKind, string> = {
  add_tag: "Add tag", remove_tag: "Remove tag",
  add_list: "Add to list", remove_list: "Remove from list",
  set_lifecycle: "Set lifecycle stage", set_email_status: "Set email status",
  set_consent: "Set consent", assign_owner: "Assign owner",
  add_to_pipeline: "Add to pipeline", enroll_automation: "Enroll in automation",
  enroll_sequence: "Enroll in sequence", stop_sequence: "Stop sequence",
  delete: "Delete contacts",
};

const humanReason = (r: string) =>
  r.replace(/^permission_denied:/, "no permission: ").replaceAll("_", " ");

type Named = { id: string; name: string };
type Pipeline = { id: string; name: string; status: string;
  stages: { id: string; name: string; is_won: boolean; is_lost: boolean }[] };

export default function ContactBulkBar(props: {
  isAll: boolean;
  businessId: string; // current switcher value ("all" or a business id)
  memberships: { business_id: string; business_name: string }[];
  selected: BulkSelection[];
  selectAllMatching: boolean;
  selectionCount: number;
  contactTotal: number;
  pageSelectedCount: number;
  filter: BulkFilter;
  onClear: () => void;
  onSelectAllMatching: () => void;
  onResult: (report: BulkReport, action: string) => void;
}) {
  const qc = useQueryClient();
  const [menu, setMenu] = useState<string | null>(null);
  const [dialog, setDialog] = useState<DialogKind | null>(null);
  const [toast, setToast] = useState<BulkReport | null>(null);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState("");
  const barRef = useRef<HTMLDivElement>(null);

  const { selected, selectAllMatching, selectionCount, isAll } = props;
  // Business-specific targets resolve against one business: the current
  // one, or the only business present in an explicit All selection.
  const selectedBusinesses = useMemo(
    () => [...new Set(selected.map(s => s.business_id))], [selected]);
  const targetBiz = !isAll ? props.businessId
    : !selectAllMatching && selectedBusinesses.length === 1
      ? selectedBusinesses[0] : null;
  const groupCounts = useMemo(() => {
    const counts = new Map<string, number>();
    for (const s of selected) counts.set(s.business_name, (counts.get(s.business_name) || 0) + 1);
    return [...counts.entries()];
  }, [selected]);

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (barRef.current && !barRef.current.contains(e.target as Node)) setMenu(null);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);
  useEffect(() => {
    if (!toast || toast.skipped || toast.failed) return;
    const t = setTimeout(() => setToast(null), 6000);
    return () => clearTimeout(t);
  }, [toast]);

  const selectionPayload = selectAllMatching
    ? { select_all_matching: true, filter: props.filter }
    : isAll
      ? { selections: selected.map(s => ({ id: s.id, business_id: s.business_id })) }
      : { ids: selected.map(s => s.id) };

  const bulk = useMutation({
    mutationFn: ({ action, params }: { action: DialogKind; params: Record<string, unknown> }) =>
      api.post<BulkReport>(
        isAll ? "/api/v1/contacts/bulk"
              : `/api/v1/businesses/${props.businessId}/contacts/bulk`,
        { ...selectionPayload, action, params }),
    onSuccess: (report, vars) => {
      setDialog(null);
      setToast(report);
      props.onResult(report, vars.action);
      for (const key of ["contacts", "tags", "lists", "pipelines", "deals",
                         "automations", "email", "segments"])
        qc.invalidateQueries({ queryKey: [key] });
    },
  });

  const doExport = async () => {
    setExporting(true); setExportError(""); setMenu(null);
    try {
      await api.download(
        isAll ? "/api/v1/contacts-export-selected"
              : `/api/v1/businesses/${props.businessId}/contacts-export-selected`,
        "contacts-selected.csv",
        { ...selectionPayload, action: "export" });
    } catch (e) {
      setExportError(e instanceof Error ? e.message : "Export failed");
    } finally { setExporting(false); }
  };

  const open = (kind: DialogKind) => { setMenu(null); bulk.reset(); setDialog(kind); };
  const needsSingleBiz = !targetBiz;
  const singleBizNote = selectAllMatching && isAll
    ? "Select contacts from one business (not all matching) for this action"
    : "Selection spans multiple businesses — pick contacts from one business for this action";

  const menus: { id: string; label: string; danger?: boolean;
    items: { label: string; onClick: () => void; disabled?: boolean; title?: string }[] }[] = [
    { id: "organize", label: "Organize", items: [
      { label: "Add tag…", onClick: () => open("add_tag") },
      { label: "Remove tag…", onClick: () => open("remove_tag") },
      { label: "Add to list…", onClick: () => open("add_list") },
      { label: "Remove from list…", onClick: () => open("remove_list") },
      { label: "Set lifecycle stage…", onClick: () => open("set_lifecycle") },
      { label: "Assign owner…", onClick: () => open("assign_owner"),
        disabled: needsSingleBiz, title: needsSingleBiz ? singleBizNote : undefined },
      { label: exporting ? "Exporting…" : selectAllMatching ? "Export filtered (CSV)" : "Export selected (CSV)",
        onClick: doExport, disabled: exporting },
    ] },
    { id: "engage", label: "Engage", items: [
      { label: "Add to pipeline…", onClick: () => open("add_to_pipeline"),
        disabled: needsSingleBiz, title: needsSingleBiz ? singleBizNote : undefined },
      { label: "Enroll in automation…", onClick: () => open("enroll_automation"),
        disabled: needsSingleBiz, title: needsSingleBiz ? singleBizNote : undefined },
      { label: "Enroll in sequence…", onClick: () => open("enroll_sequence"),
        disabled: needsSingleBiz, title: needsSingleBiz ? singleBizNote : undefined },
      { label: "Stop sequence…", onClick: () => open("stop_sequence"),
        disabled: needsSingleBiz, title: needsSingleBiz ? singleBizNote : undefined },
      { label: "Set email status…", onClick: () => open("set_email_status") },
      { label: "Set consent…", onClick: () => open("set_consent") },
    ] },
    { id: "danger", label: "Danger", danger: true, items: [
      { label: `Delete ${selectionCount} contact${selectionCount === 1 ? "" : "s"}…`,
        onClick: () => open("delete") },
    ] },
  ];

  return <div ref={barRef} className="sticky top-16 z-20 mb-4">
    <div className="card p-3 flex flex-wrap gap-2 items-center bg-[#E3FAF5] shadow-sm"
      role="toolbar" aria-label="Bulk actions">
      <span className="text-sm font-semibold">
        {selectionCount} selected{selectAllMatching ? " (all matching filters)" : ""}
      </span>
      {isAll && !selectAllMatching && groupCounts.length > 1 &&
        <span className="text-xs text-[#555]">
          {groupCounts.map(([name, n]) => `${name}: ${n}`).join(" · ")}
        </span>}
      {!selectAllMatching && props.contactTotal > selectionCount &&
        props.pageSelectedCount > 0 &&
        <button className="btn-ghost text-sm" onClick={props.onSelectAllMatching}>
          Select all {props.contactTotal} matching</button>}
      <div className="flex flex-wrap gap-2 ml-auto">
        {menus.map(m => <div key={m.id} className="relative">
          <button className={`btn-ghost text-sm flex items-center gap-1 ${m.danger ? "text-[#B91C1C]" : ""}`}
            aria-haspopup="menu" aria-expanded={menu === m.id}
            disabled={bulk.isPending}
            onClick={() => setMenu(menu === m.id ? null : m.id)}>
            {m.label} <ChevronDown size={14} /></button>
          {menu === m.id && <div role="menu"
            className="absolute right-0 mt-1 w-64 card p-1.5 shadow-lg z-30">
            {m.items.map(item => <button key={item.label} role="menuitem"
              disabled={item.disabled} title={item.title}
              className={`w-full text-left px-3 py-2 rounded-xl text-sm hover:bg-[#F0F2F1] disabled:opacity-45 disabled:cursor-not-allowed ${m.danger ? "text-[#B91C1C] font-semibold" : ""}`}
              onClick={item.onClick}>{item.label}</button>)}
            {m.items.some(i => i.disabled && i.title) &&
              <p className="px-3 py-1.5 text-xs text-[#777]">{singleBizNote}.</p>}
          </div>}
        </div>)}
        <button className="btn-ghost text-sm" onClick={props.onClear}>Clear</button>
      </div>
      {bulk.isPending && <span className="text-sm flex items-center gap-2" role="status">
        <Loader2 size={16} className="animate-spin" />
        Working on {selectionCount} contacts…</span>}
      {exportError && <span className="text-sm text-[#B91C1C]">{exportError}</span>}
    </div>
    {toast && <div className="card p-3 mt-2 text-sm shadow-sm" role="status">
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <span className="font-semibold">
            {DIALOG_TITLES[toast.action as DialogKind] || toast.action}:{" "}
            {toast.succeeded} done
            {toast.skipped ? `, ${toast.skipped} skipped` : ""}
            {toast.failed ? `, ${toast.failed} failed` : ""}
          </span>
          {Object.keys(toast.reasons).length > 0 && <div className="text-[#555] mt-0.5">
            {Object.entries(toast.reasons)
              .map(([r, n]) => `${humanReason(r)}: ${n}`).join(" · ")}</div>}
          {toast.groups.length > 1 && <div className="text-[#555] mt-0.5">
            {toast.groups.map(g =>
              `${g.business_name || g.business_id}: ${g.succeeded}/${g.requested}`).join(" · ")}</div>}
        </div>
        <button aria-label="Dismiss result" className="p-1 hover:bg-[#F0F2F1] rounded-full"
          onClick={() => setToast(null)}><X size={16} /></button>
      </div>
    </div>}
    {dialog && <BulkDialog
      kind={dialog} targetBiz={targetBiz} memberships={props.memberships}
      selectionCount={selectionCount} selectAllMatching={selectAllMatching}
      groupCounts={groupCounts} isAll={isAll}
      pending={bulk.isPending}
      error={bulk.error}
      onClose={() => setDialog(null)}
      onApply={params => bulk.mutate({ action: dialog, params })} />}
  </div>;
}

function BulkDialog(props: {
  kind: DialogKind; targetBiz: string | null;
  memberships: { business_id: string; business_name: string }[];
  selectionCount: number; selectAllMatching: boolean;
  groupCounts: [string, number][]; isAll: boolean;
  pending: boolean; error: unknown;
  onClose: () => void; onApply: (params: Record<string, unknown>) => void;
}) {
  const { kind, targetBiz, selectionCount } = props;
  const [value, setValue] = useState("");
  const [query, setQuery] = useState("");
  const [consentSource, setConsentSource] = useState("");
  const [pipelineId, setPipelineId] = useState("");
  const [stageId, setStageId] = useState("");
  const [skipOpen, setSkipOpen] = useState(true);
  const [dealTitle, setDealTitle] = useState("");
  const [confirmText, setConfirmText] = useState("");

  const isTag = kind === "add_tag" || kind === "remove_tag";
  const isList = kind === "add_list" || kind === "remove_list";
  // Tag/list options: the target business's, or the union of names across
  // businesses in All mode (applied by name, created per business).
  const optionBizIds = targetBiz ? [targetBiz]
    : props.memberships.map(m => m.business_id);
  const namedQueries = useQueries({
    queries: optionBizIds.map(bid => ({
      queryKey: [isTag ? "tags" : "lists", bid],
      queryFn: () => api.get<Named[]>(
        `/api/v1/businesses/${bid}/${isTag ? "tags" : "lists"}`),
      enabled: isTag || isList,
    })),
  });
  const namedOptions = useMemo(() => {
    const byName = new Map<string, Named>();
    for (const q of namedQueries)
      for (const o of q.data || [])
        if (!byName.has(o.name.toLowerCase())) byName.set(o.name.toLowerCase(), o);
    return [...byName.values()].sort((a, b) => a.name.localeCompare(b.name));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [namedQueries.map(q => q.dataUpdatedAt).join()]);
  const members = useQuery({ queryKey: ["members", targetBiz],
    queryFn: () => api.get<{ user_id: string; name: string }[]>(
      `/api/v1/businesses/${targetBiz}/members`),
    enabled: kind === "assign_owner" && Boolean(targetBiz) });
  const pipelines = useQuery({ queryKey: ["pipelines", targetBiz],
    queryFn: () => api.get<Pipeline[]>(`/api/v1/businesses/${targetBiz}/pipelines`),
    enabled: kind === "add_to_pipeline" && Boolean(targetBiz) });
  const automations = useQuery({ queryKey: ["automations", "list", targetBiz],
    queryFn: () => api.get<{ id: string; name: string; status: string }[]>(
      `/api/v1/businesses/${targetBiz}/automations`),
    enabled: kind === "enroll_automation" && Boolean(targetBiz) });
  const sequences = useQuery({ queryKey: ["email", targetBiz, "sequences"],
    queryFn: () => api.get<{ id: string; name: string; status: string }[]>(
      `/api/v1/businesses/${targetBiz}/email/sequences`),
    enabled: (kind === "enroll_sequence" || kind === "stop_sequence")
      && Boolean(targetBiz) });

  const pipeline = pipelines.data?.find(p => p.id === pipelineId)
    || pipelines.data?.find(p => p.status === "active") || pipelines.data?.[0];
  const openStages = (pipeline?.stages || []).filter(s => !s.is_won && !s.is_lost);
  const stage = openStages.find(s => s.id === stageId) || openStages[0];

  const needsTypeConfirm = kind === "delete" &&
    (props.selectAllMatching || selectionCount > DELETE_CONFIRM_THRESHOLD);
  const trimmedQuery = query.trim();
  const exactOption = namedOptions.find(
    o => o.name.toLowerCase() === trimmedQuery.toLowerCase());
  const filteredOptions = namedOptions.filter(o =>
    !trimmedQuery || o.name.toLowerCase().includes(trimmedQuery.toLowerCase()));

  const canApply = (() => {
    if (props.pending) return false;
    switch (kind) {
      case "add_tag": case "add_list": return Boolean(value || trimmedQuery);
      case "remove_tag": case "remove_list": return Boolean(value);
      case "set_lifecycle": case "set_email_status": return Boolean(value);
      case "set_consent":
        return Boolean(value) && (value !== "granted" || Boolean(consentSource.trim()));
      case "assign_owner": return Boolean(value);
      case "add_to_pipeline": return Boolean(pipeline && stage);
      case "enroll_automation": case "enroll_sequence": return Boolean(value);
      case "stop_sequence": return true; // empty value = all sequences
      case "delete":
        return !needsTypeConfirm || confirmText.trim() === String(selectionCount);
    }
  })();

  const apply = () => {
    const name = value || trimmedQuery;
    switch (kind) {
      case "add_tag": case "remove_tag":
        return props.onApply({ tag_name: name });
      case "add_list": case "remove_list":
        return props.onApply({ list_name: name });
      case "set_lifecycle": return props.onApply({ lifecycle_stage: value });
      case "set_email_status": return props.onApply({ email_status: value });
      case "set_consent": return props.onApply({
        consent_status: value,
        consent_source: consentSource.trim() || undefined });
      case "assign_owner": return props.onApply(
        value === "__clear__" ? { clear_owner: true } : { owner_user_id: value });
      case "add_to_pipeline": return props.onApply({
        pipeline_id: pipeline!.id, stage_id: stage!.id,
        skip_existing_open: skipOpen,
        deal_title: dealTitle.trim() || undefined });
      case "enroll_automation": return props.onApply({ automation_id: value });
      case "enroll_sequence": return props.onApply({ sequence_id: value });
      case "stop_sequence":
        return props.onApply(value ? { sequence_id: value } : {});
      case "delete": return props.onApply(
        needsTypeConfirm ? { confirm_count: selectionCount } : {});
    }
  };

  const selectField = (label: string, options: { value: string; label: string }[],
                       placeholder: string) => (
    <label className="block"><span className="block text-[13px] font-medium mb-1.5">{label}</span>
      <select className="input" value={value} onChange={e => setValue(e.target.value)}
        aria-label={label}>
        <option value="">{placeholder}</option>
        {options.map(o => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select></label>);

  return <div className="fixed inset-0 z-40 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={DIALOG_TITLES[kind]}>
    <div className="bg-white rounded-[20px] w-full max-w-md max-h-[90dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-1">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          {kind === "delete" && <Trash2 size={18} className="text-[#B91C1C]" />}
          {(isTag || isList) && <TagIcon size={18} />}
          {DIALOG_TITLES[kind]}</h2>
        <button onClick={props.onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>
      <p className="text-sm text-[#555] mb-4">
        Applies to {selectionCount} selected contact{selectionCount === 1 ? "" : "s"}
        {props.selectAllMatching ? " (all matching filters)" : ""}
        {props.isAll && props.groupCounts.length > 1
          ? ` — ${props.groupCounts.map(([n, c]) => `${n}: ${c}`).join(", ")}` : ""}.
      </p>
      {props.error ? <div className="text-sm text-[#B91C1C] bg-[#FEF2F2] rounded-xl px-3 py-2 mb-4">
        {props.error instanceof Error ? props.error.message : "Bulk action failed"}</div> : null}
      <div className="space-y-4">
        {(isTag || isList) && <>
          <label className="block">
            <span className="block text-[13px] font-medium mb-1.5">
              {isTag ? "Tag" : "List"}{kind.startsWith("add") ? " (search or create new)" : ""}</span>
            <input className="input" value={query} autoFocus
              placeholder={kind.startsWith("add")
                ? `Type to search or create a ${isTag ? "tag" : "list"}…`
                : `Search ${isTag ? "tags" : "lists"}…`}
              onChange={e => { setQuery(e.target.value); setValue(""); }} />
          </label>
          <div className="max-h-48 overflow-y-auto space-y-1" role="listbox"
            aria-label={isTag ? "Tags" : "Lists"}>
            {filteredOptions.map(o => <button key={o.name} role="option"
              aria-selected={value === o.name}
              className={`w-full text-left px-3 py-2 rounded-xl text-sm ${value === o.name ? "bg-[#E3FAF5] font-semibold" : "hover:bg-[#F0F2F1]"}`}
              onClick={() => { setValue(o.name); setQuery(o.name); }}>{o.name}</button>)}
            {!filteredOptions.length && <p className="text-sm text-[#777] px-1">
              {kind.startsWith("add")
                ? "No match — applying creates it." : "No match."}</p>}
          </div>
          {kind.startsWith("add") && trimmedQuery && !exactOption &&
            <p className="text-sm bg-[#E3FAF5] rounded-xl px-3 py-2">
              “{trimmedQuery}” will be created
              {props.isAll && !targetBiz ? " in each selected business" : ""} and applied.</p>}
        </>}
        {kind === "set_lifecycle" && selectField("Lifecycle stage",
          LIFECYCLES.map(l => ({ value: l, label: l })), "Choose stage…")}
        {kind === "set_email_status" && <>
          {selectField("Email status",
            EMAIL_STATUSES.map(s => ({ value: s, label: s })), "Choose status…")}
          <p className="text-sm text-[#555]">Unsubscribed/suppressed contacts
            can never be bulk-resubscribed; those are skipped and reported.
            Unsubscribing or suppressing also stops active sequences.</p>
        </>}
        {kind === "set_consent" && <>
          {selectField("Consent status",
            CONSENT_STATUSES.map(s => ({ value: s, label: s })), "Choose consent…")}
          {value === "granted" && <label className="block">
            <span className="block text-[13px] font-medium mb-1.5">Consent source (required)</span>
            <input className="input" value={consentSource}
              placeholder="e.g. signup form, event, contract"
              onChange={e => setConsentSource(e.target.value)} /></label>}
          <p className="text-sm text-[#555]">Withdrawing/denying consent
            unsubscribes and suppresses the contact. Granting is skipped for
            suppressed or unsubscribed contacts.</p>
        </>}
        {kind === "assign_owner" && selectField("Owner",
          [...(members.data || []).map(m => ({ value: m.user_id, label: m.name })),
           { value: "__clear__", label: "— Unassign owner —" }], "Choose owner…")}
        {kind === "add_to_pipeline" && <>
          <label className="block"><span className="block text-[13px] font-medium mb-1.5">Pipeline</span>
            <select className="input" value={pipeline?.id || ""} aria-label="Pipeline"
              onChange={e => { setPipelineId(e.target.value); setStageId(""); }}>
              {(pipelines.data || []).map(p =>
                <option key={p.id} value={p.id}>{p.name}</option>)}
            </select></label>
          <label className="block"><span className="block text-[13px] font-medium mb-1.5">Stage</span>
            <select className="input" value={stage?.id || ""} aria-label="Stage"
              onChange={e => setStageId(e.target.value)}>
              {openStages.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select></label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={skipOpen}
              onChange={e => setSkipOpen(e.target.checked)} />
            Skip contacts who already have an open deal in this pipeline</label>
          <label className="block"><span className="block text-[13px] font-medium mb-1.5">
            Deal title (optional, same for all)</span>
            <input className="input" value={dealTitle}
              placeholder="Default: “Contact — Pipeline”"
              onChange={e => setDealTitle(e.target.value)} /></label>
        </>}
        {kind === "enroll_automation" && selectField("Automation",
          (automations.data || []).filter(a => a.status !== "paused")
            .map(a => ({ value: a.id, label: `${a.name} (${a.status})` })),
          "Choose automation…")}
        {kind === "enroll_sequence" && <>
          {selectField("Sequence",
            (sequences.data || []).filter(s => s.status === "active")
              .map(s => ({ value: s.id, label: s.name })),
            "Choose active sequence…")}
          <p className="text-sm text-[#555]">Customers (if the sequence
            excludes them), suppressed/unsubscribed and already-enrolled
            contacts are skipped and reported.</p>
        </>}
        {kind === "stop_sequence" && selectField("Sequence",
          (sequences.data || []).map(s => ({ value: s.id, label: s.name })),
          "All sequences")}
        {kind === "delete" && <>
          <p className="text-sm">Contacts are soft-deleted in
            {props.isAll ? " each of their businesses" : " this business"} and
            removed from active sequences/automations. This can be undone
            per contact via restore.</p>
          {needsTypeConfirm && <label className="block">
            <span className="block text-[13px] font-medium mb-1.5">
              Type {selectionCount} to confirm</span>
            <input className="input" value={confirmText} autoFocus
              inputMode="numeric" aria-label="Type the count to confirm"
              onChange={e => setConfirmText(e.target.value)} /></label>}
        </>}
      </div>
      <div className="flex justify-end gap-2 mt-6">
        <button className="btn-ghost" onClick={props.onClose}>Cancel</button>
        <button className={kind === "delete"
            ? "btn-primary !bg-[#B91C1C]" : "btn-primary"}
          disabled={!canApply} onClick={apply}>
          {props.pending
            ? <span className="flex items-center gap-2">
                <Loader2 size={16} className="animate-spin" /> Working…</span>
            : kind === "delete" ? `Delete ${selectionCount}`
            : `Apply to ${selectionCount}`}</button>
      </div>
    </div>
  </div>;
}
