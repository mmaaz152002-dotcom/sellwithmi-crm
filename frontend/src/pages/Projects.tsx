import { BoardSkeleton, CardGridSkeleton, TableSkeleton, SkeletonBlock } from "../components/PageLoading";
import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, CalendarDays, Check, ChevronLeft, ChevronRight,
  Clock, Download, FolderKanban, List, Paperclip, Play, Plus, Square,
  SquareKanban, Trash2, Upload, X } from "lucide-react";
import { api, type Member, type Paginated } from "../lib/api";
import { CURRENCIES, currencySymbol, hoursToMinutes, parseAmount, toMinor,
  validateManualMinutes, validateProjectForm, validateTaskForm,
  type FieldErrors } from "../lib/projectForms";
import { useAuth } from "../lib/auth";
import { money } from "./Pipeline";

export type Project = { id: string; business_id: string; business_name?: string;
  name: string; description?: string; status: string; color: string;
  owner_user_id?: string; owner_name?: string; contact_business_id?: string;
  company_id?: string; deal_id?: string; subscription_id?: string;
  start_at?: string; due_at?: string; budget_minutes: number;
  budget_amount_minor: number; hourly_rate_minor: number; cost_rate_minor: number;
  currency: string; source?: string;
  members: { user_id: string; name?: string; role: string }[];
  stages: { id: string; name: string; color: string; sort_order: number;
    is_done: boolean; task_count: number }[];
  task_total: number; task_done: number; progress_percent: number;
  tracked_seconds: number; tracked_minutes: number; estimate_minutes: number;
  overdue_tasks: number;
  profitability?: { finance_access?: boolean; collected_minor?: number;
    time_cost_minor?: number; expenses_minor?: number;
    billable_value_minor?: number; profit_minor?: number; currency?: string;
    tracked_seconds?: number; budget_minutes?: number; method?: string } };
export type Task = { id: string; business_id: string; business_name?: string;
  project_id?: string; project_name?: string; stage_id?: string; stage_name?: string;
  parent_task_id?: string; contact_business_id?: string; deal_id?: string;
  conversation_id?: string; title: string; description?: string; status: string;
  priority: string; start_at?: string; due_at?: string; estimate_minutes: number;
  labels: string[]; custom_fields: Record<string, unknown>;
  recurring_rule?: { freq: string; interval?: number } | null; source?: string;
  assignees: { user_id: string; name?: string }[];
  checklist_total: number; checklist_done: number; subtask_total: number;
  subtask_done: number; blocked_by: string[]; is_blocked: boolean;
  tracked_seconds: number; timer_running: boolean; overdue: boolean;
  checklist?: { id: string; title: string; is_done: boolean }[];
  subtasks?: Task[];
  dependencies?: { id: string; blocked_by_task_id: string; title?: string; status?: string }[];
  comments?: { id: string; author_name?: string; body: string; created_at: string }[];
  attachments?: { id: string; filename: string; content_type?: string;
    size_bytes: number; download_path: string; created_at: string }[];
  time_entries?: { id: string; user_name?: string; started_at: string;
    ended_at?: string; duration_seconds: number; is_running: boolean;
    billable: boolean; hourly_rate_minor: number; cost_rate_minor: number;
    currency: string; notes?: string; source?: string }[] };
type Template = { id: string; template_key: string; name: string;
  description?: string; stages: { name: string }[];
  tasks: { title: string; due_offset_days?: number }[] };
type Board = { project: Project; stages: (Project["stages"][number] &
  { tasks: Task[] })[]; unassigned_tasks: Task[] };

const badge = (s: string) => s === "done" || s === "active"
  ? "bg-[#E3FAF5] text-[#007A38]"
  : s === "on_hold" || s === "in_progress" ? "bg-[#FEF3C7] text-[#92400E]"
  : s === "archived" || s === "cancelled" ? "bg-[#F0F2F1] text-[#777]"
  : "bg-[#EEF2FF] text-[#3730A3]";
