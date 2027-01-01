import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Copy, Pause, Play, Plus, Trash2, X, Zap } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";

type Step = { type: string; config: Record<string, any> };
type Automation = { id: string; name: string; description?: string; status: string;
  trigger_type: string; trigger_config: Record<string, any>;
  conditions: { match?: string; conditions?: any[] }; steps: Step[];
  reentry_policy: string; cooldown_days: number; is_template: boolean;
  template_key?: string; source?: string; webhook_path: string;
  stats: { runs: number; completed: number; failed: number; waiting: number; enrollments: number } };
type Run = { id: string; automation_id: string; automation_name?: string; status: string;
  trigger_type: string; dry_run: boolean; error?: string; started_at?: string;
  steps?: { step_index: number; step_type: string; status: string; attempts: number;
    detail?: any; error?: string }[] };
type Template = { key: string; name: string; description: string; trigger_type: string };

const badge = (s: string) => ["active", "completed"].includes(s)
  ? "bg-[#E3FAF5] text-[#007A38]"
  : ["failed"].includes(s) ? "bg-[#FEE2E2] text-[#B91C1C]"
  : "bg-[#FEF3C7] text-[#92400E]";
const Badge = ({ s }: { s: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${badge(s)}`}>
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
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button>
      </div>{children}
    </div></div>;
}

export default function AutomationsPage() {
  const { businessId } = useAuth();
  const [tab, setTab] = useState<"list" | "templates" | "runs">("list");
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
    {tab === "list" && <AutomationList businessId={businessId} />}
    {tab === "templates" && <Templates businessId={businessId} />}
    {tab === "runs" && <Runs businessId={businessId} />}
  </div>;
}

function ProcessButtons({ businessId }: { businessId: string }) {
  const qc = useQueryClient(); const [msg, setMsg] = useState("");
  const run = useMutation({
    mutationFn: (path: string) => api.post<any>(`/api/v1/businesses/${businessId}/automations/${path}`),
    onSuccess: (r) => { setMsg(JSON.stringify(r)); qc.invalidateQueries({ queryKey: ["automations"] }); },
    onError: (e) => setMsg(e instanceof Error ? e.message : "Failed") });
  return <div className="text-right">
    <div className="flex gap-2">
      <button className="btn-ghost" disabled={run.isPending}
        onClick={() => run.mutate("process-due")}>Process due waits</button>
      <button className="btn-ghost" disabled={run.isPending}
        onClick={() => run.mutate("run-scans")}>Run scheduled scans</button>
    </div>
    {msg && <p className="text-xs text-[#555] mt-1 max-w-md break-all">{msg}</p>}
  </div>;
}

const useAuto = <T,>(businessId: string, key: string, path: string) =>
  useQuery({ queryKey: ["automations", key, businessId],
    queryFn: () => api.get<T>(`/api/v1/businesses/${businessId}/${path}`) });

function AutomationList({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const list = useAuto<Automation[]>(businessId, "list", "automations");
  const [editing, setEditing] = useState<Automation | null | "new">(null);
  const [testFor, setTestFor] = useState<Automation | null>(null);
  const invalidate = () => qc.invalidateQueries({ queryKey: ["automations"] });
  const toggle = useMutation({
    mutationFn: (a: Automation) => api.patch(`/api/v1/businesses/${businessId}/automations/${a.id}`,
      { status: a.status === "active" ? "paused" : "active" }),
    onSuccess: invalidate });
  const clone = useMutation({
    mutationFn: (a: Automation) => api.post(`/api/v1/businesses/${businessId}/automations/${a.id}/clone`),
    onSuccess: invalidate });
  const remove = useMutation({
    mutationFn: (a: Automation) => api.del(`/api/v1/businesses/${businessId}/automations/${a.id}`),
    onSuccess: invalidate });
  if (list.isLoading) return <p className="mt-6 text-sm">Loading automations…</p>;
  if (list.error) return <p className="mt-6 text-sm text-[#B91C1C]">{String(list.error)}</p>;
  return <div className="mt-5">
    <button className="btn-primary flex items-center gap-1" onClick={() => setEditing("new")}>
      <Plus size={16} /> New automation</button>
    {!list.data?.length && <div className="card p-8 text-center mt-4">
      <p className="font-semibold">No automations yet</p>
      <p className="text-sm text-[#555]">Clone a template or build your first automation.</p></div>}
    <div className="grid gap-4 mt-4 md:grid-cols-2">
      {list.data?.map(a => <div key={a.id} className="card p-5">
        <div className="flex items-start justify-between gap-3">
          <div><p className="font-semibold">{a.name}</p>
            <p className="text-xs text-[#777] mt-1">
              Trigger: {a.trigger_type.replaceAll("_", " ")} · {a.steps.length} steps ·
              re-entry {a.reentry_policy}{a.is_template ? " · template (draft)" : ""}</p>
            {a.description && <p className="text-sm text-[#555] mt-2">{a.description}</p>}</div>
          <Badge s={a.status} />
        </div>
        <p className="text-xs text-[#555] mt-3">
          Runs {a.stats.runs} · completed {a.stats.completed} · failed {a.stats.failed} ·
          waiting {a.stats.waiting} · enrollments {a.stats.enrollments}</p>
        <div className="flex flex-wrap gap-2 mt-4">
          <button className="btn-ghost" onClick={() => toggle.mutate(a)}>
            {a.status === "active" ? <><Pause size={14} /> Pause</> : <><Play size={14} /> Activate</>}
          </button>
          <button className="btn-ghost" onClick={() => setEditing(a)}>Edit builder</button>
          <button className="btn-ghost" onClick={() => setTestFor(a)}>Test / enroll</button>
          <button className="btn-ghost" onClick={() => clone.mutate(a)}><Copy size={14} /> Clone</button>
          <button className="btn-ghost text-[#B91C1C]" aria-label={`Delete ${a.name}`}
            onClick={() => { if (confirm(`Delete ${a.name}?`)) remove.mutate(a); }}>
            <Trash2 size={14} /></button>
        </div>
      </div>)}
    </div>
    {editing && <Builder businessId={businessId}
      automation={editing === "new" ? null : editing}
      onClose={() => setEditing(null)} onSaved={() => { setEditing(null); invalidate(); }} />}
    {testFor && <TestEnroll businessId={businessId} automation={testFor}
      onClose={() => setTestFor(null)} />}
  </div>;
}

function Templates({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const meta = useAuto<{ templates: Template[] }>(businessId, "meta", "automations/meta");
  const clone = useMutation({
    mutationFn: (key: string) =>
      api.post(`/api/v1/businesses/${businessId}/automations/templates/${key}/clone`),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["automations"] }) });
  if (meta.isLoading) return <p className="mt-6 text-sm">Loading templates…</p>;
  return <div className="grid gap-4 mt-5 md:grid-cols-2">
    {meta.data?.templates.map(t => <div key={t.key} className="card p-5">
      <p className="font-semibold">{t.name}</p>
      <p className="text-sm text-[#555] mt-1">{t.description}</p>
      <p className="text-xs text-[#777] mt-2">Trigger: {t.trigger_type.replaceAll("_", " ")} ·
        clones as draft, never auto-active</p>
      <button className="btn-primary mt-4" disabled={clone.isPending}
        onClick={() => clone.mutate(t.key)}>Clone template</button>
    </div>)}
    {clone.isSuccess && <p className="text-sm text-[#007A38]">Template cloned as draft — see Automations tab.</p>}
  </div>;
}

function Runs({ businessId }: { businessId: string }) {
  const runs = useAuto<Run[]>(businessId, "runs", "automation-runs?limit=100");
  const [open, setOpen] = useState<string | null>(null);
  if (runs.isLoading) return <p className="mt-6 text-sm">Loading runs…</p>;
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
  const contacts = useQuery({ queryKey: ["contacts", businessId],
    queryFn: () => api.get<any[]>(`/api/v1/businesses/${businessId}/contacts`) });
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
    <Field label="Contact">
      <select className="input" value={contactId} onChange={e => setContactId(e.target.value)}>
        <option value="">No contact (context-free)</option>
        {contacts.data?.map((c: any) =>
          <option key={c.id} value={c.id}>{c.name || c.email || c.id}</option>)}
      </select></Field>
    <p className="text-xs text-[#555] mt-2">Dry-run logs would-do steps only — no tags,
      emails, deal moves, or notifications are created.</p>
    <div className="flex gap-2 mt-4">
      <button className="btn-primary" disabled={run.isPending} onClick={() => run.mutate(true)}>
        Dry-run test</button>
      <button className="btn-ghost" disabled={run.isPending} onClick={() => run.mutate(false)}>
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

const STEP_FIELDS: Record<string, [string, string][]> = {
  add_tag: [["tag_name", "Tag name"]], remove_tag: [["tag_name", "Tag name"]],
  add_list: [["list_name", "List name"]], remove_list: [["list_name", "List name"]],
  update_lifecycle: [["lifecycle_stage", "Lifecycle (lead/mql/sql/opportunity/customer)"]],
  update_score: [["delta", "Score delta (or set score below)"], ["score", "Set score"]],
  assign_owner: [["user_id", "Owner user ID"]],
  update_custom_field: [["key", "Custom field key"], ["value", "Value"]],
  create_deal: [["title", "Deal title"], ["pipeline_name", "Pipeline name"], ["stage_name", "Stage name"]],
  move_deal: [["stage_name", "Stage name"]],
  create_next_action: [["title", "Task title"], ["due_in_days", "Due in days"]],
  send_email: [["template_name", "Template name"]],
  enroll_sequence: [["sequence_name", "Sequence name"]],
  stop_sequence: [["sequence_name", "Sequence name (blank = all)"]],
  notify: [["title", "Title"], ["body", "Body"], ["target", "Target: owner/managers"]],
  wait: [["days", "Days"], ["hours", "Hours"]],
  webhook: [["url", "Webhook URL"], ["secret", "Signing secret"]],
  ai: [["task", "AI task (Phase 11)"]],
  branch: [],
};

function Builder({ businessId, automation, onClose, onSaved }: { businessId: string;
  automation: Automation | null; onClose: () => void; onSaved: () => void }) {
  const meta = useAuto<{ triggers: string[]; actions: string[] }>(
    businessId, "meta", "automations/meta");
  const [name, setName] = useState(automation?.name || "");
  const [description, setDescription] = useState(automation?.description || "");
  const [status, setStatus] = useState(automation?.status || "draft");
  const [trigger, setTrigger] = useState(automation?.trigger_type || "manual");
  const [triggerCfg, setTriggerCfg] = useState(JSON.stringify(automation?.trigger_config || {}, null, 1));
  const [match, setMatch] = useState(automation?.conditions.match || "all");
  const [conds, setConds] = useState<any[]>(automation?.conditions.conditions || []);
  const [steps, setSteps] = useState<Step[]>(automation?.steps || [{ type: "notify", config: { target: "owner", title: "" } }]);
  const [reentry, setReentry] = useState(automation?.reentry_policy || "always");
  const [cooldown, setCooldown] = useState(automation?.cooldown_days ?? 30);
  const [err, setErr] = useState("");
  const [secret, setSecret] = useState("");
  const save = useMutation({
    mutationFn: () => {
      let cfg: any;
      try { cfg = JSON.parse(triggerCfg || "{}"); }
      catch { throw new Error("Trigger config must be valid JSON"); }
      const body = { name, description, status, trigger_type: trigger, trigger_config: cfg,
        conditions: { match, conditions: conds }, steps, reentry_policy: reentry,
        cooldown_days: Number(cooldown) };
      return automation
        ? api.patch<any>(`/api/v1/businesses/${businessId}/automations/${automation.id}`, body)
        : api.post<any>(`/api/v1/businesses/${businessId}/automations`, body);
    },
    onSuccess: (r) => {
      if (r.webhook_secret) { setSecret(r.webhook_secret); setErr(""); }
      else onSaved();
    },
    onError: (e) => setErr(e instanceof Error ? e.message : "Save failed") });
  const move = (i: number, dir: number) => {
    const next = [...steps]; const j = i + dir;
    if (j < 0 || j >= next.length) return;
    [next[i], next[j]] = [next[j], next[i]]; setSteps(next);
  };
  return <Modal title={automation ? "Edit automation" : "New automation"} onClose={onClose}>
    <div className="space-y-4">
      <div className="grid md:grid-cols-2 gap-4">
        <Field label="Name"><input className="input" value={name}
          onChange={e => setName(e.target.value)} /></Field>
        <Field label="Status"><select className="input" value={status}
          onChange={e => setStatus(e.target.value)}>
          <option value="draft">Draft</option><option value="active">Active</option>
          <option value="paused">Paused</option></select></Field>
      </div>
      <Field label="Description"><input className="input" value={description}
        onChange={e => setDescription(e.target.value)} /></Field>
      <div className="grid md:grid-cols-2 gap-4">
        <Field label="Trigger"><select className="input" value={trigger}
          onChange={e => setTrigger(e.target.value)}>
          {(meta.data?.triggers || [trigger]).map(t =>
            <option key={t} value={t}>{t.replaceAll("_", " ")}</option>)}</select></Field>
        <Field label="Trigger config (JSON, e.g. {&quot;classification&quot;:&quot;interested&quot;})">
          <input className="input font-mono text-xs" value={triggerCfg}
            onChange={e => setTriggerCfg(e.target.value)} /></Field>
      </div>
      <div>
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-[#555]">Conditions</span>
          <select className="input !w-32" value={match} onChange={e => setMatch(e.target.value)}>
            <option value="all">Match all</option><option value="any">Match any</option></select>
          <button className="btn-ghost" onClick={() =>
            setConds([...conds, { field: "lead_score", op: "gte", value: 50 }])}>
            <Plus size={14} /> Condition</button>
        </div>
        {conds.map((c, i) => <div key={i} className="grid grid-cols-[1fr_110px_1fr_36px] gap-2 mt-2">
          <input className="input" value={c.field} placeholder="field (lifecycle_stage, lead_score, tag, stage_name, classification…)"
            onChange={e => setConds(conds.map((x, j) => j === i ? { ...x, field: e.target.value } : x))} />
          <select className="input" value={c.op}
            onChange={e => setConds(conds.map((x, j) => j === i ? { ...x, op: e.target.value } : x))}>
            {["eq", "ne", "gt", "gte", "lt", "lte", "contains", "in", "exists"].map(op =>
              <option key={op}>{op}</option>)}</select>
          <input className="input" value={String(c.value ?? "")} placeholder="value"
            onChange={e => setConds(conds.map((x, j) => j === i
              ? { ...x, value: isNaN(Number(e.target.value)) || e.target.value === "" ? e.target.value : Number(e.target.value) } : x))} />
          <button aria-label="Remove condition" onClick={() => setConds(conds.filter((_, j) => j !== i))}>
            <Trash2 size={16} /></button>
        </div>)}
      </div>
      <div>
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-[#555]">Steps</span>
          <select className="input !w-52" defaultValue="" onChange={e => {
            if (e.target.value) setSteps([...steps, { type: e.target.value, config: {} }]);
            e.target.value = ""; }}>
            <option value="">+ Add step…</option>
            {(meta.data?.actions || []).map(a =>
              <option key={a} value={a}>{a.replaceAll("_", " ")}</option>)}
          </select>
        </div>
        {steps.map((step, i) => <div key={i} className="border border-[#E5E7EB] rounded-2xl p-3 mt-2">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold bg-[#E3FAF5] text-[#007A38] rounded-full px-2 py-1">
              {i + 1}. {step.type.replaceAll("_", " ")}</span>
            <span className="flex-1" />
            <button aria-label="Move step up" onClick={() => move(i, -1)}><ArrowUp size={16} /></button>
            <button aria-label="Move step down" onClick={() => move(i, 1)}><ArrowDown size={16} /></button>
            <button aria-label="Remove step" onClick={() => setSteps(steps.filter((_, j) => j !== i))}>
              <Trash2 size={16} /></button>
          </div>
          {step.type === "branch"
            ? <Field label="Branch config JSON {conditions, then_steps, else_steps}">
                <textarea className="input !h-28 font-mono text-xs"
                  value={JSON.stringify(step.config, null, 1)}
                  onChange={e => {
                    try { const cfg = JSON.parse(e.target.value);
                      setSteps(steps.map((x, j) => j === i ? { ...x, config: cfg } : x)); }
                    catch { /* keep typing; save validates */ }
                  }} /></Field>
            : <div className="grid md:grid-cols-2 gap-3 mt-2">
                {(STEP_FIELDS[step.type] || []).map(([key, label]) =>
                  <Field key={key} label={label}>
                    <input className="input" value={String(step.config[key] ?? "")}
                      onChange={e => setSteps(steps.map((x, j) => j === i
                        ? { ...x, config: { ...x.config, [key]:
                            ["days", "hours", "due_in_days", "delta", "score"].includes(key)
                              ? Number(e.target.value) : e.target.value } } : x))} />
                  </Field>)}
                {step.type === "ai" && <p className="text-xs text-[#777]">
                  Reserved for Phase 11 OpenRouter — logged as no-op until then.</p>}
              </div>}
        </div>)}
      </div>
      <div className="grid md:grid-cols-2 gap-4">
        <Field label="Re-entry policy"><select className="input" value={reentry}
          onChange={e => setReentry(e.target.value)}>
          <option value="always">Always</option><option value="once">Once per contact</option>
          <option value="cooldown">Cooldown</option></select></Field>
        <Field label="Cooldown days"><input className="input" type="number" value={cooldown}
          onChange={e => setCooldown(Number(e.target.value))} /></Field>
      </div>
      {secret && <div className="bg-[#FEF3C7] rounded-2xl p-4 text-sm">
        <strong>Webhook secret (shown once):</strong>
        <code className="block break-all mt-1">{secret}</code>
        <span className="text-xs">POST to the automation webhook path with header
          X-Automation-Secret.</span>
        <button className="btn-primary mt-3" onClick={onSaved}>Done</button></div>}
      {err && <p className="text-sm text-[#B91C1C]">{err}</p>}
      <div className="flex gap-2">
        <button className="btn-primary" disabled={save.isPending || !name}
          onClick={() => save.mutate()}>Save automation</button>
        <button className="btn-ghost" onClick={onClose}>Cancel</button>
      </div>
    </div>
  </Modal>;
}
