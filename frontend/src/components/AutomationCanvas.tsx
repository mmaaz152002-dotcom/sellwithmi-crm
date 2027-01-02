/* Visual automation builder (Phase A+B): React Flow canvas over steps JSON.
 * Trigger (any-of multi-trigger) -> optional condition gate -> step cards;
 * branch splits Yes/No and wait-for-event splits Event/Timeout, both merge
 * back; "+" on every connector opens the grouped action palette.
 * Click a node for its config drawer (real form fields, no raw JSON).
 * Edits autosave as draft (debounced PATCH, status never auto-changed);
 * Publish validates first and pins errors to nodes. */
import { FullScreenOverlay } from "./Modal";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Background, BackgroundVariant, BaseEdge, Controls, EdgeLabelRenderer,
  Handle, MiniMap, Position, ReactFlow, ReactFlowProvider, getSmoothStepPath,
  useEdgesState, useNodesState, useReactFlow,
  type Edge, type EdgeProps, type Node, type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  AlertCircle, ArrowDown, ArrowLeft, ArrowUp, Bell, Briefcase, Check,
  CheckSquare, CircleDot, Clock, Copy, Filter, Flag, GitBranch, ListPlus,
  GripVertical, Mail, Maximize2, Minimize2, OctagonX, Pause, Play, Plus,
  Redo2, Repeat, SlidersHorizontal,
  Sparkles, Tag, Trash2, TrendingUp, Trophy, Undo2, UserCheck, Webhook, X,
  Zap,
} from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useAvailableIdentities } from "../lib/email";
import {
  PANEL_MAX, PANEL_MIN, clampPanelWidth, defaultPanelWidth,
  isEmailEditorStep, panelStorageKey, parsePanelWidths, resolvePanelWidth,
  type PanelWidths,
} from "../lib/automationPanel";
import { EmailBlockEditor } from "./EmailBlockEditor";
import {
  ACTION_GROUPS, ACTION_TYPES, STEP_META, clone, defaultStep, deleteStep,
  duplicateStep,
  insertStep, listAt, moveStep, pathKey, stepAt, stepsToGraph, updateStep,
  type Conditions, type GraphNode, type InsertTarget, type Step, type StepPath,
} from "../lib/automationGraph";

export type TriggerItem = { trigger_type: string;
  trigger_config: Record<string, unknown> };
export type AutomationDoc = {
  id: string; name: string; description?: string; status: string;
  trigger_type: string; trigger_config: Record<string, unknown>;
  triggers?: TriggerItem[];
  conditions: Conditions; steps: Step[]; reentry_policy: string;
  cooldown_days: number; webhook_path?: string;
};
type Doc = { name: string; description: string; trigger_type: string;
  trigger_config: Record<string, unknown>; triggers: TriggerItem[];
  conditions: Conditions;
  steps: Step[]; reentry_policy: string; cooldown_days: number };
type ValidationError = { path: string; step_index: number | null;
  step_path: StepPath | null; field: string; message: string };
type Selection = { kind: "trigger" | "conditions" } | { kind: "step"; path: StepPath };

const LIFECYCLES = ["lead", "mql", "sql", "opportunity", "customer", "churned", "partner"];
const CLASSIFICATIONS = ["interested", "question", "not_interested", "auto_reply", "other", "needs_review"];

const ICONS: Record<string, typeof Zap> = {
  trigger: Zap, conditions: Filter, end: Check, branch: GitBranch, wait: Clock,
  send_email: Mail, enroll_sequence: Repeat, stop_sequence: Repeat,
  add_tag: Tag, remove_tag: Tag, add_list: ListPlus, remove_list: ListPlus,
  update_lifecycle: CircleDot, update_score: TrendingUp, assign_owner: UserCheck,
  update_custom_field: SlidersHorizontal, create_deal: Briefcase,
  move_deal: Briefcase, mark_deal_won: Trophy, mark_deal_lost: OctagonX,
  create_next_action: CheckSquare, notify: Bell,
  send_custom_email: Mail, goal: Flag, "step:end": OctagonX,
  webhook: Webhook, ai: Sparkles,
};

type NodeData = GraphNode["data"] & { errors?: string[] };
type FlowNode = Node<NodeData, "automation">;

function AutomationNode({ data, selected }: NodeProps<FlowNode>) {
  const Icon = ICONS[data.kind === "step"
    ? (data.step!.type === "end" ? "step:end" : data.step!.type)
    : data.kind] || Zap;
  const isTrigger = data.kind === "trigger";
  const splitHandles = data.step?.type === "branch" ? ["then", "else"]
    : data.step?.type === "wait" && data.step.config?.mode === "event"
      ? ["event", "timeout"] : null;
  return <div className={`w-[264px] h-[76px] rounded-2xl border-2 shadow-sm px-3 py-2.5
      flex items-center gap-3 cursor-pointer bg-white
      ${selected ? "ring-2 ring-[#00B14F] ring-offset-1" : ""}
      ${data.errors?.length ? "!border-[#DC2626]" : "border-[#E5E7EB]"}`}
    style={isTrigger ? { background: "#2E2E2E", borderColor: "#2E2E2E" } : undefined}
    title={data.errors?.join("\n")}>
    {data.kind !== "trigger" &&
      <Handle type="target" position={Position.Top} className="!w-2.5 !h-2.5 !bg-[#9CA3AF]" />}
    <span className="shrink-0 w-10 h-10 rounded-xl grid place-items-center"
      style={{ background: isTrigger ? "#00B14F" : data.bg, color: isTrigger ? "#fff" : data.color }}>
      <Icon size={20} /></span>
    <span className="min-w-0 flex-1">
      <span className={`block font-semibold text-sm truncate ${isTrigger ? "text-white" : ""}`}>
        {data.title}</span>
      <span className={`block text-xs truncate ${isTrigger ? "text-[#D1D5DB]" : "text-[#666]"}`}>
        {data.summary}</span>
      {data.errors?.length ? <span className="flex items-center gap-1 text-[11px] font-semibold text-[#B91C1C] truncate">
        <AlertCircle size={12} /> {data.errors[0]}</span> : null}
    </span>
    {splitHandles ? <>
      <Handle type="source" id={splitHandles[0]} position={Position.Bottom}
        className="!w-2.5 !h-2.5 !bg-[#00B14F]" style={{ left: "30%" }} />
      <Handle type="source" id={splitHandles[1]} position={Position.Bottom}
        className="!w-2.5 !h-2.5 !bg-[#DC2626]" style={{ left: "70%" }} />
    </> : data.kind !== "end" &&
      <Handle type="source" position={Position.Bottom} className="!w-2.5 !h-2.5 !bg-[#9CA3AF]" />}
  </div>;
}

type InsertEdgeData = { insert: InsertTarget; tone?: "yes" | "no";
  onInsert: (t: InsertTarget) => void };
