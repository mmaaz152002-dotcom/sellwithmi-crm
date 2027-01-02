import { CardGridSkeleton, TableSkeleton } from "../components/PageLoading";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Pause, Play, Plus, Trash2, X, Zap } from "lucide-react";
import { api, type Paginated } from "../lib/api";
import { useAuth } from "../lib/auth";
import AutomationCanvas from "../components/AutomationCanvas";
import type { Conditions } from "../lib/automationGraph";

type Step = { type: string; config: Record<string, unknown> };
type Automation = { id: string; name: string; description?: string; status: string;
  trigger_type: string; trigger_config: Record<string, unknown>;
  triggers?: { trigger_type: string; trigger_config: Record<string, unknown> }[];
  conditions: Conditions; steps: Step[];
  reentry_policy: string; cooldown_days: number; is_template: boolean;
  template_key?: string; source?: string; webhook_path: string;
  stats: { runs: number; completed: number; failed: number; waiting: number;
    goal_met?: number; enrollments: number } };
type Run = { id: string; automation_id: string; automation_name?: string; status: string;
  trigger_type: string; dry_run: boolean; error?: string; started_at?: string;
  steps?: { step_index: number; step_type: string; status: string; attempts: number;
    detail?: Record<string, unknown>; error?: string }[] };
type Template = { key: string; name: string; description: string; trigger_type: string };

const badge = (s: string) => ["active", "completed", "goal_met"].includes(s)
  ? "bg-[#E3FAF5] text-[#007A38]"
  : ["failed"].includes(s) ? "bg-[#FEE2E2] text-[#B91C1C]"
  : "bg-[#FEF3C7] text-[#92400E]";
const Badge = ({ s }: { s: string }) =>
  <span className={`inline-flex h-6 shrink-0 items-center whitespace-nowrap px-2.5
    rounded-full text-xs font-semibold capitalize ${badge(s)}`}>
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
        <button onClick={onClose} aria-label="Close" className="shrink-0 p-1.5 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}

export default function AutomationsPage() {
  const { businessId } = useAuth();
  const [tab, setTab] = useState<"list" | "templates" | "runs">("list");
  const [editing, setEditing] = useState<Automation | null | "new">(null);
  if (!businessId || businessId === "all")
    return <div className="card p-8 text-center">
      <Zap className="mx-auto text-[#00B14F]" size={32} />
      <h1 className="text-xl font-semibold mt-3">Select a business</h1>
      <p className="text-sm text-[#555] mt-1">Automations belong to one business.
        Choose Khutbif AI, Sellwithmi, or Agency Services in the switcher.</p></div>;
  return <div>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h1 className="text-[26px] font-semibold">Automations</h1>
        <p className="text-sm text-[#555]">Trigger → conditions → actions → delays.
          Every run is logged; test mode never changes real data.</p></div>
      <ProcessButtons businessId={businessId} />
    </div>
    <div className="flex gap-2 mt-5 flex-wrap">
      {(["list", "templates", "runs"] as const).map(t =>
        <button key={t} onClick={() => setTab(t)}
          className={tab === t ? "btn-primary capitalize" : "btn-ghost capitalize"}>
          {t === "list" ? "Automations" : t === "templates" ? "Template gallery" : "Run history"}
        </button>)}
    </div>
    {tab === "list" && <AutomationList businessId={businessId} onEdit={setEditing} />}
    {tab === "templates" && <Templates businessId={businessId}
      onCloned={(a) => { setTab("list"); setEditing(a); }} />}
    {tab === "runs" && <Runs businessId={businessId} />}
    {editing && <AutomationCanvas businessId={businessId}
      automation={editing === "new" ? null : editing}
      onClose={() => setEditing(null)} />}
  </div>;
}

