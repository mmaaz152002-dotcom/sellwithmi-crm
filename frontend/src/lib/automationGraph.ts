/* Visual automation builder Phase A: steps JSON <-> canvas graph.
 *
 * Steps JSON stays the execution/storage format; the canvas is a derived
 * top-down layout (FluentCRM style): trigger at top, step cards in a
 * column, a branch split into Yes (green) / No (red) columns that merge
 * back into the next step, and a "+" insert affordance on every connector
 * edge (edge.data.insert says which list/index a new step lands in).
 *
 * Round-trip is lossless: each step node carries a deep clone of the
 * original step object (unknown step-level and config keys included) and
 * graphToSteps rebuilds the tree from node paths, so
 * graphToSteps(stepsToGraph(steps).nodes) deep-equals the input.
 * Pure module (no React) so node --test can cover it like navigation.ts.
 */

export type Step = { type: string; config: Record<string, unknown> } & Record<string, unknown>;
export type ConditionRow = { field: string; op: string; value?: unknown } & Record<string, unknown>;
export type Conditions = { match?: string; conditions?: ConditionRow[] } & Record<string, unknown>;
/** Address of a step: [2] top-level, [1, "then", 0] inside a branch. */
export type StepPath = (number | "then" | "else")[];

export type GraphNode = {
  id: string;
  type: "automation";
  position: { x: number; y: number };
  draggable: boolean;
  data: {
    kind: "trigger" | "conditions" | "step" | "end";
    step?: Step;
    path?: StepPath;
    title: string;
    summary: string;
    color: string;
    bg: string;
  };
};
export type InsertTarget = { parentPath: StepPath; index: number };
export type GraphEdge = {
  id: string;
  source: string;
  target: string;
  sourceHandle?: string;
  type: "insert";
  label?: string;
  data: { insert: InsertTarget; tone?: "yes" | "no" };
};

export const NODE_W = 264;
export const NODE_H = 76;
const V_GAP = 54; // connector length between stacked cards
const COL_GAP = 72; // horizontal gap between Yes/No columns

export const clone = <T,>(v: T): T => JSON.parse(JSON.stringify(v ?? null)) as T;

export const STEP_META: Record<string, { title: string; color: string; bg: string }> = {
  add_tag: { title: "Add tag", color: "#0891B2", bg: "#ECFEFF" },
  remove_tag: { title: "Remove tag", color: "#0891B2", bg: "#ECFEFF" },
  add_list: { title: "Add to list", color: "#0891B2", bg: "#ECFEFF" },
  remove_list: { title: "Remove from list", color: "#0891B2", bg: "#ECFEFF" },
  update_lifecycle: { title: "Set lifecycle", color: "#0891B2", bg: "#ECFEFF" },
  update_score: { title: "Update score", color: "#0891B2", bg: "#ECFEFF" },
  assign_owner: { title: "Assign owner", color: "#0891B2", bg: "#ECFEFF" },
  update_custom_field: { title: "Set custom field", color: "#0891B2", bg: "#ECFEFF" },
  create_deal: { title: "Create deal", color: "#7C3AED", bg: "#F5F3FF" },
  move_deal: { title: "Move deal", color: "#7C3AED", bg: "#F5F3FF" },
  create_next_action: { title: "Create task", color: "#0D9488", bg: "#F0FDF9" },
  send_email: { title: "Send email", color: "#00B14F", bg: "#E3FAF5" },
  enroll_sequence: { title: "Enroll in sequence", color: "#00B14F", bg: "#E3FAF5" },
  stop_sequence: { title: "Stop sequence", color: "#00B14F", bg: "#E3FAF5" },
  notify: { title: "Notify", color: "#0D9488", bg: "#F0FDF9" },
  wait: { title: "Wait", color: "#2563EB", bg: "#EFF6FF" },
  branch: { title: "Condition split", color: "#D97706", bg: "#FEF3C7" },
  webhook: { title: "Webhook", color: "#6B7280", bg: "#F3F4F6" },
  ai: { title: "AI step", color: "#059669", bg: "#E3FAF5" },
};
export const ACTION_TYPES = Object.keys(STEP_META);

const s = (v: unknown): string => (v == null ? "" : String(v));