function InsertEdge(props: EdgeProps<Edge<InsertEdgeData, "insert">>) {
  const [path, labelX, labelY] = getSmoothStepPath({
    sourceX: props.sourceX, sourceY: props.sourceY, sourcePosition: props.sourcePosition,
    targetX: props.targetX, targetY: props.targetY, targetPosition: props.targetPosition,
    borderRadius: 16 });
  const tone = props.data?.tone;
  const color = tone === "yes" ? "#00B14F" : tone === "no" ? "#DC2626" : "#B6BEC9";
  return <>
    <BaseEdge id={props.id} path={path} style={{ stroke: color, strokeWidth: 2 }} />
    <EdgeLabelRenderer>
      <div className="absolute flex flex-col items-center gap-0.5"
        style={{ transform: `translate(-50%,-50%) translate(${labelX}px,${labelY}px)`,
                 pointerEvents: "all" }}>
        {props.label ? <span className="text-[10px] font-bold px-1.5 py-px rounded-full text-white"
          style={{ background: color }}>{props.label}</span> : null}
        <button aria-label="Insert step here" title="Insert step here"
          className="w-6 h-6 rounded-full bg-white border-2 grid place-items-center
            text-[#007A38] hover:bg-[#E3FAF5] shadow-sm"
          style={{ borderColor: color }}
          onClick={(e) => { e.stopPropagation(); props.data?.onInsert(props.data.insert); }}>
          <Plus size={14} /></button>
      </div>
    </EdgeLabelRenderer>
  </>;
}

const nodeTypes = { automation: AutomationNode };
const edgeTypes = { insert: InsertEdge };

const Field = ({ label, hint, children }: { label: string; hint?: string;
  children: React.ReactNode }) =>
  <label className="block text-sm min-w-0"><span className="font-semibold text-[#555]">{label}</span>
    <div className="mt-1">{children}</div>
    {hint && <span className="block text-xs text-[#777] mt-1">{hint}</span>}</label>;
const Hint = ({ children }: { children: React.ReactNode }) =>
  <p className="text-xs text-[#777]">{children}</p>;
const EmptyNote = ({ children }: { children: React.ReactNode }) =>
  <p className="text-sm text-[#555] bg-[#F7FAF8] border border-dashed border-[#C9D2CC]
    rounded-2xl px-3 py-2.5">{children}</p>;

export default function AutomationCanvas(props: { businessId: string;
  automation: AutomationDoc | null; onClose: () => void }) {
  return <ReactFlowProvider><CanvasInner {...props} /></ReactFlowProvider>;
}

function CanvasInner({ businessId, automation, onClose }: { businessId: string;
  automation: AutomationDoc | null; onClose: () => void }) {
  const qc = useQueryClient();
  const flow = useReactFlow();
  const { me } = useAuth();
  const userId = me?.user.id || null;
  const [id, setId] = useState<string | null>(automation?.id || null);
  const [status, setStatus] = useState(automation?.status || "draft");
  const [doc, setDoc] = useState<Doc>(() => ({
    name: automation?.name || "Untitled automation",
    description: automation?.description || "",
    trigger_type: automation?.trigger_type || "manual",
    trigger_config: clone(automation?.trigger_config || {}),
    triggers: clone(automation?.triggers?.length ? automation.triggers
      : [{ trigger_type: automation?.trigger_type || "manual",
           trigger_config: automation?.trigger_config || {} }]),
    conditions: clone(automation?.conditions || { match: "all", conditions: [] }),
    steps: clone(automation?.steps || []),
    reentry_policy: automation?.reentry_policy || "always",
    cooldown_days: automation?.cooldown_days ?? 30,
  }));
  const [selection, setSelection] = useState<Selection | null>(null);
  /* Node-config panel: drag-resizable, normal + wide (email editor)
   * widths remembered per user; email steps open wide by default and
   * can expand to full screen. Phones get a bottom sheet (CSS below). */
  const [panelWidths, setPanelWidths] = useState<PanelWidths>(
    () => parsePanelWidths(null));
  const [panelExpanded, setPanelExpanded] = useState(false);
  const [viewportW, setViewportW] = useState(
    () => typeof window === "undefined" ? 1440 : window.innerWidth);
  useEffect(() => {
    const onResize = () => setViewportW(window.innerWidth);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  useEffect(() => { // load this user's remembered widths once known
    if (!userId) return;
    try { setPanelWidths(parsePanelWidths(
      localStorage.getItem(panelStorageKey(userId)))); } catch { /* ignore */ }
  }, [userId]);
  useEffect(() => {
    if (!userId) return;
    try { localStorage.setItem(panelStorageKey(userId),
      JSON.stringify(panelWidths)); } catch { /* ignore */ }
  }, [panelWidths, userId]);
  const [insertTarget, setInsertTarget] = useState<InsertTarget | null>(null);
  const [errors, setErrors] = useState<ValidationError[]>([]);
  const [saveState, setSaveState] = useState<"saved" | "unsaved" | "saving" | "error">("saved");
  const [savedAt, setSavedAt] = useState<Date | null>(null);
  const [notice, setNotice] = useState("");
  const [secret, setSecret] = useState("");
  const past = useRef<Doc[]>([]); const future = useRef<Doc[]>([]);
  const [, setHistTick] = useState(0);
  const docRef = useRef(doc); docRef.current = doc;
  const idRef = useRef(id); idRef.current = id;
  const dirtyRef = useRef(false);
  const coalesce = useRef<{ key: string; at: number }>({ key: "", at: 0 });

  const commit = useCallback((next: Doc, coalesceKey = "") => {
    const now = Date.now();
    const merge = coalesceKey && coalesce.current.key === coalesceKey
      && now - coalesce.current.at < 900;
    if (!merge) { past.current.push(clone(docRef.current)); if (past.current.length > 80) past.current.shift(); }
    coalesce.current = { key: coalesceKey, at: now };
    future.current = [];
    dirtyRef.current = true;
    setSaveState("unsaved");
    setDoc(next); setHistTick((t) => t + 1);
  }, []);
  const patchDoc = useCallback((patch: Partial<Doc>, key = "") =>
    commit({ ...docRef.current, ...patch }, key), [commit]);
  const undo = useCallback(() => {
    const prev = past.current.pop(); if (!prev) return;
    future.current.push(clone(docRef.current));
    dirtyRef.current = true; setSaveState("unsaved");
    setDoc(prev); setSelection(null); setHistTick((t) => t + 1);
  }, []);
  const redo = useCallback(() => {
    const next = future.current.pop(); if (!next) return;
    past.current.push(clone(docRef.current));
    dirtyRef.current = true; setSaveState("unsaved");
    setDoc(next); setSelection(null); setHistTick((t) => t + 1);
  }, []);

  /* ---- autosave draft: debounced, never touches status ---- */
  const saveNow = useCallback(async (): Promise<boolean> => {
    if (!dirtyRef.current && idRef.current) return true;
    setSaveState("saving");
    try {
      const body = { ...docRef.current, name: docRef.current.name.trim() || "Untitled automation" };
      const saved = idRef.current
        ? await api.patch<AutomationDoc & { webhook_secret?: string }>(
            `/api/v1/businesses/${businessId}/automations/${idRef.current}`, body)
        : await api.post<AutomationDoc & { webhook_secret?: string }>(
            `/api/v1/businesses/${businessId}/automations`, { ...body, status: "draft" });
      if (saved.webhook_secret) setSecret(saved.webhook_secret);
      setId(saved.id); idRef.current = saved.id;
      dirtyRef.current = false;
      setSaveState("saved"); setSavedAt(new Date());
      qc.invalidateQueries({ queryKey: ["automations"] });
      return true;
    } catch (e) {
      setSaveState("error");
      setNotice(e instanceof Error ? e.message : "Autosave failed");
      return false;
    }
  }, [businessId, qc]);
  useEffect(() => {
    if (!dirtyRef.current) return;
    const t = setTimeout(() => { void saveNow(); }, 900);
    return () => clearTimeout(t);
  }, [doc, saveNow]);

  /* ---- live publish validation, errors pinned to nodes ---- */
  const validate = useCallback(async (): Promise<ValidationError[]> => {
    try {
      const r = await api.post<{ valid: boolean; errors: ValidationError[] }>(
        `/api/v1/businesses/${businessId}/automations/validate`, {
          trigger_type: docRef.current.trigger_type,
          trigger_config: docRef.current.trigger_config,
          triggers: docRef.current.triggers,
          conditions: docRef.current.conditions, steps: docRef.current.steps });
      setErrors(r.errors);
      return r.errors;
    } catch { return []; }
  }, [businessId]);
  useEffect(() => {
    const t = setTimeout(() => { void validate(); }, 600);
    return () => clearTimeout(t);
  }, [doc, validate]);

  const publish = async () => {
    setNotice("");
    if (!(await saveNow())) return;
    const errs = await validate();
    if (errs.length) {
      setNotice(`Fix ${errs.length} validation error${errs.length === 1 ? "" : "s"} before publishing.`);
      const first = errs.find((e) => e.step_path);
      if (first?.step_path) setSelection({ kind: "step", path: first.step_path });
      else setSelection({ kind: "trigger" });
      return;
    }
    try {
      const saved = await api.patch<AutomationDoc>(
        `/api/v1/businesses/${businessId}/automations/${idRef.current}`, { status: "active" });
      setStatus(saved.status); setNotice("Published — automation is active.");
      qc.invalidateQueries({ queryKey: ["automations"] });
    } catch (e) { setNotice(e instanceof Error ? e.message : "Publish failed"); }
  };
  const pause = async () => {
    // Pause first (always allowed), then autosave edits as paused draft —
    // an invalid edit must never trap a live automation in active state.
    try {
      if (idRef.current) {
        const saved = await api.patch<AutomationDoc>(
          `/api/v1/businesses/${businessId}/automations/${idRef.current}`, { status: "paused" });
        setStatus(saved.status);
      }
      await saveNow();
      setNotice("Paused.");
      qc.invalidateQueries({ queryKey: ["automations"] });
    } catch (e) { setNotice(e instanceof Error ? e.message : "Pause failed"); }
  };
  const close = async () => {
    if (dirtyRef.current && !(await saveNow())) {
      setNotice("Could not save — fix the error above, then close.");
      return;
    }
    onClose();
  };

  /* ---- graph derivation ---- */
  const errorsByPath = useMemo(() => {
    const map = new Map<string, string[]>();
    for (const e of errors) {
      if (!e.step_path) continue;
      const k = pathKey(e.step_path);
      map.set(k, [...(map.get(k) || []), e.message]);
    }
    return map;
  }, [errors]);
  const triggerSummary = useMemo(() => {
    const describe = (t: TriggerItem) => {
      const c = t.trigger_config;
      return [t.trigger_type.replaceAll("_", " "),
        c.classification ? String(c.classification) : "",
        c.tag_name ? `tag “${String(c.tag_name)}”` : "",
        c.form_name ? `form “${String(c.form_name)}”` : "",
        c.stage_name ? `stage “${String(c.stage_name)}”` : "",
        c.event_name ? String(c.event_name) : "",
        c.list_name ? `list “${String(c.list_name)}”` : "",
        c.product_name ? String(c.product_name) : "",
        c.campaign_name ? `campaign “${String(c.campaign_name)}”` : "",
        c.sequence_name ? `sequence “${String(c.sequence_name)}”` : "",
        c.lifecycle_stage ? `→ ${String(c.lifecycle_stage)}` : "",
        c.days_before ? `${String(c.days_before)} days before` : "",
        c.days ? `after ${String(c.days)} days` : ""].filter(Boolean).join(" · ");
    };
    const items = doc.triggers.length ? doc.triggers
      : [{ trigger_type: doc.trigger_type, trigger_config: doc.trigger_config }];
    return items.map(describe).join("  OR  ");
  }, [doc.triggers, doc.trigger_type, doc.trigger_config]);
  const graph = useMemo(
    () => stepsToGraph(doc.trigger_type, triggerSummary, doc.conditions, doc.steps),
    [doc.trigger_type, triggerSummary, doc.conditions, doc.steps]);
  const [rfNodes, setRfNodes, onNodesChange] = useNodesState<FlowNode>([]);
  const [rfEdges, setRfEdges, onEdgesChange] = useEdgesState<Edge<InsertEdgeData, "insert">>([]);
  useEffect(() => {
    setRfNodes(graph.nodes.map((n) => ({
      ...n,
      selected: selection?.kind === "step" && n.data.path
        ? pathKey(n.data.path) === pathKey(selection.path)
        : selection?.kind === n.data.kind,
      data: { ...n.data, errors: n.data.path
        ? errorsByPath.get(pathKey(n.data.path))
        : n.data.kind === "trigger"
          ? errors.filter((e) => !e.step_path).map((e) => e.message)
          : undefined },
    })) as FlowNode[]);
    setRfEdges(graph.edges.map((e) => ({
      ...e, data: { ...e.data, onInsert: (t: InsertTarget) => setInsertTarget(t) },
    })) as Edge<InsertEdgeData, "insert">[]);
  }, [graph, selection, errorsByPath, errors, setRfNodes, setRfEdges]);
  useEffect(() => { // fit once on open
    const t = setTimeout(() => flow.fitView({ padding: 0.18, maxZoom: 1 }), 60);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const onNodeDragStop = (_: unknown, node: FlowNode) => {
    const path = node.data.path; if (!path) return;
    const parent = path.slice(0, -1);
    const siblings = graph.nodes.filter((n) => n.data.path
      && pathKey(n.data.path.slice(0, -1)) === pathKey(parent)
      && pathKey(n.data.path) !== pathKey(path));
    const centerY = node.position.y + 38;
    const newIndex = siblings.filter((n) => n.position.y + 38 < centerY).length;
    if (newIndex !== path.at(-1)) {
      patchDoc({ steps: moveStep(docRef.current.steps, path, newIndex) });
      setSelection({ kind: "step", path: [...parent, newIndex] });
    } else {
      setRfNodes((ns) => ns.map((n) => n.id === node.id
        ? { ...n, position: graph.nodes.find((g) => g.id === n.id)!.position } : n));
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.closest("input,textarea,select,[contenteditable]")) return;
      if (e.key === "Escape" && panelExpanded) { setPanelExpanded(false); return; }
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        e.preventDefault(); if (e.shiftKey) redo(); else undo();
      } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "y") {
        e.preventDefault(); redo();
      } else if ((e.key === "Delete" || e.key === "Backspace")
          && selection?.kind === "step") {
        e.preventDefault();
        patchDoc({ steps: deleteStep(docRef.current.steps, selection.path) });
        setSelection(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [undo, redo, selection, patchDoc, panelExpanded]);

  const selectedStep = selection?.kind === "step" ? stepAt(doc.steps, selection.path) : null;
  const siblingCount = selection?.kind === "step"
    ? (listAt(doc.steps, selection.path.slice(0, -1))?.length || 0) : 0;
  const selectedIndex = selection?.kind === "step"
    ? Number(selection.path.at(-1)) : 0;
  const emailPanel = selection?.kind === "step"
    && isEmailEditorStep(selectedStep?.type,
      selectedStep?.config as Record<string, unknown>);
  const panelWidth = resolvePanelWidth(panelWidths, emailPanel, viewportW);
  const setPanelWidth = (width: number) => setPanelWidths((w) => ({
    ...w, [emailPanel ? "email" : "normal"]:
      clampPanelWidth(width, viewportW) }));
  const resetPanelWidth = () => setPanelWidth(defaultPanelWidth(emailPanel));
  const startPanelDrag = (e: React.PointerEvent) => {
    e.preventDefault();
    const startX = e.clientX, startW = panelWidth;
    const move = (ev: PointerEvent) =>
      setPanelWidth(startW + (startX - ev.clientX));
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      document.body.style.cursor = ""; document.body.style.userSelect = "";
    };
    document.body.style.cursor = "col-resize";
    document.body.style.userSelect = "none";
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  useEffect(() => { if (!emailPanel) setPanelExpanded(false); }, [emailPanel]);

  return <FullScreenOverlay label="Automation builder"
      onClose={() => void close()} panelClassName="bg-[#F7F7F7]">
    <header className="flex flex-wrap items-center gap-1.5 px-3 py-2 sm:gap-2 sm:px-4
        bg-white border-b border-[#E5E7EB]">
      <button className="btn-ghost !px-2.5" onClick={() => void close()}
        aria-label="Back to automations" title="Back to automations">
        <ArrowLeft size={16} /></button>
      <input className="input !h-[38px] !w-56 max-sm:!w-36 text-sm font-semibold"
        value={doc.name} aria-label="Automation name"
        onChange={(e) => patchDoc({ name: e.target.value }, "name")} />
      <span className={`inline-flex h-6 shrink-0 items-center whitespace-nowrap px-2.5
          rounded-full text-xs font-semibold capitalize
          ${status === "active" ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#FEF3C7] text-[#92400E]"}`}>
        {status}</span>
      {saveState !== "saved" || savedAt
        ? <span className="whitespace-nowrap text-xs text-[#777] max-md:hidden" role="status">
            {saveState === "saving" ? "Saving…"
              : saveState === "unsaved" ? "Unsaved changes"
              : saveState === "error" ? "Save failed — will retry on next edit"
              : savedAt ? `Saved ${savedAt.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
              : ""}</span>
        : null}
      <span className="flex-1" />
      <button className="btn-ghost !px-2.5" onClick={undo} disabled={!past.current.length}
        aria-label="Undo" title="Undo (Ctrl+Z)"><Undo2 size={16} /></button>
      <button className="btn-ghost !px-2.5" onClick={redo} disabled={!future.current.length}
        aria-label="Redo" title="Redo (Ctrl+Y)"><Redo2 size={16} /></button>
      <button className="btn-ghost !px-3 text-[13px] max-sm:hidden"
        onClick={() => flow.fitView({ padding: 0.18, maxZoom: 1 })}>
        Fit view</button>
      {errors.length > 0 && <button className="btn-ghost !px-3 text-[13px] !text-[#B91C1C]
          hover:!bg-[#FEE2E2]"
        onClick={() => { const f = errors.find((e) => e.step_path);
          if (f?.step_path) setSelection({ kind: "step", path: f.step_path }); }}>
        <AlertCircle size={15} /> {errors.length} error{errors.length === 1 ? "" : "s"}</button>}
      {status === "active"
        ? <button className="btn-ghost !px-3.5 text-[13px] max-sm:ml-auto" onClick={() => void pause()}>
            <Pause size={15} /> Pause</button>
        : <button className="btn-primary !px-4 text-[13px] max-sm:ml-auto" onClick={() => void publish()}>
            <Play size={15} /> Publish</button>}
    </header>
    {notice && <div className="px-4 py-2 text-sm bg-[#FEF3C7] text-[#92400E] flex justify-between">
      <span>{notice}</span>
      <button aria-label="Dismiss" onClick={() => setNotice("")}><X size={16} /></button></div>}
    {secret && <div className="px-4 py-2 text-sm bg-[#FEF3C7]">
      <strong>Webhook secret (shown once):</strong> <code className="break-all">{secret}</code>
      <button className="ml-2 underline" onClick={() => setSecret("")}>Hide</button></div>}
    <div className="flex-1 flex min-h-0">
      <div className="flex-1 relative">
        <ReactFlow nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
          onNodesChange={onNodesChange} onEdgesChange={onEdgesChange}
          onNodeClick={(_, node) => {
            const d = (node as FlowNode).data;
            if (d.kind === "step" && d.path) setSelection({ kind: "step", path: d.path });
            else if (d.kind === "trigger" || d.kind === "conditions") setSelection({ kind: d.kind });
            else setSelection(null);
          }}
          onPaneClick={() => { setSelection(null); setInsertTarget(null); }}
          onNodeDragStop={onNodeDragStop}
          nodesConnectable={false} deleteKeyCode={null}
          fitView fitViewOptions={{ padding: 0.18, maxZoom: 1 }}
          minZoom={0.2} maxZoom={1.75}>
          <Background variant={BackgroundVariant.Dots} gap={20} size={1.5} color="#C9D2CC" />
          <Controls showInteractive={false} />
          <MiniMap pannable zoomable nodeColor={(n) => (n.data as NodeData)?.color || "#9CA3AF"} />
        </ReactFlow>
        {insertTarget && <InsertPalette
          onClose={() => setInsertTarget(null)}
          onPick={(type) => {
            const steps = insertStep(docRef.current.steps, insertTarget, defaultStep(type));
            patchDoc({ steps });
            setSelection({ kind: "step",
              path: [...insertTarget.parentPath, insertTarget.index] });
            setInsertTarget(null);
          }} />}
      </div>
      {selection && <aside aria-label="Node settings"
          style={panelExpanded ? undefined : { width: panelWidth }}
          className={panelExpanded
            ? "fixed inset-0 z-50 bg-white overflow-y-auto p-4 sm:p-6"
            : `relative bg-white border-l border-[#E5E7EB] overflow-y-auto p-4 shrink-0
               max-sm:!w-full max-sm:fixed max-sm:inset-x-0 max-sm:bottom-0
               max-sm:max-h-[82dvh] max-sm:z-30 max-sm:border-t max-sm:border-l-0
               max-sm:rounded-t-[20px] max-sm:shadow-2xl`}>
        {!panelExpanded && <div role="separator" aria-orientation="vertical"
          aria-label="Resize settings panel (drag, arrow keys, double-click to reset)"
          aria-valuemin={PANEL_MIN} aria-valuemax={PANEL_MAX}
          aria-valuenow={panelWidth} tabIndex={0}
          title="Drag to resize · double-click to reset"
          onPointerDown={startPanelDrag} onDoubleClick={resetPanelWidth}
          onKeyDown={(e) => {
            if (e.key === "ArrowLeft") { e.preventDefault(); setPanelWidth(panelWidth + 24); }
            else if (e.key === "ArrowRight") { e.preventDefault(); setPanelWidth(panelWidth - 24); }
            else if (e.key === "Home") { e.preventDefault(); resetPanelWidth(); }
          }}
          className="max-sm:hidden absolute left-0 top-0 bottom-0 w-2.5 -ml-1 z-10
            cursor-col-resize touch-none group grid place-items-center
            focus-visible:outline-2 focus-visible:outline-[#00B14F]">
          <span className="w-1 h-14 rounded-full bg-[#C9D2CC] group-hover:bg-[#00B14F]
            grid place-items-center text-transparent group-hover:text-white">
            <GripVertical size={12} /></span>
        </div>}
        <div className={panelExpanded ? "max-w-[1280px] mx-auto" : ""}>
        <div className="flex items-center justify-between gap-2 mb-3">
          <h2 className="font-semibold min-w-0 truncate">
            {selection.kind === "step"
              ? STEP_META[selectedStep?.type || ""]?.title || selectedStep?.type || "Step"
              : selection.kind === "trigger" ? "Trigger" : "Conditions"}</h2>
          <span className="flex items-center gap-1 shrink-0">
            {emailPanel && <button
              aria-label={panelExpanded ? "Exit full screen" : "Expand email editor to full screen"}
              title={panelExpanded ? "Exit full screen (Esc)" : "Full screen"}
              onClick={() => setPanelExpanded(!panelExpanded)}
              className="p-1.5 hover:bg-[#F0F2F1] rounded-full">
              {panelExpanded ? <Minimize2 size={17} /> : <Maximize2 size={17} />}</button>}
            <button aria-label="Close settings" onClick={() => setSelection(null)}
              className="p-1.5 hover:bg-[#F0F2F1] rounded-full"><X size={18} /></button>
          </span>
        </div>
        {selection.kind === "step" && selectedStep ? <>
          {errorsByPath.get(pathKey(selection.path))?.map((m) =>
            <p key={m} className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-3 py-2 mb-2">{m}</p>)}
          <StepForm key={`${pathKey(selection.path)}:${selectedStep.type}`}
            businessId={businessId} step={selectedStep}
            onChange={(step) => patchDoc(
              { steps: updateStep(docRef.current.steps, selection.path, step) },
              `step:${pathKey(selection.path)}`)} />
          <div className="flex flex-wrap items-center gap-1.5 mt-5 pt-4 border-t border-[#E5E7EB]">
            <button className="btn-ghost flex-1 !px-3 text-[13px]" disabled={selectedIndex <= 0}
              onClick={() => {
                patchDoc({ steps: moveStep(docRef.current.steps,
                  selection.path, selectedIndex - 1) });
                setSelection({ kind: "step",
                  path: [...selection.path.slice(0, -1), selectedIndex - 1] });
              }}><ArrowUp size={14} /> Move up</button>
            <button className="btn-ghost flex-1 !px-3 text-[13px]"
              disabled={selectedIndex >= siblingCount - 1}
              onClick={() => {
                patchDoc({ steps: moveStep(docRef.current.steps,
                  selection.path, selectedIndex + 1) });
                setSelection({ kind: "step",
                  path: [...selection.path.slice(0, -1), selectedIndex + 1] });
              }}><ArrowDown size={14} /> Move down</button>
            <button className="btn-ghost flex-1 !px-3 text-[13px]" onClick={() =>
              patchDoc({ steps: duplicateStep(docRef.current.steps, selection.path) })}>
              <Copy size={14} /> Duplicate</button>
            <button className="btn-ghost flex-1 !border-transparent !px-3 text-[13px]
                !text-[#B91C1C] hover:!bg-[#FEE2E2]" onClick={() => {
              patchDoc({ steps: deleteStep(docRef.current.steps, selection.path) });
              setSelection(null);
            }}><Trash2 size={14} /> Delete</button>
          </div>
          <p className="text-xs text-[#777] mt-3">Drag the card up/down to reorder it
            within its column.</p>
        </> : <TriggerForm businessId={businessId} doc={doc} automationId={id}
            focus={selection.kind === "conditions" ? "conditions" : "trigger"}
            errors={errors.filter((e) => !e.step_path).map((e) => e.message)}
            webhookPath={automation?.webhook_path}
            onChange={(patch, key) => patchDoc(patch, key)}
            onSecret={setSecret} />}
        </div>
      </aside>}
    </div>
  </FullScreenOverlay>;
}

const PALETTE = ACTION_GROUPS;
function InsertPalette({ onPick, onClose }: { onPick: (t: string) => void; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const q = query.trim().toLowerCase();
  const groups = PALETTE.map(([group, types]) => [group, types.filter((t) =>
    ACTION_TYPES.includes(t) && (!q || STEP_META[t].title.toLowerCase().includes(q)
      || STEP_META[t].desc.toLowerCase().includes(q)
      || group.toLowerCase().includes(q)))] as [string, string[]])
    .filter(([, types]) => types.length);
  return <div className="absolute left-4 top-4 z-10 w-80 max-w-[calc(100vw-2rem)]
      max-h-[calc(100%-2rem)] overflow-y-auto
      bg-white rounded-2xl border border-[#E5E7EB] shadow-xl p-3" role="menu" aria-label="Add step">
    <div className="flex items-center justify-between mb-1">
      <p className="font-semibold text-sm">Add step here</p>
      <button aria-label="Close" onClick={onClose}
        className="shrink-0 rounded-full p-1.5 hover:bg-[#F0F2F1]"><X size={16} /></button></div>
    <input className="input !h-9" value={query} placeholder="Search actions…"
      aria-label="Search actions" autoFocus
      onChange={(e) => setQuery(e.target.value)} />
    {!groups.length && <p className="text-sm text-[#555] mt-3">
      No action matches “{query}”.</p>}
    {groups.map(([group, types]) => <div key={group}>
      <p className="text-[11px] font-bold uppercase tracking-wide text-[#777] mt-3 mb-1">{group}</p>
      {types.map((t) => {
        const Icon = ICONS[t] || Zap;
        return <button key={`${group}-${t}`} role="menuitem" onClick={() => onPick(t)}
          className="w-full flex items-center gap-2.5 px-2 py-2 rounded-xl hover:bg-[#F0F7F2] text-left text-sm">
          <span className="w-8 h-8 rounded-lg grid place-items-center shrink-0"
            style={{ background: STEP_META[t].bg, color: STEP_META[t].color }}>
            <Icon size={16} /></span>
          <span className="min-w-0">
            <span className="block font-medium truncate">
              {group === "Deal" && t === "create_next_action"
                ? "Deal next action" : STEP_META[t].title}</span>
            <span className="block text-xs text-[#777] truncate">{STEP_META[t].desc}</span>
          </span></button>;
      })}
    </div>)}
  </div>;
}

/* ---------------------------------------------------------- picker data */
type Named = { id: string; name: string };
type Pipeline = Named & { stages: { id: string; name: string; is_won?: boolean; is_lost?: boolean }[] };
type EmailTemplate = Named & { subject?: string; body_html?: string; body_text?: string; visibility?: string };

function usePickers(businessId: string) {
  const base = `/api/v1/businesses/${businessId}`;
  const opts = { retry: false as const, staleTime: 60_000 };
  const tags = useQuery({ queryKey: ["tags", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/tags`) });
  const lists = useQuery({ queryKey: ["lists", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/lists`) });
  const templates = useQuery({ queryKey: ["email-templates", businessId], ...opts,
    queryFn: () => api.get<EmailTemplate[]>(`${base}/email/templates`) });
  const pipelines = useQuery({ queryKey: ["pipelines", businessId], ...opts,
    queryFn: () => api.get<Pipeline[]>(`${base}/pipelines`) });
  const sequences = useQuery({ queryKey: ["sequences", businessId], ...opts,
    queryFn: () => api.get<(Named & { status: string })[]>(`${base}/email/sequences`) });
  const members = useQuery({ queryKey: ["members", businessId], ...opts,
    queryFn: () => api.members(businessId) });
  const customFields = useQuery({ queryKey: ["custom-fields", businessId], ...opts,
    queryFn: () => api.get<{ id: string; key: string; label: string;
      field_type: string; options?: string[] }[]>(`${base}/custom-fields`) });
  const companies = useQuery({ queryKey: ["companies", businessId], ...opts,
    queryFn: async () => (await api.get<{ items: Named[] }>(
      `${base}/companies?page_size=100`)).items });
  const campaigns = useQuery({ queryKey: ["campaigns", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/email/campaigns`) });
  const forms = useQuery({ queryKey: ["forms", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/forms`) });
  const products = useQuery({ queryKey: ["products", businessId], ...opts,
    queryFn: () => api.get<Named[]>(`${base}/products?include_inactive=true`) });
  const exitReasons = useQuery({ queryKey: ["exit-reasons", businessId], ...opts,
    queryFn: () => api.get<(Named & { category: string })[]>(
      `${base}/exit-reasons`) });
  const meta = useQuery({ queryKey: ["automations", "meta", businessId], ...opts,
    queryFn: () => api.get<{ triggers: string[]; actions: string[] }>(`${base}/automations/meta`) });
  return { tags, lists, templates, pipelines, sequences, members,
           customFields, forms, products, exitReasons, meta, companies,
           campaigns };
}
type Pickers = ReturnType<typeof usePickers>;

/** Tag/list picker with inline create (POST returns existing on duplicate). */
function NamePicker({ businessId, kind, items, failed, idValue, nameValue, onPick }: {
  businessId: string; kind: "tags" | "lists"; items?: Named[]; failed?: boolean;
  idValue?: unknown; nameValue?: unknown;
  onPick: (id: string, name: string) => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState("");
  const create = useMutation({
    mutationFn: (name: string) =>
      api.post<Named>(`/api/v1/businesses/${businessId}/${kind}`, { name }),
    onSuccess: (row) => { onPick(row.id, row.name); setDraft("");
      qc.invalidateQueries({ queryKey: [kind, businessId] }); } });
  const label = kind === "tags" ? "tag" : "list";
  if (!items && !failed) return <p className="text-sm text-[#777]">Loading {label}s…</p>;
  if (failed || !items) return <div className="space-y-1">
    <input className="input" value={String(nameValue || "")}
      placeholder={`${label} name`} onChange={(e) => onPick("", e.target.value)} />
    <Hint>Could not load {label}s — type the exact name instead.</Hint></div>;
  const current = items.find((i) => i.id === idValue)
    || items.find((i) => i.name === nameValue);
  return <div className="space-y-2">
    <select className="input" value={current?.id || ""}
      onChange={(e) => { const row = items.find((i) => i.id === e.target.value);
        onPick(row?.id || "", row?.name || ""); }}>
      <option value="">{nameValue && !current
        ? `${String(nameValue)} (will be created)` : `Choose a ${label}…`}</option>
      {items.map((i) => <option key={i.id} value={i.id}>{i.name}</option>)}
    </select>
    <div className="flex gap-2">
      <input className="input" value={draft} placeholder={`New ${label} name`}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && draft.trim()) create.mutate(draft.trim()); }} />
      <button className="btn-ghost shrink-0 !px-3 text-[13px]" disabled={!draft.trim() || create.isPending}
        onClick={() => create.mutate(draft.trim())}><Plus size={14} /> Create</button>
    </div>
    {!items.length && <Hint>No {label}s yet — create the first one below.</Hint>}
    {create.isError && <p className="text-xs text-[#B91C1C]">
      {create.error instanceof Error ? create.error.message : "Create failed"}</p>}
  </div>;
}

/** Pipeline + stage picker. mode "move"/"won": the engine resolves the
 * stage by NAME inside the deal's own pipeline at runtime, so only the
 * stage name is stored (an id from another pipeline would fail there);
 * lost stages are hidden for move (engine blocks them without an exit
 * reason) and only won stages show for won. */
function PipelineStagePicker({ pipelines, cfg, set, requirePipeline,
    mode = "any" }: {
  pipelines?: Pipeline[]; cfg: Record<string, unknown>;
  set: (patch: Record<string, unknown>) => void; requirePipeline?: boolean;
  mode?: "any" | "move" | "won" }) {
  const [browseId, setBrowseId] = useState("");
  if (!pipelines) return <p className="text-sm text-[#777]">Loading pipelines…</p>;
  if (!pipelines.length) return <div className="space-y-3">
    <EmptyNote>No pipelines in this business yet — create one in Pipeline,
      then come back. You can still type names; publishing checks them.</EmptyNote>
    {mode === "any" && <Field label="Pipeline name">
      <input className="input" value={String(cfg.pipeline_name || "")}
        onChange={(e) => set({ pipeline_name: e.target.value, pipeline_id: undefined })} /></Field>}
    <Field label="Stage name"><input className="input" value={String(cfg.stage_name || "")}
      onChange={(e) => set({ stage_name: e.target.value, stage_id: undefined })} /></Field>
  </div>;
  const byName = mode !== "any";
  const pipeline = pipelines.find((pl) => pl.id === browseId)
    || pipelines.find((pl) => pl.id === cfg.pipeline_id)
    || pipelines.find((pl) => pl.name === cfg.pipeline_name)
    || pipelines.find((pl) => pl.stages.some(
        (st) => st.id === cfg.stage_id || st.name === cfg.stage_name))
    || (byName ? pipelines[0] : undefined);
  const stages = (pipeline?.stages || []).filter((st) =>
    mode === "move" ? !st.is_lost : mode === "won" ? st.is_won : true);
  const stageValue = byName
    ? (stages.find((st) => st.name === cfg.stage_name)?.id || "")
    : String(cfg.stage_id || "");
  return <div className="space-y-3">
    <Field label={byName ? "Browse pipeline" : requirePipeline
        ? "Pipeline" : "Pipeline (to pick a stage)"}
      hint={mode === "move"
        ? "Matched by stage name in the deal's own pipeline when it runs."
        : mode === "won"
          ? "Leave empty to use the Won stage of the deal's own pipeline."
          : undefined}>
      <select className="input" value={pipeline?.id || ""}
        onChange={(e) => {
          setBrowseId(e.target.value);
          if (!byName) { const pl = pipelines.find((x) => x.id === e.target.value);
            set({ pipeline_id: pl?.id, pipeline_name: pl?.name,
                  stage_id: undefined, stage_name: undefined }); }
        }}>
        {!byName && <option value="">{requirePipeline
          ? "Default pipeline" : "Choose a pipeline…"}</option>}
        {pipelines.map((pl) => <option key={pl.id} value={pl.id}>{pl.name}</option>)}
      </select></Field>
    <Field label="Stage">
      <select className="input" value={stageValue} disabled={!pipeline}
        onChange={(e) => { const st = stages.find((x) => x.id === e.target.value);
          if (byName) set({ stage_name: st?.name, stage_id: undefined,
                            pipeline_id: undefined, pipeline_name: undefined });
          else set({ stage_id: st?.id, stage_name: st?.name }); }}>
        <option value="">{cfg.stage_name && !stageValue
          ? `${String(cfg.stage_name)} (not in this pipeline)`
          : mode === "won" ? "Won stage (automatic)"
          : requirePipeline ? "First stage (automatic)" : "Choose a stage…"}</option>
        {stages.map((st) =>
          <option key={st.id} value={st.id}>{st.name}{st.is_won ? " (won)" : st.is_lost ? " (lost)" : ""}</option>)}
      </select></Field>
    {mode === "won" && pipeline && !stages.length &&
      <EmptyNote>“{pipeline.name}” has no Won stage — the automatic Won
        stage of the deal's pipeline will be used instead.</EmptyNote>}
  </div>;
}

/* Every field backend automation_service.CONDITION_FIELDS evaluates,
 * grouped for the picker. Id-valued fields (owner/company/pipeline) are
 * picked by name but stored as ids, exactly as the engine compares. */
const CONDITION_FIELD_GROUPS: [string, [string, string][]][] = [
  ["Contact", [
    ["tag", "Has tag"], ["list", "In list"],
    ["lifecycle_stage", "Lifecycle stage"], ["lead_score", "Lead score"],
    ["email_status", "Email status"], ["consent_status", "Consent status"],
    ["source", "Source"], ["owner_user_id", "Owner"],
    ["company_id", "Company"], ["country", "Country"], ["city", "City"],
    ["language", "Language"], ["email", "Email address"],
  ]],
  ["Deal", [
    ["deal_stage", "Deal stage"], ["pipeline_id", "Deal pipeline"],
    ["deal_status", "Deal status"], ["probability", "Deal probability %"],
    ["deal_value_minor", "Deal value (minor units, e.g. cents)"],
    ["mrr_minor", "Deal MRR (minor units)"],
    ["one_time_minor", "Deal one-time value (minor units)"],
    ["currency", "Deal currency"],
  ]],
  ["Email & subscription", [
    ["subscription_status", "Subscription status"],
    ["product_owned", "Product owned"],
    ["email_activity", "Email activity"],
    ["email_sent_count", "Emails sent"], ["email_opened_count", "Email opens"],
    ["email_clicked_count", "Email clicks"],
    ["email_reply_count", "Email replies"],
    ["reply_classification", "Reply classification"],
  ]],
];
const CONDITION_FIELDS = CONDITION_FIELD_GROUPS.flatMap(([, f]) => f);
const OPS: [string, string][] = [["eq", "is"], ["ne", "is not"], ["gt", "greater than"],
  ["gte", "at least"], ["lt", "less than"], ["lte", "at most"],
  ["contains", "contains"], ["in", "is one of"], ["exists", "exists"],
  ["not_exists", "does not exist"]];
const SUBSCRIPTION_STATUSES = ["trial", "active", "past_due", "paused",
  "cancelled", "expired"];
const EMAIL_ACTIVITY = ["sent", "opened", "clicked", "replied", "bounced",
  "failed", "queued"];
const EMAIL_STATUSES = ["subscribed", "unsubscribed", "suppressed", "pending"];
const CONSENT_STATUSES = ["granted", "withdrawn", "denied", "pending", "unknown"];
const NUMERIC_FIELDS = new Set(["lead_score", "deal_value_minor", "mrr_minor",
  "one_time_minor", "email_sent_count", "email_opened_count",
  "email_clicked_count", "email_reply_count", "probability"]);

/** Condition builder with AND/OR groups (Phase B). Value pickers for
 * tag/list/stage/product/classification/subscription/email-activity when
 * the picker data loaded; free text otherwise (server validates refs). */
function ConditionRows({ value, onChange, pickers, depth = 0 }: {
  value: Conditions; onChange: (c: Conditions) => void;
  pickers: Pickers; depth?: number }) {
  // Backend accepts legacy aliases (lifecycle, tags, stage_name…);
  // show them under their canonical field instead of "unknown field".
  const FIELD_ALIASES: Record<string, string> = {
    lifecycle: "lifecycle_stage", tags: "tag", lists: "list",
    stage_name: "deal_stage", product: "product_owned",
    classification: "reply_classification" };
  const rows = (value.conditions || []).map((r) =>
    FIELD_ALIASES[r.field] ? { ...r, field: FIELD_ALIASES[r.field] } : r);
  const groups = value.groups || [];
  const customFields = pickers.customFields.data;
  const setRows = (next: typeof rows) => onChange({ ...value, conditions: next });
  const coerce = (field: string, op: string, raw: string): unknown => {
    if (op === "in") return raw.split(",").map((v) => v.trim()).filter(Boolean)
      .map((v) => NUMERIC_FIELDS.has(field) && !Number.isNaN(Number(v))
        ? Number(v) : v);
    if (NUMERIC_FIELDS.has(field) && raw !== "" && !Number.isNaN(Number(raw))) {
      return Number(raw);
    }
    return raw;
  };
  const named = (items?: Named[]) =>
    items?.map((t) => ({ value: t.name, label: t.name })) ?? null;
  const plain = (values: string[]) =>
    values.map((v) => ({ value: v, label: v.replaceAll("_", " ") }));
  const valueOptions = (field: string):
      { value: string; label: string }[] | null => {
    switch (field) {
      case "tag": case "tags": return named(pickers.tags.data);
      case "list": case "lists": return named(pickers.lists.data);
      case "lifecycle_stage": case "lifecycle": return plain(LIFECYCLES);
      case "deal_stage": case "stage_name":
        return pickers.pipelines.data
          ? [...new Set(pickers.pipelines.data.flatMap(
              (pl) => pl.stages.map((st) => st.name)))]
              .map((name) => ({ value: name, label: name })) : null;
      case "pipeline_id":
        return pickers.pipelines.data?.map(
          (pl) => ({ value: pl.id, label: pl.name })) ?? null;
      case "owner_user_id":
        return pickers.members.data?.map(
          (m) => ({ value: m.user_id, label: `${m.name} (${m.role})` })) ?? null;
      case "company_id":
        return pickers.companies.data?.map(
          (c) => ({ value: c.id, label: c.name })) ?? null;
      case "product_owned": case "product": return named(pickers.products.data);
      case "reply_classification": case "classification":
        return plain(CLASSIFICATIONS);
      case "subscription_status": return plain(SUBSCRIPTION_STATUSES);
      case "email_activity": return plain(EMAIL_ACTIVITY);
      case "email_status": return plain(EMAIL_STATUSES);
      case "consent_status": return plain(CONSENT_STATUSES);
      case "currency": return plain(["EUR", "HUF", "USD"]);
      case "deal_status": return plain(["open", "won", "lost",
        "disqualified", "archived"]);
      default: {
        if (field.startsWith("custom.")) {
          const def = customFields?.find((f) => `custom.${f.key}` === field);
          if (def?.field_type === "checkbox")
            return [{ value: "true", label: "Yes" },
                    { value: "false", label: "No" }];
          if (def?.options?.length) return plain(def.options);
        }
        return null;
      }
    }
  };
  const coerceOption = (field: string, raw: string): unknown => {
    const def = field.startsWith("custom.")
      ? customFields?.find((f) => `custom.${f.key}` === field) : undefined;
    if (def?.field_type === "checkbox") return raw === "true";
    if (def?.field_type === "number" || def?.field_type === "currency")
      return raw === "" ? "" : Number(raw);
    return raw;
  };
  return <div className={`space-y-2 ${depth ? "border-l-2 border-[#E3FAF5] pl-3" : ""}`}>
    <div className="flex flex-wrap items-center gap-2">
      <select className="input !w-36" value={value.match || "all"} aria-label="Match"
        onChange={(e) => onChange({ ...value, match: e.target.value })}>
        <option value="all">Match all (AND)</option>
        <option value="any">Match any (OR)</option>
      </select>
      <button className="btn-ghost !px-3 text-[13px]" onClick={() =>
        setRows([...rows, { field: "lead_score", op: "gte", value: 50 }])}>
        <Plus size={14} /> Condition</button>
      {depth < 2 && <button className="btn-ghost !px-3 text-[13px]" onClick={() =>
        onChange({ ...value, groups: [...groups,
          { match: "any", conditions: [{ field: "tag", op: "eq", value: "" }] }] })}>
        <Plus size={14} /> Group</button>}
    </div>
    {rows.map((row, i) => {
      const options = valueOptions(row.field);
      const setRow = (patch: Partial<typeof row>) =>
        setRows(rows.map((r, j) => j === i ? { ...r, ...patch } : r));
      const listField = ["tag", "tags", "list", "lists", "product_owned",
        "product", "subscription_status", "email_activity"].includes(row.field);
      const allowedOps = NUMERIC_FIELDS.has(row.field)
        ? ["eq", "ne", "gt", "gte", "lt", "lte", "in", "exists", "not_exists"]
        : listField
          ? ["eq", "ne", "contains", "in", "exists", "not_exists"]
          : ["eq", "ne", "contains", "in", "exists", "not_exists"];
      const selectedValues = (Array.isArray(row.value) ? row.value : [])
        .map((v) => String(v));
      const needsValue = !["exists", "not_exists"].includes(row.op)
        && (row.value === "" || row.value == null
          || (Array.isArray(row.value) && !row.value.length));
      return <div key={i} className="border border-[#E5E7EB] rounded-xl p-2 space-y-2">
      <div className="flex gap-2">
        <select className="input min-w-0" value={row.field} aria-label="Condition field"
          onChange={(e) => setRow({ field: e.target.value, value: "",
            op: NUMERIC_FIELDS.has(e.target.value) ? "gte" : "eq" })}>
          {CONDITION_FIELD_GROUPS.map(([group, fields]) =>
            <optgroup key={group} label={group}>
              {fields.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </optgroup>)}
          {customFields?.length ? <optgroup label="Custom fields">
            {customFields.map((f) =>
              <option key={f.key} value={`custom.${f.key}`}>{f.label}</option>)}
          </optgroup> : null}
          {!CONDITION_FIELDS.some(([v]) => v === row.field)
            && !customFields?.some((f) => `custom.${f.key}` === row.field)
            && <option value={row.field}>{row.field} (unknown field)</option>}
        </select>
        <button aria-label="Remove condition" title="Remove condition"
          className="shrink-0 rounded-full p-1.5 text-[#777] hover:bg-[#FEE2E2] hover:text-[#B91C1C]"
          onClick={() => setRows(rows.filter((_, j) => j !== i))}><Trash2 size={16} /></button>
      </div>
      <div className="flex flex-wrap gap-2">
        <select className="input !w-36 shrink-0" value={row.op} aria-label="Condition operator"
          onChange={(e) => setRow({ op: e.target.value,
            value: e.target.value === "in" && !Array.isArray(row.value)
              ? (row.value === "" || row.value == null ? [] : [row.value])
              : e.target.value !== "in" && Array.isArray(row.value)
                ? (row.value[0] ?? "") : row.value })}>
          {OPS.filter(([v]) => allowedOps.includes(v) || v === row.op)
            .map(([v, l]) => <option key={v} value={v}>
              {listField && v === "eq" ? "includes"
                : listField && v === "ne" ? "does not include" : l}</option>)}
        </select>
        {!["exists", "not_exists"].includes(row.op) && options && row.op !== "in" &&
          <select className="input flex-1 min-w-[140px]" aria-label="Condition value"
            value={String(row.value ?? "")}
            onChange={(e) => setRow({ value: coerceOption(row.field, e.target.value) })}>
            <option value="">Choose…</option>
            {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
            {row.value != null && String(row.value) !== ""
              && !options.some((o) => o.value === String(row.value))
              && <option value={String(row.value)}>{String(row.value)} (not found)</option>}
          </select>}
        {!["exists", "not_exists"].includes(row.op) && !options &&
          <input className="input flex-1 min-w-[140px]" aria-label="Condition value"
            type={NUMERIC_FIELDS.has(row.field) ? "number" : "text"}
            value={Array.isArray(row.value) ? row.value.join(", ") : String(row.value ?? "")}
            placeholder={row.op === "in" ? "comma, separated, values" : "value"}
            onChange={(e) => setRow({
              value: coerce(row.field, row.op, e.target.value) })} />}
      </div>
      {row.op === "in" && options && <div className="flex flex-wrap gap-1.5"
          role="group" aria-label="Condition values">
        {options.length ? options.map((o) => {
          const on = selectedValues.includes(o.value);
          return <button key={o.value} type="button" aria-pressed={on}
            onClick={() => setRow({ value: on
              ? selectedValues.filter((v) => v !== o.value)
                  .map((v) => coerceOption(row.field, v))
              : [...selectedValues, o.value]
                  .map((v) => coerceOption(row.field, v)) })}
            className={`px-2.5 py-1 rounded-full text-xs font-semibold border
              ${on ? "bg-[#00B14F] text-white border-[#00B14F]"
                   : "bg-white border-[#E5E7EB] hover:bg-[#F7FAF8]"}`}>
            {o.label}</button>;
        }) : <Hint>Nothing to choose yet in this business.</Hint>}
      </div>}
      {needsValue && <p className="text-xs text-[#92400E]">
        Choose a value — an empty condition never matches as intended.</p>}
    </div>;
    })}
    {groups.map((group, gi) => <div key={gi}
        className="border border-[#E5E7EB] rounded-xl p-2">
      <div className="flex items-center justify-between">
        <p className="text-xs font-bold uppercase tracking-wide text-[#777]">
          Group {gi + 1}</p>
        <button aria-label="Remove group" title="Remove group"
          className="rounded-full p-1.5 text-[#777] hover:bg-[#FEE2E2] hover:text-[#B91C1C]"
          onClick={() =>
          onChange({ ...value, groups: groups.filter((_, j) => j !== gi) })}>
          <Trash2 size={15} /></button>
      </div>
      <ConditionRows value={group} pickers={pickers} depth={depth + 1}
        onChange={(next) => onChange({ ...value,
          groups: groups.map((g, j) => j === gi ? next : g) })} />
    </div>)}
    {!rows.length && !groups.length &&
      <p className="text-xs text-[#777]">No conditions — always matches.
        Add one above, or a group for nested AND/OR logic.</p>}
  </div>;
}

/** Send-email step: explicit Template vs Custom mode. A chosen template
 * is authoritative at send time (stale custom body never overrides it);
 * only the optional subject override may replace the template subject. */
function SendEmailForm({ businessId, cfg, set, shared, template,
    templatesLoading, templatesFailed }: {
  businessId: string; cfg: Record<string, unknown>;
  set: (patch: Record<string, unknown>) => void;
  shared: EmailTemplate[]; template?: EmailTemplate;
  templatesLoading: boolean; templatesFailed: boolean }) {
  // Default to template unless the step already carries custom
  // content: opening the panel must not turn an unconfigured step
  // into a "custom email" holding the editor's starter placeholder.
  const [mode, setMode] = useState<"template" | "custom">(
    cfg.template_id || cfg.template_name ? "template"
    : cfg.subject || cfg.body_html || cfg.body_text || cfg.design_json
      ? "custom" : "template");
  const previewText = template
    ? (template.body_text || (template.body_html || "")
        .replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim()) : "";
  return <div className="space-y-3">
    <div className="flex gap-1" role="group" aria-label="Email source">
      {([["template", "Use a template"], ["custom", "Write custom email"]] as const)
        .map(([value, label]) =>
          <button key={value} type="button" aria-pressed={mode === value}
            onClick={() => { setMode(value);
              if (value === "custom") set({ template_id: undefined,
                template_name: undefined, subject_override: undefined }); }}
            className={`px-3 py-1.5 rounded-full text-sm font-semibold border
              ${mode === value ? "bg-[#2E2E2E] text-white border-[#2E2E2E]"
                               : "bg-white border-[#E5E7EB] hover:bg-[#F7FAF8]"}`}>
            {label}</button>)}
    </div>
    <SenderPicker businessId={businessId} cfg={cfg} set={set} />
    {mode === "template" ? <>
      <Field label="Email template (shared)"
        hint="Only shared templates can run in automations — private templates stay personal.">
        {templatesLoading
          ? <p className="text-sm text-[#777]">Loading templates…</p>
          : templatesFailed
          ? <input className="input" value={String(cfg.template_name || "")}
              placeholder="Template name"
              onChange={(e) => set({ template_name: e.target.value, template_id: undefined })} />
          : shared.length
          ? <select className="input" value={template?.id || ""}
              onChange={(e) => { const t = shared.find((x) => x.id === e.target.value);
                set({ template_id: t?.id, template_name: t?.name }); }}>
              <option value="">{cfg.template_name && !template
                ? `${String(cfg.template_name)} (not found)` : "Choose a template…"}</option>
              {shared.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          : <EmptyNote>No shared templates yet — create one in Email →
              Templates (visibility: shared), or write a custom email
              above.</EmptyNote>}
      </Field>
      {template && <div className="bg-[#F7FAF8] border border-[#E5E7EB] rounded-2xl p-3">
        <p className="text-xs font-bold uppercase tracking-wide text-[#777]">Preview</p>
        <p className="font-semibold text-sm mt-1">{template.subject || "(no subject)"}</p>
        {template.body_html
          ? <iframe title="Template preview" sandbox="" srcDoc={template.body_html}
              className="w-full h-64 bg-white rounded-xl border border-[#E5E7EB] mt-2" />
          : <p className="text-sm text-[#555] mt-1 whitespace-pre-wrap line-clamp-6">
              {previewText}</p>}
      </div>}
      <Field label="Subject override (optional)"
        hint="Leave empty to use the template subject. Variables work here too.">
        <input className="input" value={String(cfg.subject_override ?? "")}
          placeholder={template?.subject || "Template subject"}
          onChange={(e) => set({ subject_override: e.target.value || undefined })} />
      </Field>
    </> : <>
      <EmailBlockEditor businessId={businessId}
        initialDesignJson={typeof cfg.design_json === "string" ? cfg.design_json : null}
        initialHtml={String(cfg.body_html ?? "")}
        subject={String(cfg.subject ?? "")}
        onSubjectChange={(subject) => set({ subject })}
        onChange={(value) => set({ design_json: value.designJson,
          body_html: value.bodyHtml, body_text: value.bodyText,
          preheader: value.preheader || undefined })}
        purpose="campaign" />
      <Hint>Preview includes desktop/mobile/dark and send-test. Drag the
        panel edge wider or expand to full screen if needed.</Hint>
    </>}
  </div>;
}

/* ------------------------------------------------------------- step form */
/** Sender picker for email steps: campaign identities assigned to this
 * business (system identity is never offered — engine blocks it).
 * Empty = business default at send time (cfg.sending_account_id). */
function SenderPicker({ businessId, cfg, set }: { businessId: string;
  cfg: Record<string, unknown>;
  set: (patch: Record<string, unknown>) => void }) {
  const available = useAvailableIdentities(businessId, "campaign");
  const senders = (available.data?.items ?? [])
    .filter((i) => i.sending_account_id);
  const current = senders.find((i) => i.sending_account_id === cfg.sending_account_id);
  return <Field label="Send from"
    hint="Default uses the business campaign sender at send time. Suppression, unsubscribe and daily caps are rechecked when the email actually sends.">
    {available.isLoading
      ? <p className="text-sm text-[#777]">Loading senders…</p>
      : senders.length
        ? <select className="input" value={String(cfg.sending_account_id || "")}
            onChange={(e) => { const sender = senders.find(
                (i) => i.sending_account_id === e.target.value);
              set({ sending_account_id: sender?.sending_account_id,
                    sender_name: sender
                      ? `${sender.from_name || sender.name} <${sender.from_email}>`
                      : undefined }); }}>
            <option value="">{cfg.sending_account_id && !current
              ? "Previously chosen sender (no longer assigned) — pick again"
              : "Business default sender"}</option>
            {senders.map((i) =>
              <option key={i.identity_id} value={i.sending_account_id || ""}>
                {i.from_name || i.name} &lt;{i.from_email}&gt;
                {i.is_default ? " (default)" : ""}</option>)}
          </select>
        : <EmptyNote>No campaign sender is assigned to this business yet —
            set one up in Settings → Email, or this step will fail when it
            runs.</EmptyNote>}
  </Field>;
}

/** Days/hours/minutes duration stored as cfg[daysKey] + fractional
 * cfg[hoursKey] (the engine's format; minutes ride in the fraction). */
function DurationFields({ cfg, set, daysKey, hoursKey }: {
  cfg: Record<string, unknown>;
  set: (patch: Record<string, unknown>) => void;
  daysKey: string; hoursKey: string }) {
  const totalHours = Number(cfg[hoursKey] || 0);
  const days = Number(cfg[daysKey] || 0);
  const hours = Math.floor(totalHours);
  const minutes = Math.round((totalHours - hours) * 60);
  const update = (d: number, h: number, m: number) => set({
    [daysKey]: d || undefined,
    [hoursKey]: h + m / 60 || undefined });
  const cell = (label: string, value: number, max: number,
      onChange: (v: number) => void) =>
    <Field label={label}><input className="input" type="number" min={0}
      max={max} value={value || ""}
      onChange={(e) => onChange(Math.max(0,
        Math.min(max, Number(e.target.value) || 0)))} /></Field>;
  return <div className="grid grid-cols-3 gap-2">
    {cell("Days", days, 365, (v) => update(v, hours, minutes))}
    {cell("Hours", hours, 23, (v) => update(days, v, minutes))}
    {cell("Minutes", minutes, 59, (v) => update(days, hours, v))}
  </div>;
}

/** ISO UTC <-> datetime-local value in the viewer's timezone. */
const toLocalInput = (iso: unknown): string => {
  if (!iso) return "";
  const d = new Date(String(iso));
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
    + `T${pad(d.getHours())}:${pad(d.getMinutes())}`;
};
function StepForm({ businessId, step, onChange }: { businessId: string;
  step: Step; onChange: (s: Step) => void }) {
  const pickers = usePickers(businessId);
  const cfg = (step.config || {}) as Record<string, unknown>;
  const set = (patch: Record<string, unknown>) => {
    const next = { ...cfg };
    for (const [k, v] of Object.entries(patch)) {
      if (v === undefined) delete next[k]; else next[k] = v;
    }
    onChange({ ...step, config: next });
  };
  const text = (key: string, label: string, placeholder = "", hint?: string) =>
    <Field label={label} hint={hint}><input className="input" value={String(cfg[key] ?? "")}
      placeholder={placeholder} onChange={(e) => set({ [key]: e.target.value })} /></Field>;
  const num = (key: string, label: string, min?: number, max?: number) =>
    <Field label={label}><input className="input" type="number" min={min} max={max}
      value={String(cfg[key] ?? "")}
      onChange={(e) => set({ [key]: e.target.value === "" ? undefined
        : Math.min(max ?? Infinity, Math.max(min ?? -Infinity,
            Number(e.target.value))) })} /></Field>;
  const memberSelect = (label: string, allowBlank: string,
      key = "user_id", hint?: string) =>
    <Field label={label} hint={hint}>
      {pickers.members.isLoading
        ? <p className="text-sm text-[#777]">Loading team members…</p>
        : pickers.members.data?.length
        ? <select className="input" value={String(cfg[key] || "")}
            onChange={(e) => { const m = pickers.members.data?.find((x) => x.user_id === e.target.value);
              set({ [key]: e.target.value || undefined, owner_name: m?.name }); }}>
            <option value="">{cfg[key] && !pickers.members.data
                .some((m) => m.user_id === cfg[key])
              ? "Previously chosen user (no longer a member)" : allowBlank}</option>
            {pickers.members.data.map((m) =>
              <option key={m.user_id} value={m.user_id}>{m.name} ({m.role})</option>)}
          </select>
        : <EmptyNote>No team members found for this business.</EmptyNote>}
    </Field>;

  switch (step.type) {
    case "add_tag": case "remove_tag":
      return <Field label="Tag" hint={step.type === "add_tag"
          ? "A new name is created automatically when this runs."
          : "Only an existing tag can be removed."}>
        <NamePicker businessId={businessId} kind="tags"
        items={pickers.tags.data} failed={pickers.tags.isError}
        idValue={cfg.tag_id} nameValue={cfg.tag_name}
        onPick={(id, name) => set({ tag_id: id || undefined, tag_name: name || undefined })} /></Field>;
    case "add_list": case "remove_list":
      return <Field label="List" hint={step.type === "add_list"
          ? "A new name is created automatically when this runs."
          : "Only an existing list can be removed from."}>
        <NamePicker businessId={businessId} kind="lists"
        items={pickers.lists.data} failed={pickers.lists.isError}
        idValue={cfg.list_id} nameValue={cfg.list_name}
        onPick={(id, name) => set({ list_id: id || undefined, list_name: name || undefined })} /></Field>;
    case "update_lifecycle":
      return <Field label="Lifecycle stage"><select className="input"
        value={String(cfg.lifecycle_stage || "")}
        onChange={(e) => set({ lifecycle_stage: e.target.value })}>
        <option value="">Choose…</option>
        {LIFECYCLES.map((l) => <option key={l} value={l}>{l.toUpperCase() === l ? l : l}</option>)}
      </select></Field>;
    case "update_score": {
      const mode = cfg.score != null ? "set" : "delta";
      return <div className="space-y-3">
        <Field label="Mode"><select className="input" value={mode}
          onChange={(e) => e.target.value === "set"
            ? set({ score: 50, delta: undefined }) : set({ delta: 10, score: undefined })}>
          <option value="delta">Add / subtract points</option>
          <option value="set">Set absolute score</option></select></Field>
        {mode === "set" ? num("score", "Score (0–100)", 0, 100)
          : num("delta", "Points (can be negative)", -100, 100)}
        <Hint>The score is always kept between 0 and 100.</Hint>
      </div>;
    }
    case "assign_owner":
      return memberSelect("Owner", "Choose an owner…", "user_id",
        "Sets the owner on the contact and on their deal in context.");
    case "update_custom_field": {
      const fields = pickers.customFields.data || [];
      const field = fields.find((f) => f.key === cfg.key);
      if (pickers.customFields.isLoading)
        return <p className="text-sm text-[#777]">Loading custom fields…</p>;
      if (!fields.length) return <EmptyNote>No custom fields in this
        business yet — add one under Contacts → Custom fields, then pick
        it here.</EmptyNote>;
      const multi = field?.field_type === "multi_select";
      const selected = Array.isArray(cfg.value) ? cfg.value.map(String) : [];
      return <div className="space-y-3">
        <Field label="Custom field">
          <select className="input" value={String(cfg.key || "")}
            onChange={(e) => { const f = fields.find((x) => x.key === e.target.value);
              set({ key: f?.key, custom_field_id: f?.id, value: undefined }); }}>
            <option value="">{cfg.key && !field
              ? `${String(cfg.key)} (not found)` : "Choose…"}</option>
            {fields.map((f) => <option key={f.id} value={f.key}>
              {f.label} ({f.field_type.replaceAll("_", " ")})</option>)}
          </select>
        </Field>
        {field && <Field label="Value">
          {field.field_type === "checkbox"
            ? <select className="input" value={String(cfg.value ?? "false")}
                onChange={(e) => set({ value: e.target.value === "true" })}>
                <option value="true">Yes</option><option value="false">No</option></select>
            : field.field_type === "dropdown" && field.options?.length
            ? <select className="input" value={String(cfg.value ?? "")}
                onChange={(e) => set({ value: e.target.value })}>
                <option value="">Choose…</option>
                {field.options.map((o) => <option key={o} value={o}>{o}</option>)}
              </select>
            : multi && field.options?.length
            ? <span className="flex flex-wrap gap-1.5">
                {field.options.map((o) => { const on = selected.includes(o);
                  return <button key={o} type="button" aria-pressed={on}
                    onClick={() => set({ value: on
                      ? selected.filter((v) => v !== o) : [...selected, o] })}
                    className={`px-2.5 py-1 rounded-full text-xs font-semibold border
                      ${on ? "bg-[#00B14F] text-white border-[#00B14F]"
                           : "bg-white border-[#E5E7EB]"}`}>{o}</button>; })}
              </span>
            : <input className="input" value={String(cfg.value ?? "")}
                type={field.field_type === "number" || field.field_type === "currency"
                  ? "number" : field.field_type === "date" ? "date"
                  : field.field_type === "url" ? "url" : "text"}
                placeholder={field.field_type === "url" ? "https://…" : ""}
                onChange={(e) => set({ value:
                  field.field_type === "number" || field.field_type === "currency"
                    ? (e.target.value === "" ? undefined : Number(e.target.value))
                    : e.target.value })} />}
        </Field>}
      </div>;
    }
    case "create_deal":
      return <div className="space-y-3">
        {text("title", "Deal title", "Deal for {{first_name}}",
          "Leave empty for “Deal for <first name>”.")}
        <PipelineStagePicker pipelines={pickers.pipelines.data} cfg={cfg} set={set} requirePipeline />
        {memberSelect("Deal owner", "Contact owner", "owner_user_id")}
      </div>;
    case "move_deal":
      return <div className="space-y-3">
        <PipelineStagePicker pipelines={pickers.pipelines.data} cfg={cfg} set={set} mode="move" />
        <Hint>Uses the contact's deal in context (or their latest open
          deal). To mark a deal lost, use “Mark deal lost” so an exit
          reason is recorded.</Hint>
      </div>;
    case "mark_deal_won":
      return <div className="space-y-3">
        <p className="text-sm text-[#555]">Moves the deal to its pipeline's
          Won stage. Subscription/project setup stays a separate finance
          step — nothing is charged here.</p>
        <PipelineStagePicker pipelines={pickers.pipelines.data} cfg={cfg} set={set} mode="won" />
        {text("won_reason", "Won reason (optional)")}
      </div>;
    case "mark_deal_lost": {
      const reasons = pickers.exitReasons.data || [];
      const current = reasons.find((r) => r.id === cfg.exit_reason_id)
        || reasons.find((r) => r.name === cfg.exit_reason_name);
      return <div className="space-y-3">
        <p className="text-sm text-[#555]">Marks the deal lost. An exit
          reason is required and recorded on the deal.</p>
        <Field label="Exit reason">
          {reasons.length
            ? <select className="input" value={current?.id || ""}
                onChange={(e) => { const r = reasons.find((x) => x.id === e.target.value);
                  set({ exit_reason_id: r?.id, exit_reason_name: r?.name,
                        exit_category: r?.category }); }}>
                <option value="">Choose a reason…</option>
                {reasons.map((r) =>
                  <option key={r.id} value={r.id}>{r.name}</option>)}
              </select>
            : <select className="input" value={String(cfg.exit_category || "")}
                onChange={(e) => set({ exit_category: e.target.value,
                  exit_reason_id: undefined, exit_reason_name: undefined })}>
                <option value="">Choose a category…</option>
                {["price", "timing", "no_reply", "competitor",
                  "not_interested", "no_budget", "wrong_fit",
                  "chose_alternative", "no_need", "missing_feature",
                  "trust_concern", "other"].map((c) =>
                  <option key={c} value={c}>{c.replaceAll("_", " ")}</option>)}
              </select>}
        </Field>
        {reasons.length > 0 && <Field label="Category (from reason)">
          <input className="input" disabled
            value={String(cfg.exit_category || current?.category || "—")} /></Field>}
        {text("exit_note", "Note (optional)")}
        {text("competitor", "Competitor (optional)")}
      </div>;
    }
    case "create_next_action":
      return <div className="space-y-3">
        {text("title", "Task title", "Follow up")}
        {num("due_in_days", "Due in days (0 = today)", 0, 365)}
        <Field label="Priority"><select className="input"
          value={String(cfg.priority || "normal")}
          onChange={(e) => set({ priority: e.target.value })}>
          {["low", "normal", "high", "urgent"].map((p) => <option key={p} value={p}>{p}</option>)}
        </select></Field>
        {memberSelect("Assignee", "Deal/contact owner", "user_id",
          "Creates a real task linked to the contact/deal and notifies the assignee.")}
      </div>;
    case "send_custom_email":
      return <div className="space-y-3">
        <SenderPicker businessId={businessId} cfg={cfg} set={set} />
        <EmailBlockEditor businessId={businessId}
          initialDesignJson={typeof cfg.design_json === "string" ? cfg.design_json : null}
          initialHtml={String(cfg.body_html ?? "")}
          subject={String(cfg.subject ?? "")}
          onSubjectChange={(subject) => set({ subject })}
          onChange={(value) => set({ design_json: value.designJson,
            body_html: value.bodyHtml, body_text: value.bodyText,
            preheader: value.preheader || undefined })}
          purpose="campaign" />
        <Hint>Use Preview for desktop/mobile/dark and to send yourself a
          test. Variables like {"{{first_name}}"} are filled per contact.
          Drag the panel edge wider, or expand to full screen (top right),
          if the editor feels cramped.</Hint>
      </div>;
    case "send_email": {
      const shared = (pickers.templates.data || []).filter((t) => t.visibility !== "private");
      const template = shared.find((t) => t.id === cfg.template_id)
        || shared.find((t) => t.name === cfg.template_name);
      return <SendEmailForm businessId={businessId} cfg={cfg} set={set}
        shared={shared} template={template}
        templatesLoading={pickers.templates.isLoading}
        templatesFailed={pickers.templates.isError} />;
    }
    case "enroll_sequence": case "stop_sequence": {
      const seqs = pickers.sequences.data || [];
      const current = seqs.find((x) => x.id === cfg.sequence_id)
        || seqs.find((x) => x.name === cfg.sequence_name);
      return <div className="space-y-3">
        <Field label="Sequence" hint={step.type === "stop_sequence"
            ? "Leave empty to stop every active sequence for this contact."
            : "The contact starts at step 1; already-enrolled contacts restart."}>
          {pickers.sequences.isLoading
            ? <p className="text-sm text-[#777]">Loading sequences…</p>
            : seqs.length || !pickers.sequences.isError
            ? seqs.length
              ? <select className="input" value={current?.id || ""}
                  onChange={(e) => { const x = seqs.find((y) => y.id === e.target.value);
                    set({ sequence_id: x?.id, sequence_name: x?.name }); }}>
                  <option value="">{step.type === "stop_sequence"
                    ? "All sequences" : cfg.sequence_name
                      ? `${String(cfg.sequence_name)} (not found)` : "Choose a sequence…"}</option>
                  {seqs.map((x) => <option key={x.id} value={x.id}>{x.name} ({x.status})</option>)}
                </select>
              : <EmptyNote>No sequences yet — create one in Email → Cold
                  sequences first.</EmptyNote>
            : <input className="input" value={String(cfg.sequence_name || "")}
                placeholder="Sequence name"
                onChange={(e) => set({ sequence_name: e.target.value, sequence_id: undefined })} />}
        </Field>
        {step.type === "enroll_sequence" && current && current.status !== "active" &&
          <p className="text-sm text-[#92400E] bg-[#FEF3C7] rounded-xl px-3 py-2">
            “{current.name}” is {current.status} — enrollment will fail
            until the sequence is activated.</p>}
      </div>;
    }
    case "notify":
      return <div className="space-y-3">
        <Field label="Notify"><select className="input"
          value={cfg.user_id ? "user" : String(cfg.target || "owner")}
          onChange={(e) => e.target.value === "user"
            ? set({ target: "user" })
            : set({ target: e.target.value, user_id: undefined })}>
          <option value="owner">Contact/deal owner</option>
          <option value="managers">Managers</option>
          <option value="user">Specific user…</option>
        </select></Field>
        {cfg.target === "user" || Boolean(cfg.user_id)
          ? memberSelect("User", "Choose a user…") : null}
        {text("title", "Title", "Positive reply received",
          "Empty uses the automation name. In-app notification + push if enabled.")}
        <Field label="Body"><textarea className="input !h-20 py-2"
          value={String(cfg.body ?? "")}
          onChange={(e) => set({ body: e.target.value })} /></Field>
      </div>;
    case "wait": {
      const mode = String(cfg.mode || "delay");
      return <div className="space-y-3">
        <Field label="Wait type"><select className="input" value={mode}
          onChange={(e) => {
            const next = e.target.value;
            if (next === "event") set({ mode: next, event: cfg.event || "reply",
              timeout_days: cfg.timeout_days ?? 3,
              event_steps: cfg.event_steps || [],
              timeout_steps: cfg.timeout_steps || [] });
            else set({ mode: next });
          }}>
          <option value="delay">Fixed delay</option>
          <option value="until">Until date/time</option>
          <option value="event">Wait for event (with timeout)</option>
        </select></Field>
        {mode === "delay" && <>
          <div className="flex flex-wrap gap-2">
            {([["15 min", 0, 0.25], ["1 hour", 0, 1], ["1 day", 1, 0],
              ["3 days", 3, 0], ["7 days", 7, 0]] as const)
              .map(([label, d, h]) => <button key={label} className="btn-ghost !px-2.5 !py-1 text-xs"
                onClick={() => set({ days: d || undefined, hours: h || undefined })}>{label}</button>)}
          </div>
          <DurationFields cfg={cfg} set={set} daysKey="days" hoursKey="hours" />
          {!(Number(cfg.days || 0) || Number(cfg.hours || 0)) &&
            <p className="text-xs text-[#92400E]">Set a duration longer than zero.</p>}
          <Hint>The contact waits here, then continues below.</Hint>
        </>}
        {mode === "until" && <>
          <Field label="Continue at"><input className="input" type="datetime-local"
            value={toLocalInput(cfg.until || cfg.until_at)}
            onChange={(e) => set({ until: e.target.value
              ? new Date(e.target.value).toISOString() : undefined,
              until_at: undefined })} /></Field>
          {cfg.until && new Date(String(cfg.until)).getTime() <= Date.now()
            ? <p className="text-xs text-[#B91C1C]">This time is in the past —
                publishing is blocked until you pick a future date/time.</p>
            : <Hint>Shown in your timezone ({Intl.DateTimeFormat()
                .resolvedOptions().timeZone}), stored as UTC.</Hint>}
        </>}
        {mode === "event" && <>
          <Field label="Event"><select className="input"
            value={String(cfg.event || "reply")}
            onChange={(e) => set({ event: e.target.value })}>
            <option value="reply">Contact replies</option>
            <option value="open">Email opened</option>
            <option value="click">Email clicked</option>
            <option value="tag">Tag added</option>
          </select></Field>
          {cfg.event === "tag" &&
            <Field label="Only this tag"><NamePicker businessId={businessId}
              kind="tags" items={pickers.tags.data}
              failed={pickers.tags.isError}
              idValue={cfg.tag_id} nameValue={cfg.tag_name}
              onPick={(id, name) => set({ tag_id: id || undefined,
                tag_name: name || undefined })} /></Field>}
          {cfg.event === "reply" &&
            <Field label="Only when classification is"><select className="input"
              value={String(cfg.classification || "")}
              onChange={(e) => set({ classification: e.target.value || undefined })}>
              <option value="">Any reply</option>
              {CLASSIFICATIONS.map((c) =>
                <option key={c} value={c}>{c.replaceAll("_", " ")}</option>)}
            </select></Field>}
          <Field label="Timeout after">
            <DurationFields cfg={cfg} set={set}
              daysKey="timeout_days" hoursKey="timeout_hours" /></Field>
          {!(Number(cfg.timeout_days || 0) || Number(cfg.timeout_hours || 0)) &&
            <p className="text-xs text-[#92400E]">Set a timeout so contacts
              do not wait forever.</p>}
          <p className="text-xs text-[#777]">If the event happens, contacts
            take the <strong className="text-[#007A38]">Event</strong> column;
            after the timeout they take the
            <strong className="text-[#B91C1C]"> Timeout</strong> column.
            Both merge back below. Use “+” on each column to add steps.</p>
        </>}
      </div>;
    }
    case "goal":
      return <div className="space-y-3">
        <p className="text-sm text-[#555]">Exit condition, checked
          <strong> before every step</strong>: as soon as these conditions
          hold, the contact leaves the automation as
          <strong> goal met</strong> — wherever this node sits.</p>
        <ConditionRows
          value={(cfg.conditions as Conditions) || { match: "all", conditions: [] }}
          pickers={pickers}
          onChange={(conditions) => set({ conditions })} />
        {!((cfg.conditions as Conditions)?.conditions?.length
            || (cfg.conditions as Conditions)?.groups?.length) &&
          <p className="text-xs text-[#92400E]">Add at least one goal
            condition — an empty goal would exit everyone immediately, so
            publishing is blocked.</p>}
      </div>;
    case "end":
      return <p className="text-sm text-[#555]">Stops the automation here
        for this contact. Steps below End in the same column are
        unreachable and block publishing.</p>;
    case "branch":
      return <div className="space-y-3">
        <p className="text-sm text-[#555]">Contacts matching go down the
          <strong className="text-[#007A38]"> Yes</strong> column, everyone else down
          <strong className="text-[#B91C1C]"> No</strong>. Both merge back below.</p>
        <ConditionRows value={(cfg.conditions as Conditions) || { match: "all", conditions: [] }}
          pickers={pickers}
          onChange={(conditions) => set({ conditions })} />
      </div>;
    case "webhook": {
      const urlOk = /^https?:\/\/[^\s/]+/i.test(String(cfg.url || ""));
      return <div className="space-y-3">
        {text("url", "Webhook URL", "https://example.com/hook")}
        {Boolean(cfg.url) && !urlOk &&
          <p className="text-xs text-[#B91C1C]">Enter a full http(s) URL.</p>}
        <Field label="Signing secret"
          hint="Sent as HMAC-SHA256 in the X-CRM-Signature header (sha256=…). Share it with the receiving system so it can verify calls.">
          <span className="flex gap-2">
            <input className="input" type="password" autoComplete="off"
              value={String(cfg.secret ?? "")}
              onChange={(e) => set({ secret: e.target.value })} />
            <button type="button" className="btn-ghost shrink-0 !px-3 text-[13px]"
              onClick={() => set({ secret: Array.from(
                crypto.getRandomValues(new Uint8Array(24)),
                (b) => b.toString(16).padStart(2, "0")).join("") })}>
              Generate</button>
          </span></Field>
        <div className="bg-[#F7FAF8] border border-[#E5E7EB] rounded-2xl p-3">
          <p className="text-xs font-bold uppercase tracking-wide text-[#777]">
            Payload sent (POST JSON)</p>
          <pre className="text-xs mt-1 whitespace-pre-wrap break-all">{`{
  "automation_id": "…", "automation": "…",
  "business_id": "…", "run_id": "…",
  "trigger_type": "…",
  "contact_business_id": "…", "deal_id": "…",
  "payload": { …trigger data… }
}`}</pre>
        </div>
        <Hint>Private/local hosts are blocked by the SSRF guard. A failed
          call fails this step and is visible in Run history / Admin Logs.</Hint>
      </div>;
    }
    case "ai": {
      const action = String(cfg.action || cfg.ai_action || "summarize");
      return <div className="space-y-3">
        <Field label="AI action"><select className="input" value={action}
          onChange={(e) => set({ action: e.target.value, ai_action: undefined })}>
          <option value="summarize">Summarize contact</option>
          <option value="classify">Classify reply</option>
          <option value="draft">Draft email (never auto-sends)</option>
        </select></Field>
        <Hint>{action === "classify"
          ? "Needs a conversation in context (e.g. a reply trigger); the classification is logged on the run."
          : action === "draft"
            ? "Writes a personalized draft into the run log only — add an explicit send step if a human-approved email should go out."
            : "Writes a contact summary + suggested next action into the run log."}
          {" "}Uses the automation model from Settings → LLM; if AI is not
          configured this step fails visibly instead of inventing output.</Hint>
        {action === "draft" && <>
          {text("goal", "Goal", "cold outreach")}
          <Field label="Template text"
            hint="The AI personalizes this text for the contact.">
            <textarea className="input !h-24 py-2"
              value={String(cfg.template_text ?? "")}
              placeholder={"Hi {{first_name}}, …"}
              onChange={(e) => set({ template_text: e.target.value })} /></Field>
        </>}
      </div>;
    }
    default:
      return <p className="text-sm text-[#555]">This step type (“{step.type}”) has no
        form fields yet; its existing configuration is preserved as-is.</p>;
  }
}

/* ---------------------------------------------------------- trigger form */
const TRIGGER_META: Record<string, [string, string]> = {
  contact_created: ["Contact created", "A new contact is added to this business."],
  form_submitted: ["Form submitted", "A lead form submission creates/updates a contact."],
  tag_added: ["Tag added", "The chosen tag (or any tag) is added to a contact."],
  list_added: ["Added to list", "A contact joins the chosen list (or any list)."],
  lifecycle_changed: ["Lifecycle changed", "A contact's lifecycle stage changes."],
  deal_created: ["Deal created", "A new deal is created, optionally in one pipeline/stage."],
  deal_stage_changed: ["Deal stage changed", "A deal moves, optionally into one stage."],
  deal_won: ["Deal won", "A deal is marked won."],
  deal_lost: ["Deal lost", "A deal is marked lost with an exit reason."],
  reply_received: ["Reply received", "An inbound email reply arrives in the inbox."],
  email_opened: ["Email opened", "A tracked email is opened."],
  email_clicked: ["Email clicked", "A tracked link is clicked."],
  email_bounced: ["Email bounced", "A send bounces (hard/soft via provider webhook)."],
  email_unsubscribed: ["Email unsubscribed", "A contact unsubscribes."],
  payment_succeeded: ["Payment succeeded", "A payment is recorded as succeeded."],
  payment_failed: ["Payment failed", "A payment is recorded as failed."],
  trial_ending: ["Trial ending", "Scheduled scan: trial ends within the chosen days."],
  renewal_due: ["Renewal due", "Scheduled scan: next billing within the chosen days."],
  invoice_overdue: ["Invoice overdue", "Scheduled scan: an unpaid invoice passes its due date (once per invoice)."],
  no_reply: ["No reply", "Scheduled scan: a sent email got no reply within the chosen days."],
  manual: ["Manual only", "Never fires automatically — enroll contacts from the list, a contact profile, or bulk actions."],
  webhook: ["Webhook", "An external system POSTs to this automation's webhook URL with its secret."],
  custom_event: ["Custom event", "Your app/API sends an event with this exact name (public API events endpoint)."],
};
const triggerLabel = (t: string) => TRIGGER_META[t]?.[0] || t.replaceAll("_", " ");
/** Any-of multi-trigger start (Phase B): each trigger has its own config
 * pickers; the first is the primary (legacy trigger_type/config mirror). */
function TriggerForm({ businessId, doc, automationId, webhookPath, onChange,
    onSecret, focus = "trigger", errors = [] }: {
  businessId: string; doc: Doc; automationId: string | null;
  webhookPath?: string; onChange: (patch: Partial<Doc>, key?: string) => void;
  onSecret: (s: string) => void;
  focus?: "trigger" | "conditions"; errors?: string[] }) {
  const pickers = usePickers(businessId);
  const triggers = doc.triggers.length ? doc.triggers
    : [{ trigger_type: doc.trigger_type, trigger_config: doc.trigger_config }];
  const setTriggers = (next: TriggerItem[]) => {
    const items = next.length ? next
      : [{ trigger_type: "manual", trigger_config: {} }];
    onChange({ triggers: items, trigger_type: items[0].trigger_type,
               trigger_config: items[0].trigger_config }, "triggers");
  };
  const setItem = (i: number, patch: Partial<TriggerItem>) =>
    setTriggers(triggers.map((t, j) => j === i ? { ...t, ...patch } : t));
  const setCfg = (i: number, patch: Record<string, unknown>) => {
    const next = { ...triggers[i].trigger_config };
    for (const [k, v] of Object.entries(patch)) {
      if (v === undefined || v === "") delete next[k]; else next[k] = v;
    }
    setItem(i, { trigger_config: next });
  };
  const regen = useMutation({
    mutationFn: () => api.post<{ webhook_secret: string }>(
      `/api/v1/businesses/${businessId}/automations/${automationId}/webhook-secret`),
    onSuccess: (r) => onSecret(r.webhook_secret) });
  const hasWebhook = triggers.some((t) => t.trigger_type === "webhook");
  const entryConditions = <div>
      <p className="text-sm font-semibold text-[#555] mb-1">Entry conditions</p>
      <p className="text-xs text-[#777] mb-2">Checked when a trigger fires —
        contacts who do not match are not enrolled.</p>
      <ConditionRows value={doc.conditions} pickers={pickers}
        onChange={(conditions) => onChange({ conditions }, "conditions")} />
    </div>;
  return <div className="space-y-4">
    {errors.map((m) =>
      <p key={m} className="text-sm text-[#B91C1C] bg-[#FEE2E2] rounded-xl px-3 py-2">{m}</p>)}
    {focus === "conditions" && entryConditions}
    <Field label="Description"><textarea className="input !h-16 py-2"
      value={doc.description} placeholder="What is this automation for?"
      onChange={(e) => onChange({ description: e.target.value }, "description")} /></Field>
    <div>
      <p className="text-sm font-semibold text-[#555]">Triggers (any of)</p>
      <p className="text-xs text-[#777] mt-0.5">The automation starts when
        <strong> any</strong> of these happens.</p>
    </div>
    {triggers.map((item, i) => {
      const cfg = item.trigger_config;
      const type = item.trigger_type;
      return <div key={i} className="border border-[#E5E7EB] rounded-2xl p-3 space-y-3">
        <div className="flex items-center gap-2">
          <span className="text-xs font-bold uppercase tracking-wide text-[#777]">
            {i === 0 ? "Starts when" : "Or when"}</span>
          <span className="flex-1" />
          {triggers.length > 1 && <button aria-label="Remove trigger" title="Remove trigger"
            className="rounded-full p-1.5 text-[#777] hover:bg-[#FEE2E2] hover:text-[#B91C1C]"
            onClick={() => setTriggers(triggers.filter((_, j) => j !== i))}>
            <Trash2 size={15} /></button>}
        </div>
        <Field label="Trigger"><select className="input" value={type}
          onChange={(e) => setItem(i, { trigger_type: e.target.value,
                                        trigger_config: {} })}>
          {(pickers.meta.data?.triggers || [type]).map((t) =>
            <option key={t} value={t}>{triggerLabel(t)}</option>)}
          {pickers.meta.data && !pickers.meta.data.triggers.includes(type)
            && <option value={type}>{triggerLabel(type)}</option>}
        </select></Field>
        {TRIGGER_META[type] && <Hint>{TRIGGER_META[type][1]}</Hint>}
        {type === "reply_received" &&
          <Field label="Only when classification is"><select className="input"
            value={String(cfg.classification || "")}
            onChange={(e) => setCfg(i, { classification: e.target.value })}>
            <option value="">Any reply</option>
            {CLASSIFICATIONS.map((c) =>
              <option key={c} value={c}>{c.replaceAll("_", " ")}</option>)}
          </select></Field>}
        {type === "tag_added" &&
          <Field label="Only this tag"><NamePicker businessId={businessId}
            kind="tags" items={pickers.tags.data}
            failed={pickers.tags.isError}
            idValue={cfg.tag_id} nameValue={cfg.tag_name}
            onPick={(id, name) => setCfg(i, { tag_id: id || undefined,
              tag_name: name || undefined })} /></Field>}
        {type === "list_added" &&
          <Field label="Only this list"><NamePicker businessId={businessId}
            kind="lists" items={pickers.lists.data}
            failed={pickers.lists.isError}
            idValue={cfg.list_id} nameValue={cfg.list_name}
            onPick={(id, name) => setCfg(i, { list_id: id || undefined,
              list_name: name || undefined })} /></Field>}
        {type === "form_submitted" &&
          <Field label="Only this form">
            {pickers.forms.data?.length
              ? <select className="input" value={String(cfg.form_id || "")}
                  onChange={(e) => { const f = pickers.forms.data
                      ?.find((x) => x.id === e.target.value);
                    setCfg(i, { form_id: f?.id, form_name: f?.name }); }}>
                  <option value="">Any form</option>
                  {pickers.forms.data.map((f) =>
                    <option key={f.id} value={f.id}>{f.name}</option>)}
                </select>
              : <input className="input" value={String(cfg.form_name || "")}
                  placeholder="Form name"
                  onChange={(e) => setCfg(i, { form_name: e.target.value,
                    form_id: undefined })} />}
          </Field>}
        {["deal_stage_changed", "deal_created", "deal_won", "deal_lost"]
            .includes(type) &&
          <PipelineStagePicker pipelines={pickers.pipelines.data} cfg={cfg}
            set={(patch) => setCfg(i, patch)} />}
        {type === "custom_event" &&
          <Field label="Event name" hint="Required — must match the event_name your system sends, e.g. trial_started.">
            <input className="input"
            value={String(cfg.event_name || "")} placeholder="booking_created"
            onChange={(e) => setCfg(i, { event_name: e.target.value })} /></Field>}
        {["trial_ending", "renewal_due"].includes(type) &&
          <Field label="Days before"><input className="input" type="number" min={0} max={365}
            value={String(cfg.days_before ?? "")}
            onChange={(e) => setCfg(i, { days_before: e.target.value === ""
              ? undefined : Number(e.target.value) })} /></Field>}
        {type === "no_reply" &&
          <Field label="Days without reply"><input className="input"
            type="number" min={1} max={365} value={String(cfg.days ?? "")}
            onChange={(e) => setCfg(i, { days: e.target.value === ""
              ? undefined : Number(e.target.value) })} /></Field>}
        {["payment_succeeded", "payment_failed", "trial_ending",
          "renewal_due"].includes(type) &&
          <Field label="Only this product">
            <select className="input" value={String(cfg.product_id || "")}
              onChange={(e) => { const prod = pickers.products.data
                  ?.find((x) => x.id === e.target.value);
                setCfg(i, { product_id: prod?.id, product_name: prod?.name }); }}>
              <option value="">Any product</option>
              {pickers.products.data?.map((prod) =>
                <option key={prod.id} value={prod.id}>{prod.name}</option>)}
            </select></Field>}
        {["email_opened", "email_clicked", "no_reply"].includes(type) && <>
          <Field label="Only this campaign">
            <select className="input" value={String(cfg.campaign_id || "")}
              onChange={(e) => { const c = pickers.campaigns.data
                  ?.find((x) => x.id === e.target.value);
                setCfg(i, { campaign_id: c?.id, campaign_name: c?.name }); }}>
              <option value="">Any campaign</option>
              {pickers.campaigns.data?.map((c) =>
                <option key={c.id} value={c.id}>{c.name}</option>)}
            </select></Field>
          <Field label="Only this sequence">
            <select className="input" value={String(cfg.sequence_id || "")}
              onChange={(e) => { const x = pickers.sequences.data
                  ?.find((y) => y.id === e.target.value);
                setCfg(i, { sequence_id: x?.id, sequence_name: x?.name }); }}>
              <option value="">Any sequence</option>
              {pickers.sequences.data?.map((x) =>
                <option key={x.id} value={x.id}>{x.name}</option>)}
            </select></Field>
        </>}
        {type === "invoice_overdue" &&
          <Hint>Runs on the scheduled scan; each overdue invoice enrolls
            once. Add a Wait + condition if you want reminders at
            intervals.</Hint>}
        {type === "lifecycle_changed" &&
          <Field label="Only when lifecycle becomes"><select className="input"
            value={String(cfg.lifecycle_stage || "")}
            onChange={(e) => setCfg(i, { lifecycle_stage: e.target.value })}>
            <option value="">Any stage</option>
            {LIFECYCLES.map((l) => <option key={l} value={l}>{l}</option>)}
          </select></Field>}
      </div>;
    })}
    <button className="btn-ghost !px-3 text-[13px]" onClick={() =>
      setTriggers([...triggers, { trigger_type: "tag_added",
                                  trigger_config: {} }])}>
      <Plus size={14} /> Add trigger (any of)</button>
    {hasWebhook && <div className="bg-[#F7FAF8] rounded-2xl p-3 text-sm">
      <p className="font-semibold">Webhook trigger</p>
      <p className="text-xs text-[#555] mt-1 break-all">POST {webhookPath
        || (automationId ? `/api/v1/public/automations/${automationId}/webhook`
          : "— save the draft first to get the URL —")}
        {" "}with header X-Automation-Secret.</p>
      <span className="flex flex-wrap gap-2 mt-2">
        <button className="btn-ghost !px-3 text-[13px]" onClick={() => void navigator.clipboard
          ?.writeText(`${window.location.origin}${webhookPath
            || `/api/v1/public/automations/${automationId}/webhook`}`)}>
          Copy URL</button>
        {automationId && <button className="btn-ghost !px-3 text-[13px]"
          disabled={regen.isPending}
          onClick={() => regen.mutate()}>Regenerate secret</button>}
      </span>
      {regen.isError && <p className="text-xs text-[#B91C1C] mt-1">
        Could not regenerate the secret.</p>}
    </div>}
    {focus !== "conditions" && entryConditions}
    <Field label="Re-entry policy"
      hint="What happens if the trigger fires again for the same contact/deal.">
      <select className="input"
      value={doc.reentry_policy}
      onChange={(e) => onChange({ reentry_policy: e.target.value })}>
      <option value="always">Always</option>
      <option value="once">Once per contact</option>
      <option value="cooldown">Cooldown</option>
    </select></Field>
    {doc.reentry_policy === "cooldown" &&
      <Field label="Cooldown days"><input className="input" type="number" min={0} max={3650}
        value={doc.cooldown_days}
        onChange={(e) => onChange(
          { cooldown_days: Number(e.target.value) }, "cooldown")} /></Field>}
  </div>;
}