function ProcessButtons({ businessId }: { businessId: string }) {
  const qc = useQueryClient(); const [msg, setMsg] = useState("");
  const run = useMutation({
    mutationFn: (path: string) => api.post<{ processed?: unknown[]; runs?: unknown[] }>(
      `/api/v1/businesses/${businessId}/automations/${path}`),
    onSuccess: (r, path) => {
      const n = (r.processed ?? r.runs ?? []).length;
      setMsg(path === "process-due"
        ? n ? `Resumed ${n} waiting enrollment${n === 1 ? "" : "s"}.`
            : "No waits were due."
        : n ? `Scans started ${n} run${n === 1 ? "" : "s"}.`
            : "Scans ran — nothing matched.");
      qc.invalidateQueries({ queryKey: ["automations"] }); },
    onError: (e) => setMsg(e instanceof Error ? e.message : "Failed") });
  return <div className="text-right">
    <div className="flex gap-2 flex-wrap justify-end">
      <button className="btn-ghost !px-3 text-[13px]" disabled={run.isPending}
        title="Resume enrollments whose wait finished (the worker also does this automatically)"
        onClick={() => run.mutate("process-due")}>Process due waits</button>
      <button className="btn-ghost !px-3 text-[13px]" disabled={run.isPending}
        title="Check trial-ending, renewal, overdue-invoice and no-reply triggers now"
        onClick={() => run.mutate("run-scans")}>Run scheduled scans</button>
    </div>
    {msg && <p className="text-xs text-[#555] mt-1 max-w-md" role="status">{msg}</p>}
  </div>;
}

const useAuto = <T,>(businessId: string, key: string, path: string) =>
  useQuery({ queryKey: ["automations", key, businessId],
    queryFn: () => api.get<T>(`/api/v1/businesses/${businessId}/${path}`) });

function AutomationList({ businessId, onEdit }: { businessId: string;
  onEdit: (a: Automation | "new") => void }) {
  const qc = useQueryClient();
  const list = useAuto<Automation[]>(businessId, "list", "automations");
  const [testFor, setTestFor] = useState<Automation | null>(null);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["automations"] });
  const [toggleErr, setToggleErr] = useState("");
  const toggle = useMutation({
    mutationFn: (a: Automation) => api.patch(`/api/v1/businesses/${businessId}/automations/${a.id}`,
      { status: a.status === "active" ? "paused" : "active" }),
    onSuccess: () => { setToggleErr(""); invalidate(); },
    onError: (e) => setToggleErr(e instanceof Error
      ? `Cannot publish yet: ${e.message} — open the builder to fix it.` : "Failed") });
  const clone = useMutation({
    mutationFn: (a: Automation) => api.post(`/api/v1/businesses/${businessId}/automations/${a.id}/clone`),
    onSuccess: () => { setToggleErr(""); invalidate(); },
    onError: (e) => setToggleErr(e instanceof Error ? e.message : "Clone failed") });
  const remove = useMutation({
    mutationFn: (a: Automation) => api.del(`/api/v1/businesses/${businessId}/automations/${a.id}`),
    onSuccess: () => { setToggleErr(""); invalidate(); },
    onError: (e) => setToggleErr(e instanceof Error ? e.message : "Delete failed") });
  if (list.isLoading) return <div className="mt-6"><TableSkeleton label="Loading automations" /></div>;
  if (list.error) return <p className="mt-6 text-sm text-[#B91C1C]">{String(list.error)}</p>;
  return <div className="mt-5">
    <button className="btn-primary" onClick={() => onEdit("new")}>
      <Plus size={16} /> New automation</button>
    {toggleErr && <p className="text-sm text-[#B91C1C] mt-3">{toggleErr}</p>}
    {!list.data?.length && <div className="card p-8 text-center mt-4">
      <p className="font-semibold">No automations yet</p>
      <p className="text-sm text-[#555]">Clone a template or build your first automation.</p></div>}
    <div className="grid gap-4 mt-4 md:grid-cols-2">
      {list.data?.map(a => <div key={a.id} className="card p-4 sm:p-5">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0"><p className="text-[15px] font-semibold leading-snug">{a.name}</p>
            <p className="text-xs leading-relaxed text-[#777] mt-1">
              Trigger{(a.triggers?.length || 1) > 1 ? "s (any of)" : ""}: {(a.triggers?.length
                ? a.triggers.map(t => t.trigger_type.replaceAll("_", " ")).join(" OR ")
                : a.trigger_type.replaceAll("_", " "))} · {a.steps.length} steps ·
              re-entry {a.reentry_policy}{a.is_template ? " · template (draft)" : ""}</p>
            {a.description && <p className="text-sm text-[#555] mt-2">{a.description}</p>}</div>
          <Badge s={a.status} />
        </div>
        <p className="text-xs leading-relaxed text-[#555] mt-3">
          Runs {a.stats.runs} · completed {a.stats.completed} · failed {a.stats.failed} ·
          waiting {a.stats.waiting} · goal met {a.stats.goal_met || 0} ·
          enrollments {a.stats.enrollments}</p>
        <div className="flex flex-wrap items-center gap-1.5 mt-4">
          {a.status === "active"
            ? <button className="btn-ghost !px-3 text-[13px]" disabled={toggle.isPending}
                onClick={() => toggle.mutate(a)}><Pause size={14} /> Pause</button>
            : <button className="btn-primary !px-3.5 text-[13px]" disabled={toggle.isPending}
                onClick={() => toggle.mutate(a)}><Play size={14} /> Activate</button>}
          <button className="btn-ghost !px-3 text-[13px]" onClick={() => onEdit(a)}>
            Open builder</button>
          <button className="btn-ghost !px-3 text-[13px]" onClick={() => setTestFor(a)}>
            Test / enroll</button>
          <button className="btn-ghost !px-3 text-[13px]" disabled={clone.isPending}
            onClick={() => clone.mutate(a)}><Copy size={14} /> Clone</button>
          <button className="btn-ghost ml-auto !border-transparent !px-2.5
              !text-[#B91C1C] hover:!bg-[#FEE2E2]"
            aria-label={`Delete ${a.name}`} title={`Delete ${a.name}`}
            disabled={remove.isPending}
            onClick={() => { if (confirm(`Delete ${a.name}?`)) remove.mutate(a); }}>
            <Trash2 size={15} /></button>
        </div>
      </div>)}
    </div>
    {testFor && <TestEnroll businessId={businessId} automation={testFor}
      onClose={() => setTestFor(null)} />}
  </div>;
}

