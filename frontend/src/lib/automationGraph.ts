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
export type Conditions = { match?: string; conditions?: ConditionRow[];
  groups?: Conditions[] } & Record<string, unknown>;
/** Address of a step: [2] top-level, [1, "then", 0] inside a branch,
 * [1, "timeout", 0] inside a wait-for-event timeout column. */
export type StepPath = (number | "then" | "else" | "event" | "timeout")[];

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

export const STEP_META: Record<string, { title: string; color: string; bg: string; desc: string }> = {
  add_tag: { title: "Add tag", color: "#0891B2", bg: "#ECFEFF", desc: "Tag the contact" },
  remove_tag: { title: "Remove tag", color: "#0891B2", bg: "#ECFEFF", desc: "Remove a tag" },
  add_list: { title: "Add to list", color: "#0891B2", bg: "#ECFEFF", desc: "Add to a list" },
  remove_list: { title: "Remove from list", color: "#0891B2", bg: "#ECFEFF", desc: "Remove from a list" },
  update_lifecycle: { title: "Set lifecycle", color: "#0891B2", bg: "#ECFEFF", desc: "Set lifecycle stage" },
  update_score: { title: "Update score", color: "#0891B2", bg: "#ECFEFF", desc: "Add/set lead score" },
  assign_owner: { title: "Assign owner", color: "#0891B2", bg: "#ECFEFF", desc: "Assign contact + deal owner" },
  update_custom_field: { title: "Set custom field", color: "#0891B2", bg: "#ECFEFF", desc: "Set a custom field value" },
  create_deal: { title: "Create deal", color: "#7C3AED", bg: "#F5F3FF", desc: "Open a new deal" },
  move_deal: { title: "Move deal", color: "#7C3AED", bg: "#F5F3FF", desc: "Move deal to a stage" },
  mark_deal_won: { title: "Mark deal won", color: "#00B14F", bg: "#E3FAF5", desc: "Close as won" },
  mark_deal_lost: { title: "Mark deal lost", color: "#DC2626", bg: "#FEE2E2", desc: "Close as lost (exit reason)" },
  create_next_action: { title: "Create task", color: "#0D9488", bg: "#F0FDF9", desc: "Create a follow-up task" },
  send_email: { title: "Send email (template)", color: "#00B14F", bg: "#E3FAF5", desc: "Template or custom email" },
  send_custom_email: { title: "Send custom email", color: "#00B14F", bg: "#E3FAF5", desc: "Block-editor email" },
  enroll_sequence: { title: "Enroll in sequence", color: "#00B14F", bg: "#E3FAF5", desc: "Start a cold sequence" },
  stop_sequence: { title: "Stop sequence", color: "#00B14F", bg: "#E3FAF5", desc: "Stop sequence(s)" },
  notify: { title: "Notify", color: "#0D9488", bg: "#F0FDF9", desc: "Notify owner/managers/user" },
  wait: { title: "Wait", color: "#2563EB", bg: "#EFF6FF", desc: "Delay, date, or wait for event" },
  branch: { title: "Condition split", color: "#D97706", bg: "#FEF3C7", desc: "Yes/No condition split" },
  goal: { title: "Goal / exit", color: "#059669", bg: "#E3FAF5", desc: "Exit when goal is met" },
  end: { title: "End", color: "#DC2626", bg: "#FEE2E2", desc: "Stop here" },
  webhook: { title: "Webhook", color: "#6B7280", bg: "#F3F4F6", desc: "Signed POST to a URL" },
  ai: { title: "AI step", color: "#059669", bg: "#E3FAF5", desc: "Summarize / classify / draft" },
};
export const ACTION_TYPES = Object.keys(STEP_META);

/** Grouped add-action palette (Phase B). create_next_action is both the
 * deal next action and the task creator, so it appears in both groups. */