export const Badge = ({ s }: { s: string }) =>
  <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${badge(s)}`}>
    {s.replaceAll("_", " ")}</span>;
const prio = (p: string) => p === "urgent" ? "bg-[#FEE2E2] text-[#B91C1C]"
  : p === "high" ? "bg-[#FEF3C7] text-[#92400E]" : "bg-[#F0F2F1] text-[#555]";
const fmtDate = (v?: string) => v ? new Date(v).toLocaleDateString() : "—";
/* ISO (UTC) -> value for <input type=date|datetime-local> in local time.
 * Slicing the ISO string showed UTC wall-clock in a local input, so
 * editing a due time silently shifted it by the timezone offset. */
const pad = (n: number) => String(n).padStart(2, "0");
const localDateValue = (iso?: string) => {
  if (!iso) return "";
  const d = new Date(iso);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
};
const localDateTimeValue = (iso?: string) => {
  if (!iso) return "";
  const d = new Date(iso);
  return `${localDateValue(iso)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
const fmtDur = (sec: number) => sec >= 3600
  ? `${Math.floor(sec / 3600)}h ${Math.round(sec % 3600 / 60)}m`
  : `${Math.max(0, Math.round(sec / 60))}m`;
const errMsg = (e: unknown) => e instanceof Error ? e.message : "Something failed";
const Field = ({ label, error, children }: { label: string; error?: string;
  children: React.ReactNode }) =>
  <label className="block text-sm"><span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div>
    {error && <span className="block text-xs text-[#B91C1C] mt-1" role="alert">
      {error}</span>}</label>;

/** Destructive actions always confirm first (deletes used to fire on a
 * single click with no way back and, on failure, no message at all). */
function ConfirmDialog({ title, body, confirmLabel, pending, onCancel,
  onConfirm }: { title: string; body: string; confirmLabel: string;
  pending?: boolean; onCancel: () => void; onConfirm: () => void }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onCancel(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return <div className="fixed inset-0 z-40 bg-black/50 grid place-items-center p-4"
    role="alertdialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-md p-6">
      <h2 className="text-lg font-semibold">{title}</h2>
      <p className="text-sm text-[#555] mt-2">{body}</p>
      <div className="flex justify-end gap-2 mt-5">
        <button className="btn-ghost" onClick={onCancel} autoFocus>Cancel</button>
        <button className="btn-primary !bg-[#DC2626] hover:!bg-[#B91C1C]"
          disabled={pending} onClick={onConfirm}>
          {pending ? "Deleting…" : confirmLabel}</button>
      </div></div></div>;
}

export type Notice = { kind: "success" | "error"; text: string };
function NoticeToast({ notice, onClose }: { notice: Notice;
  onClose: () => void }) {
  useEffect(() => {
    const id = setTimeout(onClose, notice.kind === "error" ? 8000 : 4000);
    return () => clearTimeout(id);
  }, [notice, onClose]);
  return <div role={notice.kind === "error" ? "alert" : "status"}
    className={`fixed bottom-20 md:bottom-4 right-4 z-40 max-w-sm rounded-2xl px-4 py-3 text-sm shadow-lg flex gap-3 items-start ${
      notice.kind === "error" ? "bg-[#FEE2E2] text-[#B91C1C]"
      : "bg-[#2E2E2E] text-white"}`}>
    <span className="flex-1">{notice.text}</span>
    <button aria-label="Dismiss" onClick={onClose}><X size={16} /></button>
  </div>;
}
function Modal({ title, onClose, children }: { title: string; onClose: () => void;
  children: React.ReactNode }) {
  return <div className="fixed inset-0 z-30 bg-black/45 grid place-items-center p-4"
    role="dialog" aria-modal="true" aria-label={title}>
    <div className="bg-white rounded-[20px] w-full max-w-2xl max-h-[90dvh] overflow-y-auto p-6">
      <div className="flex items-center justify-between mb-4">
        <h2 className="text-lg font-semibold">{title}</h2>
        <button onClick={onClose} aria-label="Close" className="p-1 hover:bg-[#F0F2F1] rounded-full">
          <X size={20} /></button></div>{children}</div></div>;
}
const invalidateProjects = (qc: ReturnType<typeof useQueryClient>) => {
  qc.invalidateQueries({ queryKey: ["projects"] });
  qc.invalidateQueries({ queryKey: ["board"] });
  qc.invalidateQueries({ queryKey: ["tasks"] });
  qc.invalidateQueries({ queryKey: ["my-tasks"] });
  qc.invalidateQueries({ queryKey: ["calendar"] });
  qc.invalidateQueries({ queryKey: ["task"] });
};

export default function ProjectsPage() {
  const { businessId } = useAuth();
  const [tab, setTab] = useState<"projects" | "mine" | "calendar" | "templates">("projects");
  const [openProject, setOpenProject] = useState<{ businessId: string; id: string } | null>(null);
  const [openTask, setOpenTask] = useState<{ businessId: string; id: string } | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const all = !businessId || businessId === "all";
  return <div>
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div><h1 className="text-[26px] font-semibold">Projects &amp; tasks</h1>
        <p className="text-sm text-[#555]">Delivery boards, standalone CRM tasks,
          time tracking and project profitability.
          {all ? " Showing all businesses you can access." : ""}</p></div>
      <RunningTimer onTask={(bid, id) => setOpenTask({ businessId: bid, id })}
        onNotice={setNotice} />
    </div>
    <div className="flex gap-2 mt-5 flex-wrap">
      {([["projects", "Projects"], ["mine", "My Tasks"], ["calendar", "Calendar"],
        ["templates", "Templates"]] as const).map(([id, label]) =>
        <button key={id} onClick={() => { setTab(id); setOpenProject(null); }}
          className={tab === id && !openProject ? "btn-primary" : "btn-ghost"}>{label}</button>)}
    </div>
    {openProject
      ? <ProjectBoard businessId={openProject.businessId} projectId={openProject.id}
          onBack={() => setOpenProject(null)} onNotice={setNotice}
          onTask={id => setOpenTask({ businessId: openProject.businessId, id })} />
      : tab === "projects"
        ? <ProjectList businessId={all ? "all" : businessId}
            onOpen={(bid, id) => setOpenProject({ businessId: bid, id })}
            onTask={(bid, id) => setOpenTask({ businessId: bid, id })} />
        : tab === "mine"
          ? <MyTasks onTask={(bid, id) => setOpenTask({ businessId: bid, id })} />
          : tab === "calendar"
            ? <TaskCalendar onTask={(bid, id) => setOpenTask({ businessId: bid, id })} />
            : all
              ? <div className="card p-8 text-center mt-4">
                  <FolderKanban className="mx-auto text-[#00B14F]" size={32} />
                  <p className="text-sm text-[#555] mt-2">Templates belong to one
                    business. Select a business in the switcher to use them.</p></div>
              : <Templates businessId={businessId}
                  onOpen={id => setOpenProject({ businessId, id })} />}
    {openTask && <TaskDrawer businessId={openTask.businessId} taskId={openTask.id}
      onClose={() => setOpenTask(null)} onNotice={setNotice}
      onOpenTask={id => setOpenTask({ businessId: openTask.businessId, id })} />}
    {notice && <NoticeToast notice={notice} onClose={() => setNotice(null)} />}
  </div>;
}

type TimerEntry = { id: string; business_id: string; task_id?: string;
  task_title?: string; project_name?: string; started_at: string;
  duration_seconds: number };
function RunningTimer({ onTask, onNotice }: {
  onTask: (bid: string, id: string) => void;
  onNotice: (n: Notice) => void }) {
  const qc = useQueryClient();
  const [, setTick] = useState(0);
  const current = useQuery({ queryKey: ["timer-current"],
    queryFn: () => api.get<{ timer: TimerEntry | null }>(
      "/api/v1/time-entries/timer/current"),
    refetchInterval: 30000 });
  const t = current.data?.timer;
  useEffect(() => {
    if (!t) return;
    const id = setInterval(() => setTick(x => x + 1), 1000);
    return () => clearInterval(id);
  }, [t?.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const stop = useMutation({
    mutationFn: (bid: string) =>
      api.post(`/api/v1/businesses/${bid}/time-entries/timer/stop`),
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["timer-current"] });
      invalidateProjects(qc);
      onNotice({ kind: "success", text: "Timer stopped." }); },
    onError: e => onNotice({ kind: "error",
      text: `Could not stop timer: ${errMsg(e)}` }) });
  if (!t) return null;
  const seconds = Math.max(t.duration_seconds || 0,
    Math.floor((Date.now() - new Date(t.started_at).getTime()) / 1000));
  return <div className="flex items-center gap-2 bg-[#2E2E2E] text-white rounded-full px-4 py-2 text-sm max-w-full">
    <Clock size={16} className="text-[#00B14F] shrink-0" />
    <button className="truncate text-left" disabled={!t.task_id}
      onClick={() => t.task_id && onTask(t.business_id, t.task_id)}
      title={t.task_title || undefined}>
      Timer · {fmtDur(seconds)}
      {t.task_title ? ` · ${t.task_title}` : ""}</button>
    <button className="font-semibold text-[#7CF2B0] shrink-0"
      disabled={stop.isPending}
      onClick={() => stop.mutate(t.business_id)}>Stop</button></div>;
}

function ProjectList({ businessId, onOpen, onTask }: { businessId: string;
  onOpen: (bid: string, id: string) => void;
  onTask: (bid: string, id: string) => void }) {
  const { me } = useAuth();
  const all = businessId === "all";
  const [creating, setCreating] = useState(false);
  const [newTask, setNewTask] = useState(false);
  const [showFluent, setShowFluent] = useState(false);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  // In All Businesses, creating asks which business (was: dead-end text).
  const [createBusinessId, setCreateBusinessId] = useState("");
  const targetBusinessId = all ? createBusinessId : businessId;
  const projects = useQuery({ queryKey: ["projects", businessId, status],
    queryFn: () => api.get<Project[]>(all ? "/api/v1/projects"
      : `/api/v1/businesses/${businessId}/projects${status ? `?status=${status}` : ""}`) });
  const q = search.trim().toLowerCase();
  const rows = (projects.data || []).filter(p =>
    (!all || !status || p.status === status) &&
    (!q || p.name.toLowerCase().includes(q) ||
      (p.business_name || "").toLowerCase().includes(q) ||
      (p.owner_name || "").toLowerCase().includes(q)));
  const filtering = Boolean(status || q);
  return <div className="mt-4">
    <div className="flex flex-wrap gap-2 items-center mb-4">
      <input aria-label="Search projects" className="input !w-52 max-w-full"
        placeholder="Search projects…" value={search}
        onChange={e => setSearch(e.target.value)} />
      <select aria-label="Project status" className="input !w-auto" value={status}
        onChange={e => setStatus(e.target.value)}>
        <option value="">All statuses</option>
        {["planned", "active", "on_hold", "done", "archived"].map(s =>
          <option key={s} value={s}>{s.replaceAll("_", " ")}</option>)}
      </select>
      <span className="flex-1" />
      {!all && <button className="btn-ghost text-sm"
          onClick={() => setShowFluent(true)}>
          <Upload size={15} className="inline" /> Import FluentBoards</button>}
      {!all && <button className="btn-ghost text-sm" onClick={() => setNewTask(true)}>
          <Plus size={15} className="inline" /> New task</button>}
      <button className="btn-primary text-sm" onClick={() => setCreating(true)}>
        <Plus size={15} className="inline" /> New project</button>
    </div>
    {projects.isLoading && <CardGridSkeleton cards={8} label="Loading projects" />}
    {projects.error && <div className="card p-6 text-sm text-[#B91C1C]" role="alert">
      Could not load projects: {errMsg(projects.error)}{" "}
      <button className="font-semibold underline"
        onClick={() => projects.refetch()}>Retry</button></div>}
    {!projects.isLoading && !projects.error && !rows.length &&
      <div className="card p-10 text-center">
        <FolderKanban className="mx-auto text-[#00B14F]" size={34} />
        <h2 className="font-semibold mt-3">
          {filtering ? "No projects match" : "No projects yet"}</h2>
        <p className="text-sm text-[#555] mt-1">{filtering
          ? "Try a different search or status."
          : "Create one, start from a template, or create it from a won deal in the pipeline."}</p>
        {filtering
          ? <button className="btn-ghost text-sm mt-4"
              onClick={() => { setSearch(""); setStatus(""); }}>
              Clear filters</button>
          : <button className="btn-primary text-sm mt-4"
              onClick={() => setCreating(true)}>New project</button>}
      </div>}
    <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
      {rows.map(p => <button key={p.id} onClick={() => onOpen(p.business_id, p.id)}
        className="card p-5 text-left hover:border-[#00B14F] transition-colors">
        <div className="flex items-start justify-between gap-2">
          <span className="w-3 h-3 rounded-full mt-1 shrink-0" style={{ background: p.color }} />
          <span className="font-semibold flex-1 break-words">{p.name}</span><Badge s={p.status} /></div>
        <div className="text-xs text-[#777] mt-1">
          {[p.business_name, p.owner_name].filter(Boolean).join(" · ") || "No owner"}</div>
        <div className="mt-4 h-2 rounded-full bg-[#F0F2F1] overflow-hidden">
          <div className="h-full bg-[#00B14F]"
            style={{ width: `${Math.min(100, Math.max(0, p.progress_percent))}%` }} /></div>
        <div className="flex justify-between text-xs text-[#555] mt-1.5">
          <span>{p.task_done}/{p.task_total} tasks · {p.progress_percent}%</span>
          <span>Due {fmtDate(p.due_at)}</span></div>
        <div className="flex flex-wrap gap-2 mt-3 text-xs">
          <span className="bg-[#F0F2F1] rounded-full px-2.5 py-1">
            Tracked {fmtDur(p.tracked_seconds)}
            {p.budget_minutes ? ` / ${fmtDur(p.budget_minutes * 60)} budget` : ""}</span>
          {!!p.budget_amount_minor && <span className="bg-[#E3FAF5] text-[#007A38] rounded-full px-2.5 py-1 font-semibold">
            Budget {money(p.budget_amount_minor, p.currency)}</span>}
          {!!p.overdue_tasks && <span className="bg-[#FEE2E2] text-[#B91C1C] rounded-full px-2.5 py-1 font-semibold">
            {p.overdue_tasks} overdue</span>}
          <span className="bg-[#F0F2F1] rounded-full px-2.5 py-1">
            {(p.members || []).length} member{(p.members || []).length === 1 ? "" : "s"}</span>
        </div></button>)}
    </div>
    {creating && all && !targetBusinessId &&
      <Modal title="New project" onClose={() => setCreating(false)}>
        <Field label="Business">
          <select className="input" value={createBusinessId}
            onChange={e => setCreateBusinessId(e.target.value)}>
            <option value="">Select a business…</option>
            {me?.memberships.map(m =>
              <option key={m.business_id} value={m.business_id}>
                {m.business_name}</option>)}
          </select></Field>
        <p className="text-sm text-[#555] mt-3">Projects belong to one
          business. Pick where this project lives.</p>
      </Modal>}
    {creating && targetBusinessId && <ProjectForm businessId={targetBusinessId}
      onClose={() => { setCreating(false); setCreateBusinessId(""); }}
      onDone={id => { setCreating(false); setCreateBusinessId("");
        onOpen(targetBusinessId, id); }} />}
    {newTask && !all && <TaskForm businessId={businessId}
      onClose={() => setNewTask(false)}
      onDone={id => { setNewTask(false); onTask(businessId, id); }} />}
    {showFluent && !all && <Modal title="Import from FluentBoards"
      onClose={() => setShowFluent(false)}>
      <FluentBoardsImport businessId={businessId} /></Modal>}
  </div>;
}

type ContactOption = { id: string; name?: string; email?: string };
function ProjectForm({ businessId, project, onClose, onDone }: {
  businessId: string; project?: Project;
  onClose: () => void; onDone: (id: string) => void }) {
  const qc = useQueryClient();
  const { me } = useAuth();
  const editing = Boolean(project);
  const members = useQuery({ queryKey: ["members", businessId],
    queryFn: () => api.members(businessId) });
  const contacts = useQuery({ queryKey: ["contacts", businessId],
    queryFn: async () => (await api.get<Paginated<ContactOption>>(
      `/api/v1/businesses/${businessId}/contacts?page_size=100`)).items });
  const businessCurrency = me?.memberships.find(
    m => m.business_id === businessId)?.currency || "EUR";
  const [f, setF] = useState({
    name: project?.name || "", description: project?.description || "",
    status: project?.status || "planned",
    start_at: localDateValue(project?.start_at),
    due_at: localDateValue(project?.due_at),
    budget_hours: project?.budget_minutes
      ? String(project.budget_minutes / 60) : "",
    budget_amount: project?.budget_amount_minor
      ? String(project.budget_amount_minor / 100) : "",
    hourly: project?.hourly_rate_minor
      ? String(project.hourly_rate_minor / 100) : "",
    cost: project?.cost_rate_minor ? String(project.cost_rate_minor / 100) : "",
    owner_user_id: project?.owner_user_id || "",
    contact_business_id: project?.contact_business_id || "",
    color: project?.color || "#00B14F",
    currency: project?.currency || businessCurrency,
    member_user_ids: (project?.members || []).map(m => m.user_id) });
  const [errors, setErrors] = useState<FieldErrors>({});
  const set = (k: string, v: string) => setF({ ...f, [k]: v });
  const save = useMutation({
    mutationFn: () => {
      const body = {
        name: f.name.trim(), description: f.description || null,
        status: f.status, color: f.color, currency: f.currency,
        owner_user_id: editing ? (f.owner_user_id || null)
          : (f.owner_user_id || undefined),
        member_user_ids: f.member_user_ids,
        contact_business_id: f.contact_business_id || null,
        start_at: f.start_at ? new Date(f.start_at).toISOString() : null,
        due_at: f.due_at ? new Date(f.due_at).toISOString() : null,
        budget_minutes: hoursToMinutes(parseAmount(f.budget_hours, "").value),
        budget_amount_minor: toMinor(parseAmount(f.budget_amount, "").value),
        hourly_rate_minor: toMinor(parseAmount(f.hourly, "").value),
        cost_rate_minor: toMinor(parseAmount(f.cost, "").value) };
      return editing
        ? api.patch<Project>(
            `/api/v1/businesses/${businessId}/projects/${project!.id}`, body)
        : api.post<Project>(`/api/v1/businesses/${businessId}/projects`, body);
    },
    onSuccess: p => { invalidateProjects(qc); onDone(p.id); } });
  const submit = () => {
    const found = validateProjectForm(f);
    setErrors(found);
    if (!Object.keys(found).length) save.mutate();
  };
  const sym = currencySymbol(f.currency);
  return <Modal title={editing ? "Edit project" : "New project"} onClose={onClose}>
    <div className="grid sm:grid-cols-2 gap-3">
      <Field label="Name *" error={errors.name}>
        <input className="input" value={f.name} autoFocus
          onChange={e => set("name", e.target.value)} /></Field>
      <Field label="Status"><select className="input" value={f.status}
        onChange={e => set("status", e.target.value)}>
        {["planned", "active", "on_hold", "done", "archived"].map(s =>
          <option key={s} value={s}>{s.replaceAll("_", " ")}</option>)}</select></Field>
      <Field label="Owner"><select className="input" value={f.owner_user_id}
        onChange={e => set("owner_user_id", e.target.value)}>
        <option value="">{editing ? "No owner" : "Me"}</option>
        {members.data?.map((m: Member) =>
          <option key={m.user_id} value={m.user_id}>{m.name}</option>)}</select>
        {members.error && <span className="block text-xs text-[#B91C1C] mt-1">
          Could not load members: {errMsg(members.error)}</span>}</Field>
      <Field label="Contact (optional)"><select className="input"
        value={f.contact_business_id}
        onChange={e => set("contact_business_id", e.target.value)}>
        <option value="">None</option>
        {contacts.data?.map(c =>
          <option key={c.id} value={c.id}>{c.name || c.email}</option>)}</select>
        {contacts.error && <span className="block text-xs text-[#B91C1C] mt-1">
          Could not load contacts: {errMsg(contacts.error)}</span>}</Field>
      <Field label="Start date"><input type="date" className="input"
        value={f.start_at} onChange={e => set("start_at", e.target.value)} /></Field>
      <Field label="Due date" error={errors.due_at}>
        <input type="date" className="input" value={f.due_at}
          onChange={e => set("due_at", e.target.value)} /></Field>
      <Field label="Currency"><select className="input" value={f.currency}
        onChange={e => set("currency", e.target.value)}>
        {CURRENCIES.map(c => <option key={c} value={c}>{c}</option>)}
        {!CURRENCIES.includes(f.currency as typeof CURRENCIES[number]) &&
          <option value={f.currency}>{f.currency}</option>}
      </select></Field>
      <Field label="Color"><input type="color" className="input !p-1"
        value={f.color} onChange={e => set("color", e.target.value)} /></Field>
      <Field label="Budget hours" error={errors.budget_hours}>
        <input type="number" min="0" step="0.5" className="input"
          value={f.budget_hours}
          onChange={e => set("budget_hours", e.target.value)} /></Field>
      <Field label={`Budget amount (${sym})`} error={errors.budget_amount}>
        <input type="number" min="0" step="any" className="input"
          value={f.budget_amount}
          onChange={e => set("budget_amount", e.target.value)} /></Field>
      <Field label={`Hourly rate (${sym})`} error={errors.hourly}>
        <input type="number" min="0" step="any" className="input"
          value={f.hourly} onChange={e => set("hourly", e.target.value)} /></Field>
      <Field label={`Cost rate (${sym}/h)`} error={errors.cost}>
        <input type="number" min="0" step="any" className="input"
          value={f.cost} onChange={e => set("cost", e.target.value)} /></Field>
    </div>
    <div className="mt-3"><Field label="Description">
      <textarea className="input !h-20 py-2" value={f.description}
        onChange={e => set("description", e.target.value)} /></Field></div>
    <div className="mt-3 text-sm">
      <span className="font-semibold text-[#555]">Members</span>
      <div className="flex flex-wrap gap-2 mt-1.5">
        {members.data?.map((m: Member) => {
          const on = f.member_user_ids.includes(m.user_id);
          return <button key={m.user_id} type="button"
            aria-pressed={on}
            onClick={() => setF({ ...f, member_user_ids: on
              ? f.member_user_ids.filter(x => x !== m.user_id)
              : [...f.member_user_ids, m.user_id] })}
            className={on ? "btn-primary !py-1.5 text-sm"
              : "btn-ghost !py-1.5 text-sm"}>{m.name}</button>; })}
        {members.isLoading &&
          <span className="text-xs text-[#777]">Loading members…</span>}
      </div>
      <p className="text-xs text-[#777] mt-1.5">The owner is always kept
        as a member.</p>
    </div>
    {save.error && <p className="text-sm text-[#B91C1C] mt-3" role="alert">
      {errMsg(save.error)}</p>}
    <div className="flex justify-end gap-2 mt-5">
      <button className="btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn-primary" disabled={save.isPending} onClick={submit}>
        {save.isPending ? "Saving…"
          : editing ? "Save changes" : "Create project"}</button></div>
  </Modal>;
}

function TaskForm({ businessId, projectId, stageId, onClose, onDone }: {
  businessId: string; projectId?: string; stageId?: string;
  onClose: () => void; onDone: (id: string) => void }) {
  const qc = useQueryClient();
  const members = useQuery({ queryKey: ["members", businessId],
    queryFn: () => api.members(businessId) });
  const [f, setF] = useState({ title: "", description: "", priority: "normal",
    due_at: "", estimate_minutes: "", labels: "", assignee_ids: [] as string[],
    recurring: "" });
  const [errors, setErrors] = useState<FieldErrors>({});
  const create = useMutation({
    mutationFn: () => api.post<Task>(`/api/v1/businesses/${businessId}/tasks`, {
      title: f.title.trim(), description: f.description || undefined,
      project_id: projectId, stage_id: stageId, priority: f.priority,
      due_at: f.due_at ? new Date(f.due_at).toISOString() : undefined,
      estimate_minutes: Number(f.estimate_minutes || 0),
      labels: f.labels.split(",").map(x => x.trim()).filter(Boolean),
      assignee_ids: f.assignee_ids,
      recurring_rule: f.recurring ? { freq: f.recurring, interval: 1 } : undefined }),
    onSuccess: t => { invalidateProjects(qc); onDone(t.id); } });
  const submit = () => {
    const found = validateTaskForm(f);
    setErrors(found);
    if (!Object.keys(found).length) create.mutate();
  };
  return <Modal title={projectId ? "New project task" : "New task"} onClose={onClose}>
    <div className="grid sm:grid-cols-2 gap-3">
      <Field label="Title *" error={errors.title}><input className="input" autoFocus value={f.title}
        onChange={e => setF({ ...f, title: e.target.value })} /></Field>
      <Field label="Priority"><select className="input" value={f.priority}
        onChange={e => setF({ ...f, priority: e.target.value })}>
        {["low", "normal", "high", "urgent"].map(p =>
          <option key={p} value={p}>{p}</option>)}</select></Field>
      <Field label="Due" error={errors.due_at}><input type="datetime-local" className="input" value={f.due_at}
        onChange={e => setF({ ...f, due_at: e.target.value })} /></Field>
      <Field label="Estimate (minutes)" error={errors.estimate_minutes}>
        <input type="number" min="0" step="1" className="input"
        value={f.estimate_minutes}
        onChange={e => setF({ ...f, estimate_minutes: e.target.value })} /></Field>
      <Field label="Labels (comma separated)"><input className="input" value={f.labels}
        onChange={e => setF({ ...f, labels: e.target.value })} /></Field>
      <Field label="Recurring"><select className="input" value={f.recurring}
        onChange={e => setF({ ...f, recurring: e.target.value })}>
        <option value="">Does not repeat</option>
        {["daily", "weekly", "monthly"].map(r =>
          <option key={r} value={r}>{r}</option>)}</select></Field>
    </div>
    <div className="mt-3"><Field label="Description">
      <textarea className="input !h-20 py-2" value={f.description}
        onChange={e => setF({ ...f, description: e.target.value })} /></Field></div>
    <div className="mt-3 text-sm"><span className="font-semibold text-[#555]">Assignees</span>
      <div className="flex flex-wrap gap-2 mt-1.5">
        {members.data?.map((m: Member) => {
          const on = f.assignee_ids.includes(m.user_id);
          return <button key={m.user_id} onClick={() => setF({ ...f,
            assignee_ids: on ? f.assignee_ids.filter(x => x !== m.user_id)
              : [...f.assignee_ids, m.user_id] })}
            className={on ? "btn-primary !py-1.5 text-sm" : "btn-ghost !py-1.5 text-sm"}>
            {m.name}</button>; })}
      </div>
      {members.error && <p className="text-xs text-[#B91C1C] mt-1">
        Could not load members: {errMsg(members.error)}</p>}</div>
    {create.error && <p className="text-sm text-[#B91C1C] mt-3" role="alert">
      {errMsg(create.error)}</p>}
    <div className="flex justify-end gap-2 mt-5">
      <button className="btn-ghost" onClick={onClose}>Cancel</button>
      <button className="btn-primary" disabled={create.isPending}
        onClick={submit}>{create.isPending ? "Creating…" : "Create task"}</button></div>
  </Modal>;
}

function TaskCard({ task, onOpen }: { task: Task; onOpen: () => void }) {
  return <button draggable
    onDragStart={e => e.dataTransfer.setData("text/task-id", task.id)}
    onClick={onOpen}
    className="w-full text-left bg-white border border-[#E5E7EB] rounded-2xl p-3.5 hover:border-[#00B14F] transition-colors">
    <div className="font-medium text-sm leading-snug">{task.title}</div>
    <div className="flex flex-wrap gap-1.5 mt-2 text-[11px]">
      <span className={`px-2 py-0.5 rounded-full font-semibold capitalize ${prio(task.priority)}`}>
        {task.priority}</span>
      {task.is_blocked && <span className="px-2 py-0.5 rounded-full font-semibold bg-[#FEE2E2] text-[#B91C1C]">Blocked</span>}
      {task.timer_running && <span className="px-2 py-0.5 rounded-full font-semibold bg-[#2E2E2E] text-white">Timer on</span>}
      {(task.labels || []).map(l => <span key={l} className="px-2 py-0.5 rounded-full bg-[#E3FAF5] text-[#007A38] font-semibold">{l}</span>)}
    </div>
    <div className="flex flex-wrap gap-x-3 gap-y-1 mt-2 text-xs text-[#777]">
      {task.due_at && <span className={task.overdue ? "text-[#B91C1C] font-semibold" : ""}>
        Due {fmtDate(task.due_at)}{task.overdue ? " · overdue" : ""}</span>}
      {!!task.checklist_total && <span>Checklist {task.checklist_done}/{task.checklist_total}</span>}
      {!!task.subtask_total && <span>Subtasks {task.subtask_done}/{task.subtask_total}</span>}
      {!!task.tracked_seconds && <span>{fmtDur(task.tracked_seconds)} tracked</span>}
      {(task.assignees || []).length > 0 &&
        <span>{task.assignees.map(a => a.name).filter(Boolean).join(", ")}</span>}
    </div>
  </button>;
}

function ProjectBoard({ businessId, projectId, onBack, onTask, onNotice }: {
  businessId: string; projectId: string; onBack: () => void;
  onTask: (id: string) => void; onNotice: (n: Notice) => void }) {
  const qc = useQueryClient();
  const [view, setView] = useState<"board" | "list">("board");
  const [adding, setAdding] = useState<string | null>(null);
  const [stagesOpen, setStagesOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [search, setSearch] = useState("");
  const [dragOver, setDragOver] = useState<string | null>(null);
  const board = useQuery({ queryKey: ["board", businessId, projectId],
    queryFn: () => api.get<Board>(
      `/api/v1/businesses/${businessId}/projects/${projectId}/board`) });
  const boardKey = ["board", businessId, projectId];
  const move = useMutation({
    mutationFn: ({ taskId, stageId }: { taskId: string; stageId: string }) =>
      api.post(`/api/v1/businesses/${businessId}/tasks/${taskId}/move`,
        { stage_id: stageId }),
    // Optimistic: card follows the drop immediately; a failed move
    // rolls the board back and says why (was: card snapped back
    // after a delay, or silently stayed wrong until refetch).
    onMutate: async ({ taskId, stageId }) => {
      await qc.cancelQueries({ queryKey: boardKey });
      const previous = qc.getQueryData<Board>(boardKey);
      if (previous) {
        const task = previous.stages.flatMap(st => st.tasks)
          .concat(previous.unassigned_tasks).find(t => t.id === taskId);
        if (task) qc.setQueryData<Board>(boardKey, {
          ...previous,
          stages: previous.stages.map(st => ({ ...st,
            tasks: st.id === stageId
              ? [...st.tasks.filter(t => t.id !== taskId),
                 { ...task, stage_id: stageId, stage_name: st.name }]
              : st.tasks.filter(t => t.id !== taskId) })),
          unassigned_tasks: previous.unassigned_tasks
            .filter(t => t.id !== taskId) });
      }
      return { previous };
    },
    onError: (e, _vars, ctx) => {
      if (ctx?.previous) qc.setQueryData(boardKey, ctx.previous);
      onNotice({ kind: "error",
        text: `Could not move task: ${errMsg(e)}` });
    },
    onSettled: () => invalidateProjects(qc) });
  const patchProject = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.patch(`/api/v1/businesses/${businessId}/projects/${projectId}`, body),
    onSuccess: () => invalidateProjects(qc),
    onError: e => onNotice({ kind: "error",
      text: `Could not update project: ${errMsg(e)}` }) });
  const deleteProject = useMutation({
    mutationFn: () => api.del<{ deleted_tasks: number }>(
      `/api/v1/businesses/${businessId}/projects/${projectId}`),
    onSuccess: r => { invalidateProjects(qc); setConfirmDelete(false);
      onNotice({ kind: "success",
        text: `Project deleted${r.deleted_tasks
          ? ` with its ${r.deleted_tasks} task${r.deleted_tasks === 1 ? "" : "s"}` : ""}.` });
      onBack(); },
    onError: e => onNotice({ kind: "error",
      text: `Could not delete project: ${errMsg(e)}` }) });
  if (board.isLoading) return <div className="mt-4"><BoardSkeleton label="Loading board" /></div>;
  if (board.error || !board.data)
    return <div className="card p-6 mt-4 text-sm text-[#B91C1C]" role="alert">
      Could not load this project: {errMsg(board.error)}{" "}
      <button className="font-semibold underline"
        onClick={() => board.refetch()}>Retry</button>{" "}
      <button className="font-semibold underline" onClick={onBack}>
        Back to projects</button></div>;
  const p = board.data.project;
  const prof = p.profitability;
  const q = search.trim().toLowerCase();
  const matches = (t: Task) => !q || t.title.toLowerCase().includes(q) ||
    (t.labels || []).some(l => l.toLowerCase().includes(q));
  const allTasks = board.data.stages.flatMap(s => s.tasks)
    .concat(board.data.unassigned_tasks).filter(matches);
  return <div className="mt-4">
    <button className="btn-ghost text-sm" onClick={onBack}>
      <ChevronLeft size={15} className="inline" /> All projects</button>
    <div className="card p-5 mt-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-xl font-semibold flex items-center gap-2">
            <span className="w-3 h-3 rounded-full" style={{ background: p.color }} />{p.name}</h2>
          <p className="text-sm text-[#555] mt-1">
            {[p.business_name, p.owner_name && `Owner ${p.owner_name}`,
              `Due ${fmtDate(p.due_at)}`].filter(Boolean).join(" · ")}</p>
          {p.description && <p className="text-sm text-[#555] mt-1 max-w-2xl">{p.description}</p>}
        </div>
        <div className="flex flex-wrap gap-2 items-center">
          <Badge s={p.status} />
          <select aria-label="Project status" className="input !w-auto !h-9 text-sm"
            value={p.status} onChange={e => patchProject.mutate({ status: e.target.value })}>
            {["planned", "active", "on_hold", "done", "archived"].map(s =>
              <option key={s} value={s}>{s.replaceAll("_", " ")}</option>)}</select>
          <button className="btn-ghost text-sm" onClick={() => setStagesOpen(true)}>Stages</button>
          <button className="btn-ghost text-sm" onClick={() => setEditing(true)}>Edit</button>
          <button className="btn-ghost text-sm text-[#B91C1C]"
            onClick={() => setConfirmDelete(true)}>
            <Trash2 size={15} className="inline" /> Delete</button>
          <button className="btn-primary text-sm" onClick={() => setAdding("")}>
            <Plus size={15} className="inline" /> Task</button>
        </div>
      </div>
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3 mt-4 text-sm">
        <div className="bg-[#F7F7F7] rounded-2xl p-3"><div className="text-xs text-[#777] font-semibold">PROGRESS</div>
          <div className="font-semibold mt-0.5">{p.task_done}/{p.task_total} · {p.progress_percent}%</div></div>
        <div className="bg-[#F7F7F7] rounded-2xl p-3"><div className="text-xs text-[#777] font-semibold">TIME</div>
          <div className="font-semibold mt-0.5">{fmtDur(p.tracked_seconds)}
            {p.budget_minutes ? ` / ${fmtDur(p.budget_minutes * 60)}` : ""}</div></div>
        {prof?.finance_access ? <>
          <div className="bg-[#F7F7F7] rounded-2xl p-3"><div className="text-xs text-[#777] font-semibold">COLLECTED</div>
            <div className="font-semibold mt-0.5">{money(prof.collected_minor || 0, prof.currency || p.currency)}</div></div>
          <div className="bg-[#F7F7F7] rounded-2xl p-3"><div className="text-xs text-[#777] font-semibold">TIME COST + EXPENSES</div>
            <div className="font-semibold mt-0.5">{money((prof.time_cost_minor || 0) + (prof.expenses_minor || 0), prof.currency || p.currency)}</div></div>
          <div className="bg-[#E3FAF5] rounded-2xl p-3"><div className="text-xs text-[#007A38] font-semibold">PROFIT</div>
            <div className="font-semibold mt-0.5">{money(prof.profit_minor || 0, prof.currency || p.currency)}</div></div>
        </> : <div className="bg-[#F7F7F7] rounded-2xl p-3 lg:col-span-3">
          <div className="text-xs text-[#777] font-semibold">PROFITABILITY</div>
          <div className="text-[#555] mt-0.5">Money figures need finance access.</div></div>}
      </div>
      {!!(p.members || []).length && <div className="flex flex-wrap gap-1.5 mt-3 text-xs">
        {p.members.map(m => <span key={m.user_id}
          className="bg-[#F0F2F1] rounded-full px-2.5 py-1">{m.name} · {m.role}</span>)}</div>}
    </div>
    <div className="flex flex-wrap gap-2 mt-4 items-center">
      <input aria-label="Search tasks" className="input !w-52 max-w-full"
        placeholder="Search tasks…" value={search}
        onChange={e => setSearch(e.target.value)} />
      <button onClick={() => setView("board")}
        className={view === "board" ? "btn-primary text-sm" : "btn-ghost text-sm"}>
        <SquareKanban size={15} className="inline" /> Board</button>
      <button onClick={() => setView("list")}
        className={view === "list" ? "btn-primary text-sm" : "btn-ghost text-sm"}>
        <List size={15} className="inline" /> List</button>
    </div>
    {view === "board"
      ? <div className="flex gap-4 mt-4 overflow-x-auto pb-4 items-start">
          {board.data.stages.map(stage =>
            <section key={stage.id}
              onDragOver={e => { e.preventDefault(); setDragOver(stage.id); }}
              onDragLeave={() => setDragOver(null)}
              onDrop={e => { e.preventDefault(); setDragOver(null);
                const taskId = e.dataTransfer.getData("text/task-id");
                if (taskId) move.mutate({ taskId, stageId: stage.id }); }}
              className={`w-[85vw] max-w-[290px] sm:w-[290px] shrink-0 rounded-[20px] p-3 border ${
                dragOver === stage.id ? "bg-[#E3FAF5] border-[#00B14F]"
                : "bg-[#F0F2F1]/70 border-transparent"}`}>
              <header className="flex items-center gap-2 px-1 pb-2">
                <span className="w-2.5 h-2.5 rounded-full" style={{ background: stage.color }} />
                <h3 className="font-semibold text-sm flex-1">{stage.name}</h3>
                <span className="text-xs text-[#777] font-semibold">{stage.tasks.length}</span>
                <button aria-label={`Add task to ${stage.name}`} className="p-1 hover:bg-white rounded-full"
                  onClick={() => setAdding(stage.id)}><Plus size={16} /></button>
              </header>
              <div className="space-y-2.5">
                {stage.tasks.filter(matches).map(t =>
                  <TaskCard key={t.id} task={t} onOpen={() => onTask(t.id)} />)}
                {!stage.tasks.filter(matches).length &&
                  <p className="text-xs text-[#999] text-center py-4">
                    {q ? "No matching tasks" : "Drop tasks here"}</p>}
              </div>
            </section>)}
          {!!board.data.unassigned_tasks.filter(matches).length &&
            <section className="w-[85vw] max-w-[290px] sm:w-[290px] shrink-0 rounded-[20px] p-3 bg-[#FFF7ED]">
              <h3 className="font-semibold text-sm px-1 pb-2">No stage</h3>
              <div className="space-y-2.5">{board.data.unassigned_tasks.filter(matches).map(t =>
                <TaskCard key={t.id} task={t} onOpen={() => onTask(t.id)} />)}</div>
            </section>}
        </div>
      : <div className="card mt-4 divide-y divide-[#F0F2F1] overflow-hidden">
          {allTasks.map(t => <button key={t.id} onClick={() => onTask(t.id)}
            className="w-full text-left px-5 py-3.5 flex flex-wrap items-center gap-3 hover:bg-[#F7F7F7]">
            <span className="font-medium text-sm flex-1 min-w-[180px]">{t.title}</span>
            <span className="text-xs text-[#777]">{t.stage_name || "No stage"}</span>
            <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold capitalize ${prio(t.priority)}`}>{t.priority}</span>
            <span className={`text-xs ${t.overdue ? "text-[#B91C1C] font-semibold" : "text-[#777]"}`}>
              {t.due_at ? fmtDate(t.due_at) : "No due date"}</span>
            <Badge s={t.status} /></button>)}
          {!allTasks.length && <p className="p-6 text-sm text-[#777]">
            {q ? "No tasks match your search." : "No tasks yet. Add the first one."}</p>}
        </div>}
    {adding !== null && <TaskForm businessId={businessId} projectId={projectId}
      stageId={adding || undefined} onClose={() => setAdding(null)}
      onDone={id => { setAdding(null); onTask(id); }} />}
    {stagesOpen && <StageManager businessId={businessId} projectId={projectId}
      stages={board.data.stages} onClose={() => setStagesOpen(false)} />}
    {editing && <ProjectForm businessId={businessId} project={p}
      onClose={() => setEditing(false)}
      onDone={() => { setEditing(false); invalidateProjects(qc);
        onNotice({ kind: "success", text: "Project saved." }); }} />}
    {confirmDelete && <ConfirmDialog title={`Delete “${p.name}”?`}
      body={`This deletes the project and its ${p.task_total} task${p.task_total === 1 ? "" : "s"} (including subtasks), and stops any running timer on them. This cannot be undone from the UI.`}
      confirmLabel="Delete project" pending={deleteProject.isPending}
      onCancel={() => setConfirmDelete(false)}
      onConfirm={() => deleteProject.mutate()} />}
  </div>;
}

function StageManager({ businessId, projectId, stages, onClose }: { businessId: string;
  projectId: string; stages: Board["stages"]; onClose: () => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [moveTo, setMoveTo] = useState<Record<string, string>>({});
  const [confirmId, setConfirmId] = useState<string | null>(null);
  // task_count includes subtasks (backend delete guard counts them too;
  // tasks.length alone let the UI enable a delete the API then refused).
  const countOf = (s: Board["stages"][number]) =>
    s.task_count ?? s.tasks.length;
  const base = `/api/v1/businesses/${businessId}/projects/${projectId}/stages`;
  const done = () => invalidateProjects(qc);
  const add = useMutation({ mutationFn: () => api.post(base, { name: name.trim() }),
    onSuccess: () => { setName(""); done(); } });
  const rename = useMutation({
    mutationFn: ({ id, name: n }: { id: string; name: string }) =>
      api.patch(`${base}/${id}`, { name: n }), onSuccess: done });
  const reorder = useMutation({
    mutationFn: (ids: string[]) => api.post(`${base}/reorder`, { stage_ids: ids }),
    onSuccess: done });
  const remove = useMutation({
    mutationFn: (id: string) => api.del(
      `${base}/${id}${moveTo[id] ? `?move_to_stage_id=${moveTo[id]}` : ""}`),
    onSuccess: () => { setConfirmId(null); done(); } });
  const swap = (i: number, dir: number) => {
    const ids = stages.map(s => s.id);
    [ids[i], ids[i + dir]] = [ids[i + dir], ids[i]];
    reorder.mutate(ids);
  };
  const error = add.error || rename.error || reorder.error || remove.error;
  return <Modal title="Board stages" onClose={onClose}>
    <div className="space-y-2">
      {stages.map((s, i) => <div key={s.id}
        className="flex flex-wrap items-center gap-2 border border-[#E5E7EB] rounded-2xl p-3">
        <span className="w-2.5 h-2.5 rounded-full" style={{ background: s.color }} />
        <input className="input !w-44 max-w-full" defaultValue={s.name}
          key={s.name} aria-label="Stage name"
          onBlur={e => { const v = e.target.value.trim();
            if (!v) { e.target.value = s.name; return; }
            if (v !== s.name) rename.mutate({ id: s.id, name: v }); }} />
        <span className="text-xs text-[#777]">{countOf(s)} tasks</span>
        <span className="flex-1" />
        <button aria-label="Move stage up" disabled={i === 0} className="btn-ghost !px-2.5 !py-1.5"
          onClick={() => swap(i, -1)}><ArrowUp size={15} /></button>
        <button aria-label="Move stage down" disabled={i === stages.length - 1}
          className="btn-ghost !px-2.5 !py-1.5" onClick={() => swap(i, 1)}>
          <ArrowDown size={15} /></button>
        {countOf(s) > 0 && <select aria-label="Move tasks to" className="input !w-40 text-sm"
          value={moveTo[s.id] || ""}
          onChange={e => setMoveTo({ ...moveTo, [s.id]: e.target.value })}>
          <option value="">Move tasks to…</option>
          {stages.filter(x => x.id !== s.id).map(x =>
            <option key={x.id} value={x.id}>{x.name}</option>)}</select>}
        <button aria-label={`Delete ${s.name}`} className="btn-ghost !px-2.5 !py-1.5 text-[#B91C1C]"
          disabled={remove.isPending || stages.length <= 1 ||
            (countOf(s) > 0 && !moveTo[s.id])}
          title={stages.length <= 1 ? "A project needs at least one stage"
            : countOf(s) > 0 && !moveTo[s.id]
              ? "Choose where its tasks move first" : undefined}
          onClick={() => setConfirmId(s.id)}><Trash2 size={15} /></button>
      </div>)}
    </div>
    <div className="flex gap-2 mt-4">
      <input className="input flex-1" placeholder="New stage name" value={name}
        onChange={e => setName(e.target.value)} />
      <button className="btn-primary" disabled={!name.trim() || add.isPending}
        onClick={() => add.mutate()}>Add stage</button>
    </div>
    {error && <p className="text-sm text-[#B91C1C] mt-3" role="alert">
      {errMsg(error)}</p>}
    {confirmId && (() => { const s = stages.find(x => x.id === confirmId);
      const target = stages.find(x => x.id === moveTo[confirmId]);
      return s ? <ConfirmDialog title={`Delete stage “${s.name}”?`}
        body={countOf(s)
          ? `Its ${countOf(s)} task${countOf(s) === 1 ? "" : "s"} will move to “${target?.name || ""}”${target?.is_done ? " and be marked done" : ""}.`
          : "This stage has no tasks."}
        confirmLabel="Delete stage" pending={remove.isPending}
        onCancel={() => setConfirmId(null)}
        onConfirm={() => remove.mutate(s.id)} /> : null; })()}
    <p className="text-xs text-[#777] mt-3">Deleting a stage with tasks requires
      choosing where those tasks move. Tasks moved into a Done stage are completed.</p>
  </Modal>;
}

function MyTasks({ onTask }: { onTask: (bid: string, id: string) => void }) {
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const tasks = useQuery({ queryKey: ["my-tasks", status],
    queryFn: () => api.get<Task[]>(`/api/v1/my-tasks${status ? `?status=${status}` : ""}`) });
  return <div className="mt-4">
    <div className="flex flex-wrap gap-2 mb-4 items-center">
      <input aria-label="Search my tasks" className="input !w-52 max-w-full"
        placeholder="Search tasks…" value={search}
        onChange={e => setSearch(e.target.value)} />
      {["", "open", "in_progress", "done"].map(s =>
        <button key={s} onClick={() => setStatus(s)}
          className={status === s ? "btn-primary text-sm capitalize" : "btn-ghost text-sm capitalize"}>
          {s ? s.replaceAll("_", " ") : "All"}</button>)}
    </div>
    {tasks.isLoading && <TableSkeleton label="Loading your tasks" />}
    {tasks.error && <div className="card p-6 text-sm text-[#B91C1C]" role="alert">
      Could not load your tasks: {errMsg(tasks.error)}{" "}
      <button className="font-semibold underline"
        onClick={() => tasks.refetch()}>Retry</button></div>}
    {!tasks.isLoading && !tasks.error &&
      !(tasks.data || []).filter(t => !search.trim() ||
        t.title.toLowerCase().includes(search.trim().toLowerCase())).length &&
      <div className="card p-10 text-center text-sm text-[#555]">
        {search.trim() ? "No assigned tasks match your search."
          : <>Nothing assigned to you{status
              ? ` with status ${status.replaceAll("_", " ")}` : ""}.</>}</div>}
    <div className="card divide-y divide-[#F0F2F1] overflow-hidden">
      {(tasks.data || []).filter(t => !search.trim() ||
        t.title.toLowerCase().includes(search.trim().toLowerCase()))
        .map(t => <button key={t.id} onClick={() => onTask(t.business_id, t.id)}
        className="w-full text-left px-5 py-3.5 flex flex-wrap items-center gap-3 hover:bg-[#F7F7F7]">
        <span className="font-medium text-sm flex-1 min-w-[200px]">{t.title}
          <span className="block text-xs text-[#777] font-normal">
            {[t.business_name, t.project_name, t.stage_name].filter(Boolean).join(" · ")}</span></span>
        <span className={`px-2 py-0.5 rounded-full text-[11px] font-semibold capitalize ${prio(t.priority)}`}>{t.priority}</span>
        <span className={`text-xs ${t.overdue ? "text-[#B91C1C] font-semibold" : "text-[#777]"}`}>
          {t.due_at ? `Due ${fmtDate(t.due_at)}` : "No due date"}</span>
        <Badge s={t.status} /></button>)}
    </div>
  </div>;
}

function TaskCalendar({ onTask }: { onTask: (bid: string, id: string) => void }) {
  const [cursor, setCursor] = useState(() => {
    const d = new Date(); return new Date(d.getFullYear(), d.getMonth(), 1); });
  const start = useMemo(() => {
    const d = new Date(cursor); d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
    return d; }, [cursor]);
  const end = useMemo(() => { const d = new Date(start); d.setDate(d.getDate() + 42);
    return d; }, [start]);
  const tasks = useQuery({ queryKey: ["calendar", start.toISOString()],
    queryFn: () => api.get<Task[]>(
      `/api/v1/tasks/calendar?date_from=${encodeURIComponent(start.toISOString())}` +
      `&date_to=${encodeURIComponent(end.toISOString())}`) });
  const days = Array.from({ length: 42 }, (_, i) => {
    const d = new Date(start); d.setDate(d.getDate() + i); return d; });
  const byDay = (d: Date) => (tasks.data || []).filter(t => t.due_at &&
    new Date(t.due_at).toDateString() === d.toDateString());
  return <div className="card mt-4 p-4 sm:p-5">
    <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
      <h2 className="font-semibold flex items-center gap-2"><CalendarDays size={18}
        className="text-[#00B14F]" />
        {cursor.toLocaleDateString(undefined, { month: "long", year: "numeric" })}</h2>
      <div className="flex gap-2">
        <button className="btn-ghost !px-3" aria-label="Previous month"
          onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() - 1, 1))}>
          <ChevronLeft size={16} /></button>
        <button className="btn-ghost text-sm" onClick={() => {
          const d = new Date(); setCursor(new Date(d.getFullYear(), d.getMonth(), 1)); }}>
          Today</button>
        <button className="btn-ghost !px-3" aria-label="Next month"
          onClick={() => setCursor(new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1))}>
          <ChevronRight size={16} /></button>
      </div></div>
    {tasks.error && <p className="text-sm text-[#B91C1C] mb-3" role="alert">
      Could not load calendar tasks: {errMsg(tasks.error)}{" "}
      <button className="font-semibold underline"
        onClick={() => tasks.refetch()}>Retry</button></p>}
    {/* Month grid scrolls sideways on phones instead of crushing
        seven columns into 360px. */}
    <div className="overflow-x-auto -mx-1 px-1">
    <div className="min-w-[640px]">
    <div className="grid grid-cols-7 gap-1.5 text-xs font-semibold text-[#777] mb-1.5">
      {["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].map(d =>
        <div key={d} className="px-1">{d}</div>)}</div>
    <div className="grid grid-cols-7 gap-1.5">
      {days.map(d => {
        const inMonth = d.getMonth() === cursor.getMonth();
        const today = d.toDateString() === new Date().toDateString();
        return <div key={d.toISOString()}
          className={`min-h-[92px] rounded-2xl border p-1.5 ${
            today ? "border-[#00B14F] bg-[#E3FAF5]/50" : "border-[#E5E7EB]"} ${
            inMonth ? "" : "opacity-45"}`}>
          <div className="text-xs font-semibold px-0.5">{d.getDate()}</div>
          <div className="space-y-1 mt-1">
            {byDay(d).slice(0, 3).map(t =>
              <button key={t.id} onClick={() => onTask(t.business_id, t.id)}
                className={`block w-full text-left text-[11px] leading-tight rounded-lg px-1.5 py-1 font-medium ${
                  t.overdue ? "bg-[#FEE2E2] text-[#B91C1C]"
                  : t.status === "done" ? "bg-[#F0F2F1] text-[#777] line-through"
                  : "bg-[#E3FAF5] text-[#007A38]"}`}>{t.title}</button>)}
            {byDay(d).length > 3 &&
              <div className="text-[11px] text-[#777] px-1">+{byDay(d).length - 3} more</div>}
          </div></div>; })}
    </div>
    </div></div>
    {!tasks.isLoading && !tasks.data?.length &&
      <p className="text-sm text-[#555] mt-3">No tasks due in this period.</p>}
    <p className="text-xs text-[#777] mt-3">Tasks are shown on their due date,
      across every business you can access.</p>
  </div>;
}

function Templates({ businessId, onOpen }: { businessId: string;
  onOpen: (id: string) => void }) {
  const qc = useQueryClient();
  const [using, setUsing] = useState<Template | null>(null);
  const [name, setName] = useState("");
  const [due, setDue] = useState("");
  const templates = useQuery({ queryKey: ["projects", "templates", businessId],
    queryFn: () => api.get<Template[]>(
      `/api/v1/businesses/${businessId}/project-templates`) });
  const instantiate = useMutation({
    mutationFn: () => api.post<Project>(
      `/api/v1/businesses/${businessId}/project-templates/${using!.id}/instantiate`,
      { name: name.trim() || using!.name,
        due_at: due ? new Date(due).toISOString() : undefined }),
    onSuccess: p => { setUsing(null); invalidateProjects(qc); onOpen(p.id); } });
  return <div className="mt-4">
    {templates.isLoading && <CardGridSkeleton cards={8} label="Loading templates" />}
    {templates.error && <div className="card p-6 text-sm text-[#B91C1C]" role="alert">
      Could not load templates: {errMsg(templates.error)}{" "}
      <button className="font-semibold underline"
        onClick={() => templates.refetch()}>Retry</button></div>}
    {!templates.isLoading && !templates.error && !templates.data?.length &&
      <div className="card p-10 text-center text-sm text-[#555]">
        No project templates for this business yet.</div>}
    <div className="grid sm:grid-cols-2 xl:grid-cols-3 gap-4">
      {templates.data?.map(t => <div key={t.id} className="card p-5">
        <h3 className="font-semibold">{t.name}</h3>
        {t.description && <p className="text-sm text-[#555] mt-1">{t.description}</p>}
        <div className="flex flex-wrap gap-1.5 mt-3">
          {(t.stages || []).map((s, i) => <span key={i}
            className="bg-[#F0F2F1] rounded-full px-2.5 py-1 text-xs font-medium">{s.name}</span>)}
        </div>
        <ul className="text-sm text-[#555] mt-3 space-y-1">
          {(t.tasks || []).slice(0, 5).map((task, i) => <li key={i} className="flex gap-2">
            <Check size={15} className="text-[#00B14F] mt-0.5 shrink-0" />
            <span>{task.title}
              {task.due_offset_days !== undefined &&
                <span className="text-[#999]"> · day {task.due_offset_days}</span>}</span></li>)}
        </ul>
        <button className="btn-primary text-sm mt-4"
          onClick={() => { setUsing(t); setName(t.name); setDue(""); }}>
          Use template</button>
      </div>)}
    </div>
    {using && <Modal title={`New project from ${using.name}`}
      onClose={() => setUsing(null)}>
      <div className="grid sm:grid-cols-2 gap-3">
        <Field label="Project name"><input className="input" value={name}
          onChange={e => setName(e.target.value)} /></Field>
        <Field label="Due date (optional)"><input type="date" className="input"
          value={due} onChange={e => setDue(e.target.value)} /></Field>
      </div>
      <p className="text-sm text-[#555] mt-3">Creates {(using.stages || []).length} stages
        and {(using.tasks || []).length} tasks with checklists and due offsets.</p>
      {instantiate.error &&
        <p className="text-sm text-[#B91C1C] mt-3">{errMsg(instantiate.error)}</p>}
      <div className="flex justify-end gap-2 mt-5">
        <button className="btn-ghost" onClick={() => setUsing(null)}>Cancel</button>
        <button className="btn-primary" disabled={!name.trim() || instantiate.isPending}
          onClick={() => instantiate.mutate()}>Create project</button></div>
    </Modal>}
  </div>;
}

export function TaskDrawer({ businessId, taskId, onClose, onOpenTask,
  onNotice }: {
  businessId: string; taskId: string; onClose: () => void;
  onOpenTask?: (id: string) => void;
  onNotice?: (n: Notice) => void }) {
  const qc = useQueryClient();
  const base = `/api/v1/businesses/${businessId}/tasks/${taskId}`;
  const task = useQuery({ queryKey: ["task", businessId, taskId],
    queryFn: () => api.get<Task>(base) });
  const members = useQuery({ queryKey: ["members", businessId],
    queryFn: () => api.members(businessId) });
  const siblings = useQuery({ queryKey: ["tasks", businessId, "picker"],
    queryFn: () => api.get<Task[]>(`/api/v1/businesses/${businessId}/tasks?limit=200`) });
  const [checklist, setChecklist] = useState("");
  const [subtask, setSubtask] = useState("");
  const [comment, setComment] = useState("");
  const [minutes, setMinutes] = useState("");
  const [depId, setDepId] = useState("");
  const [msg, setMsg] = useState("");
  const [localError, setLocalError] = useState("");
  // One confirm slot for every delete in the drawer.
  const [confirm, setConfirm] = useState<{ title: string; body: string;
    label: string; run: () => void } | null>(null);
  const done = () => { invalidateProjects(qc);
    qc.invalidateQueries({ queryKey: ["timer-current"] }); };
  type TaskResult = Task & { recurring_spawned_task_id?: string | null };
  const patch = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      api.patch<TaskResult>(base, body),
    onSuccess: r => { done();
      // Backend field is recurring_spawned_task_id; the drawer used to
      // read spawned_task_id, so this message never appeared.
      if (r.recurring_spawned_task_id)
        setMsg("Completed — next recurring task created."); } });
  const complete = useMutation({
    mutationFn: () => api.post<TaskResult>(`${base}/complete`),
    onSuccess: r => { done();
      setMsg(r.recurring_spawned_task_id
        ? "Completed — next recurring task created." : "Task completed."); } });
  const remove = useMutation({
    mutationFn: () => api.del<{ deleted_subtasks: number }>(base),
    onSuccess: r => { done(); setConfirm(null);
      onNotice?.({ kind: "success",
        text: `Task deleted${r.deleted_subtasks
          ? ` with ${r.deleted_subtasks} subtask${r.deleted_subtasks === 1 ? "" : "s"}` : ""}.` });
      onClose(); },
    // Delete failures were invisible: remove.error was not rendered
    // anywhere, so "deleting a task doesn't work" looked like a no-op.
    onError: e => { setConfirm(null);
      setLocalError(`Could not delete task: ${errMsg(e)}`); } });
  const addChecklist = useMutation({
    mutationFn: () => api.post(`${base}/checklist`, { title: checklist.trim() }),
    onSuccess: () => { setChecklist(""); done(); } });
  const toggleChecklist = useMutation({
    mutationFn: ({ id, is_done }: { id: string; is_done: boolean }) =>
      api.patch(`${base}/checklist/${id}`, { is_done }), onSuccess: done });
  const delChecklist = useMutation({
    mutationFn: (id: string) => api.del(`${base}/checklist/${id}`), onSuccess: done });
  const addSubtask = useMutation({
    mutationFn: () => api.post<Task>(`${base}/subtasks`, { title: subtask.trim() }),
    onSuccess: () => { setSubtask(""); done(); } });
  const addComment = useMutation({
    mutationFn: () => api.post(`${base}/comments`, { body: comment.trim() }),
    onSuccess: () => { setComment(""); done(); } });
  const addDep = useMutation({
    mutationFn: () => api.post(`${base}/dependencies`, { blocked_by_task_id: depId }),
    onSuccess: () => { setDepId(""); done(); } });
  const delDep = useMutation({
    mutationFn: (id: string) => api.del(`${base}/dependencies/${id}`), onSuccess: done });
  const timer = useMutation({
    mutationFn: (action: "start" | "stop") => action === "start"
      ? api.post(`/api/v1/businesses/${businessId}/time-entries/timer/start`,
          { task_id: taskId })
      : api.post(`/api/v1/businesses/${businessId}/time-entries/timer/stop`),
    onSuccess: done });
  const manual = useMutation({
    mutationFn: () => api.post(`/api/v1/businesses/${businessId}/time-entries`,
      { task_id: taskId, minutes: Number(minutes), billable: true }),
    onSuccess: () => { setMinutes(""); done(); } });
  const delEntry = useMutation({
    mutationFn: (id: string) =>
      api.del(`/api/v1/businesses/${businessId}/time-entries/${id}`), onSuccess: done });
  const upload = useMutation({
    mutationFn: (file: File) => { const form = new FormData();
      form.append("file", file); return api.upload(`${base}/attachments`, form); },
    onSuccess: done });
  const delAttachment = useMutation({
    mutationFn: (id: string) => api.del(`${base}/attachments/${id}`), onSuccess: done });
  const t = task.data;
  const error = localError || task.error || patch.error || complete.error ||
    remove.error || addChecklist.error || toggleChecklist.error ||
    delChecklist.error || addSubtask.error || addComment.error ||
    addDep.error || delDep.error || timer.error || manual.error ||
    delEntry.error || upload.error || delAttachment.error ||
    members.error || siblings.error;
  return <div className="fixed inset-0 z-30 bg-black/45" role="dialog"
    aria-modal="true" aria-label="Task detail">
    <div className="absolute right-0 top-0 h-full w-full sm:w-[600px] bg-white overflow-y-auto p-4 sm:p-6">
      <div className="flex items-start justify-between gap-3 mb-4">
        <div><h2 className="text-lg font-semibold">{t?.title || "Loading…"}</h2>
          {t && <div className="text-sm text-[#555]">
            {[t.business_name, t.project_name, t.stage_name].filter(Boolean).join(" · ") ||
              "Standalone task"}</div>}</div>
        <button onClick={onClose} aria-label="Close"
          className="p-1 hover:bg-[#F0F2F1] rounded-full"><X size={20} /></button>
      </div>
      {error && <div className="bg-[#FEE2E2] text-[#B91C1C] rounded-2xl p-3 text-sm mb-4"
        role="alert">{typeof error === "string" ? error : errMsg(error)}</div>}
      {msg && <div className="bg-[#E3FAF5] text-[#007A38] rounded-2xl p-3 text-sm mb-4">{msg}</div>}
      {task.isLoading && <div className="space-y-2" role="status" aria-busy="true" aria-label="Loading task"><SkeletonBlock className="h-4 w-2/3" /><SkeletonBlock className="h-4 w-1/2" /><SkeletonBlock className="h-20 w-full" /></div>}
      {t && <div className="space-y-6">
        <div className="flex flex-wrap gap-2 items-center">
          <Badge s={t.status} />
          <span className={`px-2.5 py-1 rounded-full text-xs font-semibold capitalize ${prio(t.priority)}`}>
            {t.priority}</span>
          {t.is_blocked && <span className="px-2.5 py-1 rounded-full text-xs font-semibold bg-[#FEE2E2] text-[#B91C1C]">Blocked</span>}
          {t.overdue && <span className="text-xs text-[#B91C1C] font-semibold">Overdue</span>}
          <span className="text-xs text-[#777]">{fmtDur(t.tracked_seconds)} tracked
            {t.estimate_minutes ? ` · estimate ${t.estimate_minutes}m` : ""}</span>
          <span className="flex-1" />
          {t.status !== "done"
            ? <button className="btn-primary text-sm" disabled={complete.isPending}
                onClick={() => complete.mutate()}><Check size={15} className="inline" /> Complete</button>
            : <button className="btn-ghost text-sm"
                onClick={() => patch.mutate({ status: "open" })}>Reopen</button>}
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Field label="Title"><input className="input" defaultValue={t.title}
            key={t.title} onBlur={e => { const v = e.target.value.trim();
              if (!v) { e.target.value = t.title;
                setLocalError("Title must not be blank."); return; }
              setLocalError("");
              if (v !== t.title) patch.mutate({ title: v }); }} /></Field>
          <Field label="Priority"><select className="input" value={t.priority}
            onChange={e => patch.mutate({ priority: e.target.value })}>
            {["low", "normal", "high", "urgent"].map(p =>
              <option key={p} value={p}>{p}</option>)}</select></Field>
          <Field label="Status"><select className="input" value={t.status}
            onChange={e => patch.mutate({ status: e.target.value })}>
            {["open", "in_progress", "done", "cancelled"].map(s =>
              <option key={s} value={s}>{s.replaceAll("_", " ")}</option>)}</select></Field>
          <Field label="Due"><div className="flex gap-2">
            <input type="datetime-local" className="input flex-1"
              defaultValue={localDateTimeValue(t.due_at)} key={t.due_at || ""}
              onBlur={e => { if (!e.target.value) return;
                const iso = new Date(e.target.value).toISOString();
                if (iso !== t.due_at) patch.mutate({ due_at: iso }); }} />
            {t.due_at && <button className="btn-ghost text-sm shrink-0"
              onClick={() => patch.mutate({ due_at: null })}>Clear</button>}
          </div></Field>
          <Field label="Estimate (minutes)">
            <input type="number" min="0" step="1" className="input"
              defaultValue={t.estimate_minutes} key={t.estimate_minutes}
              onBlur={e => { const v = Number(e.target.value);
                if (!Number.isInteger(v) || v < 0 || v > 1_000_000) {
                  e.target.value = String(t.estimate_minutes);
                  setLocalError("Estimate must be whole minutes, 0 or more.");
                  return; }
                setLocalError("");
                if (v !== t.estimate_minutes)
                  patch.mutate({ estimate_minutes: v }); }} /></Field>
          <Field label="Recurring"><select className="input"
            value={t.recurring_rule?.freq || ""}
            onChange={e => patch.mutate({ recurring_rule: e.target.value
              ? { freq: e.target.value, interval: t.recurring_rule?.interval || 1 }
              : null })}>
            <option value="">Does not repeat</option>
            {["daily", "weekly", "monthly"].map(r =>
              <option key={r} value={r}>{r}</option>)}</select></Field>
          <Field label="Labels (comma separated)"><input className="input"
            defaultValue={(t.labels || []).join(", ")}
            key={(t.labels || []).join(",")}
            onBlur={e => patch.mutate({ labels: e.target.value.split(",")
              .map(x => x.trim()).filter(Boolean) })} /></Field>
        </div>
        <Field label="Description"><textarea className="input !h-24 py-2"
          defaultValue={t.description || ""} key={t.description || ""}
          onBlur={e => e.target.value !== (t.description || "") &&
            patch.mutate({ description: e.target.value })} /></Field>
        <div className="text-sm"><span className="font-semibold text-[#555]">Assignees</span>
          <div className="flex flex-wrap gap-2 mt-1.5">
            {members.data?.map((m: Member) => {
              const ids = (t.assignees || []).map(a => a.user_id);
              const on = ids.includes(m.user_id);
              return <button key={m.user_id}
                onClick={() => patch.mutate({ assignee_ids: on
                  ? ids.filter(x => x !== m.user_id) : [...ids, m.user_id] })}
                className={on ? "btn-primary !py-1.5 text-sm" : "btn-ghost !py-1.5 text-sm"}>
                {m.name}</button>; })}
          </div></div>

        <section>
          <h3 className="font-semibold text-sm mb-2">Time tracking</h3>
          <div className="flex flex-wrap gap-2 items-center">
            {t.timer_running
              ? <button className="btn-primary text-sm !bg-[#2E2E2E]" disabled={timer.isPending}
                  onClick={() => timer.mutate("stop")}><Square size={14} className="inline" /> Stop timer</button>
              : <button className="btn-primary text-sm" disabled={timer.isPending}
                  onClick={() => timer.mutate("start")}><Play size={14} className="inline" /> Start timer</button>}
            <input type="number" min="1" step="1" className="input !w-32"
              placeholder="Minutes" aria-label="Manual minutes"
              value={minutes} onChange={e => setMinutes(e.target.value)}
              onKeyDown={e => { if (e.key !== "Enter") return;
                const err = validateManualMinutes(minutes);
                if (err) setLocalError(err);
                else { setLocalError(""); manual.mutate(); } }} />
            <button className="btn-ghost text-sm" disabled={manual.isPending}
              onClick={() => { const err = validateManualMinutes(minutes);
                if (err) setLocalError(err);
                else { setLocalError(""); manual.mutate(); } }}>
              Add manual time</button>
          </div>
          <div className="mt-2 space-y-1.5">
            {t.time_entries?.map(e => <div key={e.id}
              className="flex items-center gap-2 text-sm border border-[#E5E7EB] rounded-xl px-3 py-2">
              <Clock size={15} className={e.is_running ? "text-[#00B14F]" : "text-[#999]"} />
              <span className="flex-1">{e.user_name || "User"} · {fmtDur(e.duration_seconds)}
                {e.is_running ? " · running" : ""}{e.billable ? " · billable" : ""}
                <span className="text-xs text-[#777]"> · {new Date(e.started_at).toLocaleString()}</span></span>
              {!e.is_running && <button aria-label="Delete time entry"
                className="text-[#B91C1C] p-1"
                onClick={() => setConfirm({ title: "Delete time entry?",
                  body: `Remove this ${fmtDur(e.duration_seconds)} entry? Tracked totals and profitability will change.`,
                  label: "Delete entry",
                  run: () => { delEntry.mutate(e.id); setConfirm(null); } })}>
                <Trash2 size={15} /></button>}
            </div>)}
            {!t.time_entries?.length &&
              <p className="text-sm text-[#777]">No time logged yet. One timer can
                run at a time across all your tasks.</p>}
          </div>
        </section>

        <section>
          <h3 className="font-semibold text-sm mb-2">
            Checklist {t.checklist_total ? `(${t.checklist_done}/${t.checklist_total})` : ""}</h3>
          <div className="space-y-1.5">
            {t.checklist?.map(c => <div key={c.id} className="flex items-center gap-2 text-sm">
              <button aria-label={c.is_done ? "Uncheck item" : "Check item"}
                className={`w-5 h-5 rounded-full border grid place-items-center ${
                  c.is_done ? "bg-[#00B14F] text-white border-[#00B14F]" : "border-[#C9C9C9]"}`}
                onClick={() => toggleChecklist.mutate({ id: c.id, is_done: !c.is_done })}>
                {c.is_done && <Check size={12} />}</button>
              <span className={`flex-1 ${c.is_done ? "line-through text-[#777]" : ""}`}>{c.title}</span>
              <button aria-label="Delete checklist item" className="text-[#B91C1C] p-1"
                onClick={() => setConfirm({ title: "Delete checklist item?",
                  body: `Remove “${c.title}” from the checklist?`,
                  label: "Delete item",
                  run: () => { delChecklist.mutate(c.id); setConfirm(null); } })}>
                <Trash2 size={14} /></button>
            </div>)}
          </div>
          <div className="flex gap-2 mt-2">
            <input className="input flex-1" placeholder="Add checklist item…"
              value={checklist} onChange={e => setChecklist(e.target.value)}
              onKeyDown={e => e.key === "Enter" && checklist.trim() &&
                addChecklist.mutate()} />
            <button className="btn-ghost text-sm"
              disabled={!checklist.trim() || addChecklist.isPending}
              onClick={() => addChecklist.mutate()}>Add</button>
          </div>
        </section>

        <section>
          <h3 className="font-semibold text-sm mb-2">
            Subtasks {t.subtask_total ? `(${t.subtask_done}/${t.subtask_total})` : ""}</h3>
          <div className="space-y-1.5">
            {t.subtasks?.map(s => <button key={s.id}
              onClick={() => onOpenTask?.(s.id)}
              className="w-full text-left flex items-center gap-2 text-sm border border-[#E5E7EB] rounded-xl px-3 py-2 hover:border-[#00B14F]">
              <span className={`flex-1 ${s.status === "done" ? "line-through text-[#777]" : ""}`}>{s.title}</span>
              <Badge s={s.status} /></button>)}
          </div>
          <div className="flex gap-2 mt-2">
            <input className="input flex-1" placeholder="Add subtask…"
              value={subtask} onChange={e => setSubtask(e.target.value)}
              onKeyDown={e => e.key === "Enter" && subtask.trim() &&
                addSubtask.mutate()} />
            <button className="btn-ghost text-sm"
              disabled={!subtask.trim() || addSubtask.isPending}
              onClick={() => addSubtask.mutate()}>Add</button>
          </div>
        </section>

        <section>
          <h3 className="font-semibold text-sm mb-2">Blocked by</h3>
          <div className="space-y-1.5">
            {t.dependencies?.map(d => <div key={d.id}
              className="flex items-center gap-2 text-sm border border-[#E5E7EB] rounded-xl px-3 py-2">
              <span className="flex-1">{d.title || d.blocked_by_task_id}</span>
              {d.status && <Badge s={d.status} />}
              <button aria-label="Remove dependency" className="text-[#B91C1C] p-1"
                onClick={() => setConfirm({ title: "Remove dependency?",
                  body: `This task will no longer be blocked by “${d.title || "that task"}”.`,
                  label: "Remove",
                  run: () => { delDep.mutate(d.id); setConfirm(null); } })}>
                <Trash2 size={14} /></button>
            </div>)}
            {!t.dependencies?.length &&
              <p className="text-sm text-[#777]">No dependencies. Circular
                dependencies are rejected.</p>}
          </div>
          <div className="flex gap-2 mt-2">
            <select aria-label="Blocking task" className="input flex-1" value={depId}
              onChange={e => setDepId(e.target.value)}>
              <option value="">Select blocking task…</option>
              {siblings.data?.filter(s => s.id !== taskId).map(s =>
                <option key={s.id} value={s.id}>{s.title}</option>)}
            </select>
            <button className="btn-ghost text-sm" disabled={!depId || addDep.isPending}
              onClick={() => addDep.mutate()}>Add</button>
          </div>
        </section>

        <section>
          <h3 className="font-semibold text-sm mb-2">Attachments</h3>
          <div className="space-y-1.5">
            {t.attachments?.map(a => <div key={a.id}
              className="flex items-center gap-2 text-sm border border-[#E5E7EB] rounded-xl px-3 py-2">
              <Paperclip size={15} className="text-[#777]" />
              <span className="flex-1 truncate">{a.filename}
                <span className="text-xs text-[#777]"> · {Math.max(1, Math.round(a.size_bytes / 1024))} KB</span></span>
              <button aria-label={`Download ${a.filename}`} className="btn-ghost !px-2.5 !py-1.5"
                onClick={() => api.download(a.download_path, a.filename)
                  .catch(e => setLocalError(
                    `Download failed: ${errMsg(e)}`))}>
                <Download size={15} /></button>
              <button aria-label={`Delete ${a.filename}`} className="text-[#B91C1C] p-1"
                onClick={() => setConfirm({ title: "Delete attachment?",
                  body: `Remove “${a.filename}” from this task?`,
                  label: "Delete file",
                  run: () => { delAttachment.mutate(a.id); setConfirm(null); } })}>
                <Trash2 size={15} /></button>
            </div>)}
          </div>
          <label className="btn-ghost text-sm inline-flex items-center gap-2 mt-2 cursor-pointer">
            <Paperclip size={15} /> Upload file
            <input type="file" className="hidden"
              accept=".pdf,.png,.jpg,.jpeg,.gif,.webp,.txt,.csv,.doc,.docx,.xls,.xlsx,.zip"
              onChange={e => { const f = e.target.files?.[0];
                if (f) upload.mutate(f); e.target.value = ""; }} />
          </label>
          <p className="text-xs text-[#777] mt-1.5">PDF, images, text, CSV,
            Office files or ZIP. Size limit is enforced by the server.</p>
        </section>

        <section>
          <h3 className="font-semibold text-sm mb-2">Comments</h3>
          <textarea className="input !h-20 py-2" value={comment}
            placeholder="Write a comment… mention teammates with @their-email"
            onChange={e => setComment(e.target.value)} />
          <div className="flex justify-end mt-2">
            <button className="btn-ghost text-sm"
              disabled={!comment.trim() || addComment.isPending}
              onClick={() => addComment.mutate()}>Add comment</button></div>
          <div className="space-y-2 mt-3">
            {t.comments?.map(c => <div key={c.id}
              className="border border-[#E5E7EB] rounded-xl p-3 text-sm">
              <div className="font-semibold">{c.author_name || "User"}
                <span className="text-xs text-[#777] font-normal"> · {new Date(c.created_at).toLocaleString()}</span></div>
              <div className="text-[#444] mt-1 whitespace-pre-wrap">{c.body}</div>
            </div>)}
          </div>
        </section>

        <div className="border-t border-[#F0F2F1] pt-4">
          <button className="btn-ghost text-sm text-[#B91C1C]"
            disabled={remove.isPending}
            onClick={() => setConfirm({ title: `Delete “${t.title}”?`,
              body: `This deletes the task${t.subtask_total
                ? ` and its ${t.subtask_total} subtask${t.subtask_total === 1 ? "" : "s"}` : ""}${t.timer_running
                ? ", and stops its running timer" : ""}. Comments, checklist and attachments go with it. This cannot be undone from the UI.`,
              label: "Delete task", run: () => remove.mutate() })}>
            <Trash2 size={15} className="inline" /> Delete task</button>
        </div>
      </div>}
      {confirm && <ConfirmDialog title={confirm.title} body={confirm.body}
        confirmLabel={confirm.label}
        pending={remove.isPending || delEntry.isPending ||
          delChecklist.isPending || delDep.isPending ||
          delAttachment.isPending}
        onCancel={() => setConfirm(null)} onConfirm={confirm.run} />}
    </div>
  </div>;
}

export function ContactProjects({ businessId, contactId }: { businessId: string;
  contactId: string }) {
  const [openTask, setOpenTask] = useState<string | null>(null);
  const data = useQuery({ queryKey: ["projects", "contact", businessId, contactId],
    queryFn: () => api.get<{ projects: Project[]; tasks: Task[] }>(
      `/api/v1/businesses/${businessId}/contacts/${contactId}/projects`) });
  if (data.isLoading) return <CardGridSkeleton label="Loading projects" />;
  if (data.error) return <div className="card p-6 text-sm text-[#B91C1C]">{errMsg(data.error)}</div>;
  const { projects, tasks } = data.data || { projects: [], tasks: [] };
  return <div className="space-y-4">
    {!projects.length && !tasks.length &&
      <div className="card p-10 text-center text-sm text-[#555]">
        No projects or tasks linked to this contact yet.</div>}
    {!!projects.length && <div className="grid sm:grid-cols-2 gap-4">
      {projects.map(p => <div key={p.id} className="card p-5">
        <div className="flex items-start justify-between gap-2">
          <span className="font-semibold">{p.name}</span><Badge s={p.status} /></div>
        <div className="mt-3 h-2 rounded-full bg-[#F0F2F1] overflow-hidden">
          <div className="h-full bg-[#00B14F]" style={{ width: `${p.progress_percent}%` }} /></div>
        <div className="flex justify-between text-xs text-[#555] mt-1.5">
          <span>{p.task_done}/{p.task_total} tasks</span>
          <span>Due {fmtDate(p.due_at)}</span></div>
        <div className="text-xs text-[#777] mt-2">
          Tracked {fmtDur(p.tracked_seconds)}
          {!!p.overdue_tasks && <span className="text-[#B91C1C] font-semibold">
            {" "}· {p.overdue_tasks} overdue</span>}</div>
      </div>)}
    </div>}
    {!!tasks.length && <div className="card divide-y divide-[#F0F2F1] overflow-hidden">
      {tasks.map(t => <button key={t.id} onClick={() => setOpenTask(t.id)}
        className="w-full text-left px-5 py-3.5 flex flex-wrap items-center gap-3 hover:bg-[#F7F7F7]">
        <span className="font-medium text-sm flex-1 min-w-[180px]">{t.title}
          {t.project_name && <span className="block text-xs text-[#777] font-normal">{t.project_name}</span>}</span>
        <span className={`text-xs ${t.overdue ? "text-[#B91C1C] font-semibold" : "text-[#777]"}`}>
          {t.due_at ? fmtDate(t.due_at) : "No due date"}</span>
        <Badge s={t.status} /></button>)}
    </div>}
    {openTask && <TaskDrawer businessId={businessId} taskId={openTask}
      onClose={() => setOpenTask(null)} onOpenTask={setOpenTask} />}
  </div>;
}


function FluentBoardsImport({ businessId }: { businessId: string }) {
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [projectName, setProjectName] = useState("");
  const [result, setResult] = useState("");
  const run = useMutation({
    mutationFn: () => {
      const form = new FormData();
      form.append("file", file!);
      if (projectName) form.append("project_name", projectName);
      return api.upload<{ created: number; skipped: number; errors: string[];
        projects: string[] }>(
        `/api/v1/businesses/${businessId}/projects/import/fluentboards`, form);
    },
    onSuccess: (r) => {
      setResult(`Created ${r.created} tasks, skipped ${r.skipped} duplicates` +
        (r.projects.length ? ` in: ${r.projects.join(", ")}` : "") +
        (r.errors.length ? ` — errors: ${r.errors.join("; ")}` : ""));
      qc.invalidateQueries({ queryKey: ["projects"] });
    },
  });
  return <div className="space-y-4">
    <p className="text-sm bg-[#E3FAF5] rounded-xl px-3 py-2">
      FluentBoards preset: Title, Description, Stage/List, Board/Project,
      Assignee, Due Date, Priority and Labels columns are detected.
      Done/Completed stages import as completed tasks. Re-importing the same
      file skips duplicates.</p>
    <label className="block text-sm"><span className="font-semibold text-[#555]">CSV file</span>
      <input className="input mt-1 py-2" type="file" accept=".csv"
        onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></label>
    <label className="block text-sm">
      <span className="font-semibold text-[#555]">Project name override (optional)</span>
      <input className="input mt-1" value={projectName}
        placeholder="Leave empty to use the Board column"
        onChange={(e) => setProjectName(e.target.value)} /></label>
    {run.error && <p className="text-sm text-[#DC2626]" role="alert">
      {(run.error as Error).message}</p>}
    {result && <p className="card p-3 text-sm bg-[#E3FAF5]" role="status">{result}</p>}
    <button className="btn-primary" disabled={!file || run.isPending}
      onClick={() => run.mutate()}>
      {run.isPending ? "Importing…" : "Import tasks"}</button>
  </div>;
}