function Templates({ businessId, onCloned }: { businessId: string;
  onCloned: (a: Automation) => void }) {
  const qc = useQueryClient();
  const meta = useAuto<{ templates: Template[] }>(businessId, "meta", "automations/meta");
  const clone = useMutation({
    mutationFn: (key: string) =>
      api.post<Automation>(`/api/v1/businesses/${businessId}/automations/templates/${key}/clone`),
    onSuccess: (a) => { qc.invalidateQueries({ queryKey: ["automations"] }); onCloned(a); } });
  if (meta.isLoading) return <div className="mt-6"><CardGridSkeleton cards={8} label="Loading templates" /></div>;
  if (meta.error) return <p className="mt-6 text-sm text-[#B91C1C]">
    Could not load templates. Reload the page to retry.</p>;
  if (!meta.data?.templates.length) return <div className="card p-8 text-center mt-5">
    <p className="font-semibold">No templates available</p></div>;
  return <div className="grid gap-4 mt-5 md:grid-cols-2">
    {clone.isError && <p className="text-sm text-[#B91C1C] md:col-span-2">
      {clone.error instanceof Error ? clone.error.message : "Clone failed"}</p>}
    {meta.data?.templates.map(t => <div key={t.key} className="card p-4 sm:p-5">
      <p className="text-[15px] font-semibold leading-snug">{t.name}</p>
      <p className="text-sm text-[#555] mt-1">{t.description}</p>
      <p className="text-xs text-[#777] mt-2">Trigger: {t.trigger_type.replaceAll("_", " ")} ·
        clones as draft and opens in the visual builder, never auto-active</p>
      <button className="btn-primary mt-4 !px-3.5 text-[13px]" disabled={clone.isPending}
        onClick={() => clone.mutate(t.key)}>Clone template</button>
    </div>)}
  </div>;
}

function Runs({ businessId }: { businessId: string }) {
  const runs = useAuto<Run[]>(businessId, "runs", "automation-runs?limit=100");
  const [open, setOpen] = useState<string | null>(null);
  if (runs.isLoading) return <div className="mt-6"><TableSkeleton label="Loading runs" /></div>;
  if (runs.error) return <p className="mt-6 text-sm text-[#B91C1C]">
    Could not load run history. Reload the page to retry.</p>;
  if (!runs.data?.length) return <div className="card p-8 text-center mt-5">
    <p className="font-semibold">No runs yet</p>
    <p className="text-sm text-[#555]">Activate an automation or use Test / enroll.</p></div>;
  return <div className="card mt-5 divide-y">
    {runs.data.map(r => <div key={r.id} className="p-4">
      <button className="w-full flex flex-wrap items-center gap-3 text-left"
        onClick={() => setOpen(open === r.id ? null : r.id)}>
        <Badge s={r.status} />
        <span className="font-semibold text-sm">{r.automation_name || r.automation_id}</span>
        <span className="text-xs text-[#777]">{r.trigger_type.replaceAll("_", " ")}
          {r.dry_run ? " · dry-run" : ""} · {r.started_at?.slice(0, 16).replace("T", " ")}</span>
        {r.error && <span className="text-xs text-[#B91C1C]">{r.error}</span>}
      </button>
      {open === r.id && <div className="mt-3 space-y-2">
        {r.steps?.map((s, i) => <div key={i} className="text-sm bg-[#F7FAF8] rounded-xl p-3">
          <Badge s={s.status} /> <strong>{s.step_type.replaceAll("_", " ")}</strong>
          <span className="text-xs text-[#777]"> attempts {s.attempts}</span>
          {s.detail && <pre className="text-xs mt-1 whitespace-pre-wrap break-all">
            {JSON.stringify(s.detail)}</pre>}
          {s.error && <p className="text-xs text-[#B91C1C] mt-1">{s.error}</p>}
        </div>)}
        {!r.steps?.length && <p className="text-sm text-[#555]">No step logs.</p>}
      </div>}
    </div>)}
  </div>;
}