export const ACTION_GROUPS: [string, string[]][] = [
  ["Email", ["send_email", "send_custom_email", "enroll_sequence",
    "stop_sequence"]],
  ["Contact", ["add_tag", "remove_tag", "add_list", "remove_list",
    "update_lifecycle", "update_score", "assign_owner",
    "update_custom_field"]],
  ["Deal", ["create_deal", "move_deal", "mark_deal_won", "mark_deal_lost",
    "create_next_action"]],
  ["Task", ["create_next_action", "notify"]],
  ["Flow", ["wait", "branch", "goal", "end"]],
  ["Integrations", ["webhook", "ai"]],
];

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
      return [s(c.title), s(c.pipeline_name), s(c.stage_name),
        c.owner_name ? `owner ${s(c.owner_name)}` : ""].filter(Boolean).join(" · ")
        || "New deal in default pipeline";
    case "move_deal": return s(c.stage_name) ? `To “${s(c.stage_name)}”` : "Choose a stage";
    case "mark_deal_won": return s(c.stage_name) ? `To “${s(c.stage_name)}”` : "Won stage";
    case "mark_deal_lost":
      return s(c.exit_reason_name) || s(c.exit_category || c.category)
        || "Choose an exit reason";
    case "create_next_action": return s(c.title) || "Follow up";
    case "send_email":
      return [s(c.template_name) || s(c.subject) || "Choose a template",
        s(c.sender_name)].filter(Boolean).join(" · ");
    case "send_custom_email":
      return [s(c.subject) || "Write subject + body", s(c.sender_name)]
        .filter(Boolean).join(" · ");
    case "enroll_sequence": return s(c.sequence_name) || "Choose a sequence";
    case "stop_sequence": return s(c.sequence_name) || "Stop all sequences";
    case "notify": return s(c.title) || (c.target === "managers"
      ? "Notify managers" : c.user_id
        ? `Notify ${s(c.owner_name) || "selected user"}` : "Notify owner");
    case "wait": {
      if (c.mode === "until") {
        return c.until ? `Until ${s(c.until).replace("T", " ").slice(0, 16)}`
          : "Choose date/time";
      }
      if (c.mode === "event") {
        const labels: Record<string, string> = { reply: "reply", open: "email open",
          click: "email click", tag: c.tag_name ? `tag “${s(c.tag_name)}”` : "tag" };
        const t = Number(c.timeout_days || 0), th = Number(c.timeout_hours || 0);
        const timeout = [t ? `${t}d` : "", th ? `${th}h` : ""].filter(Boolean).join(" ");
        return `For ${labels[s(c.event)] || s(c.event) || "event"}` +
          (timeout ? ` · timeout ${timeout}` : " · set timeout");
      }
      const d = Number(c.days || 0), totalH = Number(c.hours || 0);
      const h = Math.floor(totalH), m = Math.round((totalH - h) * 60);
      if (!d && !h && !m) return "Set a duration";
      return [d ? `${d} day${d === 1 ? "" : "s"}` : "",
        h ? `${h} hour${h === 1 ? "" : "s"}` : "",
        m ? `${m} min` : ""].filter(Boolean).join(", ");
    }
    case "goal":
      return summarizeConditions(c.conditions as Conditions) || "Add goal conditions";
    case "end": return "Stop here";
    case "branch": return summarizeConditions(c.conditions as Conditions) || "Add a condition";
    case "webhook": {
      try { return c.url ? new URL(s(c.url)).hostname : "Enter a URL"; }
      catch { return s(c.url) || "Enter a URL"; }
    }
    case "ai": return { summarize: "Summarize contact",
      classify: "Classify reply", draft: "Draft email" }[
      s(c.action || c.ai_action)] || "Summarize contact";
    default: return step.type.replaceAll("_", " ");
  }
}

export function summarizeConditions(conditions?: Conditions | null): string {
  if (!conditions) return "";
  const parts = (conditions.conditions || [])
    .filter((r) => r.field)
    .map((r) => `${r.field} ${r.op} ${Array.isArray(r.value)
      ? r.value.join("/") : s(r.value)}`.trim());
  for (const group of conditions.groups || []) {
    const inner = summarizeConditions(group);
    if (inner) parts.push(`(${inner})`);
  }
  if (!parts.length) return "";
  return parts.join(conditions.match === "any" ? " OR " : " AND ");
}

export function defaultStep(type: string): Step {
  const config: Record<string, Record<string, unknown>> = {
    wait: { mode: "delay", days: 1 },
    branch: { conditions: { match: "all", conditions: [{ field: "lead_score", op: "gte", value: 50 }] }, then_steps: [], else_steps: [] },
    goal: { conditions: { match: "all", conditions: [{ field: "lifecycle_stage", op: "eq", value: "customer" }] } },
    end: {},
    send_custom_email: { subject: "", body_text: "" },
    mark_deal_lost: { exit_category: "other" },
    notify: { target: "owner", title: "" },
    create_next_action: { title: "", due_in_days: 1, priority: "normal" },
    ai: { action: "summarize" },
    update_score: { delta: 10 },
  };
  return { type, config: config[type] || {} };
}