export function summarizeStep(step: Step): string {
  const c = (step.config || {}) as Record<string, unknown>;
  switch (step.type) {
    case "add_tag": case "remove_tag": return s(c.tag_name) || "Choose a tag";
    case "add_list": case "remove_list": return s(c.list_name) || "Choose a list";
    case "update_lifecycle": return s(c.lifecycle_stage || c.value) || "Choose a stage";
    case "update_score":
      return c.score != null ? `Set score to ${s(c.score)}`
        : c.delta ? `${Number(c.delta) > 0 ? "+" : ""}${s(c.delta)} points` : "Set score change";
    case "assign_owner": return s(c.owner_name) || (c.user_id ? "Selected owner" : "Choose an owner");
    case "update_custom_field":
      return c.key ? `${s(c.key)} = ${s(c.value)}` : "Choose a field";
    case "create_deal":
      return [s(c.title), s(c.pipeline_name), s(c.stage_name)].filter(Boolean).join(" · ")
        || "New deal in default pipeline";
    case "move_deal": return s(c.stage_name) ? `To “${s(c.stage_name)}”` : "Choose a stage";
    case "create_next_action": return s(c.title) || "Follow up";
    case "send_email":
      return s(c.template_name) || s(c.subject) || "Choose a template";
    case "enroll_sequence": return s(c.sequence_name) || "Choose a sequence";
    case "stop_sequence": return s(c.sequence_name) || "Stop all sequences";
    case "notify": return s(c.title) || (c.target === "managers" ? "Notify managers" : "Notify owner");
    case "wait": {
      const d = Number(c.days || 0), h = Number(c.hours || 0);
      if (!d && !h) return "Set a duration";
      return [d ? `${d} day${d === 1 ? "" : "s"}` : "", h ? `${h} hour${h === 1 ? "" : "s"}` : ""]
        .filter(Boolean).join(", ");
    }
    case "branch": return summarizeConditions(c.conditions as Conditions) || "Add a condition";
    case "webhook": {
      try { return c.url ? new URL(s(c.url)).hostname : "Enter a URL"; }
      catch { return s(c.url) || "Enter a URL"; }
    }
    case "ai": return s(c.action || c.ai_action) || "summarize";
    default: return step.type.replaceAll("_", " ");
  }
}

export function summarizeConditions(conditions?: Conditions | null): string {
  const rows = conditions?.conditions || [];
  if (!rows.length) return "";
  const joiner = conditions?.match === "any" ? " OR " : " AND ";
  return rows.map((r) => `${r.field} ${r.op} ${s(r.value)}`.trim()).join(joiner);
}

export function defaultStep(type: string): Step {
  const config: Record<string, Record<string, unknown>> = {
    wait: { days: 1 },
    branch: { conditions: { match: "all", conditions: [] }, then_steps: [], else_steps: [] },
    notify: { target: "owner", title: "" },
    create_next_action: { title: "", due_in_days: 1 },
    ai: { action: "summarize" },
    update_score: { delta: 10 },
  };
  return { type, config: config[type] || {} };
}

/* ------------------------------------------------------------------ layout */

type Exit = { id: string; handle?: string; insert: InsertTarget; tone?: "yes" | "no" };
type Placed = { width: number; height: number; entry: string | null; exits: Exit[] };

const nodeId = (path: StepPath) => "s" + path.join(".");

function measure(steps: Step[]): { width: number; height: number } {
  if (!steps.length) return { width: NODE_W, height: 0 };
  let width = NODE_W, height = 0;
  steps.forEach((step, i) => {
    if (i) height += V_GAP;
    if (step.type === "branch") {
      const c = step.config || {};
      const then = measure((c.then_steps as Step[]) || []);
      const els = measure((c.else_steps as Step[]) || []);
      width = Math.max(width, then.width + COL_GAP + els.width);
      height += NODE_H + V_GAP + Math.max(then.height, els.height);
    } else {
      height += NODE_H;
    }
  });
  return { width, height };
}