function TestEnroll({ businessId, automation, onClose }: { businessId: string;
  automation: Automation; onClose: () => void }) {
  const [search, setSearch] = useState("");
  const contacts = useQuery({ queryKey: ["contacts", businessId, search],
    queryFn: async () => (await api.get<Paginated<{ id: string;
      name?: string; email?: string }>>(
      `/api/v1/businesses/${businessId}/contacts?page_size=100`
      + (search ? `&search=${encodeURIComponent(search)}` : ""))).items });
  const [contactId, setContactId] = useState("");
  const [result, setResult] = useState<Run | null>(null);
  const [err, setErr] = useState("");
  const run = useMutation({
    mutationFn: (dry: boolean) => api.post<Run>(
      `/api/v1/businesses/${businessId}/automations/${automation.id}/${dry ? "test-run" : "enroll"}`,
      { contact_business_id: contactId || null, dry_run: dry }),
    onSuccess: (r) => { setResult(r); setErr(""); },
    onError: (e) => setErr(e instanceof Error ? e.message : "Failed") });
  return <Modal title={`Test / enroll — ${automation.name}`} onClose={onClose}>
    <Field label="Search contacts">
      <input className="input" value={search} placeholder="Name or email…"
        onChange={e => setSearch(e.target.value)} /></Field>
    <Field label="Contact">
      <select className="input" value={contactId} onChange={e => setContactId(e.target.value)}>
        <option value="">No contact (context-free)</option>
        {contacts.data?.map(c =>
          <option key={c.id} value={c.id}>
            {c.name || c.email || c.id}{c.name && c.email ? ` (${c.email})` : ""}</option>)}
      </select></Field>
    {contacts.isError && <p className="text-sm text-[#B91C1C] mt-2">
      Could not load contacts.</p>}
    {!contacts.isLoading && !contacts.data?.length &&
      <p className="text-sm text-[#555] mt-2">No contacts match — dry-run
        still works without one, but contact steps will report
        “no contact in context”.</p>}
    <p className="text-xs text-[#555] mt-2">Dry-run logs would-do steps only — no tags,
      emails, deal moves, or notifications are created.</p>
    <div className="flex flex-wrap gap-2 mt-4">
      <button className="btn-primary !px-3.5 text-[13px]" disabled={run.isPending} onClick={() => run.mutate(true)}>
        Dry-run test</button>
      <button className="btn-ghost !px-3 text-[13px]" disabled={run.isPending || !contactId}
        title={contactId ? "" : "Pick a contact to enroll for real"}
        onClick={() => run.mutate(false)}>
        Enroll for real</button>
    </div>
    {err && <p className="text-sm text-[#B91C1C] mt-3">{err}</p>}
    {result && <div className="mt-4 space-y-2">
      <p className="text-sm">Run <Badge s={result.status} /> {result.error}</p>
      {result.steps?.map((s, i) => <div key={i} className="text-sm bg-[#F7FAF8] rounded-xl p-3">
        <Badge s={s.status} /> <strong>{s.step_type.replaceAll("_", " ")}</strong>
        {s.detail && <pre className="text-xs mt-1 whitespace-pre-wrap break-all">
          {JSON.stringify(s.detail)}</pre>}
        {s.error && <p className="text-xs text-[#B91C1C]">{s.error}</p>}
      </div>)}
    </div>}
  </Modal>;
}