/* ------------------------------------------------------------------ layout */

type Exit = { id: string; handle?: string; insert: InsertTarget;
  tone?: "yes" | "no"; label?: string };

/** Split steps render two columns that merge back: branch Yes/No and
 * wait-for-event Event/Timeout. Returns [left, right] column specs. */
function splitColumns(step: Step):
    [{ side: "then" | "event"; label: string; steps: Step[] },
     { side: "else" | "timeout"; label: string; steps: Step[] }] | null {
  const c = step.config || {};
  if (step.type === "branch") return [
    { side: "then", label: "Yes", steps: (c.then_steps as Step[]) || [] },
    { side: "else", label: "No", steps: (c.else_steps as Step[]) || [] }];
  if (step.type === "wait" && c.mode === "event") return [
    { side: "event", label: "Event", steps: (c.event_steps as Step[]) || [] },
    { side: "timeout", label: "Timeout",
      steps: (c.timeout_steps as Step[]) || [] }];
  return null;
}
type Placed = { width: number; height: number; entry: string | null; exits: Exit[] };

const nodeId = (path: StepPath) => "s" + path.join(".");

function measure(steps: Step[]): { width: number; height: number } {
  if (!steps.length) return { width: NODE_W, height: 0 };
  let width = NODE_W, height = 0;
  steps.forEach((step, i) => {
    if (i) height += V_GAP;
    const split = splitColumns(step);
    if (split) {
      const left = measure(split[0].steps);
      const right = measure(split[1].steps);
      width = Math.max(width, left.width + COL_GAP + right.width);
      height += NODE_H + V_GAP + Math.max(left.height, right.height);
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
    const meta = STEP_META[step.type] || { title: step.type.replaceAll("_", " "), color: "#6B7280", bg: "#F3F4F6", desc: "" };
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
                   label: ex.label,
                   data: { insert: ex.insert, tone: ex.tone } });
    }
    const split = splitColumns(step);
    if (split) {
      const [left, right] = split;
      const leftM = measure(left.steps), rightM = measure(right.steps);
      const totalW = leftM.width + COL_GAP + rightM.width;
      const childY = y + NODE_H + V_GAP;
      const leftCx = cx - totalW / 2 + leftM.width / 2;
      const rightCx = cx + totalW / 2 - rightM.width / 2;
      const leftPlaced = layoutList(left.steps, [...path, left.side], leftCx, childY, nodes, edges);
      const rightPlaced = layoutList(right.steps, [...path, right.side], rightCx, childY, nodes, edges);
      const exits: Exit[] = [];
      const wire = (placed: Placed, col: typeof left | typeof right,
                    tone: "yes" | "no") => {
        if (placed.entry) {
          edges.push({ id: `${id}-${col.side}->${placed.entry}`, source: id,
                       target: placed.entry, sourceHandle: col.side,
                       type: "insert", label: col.label,
                       data: { insert: { parentPath: [...path, col.side],
                                         index: 0 }, tone } });
          // Column tails keep their label/tone on the merge connector.
          exits.push(...placed.exits.map((ex) => ex.label ? ex
            : { ...ex, label: col.label, tone }));
        } else {
          exits.push({ id, handle: col.side, tone, label: col.label,
                       insert: { parentPath: [...path, col.side],
                                 index: col.steps.length } });
        }
      };
      wire(leftPlaced, left, "yes");
      wire(rightPlaced, right, "no");
      prevExits = exits;
      y += NODE_H + V_GAP + Math.max(leftM.height, rightM.height);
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
  // Groups-only entry conditions still gate entry — the node must show.
  const hasGate = Boolean(conditions?.conditions?.length
    || conditions?.groups?.some((g) => g.conditions?.length || g.groups?.length));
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
                   label: ex.label,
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
      const split = splitColumns(step);
      if (split) {
        step.config = { ...(step.config || {}) };
        for (const col of split) {
          step.config[`${col.side}_steps`] =
            build([...n.data.path!, col.side]);
        }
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
      if (!step || !splitColumns(step)) return null;
      // next part selects the side; handled below via lookahead pattern
      list = [step];
    } else {
      const branch = list[0];
      if (!branch) return null;
      const key = `${part}_steps`;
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