function layoutList(steps: Step[], parentPath: StepPath, cx: number, topY: number,
                    nodes: GraphNode[], edges: GraphEdge[]): Placed {
  const { width, height } = measure(steps);
  let y = topY;
  let entry: string | null = null;
  let prevExits: Exit[] = [];
  steps.forEach((step, i) => {
    const path = [...parentPath, i];
    const id = nodeId(path);
    if (entry === null) entry = id;
    const meta = STEP_META[step.type] || { title: step.type.replaceAll("_", " "), color: "#6B7280", bg: "#F3F4F6" };
    nodes.push({
      id, type: "automation", draggable: true,
      position: { x: cx - NODE_W / 2, y },
      data: { kind: "step", step: clone(step), path, title: meta.title,
              summary: summarizeStep(step), color: meta.color, bg: meta.bg },
    });
    // Connectors from the previous item (or branch merge) into this node.
    for (const ex of prevExits) {
      edges.push({ id: `${ex.id}->${id}`, source: ex.id, target: id,
                   sourceHandle: ex.handle, type: "insert",
                   label: ex.tone === "yes" ? "Yes" : ex.tone === "no" ? "No" : undefined,
                   data: { insert: ex.insert, tone: ex.tone } });
    }
    if (step.type === "branch") {
      const c = step.config || {};
      const thenSteps = (c.then_steps as Step[]) || [];
      const elseSteps = (c.else_steps as Step[]) || [];
      const thenM = measure(thenSteps), elseM = measure(elseSteps);
      const totalW = thenM.width + COL_GAP + elseM.width;
      const childY = y + NODE_H + V_GAP;
      const thenCx = cx - totalW / 2 + thenM.width / 2;
      const elseCx = cx + totalW / 2 - elseM.width / 2;
      const thenPlaced = layoutList(thenSteps, [...path, "then"], thenCx, childY, nodes, edges);
      const elsePlaced = layoutList(elseSteps, [...path, "else"], elseCx, childY, nodes, edges);
      const exits: Exit[] = [];
      const wire = (placed: Placed, side: "then" | "else", list: Step[]) => {
        const tone = side === "then" ? "yes" as const : "no" as const;
        if (placed.entry) {
          edges.push({ id: `${id}-${side}->${placed.entry}`, source: id,
                       target: placed.entry, sourceHandle: side, type: "insert",
                       label: side === "then" ? "Yes" : "No",
                       data: { insert: { parentPath: [...path, side], index: 0 }, tone } });
          exits.push(...placed.exits);
        } else {
          exits.push({ id, handle: side, tone,
                       insert: { parentPath: [...path, side], index: list.length } });
        }
      };
      wire(thenPlaced, "then", thenSteps);
      wire(elsePlaced, "else", elseSteps);
      prevExits = exits;
      y += NODE_H + V_GAP + Math.max(thenM.height, elseM.height);
    } else {
      prevExits = [{ id, insert: { parentPath, index: i + 1 } }];
      y += NODE_H;
    }
    if (i < steps.length - 1) y += V_GAP;
  });
  return { width, height, entry, exits: prevExits };
}

export function stepsToGraph(triggerType: string, triggerSummary: string,
                             conditions: Conditions | null, steps: Step[]):
    { nodes: GraphNode[]; edges: GraphEdge[] } {
  const nodes: GraphNode[] = [];
  const edges: GraphEdge[] = [];
  const list = Array.isArray(steps) ? steps : [];
  const { height } = measure(list);
  const hasGate = Boolean(conditions?.conditions?.length);
  nodes.push({ id: "trigger", type: "automation", draggable: false,
    position: { x: -NODE_W / 2, y: 0 },
    data: { kind: "trigger", title: "Trigger",
            summary: triggerSummary || triggerType.replaceAll("_", " "),
            color: "#2E2E2E", bg: "#2E2E2E" } });
  let y = NODE_H + V_GAP;
  let headId = "trigger";
  if (hasGate) {
    nodes.push({ id: "conditions", type: "automation", draggable: false,
      position: { x: -NODE_W / 2, y },
      data: { kind: "conditions", title: "Only if…",
              summary: summarizeConditions(conditions),
              color: "#D97706", bg: "#FEF3C7" } });
    edges.push({ id: "trigger->conditions", source: "trigger", target: "conditions",
                 type: "insert", data: { insert: { parentPath: [], index: 0 } } });
    headId = "conditions";
    y += NODE_H + V_GAP;
  }
  const placed = layoutList(list, [], 0, y, nodes, edges);
  const endY = y + (list.length ? height + V_GAP : 0);
  nodes.push({ id: "end", type: "automation", draggable: false,
    position: { x: -NODE_W / 2, y: endY },
    data: { kind: "end", title: "End", summary: "Automation finished",
            color: "#007A38", bg: "#E3FAF5" } });
  if (placed.entry) {
    edges.push({ id: `${headId}->${placed.entry}`, source: headId, target: placed.entry,
                 type: "insert", data: { insert: { parentPath: [], index: 0 } } });
    for (const ex of placed.exits) {
      edges.push({ id: `${ex.id}->end`, source: ex.id, target: "end",
                   sourceHandle: ex.handle, type: "insert",
                   label: ex.tone === "yes" ? "Yes" : ex.tone === "no" ? "No" : undefined,
                   data: { insert: ex.insert, tone: ex.tone } });
    }
  } else {
    edges.push({ id: `${headId}->end`, source: headId, target: "end",
                 type: "insert", data: { insert: { parentPath: [], index: 0 } } });
  }
  return { nodes, edges };
}

/** Rebuild steps JSON from graph nodes (paths + original step objects). */
export function graphToSteps(nodes: GraphNode[]): Step[] {
  const byParent = new Map<string, GraphNode[]>();
  for (const n of nodes) {
    if (n.data.kind !== "step" || !n.data.path) continue;
    const key = JSON.stringify(n.data.path.slice(0, -1));
    byParent.set(key, [...(byParent.get(key) || []), n]);
  }
  const build = (parentPath: StepPath): Step[] => {
    const siblings = (byParent.get(JSON.stringify(parentPath)) || [])
      .sort((a, b) => Number(a.data.path!.at(-1)) - Number(b.data.path!.at(-1)));
    return siblings.map((n) => {
      const step = clone(n.data.step) as Step;
      if (step.type === "branch") {
        step.config = { ...(step.config || {}),
          then_steps: build([...n.data.path!, "then"]),
          else_steps: build([...n.data.path!, "else"]) };
      }
      return step;
    });
  };
  return build([]);
}

/* ------------------------------------------------------------- tree editing */

export function listAt(steps: Step[], parentPath: StepPath, create = false): Step[] | null {
  let list: Step[] = steps;
  for (const part of parentPath) {
    if (typeof part === "number") {
      const step = list[part];
      if (!step || step.type !== "branch") return null;
      // next part selects the side; handled below via lookahead pattern
      list = [step];
    } else {
      const branch = list[0];
      if (!branch) return null;
      const key = part === "then" ? "then_steps" : "else_steps";
      if (!Array.isArray(branch.config[key])) {
        if (!create) return [];
        branch.config[key] = [];
      }
      list = branch.config[key] as Step[];
    }
  }
  return list;
}

export function stepAt(steps: Step[], path: StepPath): Step | null {
  const parent = listAt(steps, path.slice(0, -1));
  const idx = path.at(-1);
  return parent && typeof idx === "number" ? parent[idx] || null : null;
}

export function insertStep(steps: Step[], target: InsertTarget, step: Step): Step[] {
  const next = clone(steps);
  const list = listAt(next, target.parentPath, true);
  if (list) list.splice(Math.max(0, Math.min(target.index, list.length)), 0, clone(step));
  return next;
}

export function deleteStep(steps: Step[], path: StepPath): Step[] {
  const next = clone(steps);
  const list = listAt(next, path.slice(0, -1), true);
  const idx = path.at(-1);
  if (list && typeof idx === "number") list.splice(idx, 1);
  return next;
}

export function duplicateStep(steps: Step[], path: StepPath): Step[] {
  const next = clone(steps);
  const list = listAt(next, path.slice(0, -1), true);
  const idx = path.at(-1);
  if (list && typeof idx === "number" && list[idx]) {
    list.splice(idx + 1, 0, clone(list[idx]));
  }
  return next;
}

/** Reorder within the step's own column/list only. */
export function moveStep(steps: Step[], path: StepPath, newIndex: number): Step[] {
  const next = clone(steps);
  const list = listAt(next, path.slice(0, -1), true);
  const idx = path.at(-1);
  if (!list || typeof idx !== "number" || !list[idx]) return next;
  const [item] = list.splice(idx, 1);
  list.splice(Math.max(0, Math.min(newIndex, list.length)), 0, item);
  return next;
}

export function updateStep(steps: Step[], path: StepPath, step: Step): Step[] {
  const next = clone(steps);
  const list = listAt(next, path.slice(0, -1), true);
  const idx = path.at(-1);
  if (list && typeof idx === "number" && list[idx]) list[idx] = clone(step);
  return next;
}

export const pathKey = (path: StepPath): string => JSON.stringify(path);
