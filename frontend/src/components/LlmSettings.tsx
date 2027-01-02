import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, Building2, CheckCircle2, ChevronDown, FlaskConical, Gauge,
  Globe, Loader2, Lock, Play, PlugZap, RefreshCw, RotateCcw, Save, Search,
  Sparkles, Wallet, X, XCircle,
} from "lucide-react";
import { api } from "../lib/api";

/**
 * LLM (OpenRouter) configuration: connection status, global defaults vs
 * per-business overrides, per-task model/fallback/temperature/max-tokens,
 * budget cap + alert threshold, usage breakdowns and a per-task test runner.
 *
 * The API key itself is backend-only (env) and is never requested or shown;
 * only the `configured` boolean is displayed.
 *
 * Assumed API (see task spec):
 *  GET   /api/v1/ai/llm-settings
 *  PATCH /api/v1/ai/llm-settings {default_model, task_configs, budget_alert_percent}
 *  GET   /api/v1/businesses/{id}/ai/settings  (existing fields + task_configs,
 *        effective, budget_alert_percent, budget_usage_percent, budget_alert)
 *  PATCH /api/v1/businesses/{id}/ai/settings  {task_configs, budget_alert_percent,
 *        enabled, monthly_budget_microusd, auto_classify, suggested_replies}
 *  GET   /api/v1/ai/models
 *  POST  /api/v1/ai/test-connection
 *  POST  /api/v1/businesses/{id}/ai/test-task {task, prompt}
 *  GET   /api/v1/businesses/{id}/ai/usage
 * Empty model/fallback/temperature/max_tokens/budget_alert_percent are sent as
 * null, meaning "clear / inherit" (business -> global -> env default). The full
 * task_configs map for all known tasks is sent on save.
 */

export type LlmSettingsBusiness = { id: string; name: string };

type TaskConfigRaw = {
  model?: string | null;
  fallback_model?: string | null;
  temperature?: number | null;
  max_tokens?: number | null;
  enabled?: boolean | null;
};
type EffectiveRaw = TaskConfigRaw & {
  source?: string | null;
  global_fallback_model?: string | null;
  global_fallback_source?: string | null;
  model_chain?: string[] | null;
};
type TaskDef = {
  id: string; label: string; description?: string | null;
  env_default?: string | null;
};
type GlobalSettings = {
  configured?: boolean;
  default_model?: string | null;
  fallback_model?: string | null;
  task_configs?: Record<string, TaskConfigRaw> | null;
  budget_alert_percent?: number | null;
  tasks?: TaskDef[] | null;
  setup_hint?: string | null;
};
type BusinessSettings = {
  configured?: boolean;
  enabled?: boolean;
  auto_classify?: boolean;
  suggested_replies?: boolean;
  monthly_budget_microusd?: number | null;
  month_usage_microusd?: number | null;
  fallback_model?: string | null;
  effective_fallback_model?: string | null;
  task_configs?: Record<string, TaskConfigRaw> | null;
  effective?: Record<string, EffectiveRaw> | null;
  budget_alert_percent?: number | null;
  budget_usage_percent?: number | null;
  budget_alert?: boolean;
  setup_hint?: string | null;
};
type ModelInfo = {
  id: string; name?: string | null; context_length?: number | null;
  prompt_price_per_1m?: number | null; completion_price_per_1m?: number | null;
  prompt_price_per_1m_usd?: number | null;
  completion_price_per_1m_usd?: number | null;
};
type TestConnectionResult = {
  configured?: boolean; ok?: boolean; label?: string | null;
  limit?: number | string | null; usage?: number | string | null;
  message?: string | null;
};
type TestTaskResult = {
  output?: string | null; model?: string | null;
  latency_ms?: number | null; cost_microusd?: number | null;
  fallback_used?: boolean; fallback_from?: string | null;
  fallback_reason?: string | null;
};
type UsageRow = {
  task?: string; model?: string; calls?: number;
  cost_microusd?: number; total_tokens?: number;
};
type UsageLog = {
  id?: string; task?: string; model?: string; status?: string;
  total_tokens?: number; cost_microusd?: number; created_at?: string;
  error?: string | null;
  fallback_from?: string | null; fallback_reason?: string | null;
};
type Usage = {
  month_usage_microusd?: number | null;
  logs?: UsageLog[] | null;
  by_task?: UsageRow[] | null;
  by_model?: UsageRow[] | null;
};

type TaskDraft = {
  model: string; fallback_model: string;
  temperature: string; max_tokens: string; enabled: boolean;
};
type Draft = {
  default_model: string;
  fallback_model: string;
  task_configs: Record<string, TaskDraft>;
  budget_alert_percent: string;
  monthly_budget_usd: string;
  enabled: boolean;
  auto_classify: boolean;
  suggested_replies: boolean;
};

const errText = (e: unknown) =>
  e instanceof Error ? e.message : "Request failed";
const fmtUsdMicro = (micro?: number | null) =>
  micro == null ? "—" : `$${(micro / 1e6).toFixed(micro !== 0 && Math.abs(micro) < 10000 ? 4 : 2)}`;
const fmtPrice = (v?: number | null) =>
  v == null ? "—" : v === 0 ? "Free" : `$${v < 1 ? v.toFixed(3) : v.toFixed(2)}`;
const fmtContext = (v?: number | null) =>
  v == null ? "—" : v >= 1000 ? `${Math.round(v / 1000)}k ctx` : `${v} ctx`;
const fmtInt = (v?: number | null) =>
  v == null ? "—" : Math.round(v).toLocaleString("en-US");
const humanize = (s: string) =>
  s.replace(/[_-]+/g, " ").replace(/\b\w/g, c => c.toUpperCase());

function taskDraft(cfg?: TaskConfigRaw | null): TaskDraft {
  return {
    model: cfg?.model ?? "",
    fallback_model: cfg?.fallback_model ?? "",
    temperature: cfg?.temperature != null ? String(cfg.temperature) : "",
    max_tokens: cfg?.max_tokens != null ? String(cfg.max_tokens) : "",
    enabled: cfg?.enabled ?? true,
  };
}
function draftFrom(
  tasks: TaskDef[],
  configs?: Record<string, TaskConfigRaw> | null,
  rest: Partial<Draft> = {},
): Draft {
  const task_configs: Record<string, TaskDraft> = {};
  for (const t of tasks) task_configs[t.id] = taskDraft(configs?.[t.id]);
  return {
    default_model: "", fallback_model: "",
    budget_alert_percent: "", monthly_budget_usd: "",
    enabled: true, auto_classify: false, suggested_replies: false,
    ...rest, task_configs,
  };
}

/* ------------------------------------------------------------------ */
/* Searchable model picker: catalog dropdown + free-text custom id.    */
/* Typing edits the value directly, so any OpenRouter model id works   */
/* even if it is not (yet) in the catalog.                             */
/* ------------------------------------------------------------------ */
function ModelPicker({ value, onChange, models, disabled, placeholder, ariaLabel, catalogState }: {
  value: string;
  onChange: (v: string) => void;
  models: ModelInfo[];
  disabled?: boolean;
  placeholder?: string;
  ariaLabel: string;
  catalogState: "loading" | "error" | "ready";
}) {
  const [open, setOpen] = useState(false);
  const [highlight, setHighlight] = useState(0);
  const q = value.trim().toLowerCase();
  const filtered = useMemo(() => {
    const hits = q
      ? models.filter(m => m.id.toLowerCase().includes(q)
          || (m.name ?? "").toLowerCase().includes(q))
      : models;
    return hits.slice(0, 50);
  }, [models, q]);
  const exact = models.find(m => m.id === value.trim());

  const pick = (id: string) => { onChange(id); setOpen(false); };
  return (
    <div className="relative min-w-[200px]">
      <div className="relative">
        <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-[#777] pointer-events-none" />
        <input
          className="input !h-9 !pl-8 !pr-14 text-[13px] font-mono"
          value={value} disabled={disabled} placeholder={placeholder}
          aria-label={ariaLabel} autoComplete="off" spellCheck={false}
          onChange={e => { onChange(e.target.value); setOpen(true); setHighlight(0); }}
          onFocus={() => setOpen(true)}
          onBlur={() => window.setTimeout(() => setOpen(false), 120)}
          onKeyDown={e => {
            if (e.key === "Escape") setOpen(false);
            else if (e.key === "ArrowDown") {
              e.preventDefault(); setOpen(true);
              setHighlight(h => Math.min(h + 1, filtered.length - 1));
            } else if (e.key === "ArrowUp") {
              e.preventDefault(); setHighlight(h => Math.max(h - 1, 0));
            } else if (e.key === "Enter" && open && filtered[highlight]) {
              e.preventDefault(); pick(filtered[highlight].id);
            }
          }}
        />
        {value && !disabled && (
          <button type="button" aria-label={`Clear ${ariaLabel}`}
            className="absolute right-7 top-1/2 -translate-y-1/2 text-[#777] hover:text-[#2E2E2E]"
            onMouseDown={e => { e.preventDefault(); onChange(""); }}>
            <X size={14} />
          </button>
        )}
        <ChevronDown size={14}
          className="absolute right-2.5 top-1/2 -translate-y-1/2 text-[#777] pointer-events-none" />
      </div>
      {exact && (
        <p className="text-[11px] text-[#777] mt-1 truncate" title={exact.name ?? exact.id}>
          {exact.name ?? exact.id} · {fmtContext(exact.context_length)} ·{" "}
          {fmtPrice(exact.prompt_price_per_1m ?? exact.prompt_price_per_1m_usd)} in / {fmtPrice(exact.completion_price_per_1m ?? exact.completion_price_per_1m_usd)} out per 1M
        </p>
      )}
      {/* Dropdown is in-flow (not absolute) so the table's overflow-x
          container cannot clip it. */}
      {open && !disabled && (
        <div className="relative z-30 mt-1 max-h-64 overflow-auto rounded-xl border border-[#E5E7EB] bg-white shadow-lg py-1"
          role="listbox" aria-label={`${ariaLabel} catalog`}>
          {catalogState === "loading" && (
            <p className="px-3 py-2 text-[13px] text-[#777]">Loading model catalog…</p>)}
          {catalogState === "error" && (
            <p className="px-3 py-2 text-[13px] text-[#92400E]">
              Catalog unavailable — type any model id manually.</p>)}
          {catalogState === "ready" && filtered.length === 0 && (
            <p className="px-3 py-2 text-[13px] text-[#777]">
              No catalog match — “{value.trim()}” will be used as a custom model id.</p>)}
          {filtered.map((m, i) => (
            <button key={m.id} type="button" role="option" aria-selected={m.id === value}
              className={`w-full text-left px-3 py-1.5 ${i === highlight ? "bg-[#E3FAF5]" : "hover:bg-[#F7FAF8]"}`}
              onMouseDown={e => { e.preventDefault(); pick(m.id); }}
              onMouseEnter={() => setHighlight(i)}>
              <span className="block text-[13px] font-medium truncate">{m.name ?? m.id}</span>
              <span className="block text-[11px] text-[#777] font-mono truncate">
                {m.id} · {fmtContext(m.context_length)} ·{" "}
                {fmtPrice(m.prompt_price_per_1m ?? m.prompt_price_per_1m_usd)} in / {fmtPrice(m.completion_price_per_1m ?? m.completion_price_per_1m_usd)} out per 1M
              </span>
            </button>
          ))}
          {catalogState === "ready" && models.length > filtered.length && q === "" && (
            <p className="px-3 py-1.5 text-[11px] text-[#777]">
              Showing first {filtered.length} of {models.length} — type to search.</p>)}
        </div>
      )}
    </div>
  );
}

function Toggle({ checked, onChange, disabled, ariaLabel }: {
  checked: boolean; onChange: (v: boolean) => void;
  disabled?: boolean; ariaLabel: string;
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={ariaLabel}
      disabled={disabled} onClick={() => onChange(!checked)}
      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors disabled:opacity-50 ${
        checked ? "bg-[#00B14F]" : "bg-[#C9C9C9]"}`}>
      <span className={`inline-block h-5 w-5 rounded-full bg-white shadow transition-transform ${
        checked ? "translate-x-[22px]" : "translate-x-0.5"}`} />
    </button>
  );
}

function SourceBadge({ source }: { source?: string | null }) {
  if (!source) return null;
  const s = source.toLowerCase();
  const cls = s.includes("business")
    ? "bg-[#E3FAF5] text-[#007A38]"
    : s.includes("global")
      ? "bg-[#DBEAFE] text-[#1D4ED8]"
      : s.includes("env") || s.includes("default")
        ? "bg-[#F0F2F1] text-[#555]"
        : "bg-[#FEF3C7] text-[#92400E]";
  return (
    <span className={`inline-block px-2 py-0.5 rounded-full text-[11px] font-semibold ${cls}`}>
      {humanize(source)}
    </span>
  );
}

function UsageBars({ title, rows, labelOf }: {
  title: string; rows: UsageRow[]; labelOf: (r: UsageRow) => string;
}) {
  const max = Math.max(0, ...rows.map(r => r.cost_microusd ?? 0));
  return (
    <div className="min-w-0">
      <h3 className="text-sm font-semibold mb-2">{title}</h3>
      {rows.length === 0
        ? <p className="text-sm text-[#777]">No usage recorded this month.</p>
        : (
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-left text-[#777] border-b border-[#E5E7EB]">
                <th className="py-1.5 pr-2 font-semibold">{title.includes("model") ? "Model" : "Task"}</th>
                <th className="py-1.5 px-2 font-semibold text-right">Calls</th>
                <th className="py-1.5 px-2 font-semibold text-right">Tokens</th>
                <th className="py-1.5 pl-2 font-semibold text-right">Cost</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={`${labelOf(r)}-${i}`} className="border-b border-[#E5E7EB]/60 last:border-0">
                  <td className="py-1.5 pr-2 min-w-0">
                    <span className="block truncate font-mono text-[12px]" title={labelOf(r)}>
                      {labelOf(r)}</span>
                    <span className="block h-1.5 mt-1 rounded-full bg-[#F0F2F1] overflow-hidden">
                      <span className="block h-full rounded-full bg-[#00B14F]"
                        style={{ width: `${max > 0 ? Math.max(2, ((r.cost_microusd ?? 0) / max) * 100) : 0}%` }} />
                    </span>
                  </td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{fmtInt(r.calls)}</td>
                  <td className="py-1.5 px-2 text-right tabular-nums">{fmtInt(r.total_tokens)}</td>
                  <td className="py-1.5 pl-2 text-right tabular-nums font-medium">
                    {fmtUsdMicro(r.cost_microusd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
    </div>
  );
}

export default function LlmSettings({ businessId, businesses, isAll, canManage }: {
  businessId?: string | null;
  businesses: LlmSettingsBusiness[];
  isAll: boolean;
  canManage: boolean;
}) {
  const qc = useQueryClient();
  const readOnly = !canManage;

  /* Scope: "global" or a business id. Defaults to global in All Businesses,
     otherwise to the selected business. */
  const [scope, setScope] = useState<string>(
    !isAll && businessId ? businessId : "global");
  // Follow parent context switches; manual scope picks (below) are kept
  // until businessId/isAll actually change. Draft cache/clear happens in
  // the effect further down once draft state exists.
  const parentScope = !isAll && businessId ? businessId : "global";
  const lastParentScope = useRef(parentScope);
  useEffect(() => {
    if (lastParentScope.current === parentScope) return;
    lastParentScope.current = parentScope;
    setScope(parentScope);
  }, [parentScope]);
  const isGlobal = scope === "global";
  const scopeBusiness = businesses.find(b => b.id === scope);

  const globalQ = useQuery({
    queryKey: ["llm-settings", "global"], retry: false,
    queryFn: () => api.get<GlobalSettings>("/api/v1/ai/llm-settings"),
  });
  const modelsQ = useQuery({
    queryKey: ["llm-models"], retry: false, staleTime: 5 * 60_000,
    queryFn: () => api.get<{ models?: ModelInfo[]; cached?: boolean }>("/api/v1/ai/models"),
  });
  const bizQ = useQuery({
    queryKey: ["llm-settings", "business", scope],
    enabled: !isGlobal, retry: false,
    queryFn: () => api.get<BusinessSettings>(`/api/v1/businesses/${scope}/ai/settings`),
  });
  const usageQ = useQuery({
    queryKey: ["llm-usage", scope], enabled: !isGlobal, retry: false,
    queryFn: () => api.get<Usage>(`/api/v1/businesses/${scope}/ai/usage`),
  });

  const models = modelsQ.data?.models ?? [];
  const catalogState = modelsQ.isLoading ? "loading"
    : modelsQ.isError ? "error" : "ready";

  const tasks: TaskDef[] = useMemo(() => {
    const fromGlobal = globalQ.data?.tasks ?? [];
    if (fromGlobal.length > 0) return fromGlobal;
    const keys = new Set<string>([
      ...Object.keys(globalQ.data?.task_configs ?? {}),
      ...Object.keys(bizQ.data?.task_configs ?? {}),
      ...Object.keys(bizQ.data?.effective ?? {}),
    ]);
    return [...keys].map(id => ({ id, label: humanize(id) }));
  }, [globalQ.data, bizQ.data]);

  /* Draft state, preserved per scope so switching scope keeps unsaved edits. */
  const [draft, setDraft] = useState<Draft | null>(null);
  const [baseline, setBaseline] = useState("");
  const draftCache = useRef(new Map<string, { draft: Draft; baseline: string }>());
  const loadedScope = useRef<string>("");
  // Parent-driven scope change: cache the old scope's draft and clear it so
  // one business's values never render (or save) under another scope.
  useEffect(() => {
    if (!loadedScope.current || loadedScope.current === scope) return;
    if (draft) draftCache.current.set(loadedScope.current, { draft, baseline });
    loadedScope.current = "";
    setDraft(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope]);

  const serverDraft: Draft | null = useMemo(() => {
    if (tasks.length === 0) return null;
    if (isGlobal) {
      if (!globalQ.data) return null;
      return draftFrom(tasks, globalQ.data.task_configs, {
        default_model: globalQ.data.default_model ?? "",
        fallback_model: globalQ.data.fallback_model ?? "",
        budget_alert_percent: globalQ.data.budget_alert_percent != null
          ? String(globalQ.data.budget_alert_percent) : "",
      });
    }
    if (!bizQ.data) return null;
    const cap = bizQ.data.monthly_budget_microusd;
    return draftFrom(tasks, bizQ.data.task_configs, {
      fallback_model: bizQ.data.fallback_model ?? "",
      budget_alert_percent: bizQ.data.budget_alert_percent != null
        ? String(bizQ.data.budget_alert_percent) : "",
      monthly_budget_usd: cap != null ? String(cap / 1e6) : "",
      enabled: bizQ.data.enabled ?? true,
      auto_classify: bizQ.data.auto_classify ?? false,
      suggested_replies: bizQ.data.suggested_replies ?? false,
    });
  }, [tasks, isGlobal, globalQ.data, bizQ.data]);

  useEffect(() => {
    if (!serverDraft || loadedScope.current === scope) return;
    const cached = draftCache.current.get(scope);
    if (cached) { setDraft(cached.draft); setBaseline(cached.baseline); }
    else { setDraft(serverDraft); setBaseline(JSON.stringify(serverDraft)); }
    loadedScope.current = scope;
  }, [scope, serverDraft]);

  const dirty = !!draft && JSON.stringify(draft) !== baseline;

  const switchScope = (next: string) => {
    if (next === scope) return;
    if (draft) draftCache.current.set(scope, { draft, baseline });
    loadedScope.current = "";
    setDraft(null);
    setScope(next);
  };

  const [toast, setToast] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  useEffect(() => {
    if (toast?.kind !== "success") return;
    const t = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(t);
  }, [toast]);

  /* Connection test */
  const [connResult, setConnResult] = useState<TestConnectionResult | null>(null);
  const testConn = useMutation({
    mutationFn: () => api.post<TestConnectionResult>("/api/v1/ai/test-connection"),
    onSuccess: r => setConnResult(r),
    onError: e => setConnResult({ ok: false, message: errText(e) }),
  });

  /* Per-task test runner. Runs against a business (endpoint is per-business);
     in global scope the runner lets you pick which business to test with.
     It uses saved settings, not unsaved draft edits. */
  const [openTask, setOpenTask] = useState<string | null>(null);
  const [prompts, setPrompts] = useState<Record<string, string>>({});
  const [testResults, setTestResults] = useState<Record<string, TestTaskResult>>({});
  const [testErrors, setTestErrors] = useState<Record<string, string>>({});
  const [testBusinessId, setTestBusinessId] = useState<string>("");
  const effectiveTestBusiness = !isGlobal ? scope
    : testBusinessId || businessId || businesses[0]?.id || "";
  const testTask = useMutation({
    mutationFn: (v: { task: string; prompt: string; biz: string }) =>
      api.post<TestTaskResult>(`/api/v1/businesses/${v.biz}/ai/test-task`,
        { task: v.task, prompt: v.prompt }),
    onSuccess: (r, v) => {
      setTestResults(prev => ({ ...prev, [v.task]: r }));
      setTestErrors(prev => ({ ...prev, [v.task]: "" }));
      qc.invalidateQueries({ queryKey: ["llm-usage", v.biz] });
    },
    onError: (e, v) => setTestErrors(prev => ({ ...prev, [v.task]: errText(e) })),
  });

  /* Global-fallback model test: proves that exact model answers
     (no chain), run as the test business like the task runner. */
  const [fallbackTest, setFallbackTest] = useState<TestTaskResult | null>(null);
  const [fallbackTestError, setFallbackTestError] = useState("");
  const testFallback = useMutation({
    mutationFn: (v: { model: string; biz: string }) =>
      api.post<TestTaskResult>(`/api/v1/businesses/${v.biz}/ai/test-model`, {
        model: v.model,
        prompt: "Reply with one short sentence confirming you are working.",
      }),
    onSuccess: (r, v) => {
      setFallbackTest(r); setFallbackTestError("");
      qc.invalidateQueries({ queryKey: ["llm-usage", v.biz] });
    },
    onError: e => { setFallbackTest(null); setFallbackTestError(errText(e)); },
  });

  /* Validation + save */
  const validationErrors: string[] = useMemo(() => {
    if (!draft) return [];
    const errs: string[] = [];
    for (const t of tasks) {
      const c = draft.task_configs[t.id];
      if (!c) continue;
      if (c.temperature.trim() !== "") {
        const n = Number(c.temperature);
        if (!Number.isFinite(n) || n < 0 || n > 2)
          errs.push(`${t.label}: temperature must be between 0 and 2.`);
      }
      if (c.max_tokens.trim() !== "") {
        const n = Number(c.max_tokens);
        if (!Number.isInteger(n) || n <= 0)
          errs.push(`${t.label}: max tokens must be a positive whole number.`);
      }
    }
    if (draft.budget_alert_percent.trim() !== "") {
      const n = Number(draft.budget_alert_percent);
      if (!Number.isFinite(n) || n < 0 || n > 100)
        errs.push("Budget alert must be between 0 and 100%.");
    }
    if (!isGlobal && draft.monthly_budget_usd.trim() !== "") {
      const n = Number(draft.monthly_budget_usd);
      if (!Number.isFinite(n) || n < 0)
        errs.push("Monthly budget cap cannot be negative.");
    }
    return errs;
  }, [draft, tasks, isGlobal]);

  const save = useMutation({
    mutationFn: (v: { scope: string; draft: Draft }) => {
      const numOrNull = (s: string) => s.trim() === "" ? null : Number(s);
      const task_configs: Record<string, {
        model: string | null; fallback_model: string | null;
        temperature: number | null; max_tokens: number | null; enabled: boolean;
      }> = {};
      for (const t of tasks) {
        const c = v.draft.task_configs[t.id] ?? taskDraft(null);
        task_configs[t.id] = {
          model: c.model.trim() || null,
          fallback_model: c.fallback_model.trim() || null,
          temperature: numOrNull(c.temperature),
          max_tokens: numOrNull(c.max_tokens),
          enabled: c.enabled,
        };
      }
      if (v.scope === "global") {
        return api.patch<GlobalSettings>("/api/v1/ai/llm-settings", {
          default_model: v.draft.default_model.trim() || null,
          fallback_model: v.draft.fallback_model.trim() || null,
          task_configs,
          budget_alert_percent: numOrNull(v.draft.budget_alert_percent),
        });
      }
      const capUsd = v.draft.monthly_budget_usd.trim() === ""
        ? 0 : Number(v.draft.monthly_budget_usd);
      return api.patch<BusinessSettings>(`/api/v1/businesses/${v.scope}/ai/settings`, {
        fallback_model: v.draft.fallback_model.trim() || null,
        task_configs,
        budget_alert_percent: numOrNull(v.draft.budget_alert_percent),
        enabled: v.draft.enabled,
        monthly_budget_microusd: Math.round(capUsd * 1e6),
        auto_classify: v.draft.auto_classify,
        suggested_replies: v.draft.suggested_replies,
      });
    },
    onSuccess: (_r, v) => {
      const savedBaseline = JSON.stringify(v.draft);
      setBaseline(savedBaseline);
      draftCache.current.set(v.scope, { draft: v.draft, baseline: savedBaseline });
      setToast({ kind: "success", text: v.scope === "global"
        ? "Global LLM defaults saved."
        : `LLM settings saved for ${businesses.find(b => b.id === v.scope)?.name ?? "business"}.` });
      qc.invalidateQueries({ queryKey: ["llm-settings"] });
      qc.invalidateQueries({ queryKey: ["llm-usage", v.scope] });
      // Keep the older AI settings section (if still mounted) in sync.
      qc.invalidateQueries({ queryKey: ["ai-settings", v.scope] });
      qc.invalidateQueries({ queryKey: ["ai-usage", v.scope] });
    },
    onError: e => setToast({ kind: "error", text: `Could not save: ${errText(e)}` }),
  });

  const setTask = (taskId: string, patch: Partial<TaskDraft>) =>
    setDraft(d => d ? {
      ...d,
      task_configs: {
        ...d.task_configs,
        [taskId]: { ...(d.task_configs[taskId] ?? taskDraft(null)), ...patch },
      },
    } : d);

  const configured = globalQ.data?.configured ?? bizQ.data?.configured;
  const setupHint = globalQ.data?.setup_hint ?? bizQ.data?.setup_hint;
  const scopeLoading = isGlobal ? globalQ.isLoading : bizQ.isLoading;
  const scopeError = isGlobal ? globalQ.error : bizQ.error;

  /* Budget figures (business scope). Percent/alert come from the server for
     the saved cap; if the cap is being edited, preview against the draft. */
  const monthUsageMicro = usageQ.data?.month_usage_microusd
    ?? bizQ.data?.month_usage_microusd ?? null;
  const savedCapMicro = bizQ.data?.monthly_budget_microusd ?? null;
  const draftCapMicro = draft && draft.monthly_budget_usd.trim() !== ""
    && Number.isFinite(Number(draft.monthly_budget_usd))
    ? Math.round(Number(draft.monthly_budget_usd) * 1e6) : null;
  const capMicro = draftCapMicro ?? savedCapMicro;
  const usagePercent = capMicro && capMicro > 0 && monthUsageMicro != null
    ? (monthUsageMicro / capMicro) * 100
    : bizQ.data?.budget_usage_percent ?? null;
  const alertPercent = draft?.budget_alert_percent.trim()
    ? Number(draft.budget_alert_percent)
    : globalQ.data?.budget_alert_percent ?? null;
  const budgetAlert = !isGlobal && (
    bizQ.data?.budget_alert === true
    || (usagePercent != null && alertPercent != null && usagePercent >= alertPercent));

  const connLimit = typeof connResult?.limit === "number" ? connResult.limit : null;
  const connUsage = typeof connResult?.usage === "number" ? connResult.usage : null;

  return (
    <div className="space-y-4">
      {/* Header */}
      <div className="flex flex-wrap items-start gap-2">
        <div className="flex-1 min-w-[220px]">
          <h2 className="text-lg font-semibold flex items-center gap-2">
            <Sparkles size={18} className="text-[#007A38]" /> LLM configuration
          </h2>
          <p className="text-sm text-[#555] mt-0.5">
            OpenRouter models per AI task. Resolution order: business override →
            global default → environment default.
          </p>
        </div>
        {readOnly && (
          <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold bg-[#FEF3C7] text-[#92400E]">
            <Lock size={12} /> Read-only
          </span>
        )}
      </div>
      {readOnly && (
        <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-3 py-2">
          You can view these settings, but changing them (and running tests)
          needs AI manage permission.
        </p>
      )}

      {/* Connection status */}
      <section className="card p-5" aria-label="OpenRouter connection">
        <div className="flex flex-wrap items-center gap-2">
          <PlugZap size={17} className="text-[#007A38]" />
          <h3 className="font-semibold flex-1">OpenRouter connection</h3>
          {configured != null && (
            <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${
              configured ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#FEF3C7] text-[#92400E]"}`}>
              {configured ? "Key configured" : "Not configured"}
            </span>
          )}
          <button type="button" className="btn-ghost text-sm inline-flex items-center gap-1.5"
            disabled={readOnly || testConn.isPending}
            onClick={() => testConn.mutate()}>
            {testConn.isPending
              ? <Loader2 size={15} className="animate-spin" />
              : <Play size={15} />}
            Test connection
          </button>
        </div>
        <p className="text-sm text-[#555] mt-2">
          The API key lives only in the backend environment
          (<span className="font-mono text-[13px]">OPENROUTER_API_KEY</span>) and
          is never shown here.
        </p>
        {configured === false && (
          <p className="text-sm bg-[#FEF3C7] text-[#92400E] rounded-xl px-3 py-2 mt-3">
            {setupHint
              || "Set OPENROUTER_API_KEY in the backend .env and restart the backend to enable AI features."}
          </p>
        )}
        {connResult && (
          <div className={`mt-3 rounded-xl px-3 py-2.5 text-sm ${
            connResult.ok ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#FEE2E2] text-[#B91C1C]"}`}
            role="status">
            <p className="flex items-center gap-1.5 font-medium">
              {connResult.ok ? <CheckCircle2 size={15} /> : <XCircle size={15} />}
              {connResult.message
                || (connResult.ok ? "Connection OK." : "Connection test failed.")}
              {connResult.label && <span className="font-normal">· {connResult.label}</span>}
            </p>
            {(connLimit != null || connUsage != null
              || connResult.limit != null || connResult.usage != null) && (
              <p className="mt-1 tabular-nums">
                {connUsage != null && <>Used ${connUsage.toFixed(4)}</>}
                {connUsage != null && connLimit != null && " of "}
                {connLimit != null && <>${connLimit.toFixed(2)} limit</>}
                {connLimit != null && connUsage != null
                  && <> · ${(connLimit - connUsage).toFixed(4)} remaining</>}
                {connLimit == null && connResult.limit != null
                  && <>Limit: {String(connResult.limit)}</>}
                {connUsage == null && connResult.usage != null
                  && <> · Usage: {String(connResult.usage)}</>}
              </p>
            )}
          </div>
        )}
      </section>

      {/* Scope selector */}
      <section className="card p-5" aria-label="Settings scope">
        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-full border border-[#E5E7EB] p-1 bg-[#F7F7F7]"
            role="tablist" aria-label="Scope">
            <button type="button" role="tab" aria-selected={isGlobal}
              onClick={() => switchScope("global")}
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-sm font-semibold ${
                isGlobal ? "bg-[#00B14F] text-white" : "text-[#555] hover:text-[#2E2E2E]"}`}>
              <Globe size={15} /> Global defaults
            </button>
            <button type="button" role="tab" aria-selected={!isGlobal}
              disabled={businesses.length === 0}
              onClick={() => switchScope(
                (!isGlobal && scope) || businessId || businesses[0]?.id || "global")}
              className={`inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-full text-sm font-semibold disabled:opacity-50 ${
                !isGlobal ? "bg-[#00B14F] text-white" : "text-[#555] hover:text-[#2E2E2E]"}`}>
              <Building2 size={15} /> Business override
            </button>
          </div>
          {!isGlobal && (
            <select className="input !w-auto !h-9 text-sm" value={scope}
              aria-label="Business for LLM override"
              onChange={e => switchScope(e.target.value)}>
              {businesses.map(b => (
                <option key={b.id} value={b.id}>{b.name}</option>))}
            </select>
          )}
          {dirty && (
            <span className="text-xs font-semibold text-[#92400E] bg-[#FEF3C7] px-2.5 py-1 rounded-full">
              Unsaved changes{scopeBusiness ? ` · ${scopeBusiness.name}` : " · Global"}
            </span>
          )}
        </div>
        <p className="text-sm text-[#555] mt-2">
          {isGlobal
            ? "These defaults apply to every business unless that business overrides them. Leave a task model empty to use the global default model, then the environment default."
            : `Overrides for ${scopeBusiness?.name ?? "this business"} only. Leave a field empty to inherit the global default. Clearing a field and saving removes the override.`}
        </p>
        {!isGlobal && draft && (
          <div className="flex flex-wrap gap-x-6 gap-y-2 mt-3 text-sm">
            <label className="flex items-center gap-2">
              <Toggle checked={draft.enabled} disabled={readOnly}
                ariaLabel="AI enabled for this business"
                onChange={v => setDraft(d => d ? { ...d, enabled: v } : d)} />
              AI enabled for this business
            </label>
            <label className="flex items-center gap-2">
              <Toggle checked={draft.auto_classify} disabled={readOnly}
                ariaLabel="Auto-classify replies"
                onChange={v => setDraft(d => d ? { ...d, auto_classify: v } : d)} />
              Auto-classify replies
            </label>
            <label className="flex items-center gap-2">
              <Toggle checked={draft.suggested_replies} disabled={readOnly}
                ariaLabel="Suggested replies"
                onChange={v => setDraft(d => d ? { ...d, suggested_replies: v } : d)} />
              Suggested replies
            </label>
          </div>
        )}
      </section>

      {/* Models per task */}
      <section className="card p-5" aria-label="Models per task">
        <h3 className="font-semibold flex items-center gap-2">
          <Gauge size={17} className="text-[#007A38]" />
          {isGlobal ? "Default model & models per task" : "Model overrides per task"}
        </h3>

        {scopeLoading && !draft && (
          <div className="mt-4 space-y-2" aria-label="Loading LLM settings">
            {[0, 1, 2, 3].map(i => (
              <div key={i} className="h-10 rounded-xl bg-[#F0F2F1] animate-pulse" />))}
          </div>
        )}
        {scopeError && !draft && (
          <div className="mt-3 text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-3 py-2.5">
            <p>Could not load {isGlobal ? "global LLM settings" : "this business's AI settings"}:{" "}
              {errText(scopeError)}</p>
            <button type="button" className="btn-ghost text-sm mt-2 inline-flex items-center gap-1.5"
              onClick={() => { globalQ.refetch(); bizQ.refetch(); }}>
              <RefreshCw size={14} /> Retry
            </button>
          </div>
        )}
        {!scopeLoading && !scopeError && tasks.length === 0 && (
          <p className="text-sm text-[#777] mt-3">
            No AI tasks were returned by the server yet.</p>
        )}

        {draft && tasks.length > 0 && (
          <>
            {isGlobal && (
              <div className="mt-4 max-w-md">
                <label className="block text-[13px] font-medium mb-1.5"
                  htmlFor="llm-default-model">Global default model</label>
                <ModelPicker
                  value={draft.default_model} models={models} disabled={readOnly}
                  catalogState={catalogState} ariaLabel="Global default model"
                  placeholder="e.g. openai/gpt-4o-mini"
                  onChange={v => setDraft(d => d ? { ...d, default_model: v } : d)} />
                <p className="text-xs text-[#777] mt-1">
                  Used by any task without its own model (before the environment default).
                  {modelsQ.data?.cached ? " Catalog served from cache." : ""}
                </p>
              </div>
            )}

            <div className="mt-5 rounded-2xl border border-[#E5E7EB] bg-[#F7FAF8] p-4">
              <div className="flex flex-wrap items-start gap-4">
                <div className="flex-1 min-w-[260px] max-w-md">
                  <label className="block text-[13px] font-medium mb-1.5"
                    htmlFor="llm-global-fallback">
                    {isGlobal ? "Global fallback model"
                      : "Fallback model override for this business"}
                  </label>
                  <ModelPicker
                    value={draft.fallback_model} models={models}
                    disabled={readOnly} catalogState={catalogState}
                    ariaLabel={isGlobal ? "Global fallback model"
                      : "Business fallback model override"}
                    placeholder={isGlobal
                      ? "e.g. mistralai/mistral-5-flash"
                      : globalQ.data?.fallback_model
                        ? `Inherit global: ${globalQ.data.fallback_model}`
                        : "No global fallback set"}
                    onChange={v => setDraft(d => d
                      ? { ...d, fallback_model: v } : d)} />
                </div>
                <div className="pt-6">
                  <button type="button"
                    className="btn-ghost text-sm inline-flex items-center gap-1.5"
                    disabled={readOnly || testFallback.isPending
                      || !draft.fallback_model.trim()
                      || !effectiveTestBusiness}
                    onClick={() => testFallback.mutate({
                      model: draft.fallback_model.trim(),
                      biz: effectiveTestBusiness,
                    })}>
                    {testFallback.isPending
                      ? <Loader2 size={15} className="animate-spin" />
                      : <FlaskConical size={15} />}
                    Test fallback model
                  </button>
                </div>
              </div>
              <p className="text-[13px] text-[#555] mt-2 max-w-3xl">
                Safety net for every AI task and the chatbot. Chain:{" "}
                <strong>task model → per-task fallback →{" "}
                {isGlobal ? "this global fallback" : "fallback"}</strong>{" "}
                (duplicates skipped, max 3 models). It is tried when a model
                fails with a provider error, rate limit (429), server error
                (5xx), timeout, unavailable model, or invalid output/tool
                call — <strong>never</strong> on auth or budget errors, which
                another model cannot fix.
                {!isGlobal && (draft.fallback_model.trim()
                  ? " This business uses its own fallback instead of the global one."
                  : globalQ.data?.fallback_model
                    ? ` Empty = inherit the global fallback (${globalQ.data.fallback_model}).`
                    : " Empty = no fallback unless a global one is set.")}
                {" "}Test uses the model typed above (save to apply it) and
                counts toward usage/budget.
              </p>
              {fallbackTestError && (
                <p className="text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-3 py-2 mt-2"
                  role="alert">{fallbackTestError}</p>)}
              {fallbackTest && !fallbackTestError && (
                <div className="mt-2 rounded-xl border border-[#E5E7EB] bg-white px-3 py-2.5">
                  <p className="text-xs text-[#777] tabular-nums">
                    <span className="font-mono">{fallbackTest.model}</span>
                    {fallbackTest.latency_ms != null
                      && <> · {fmtInt(fallbackTest.latency_ms)} ms</>}
                    {fallbackTest.cost_microusd != null
                      && <> · {fmtUsdMicro(fallbackTest.cost_microusd)}</>}
                  </p>
                  <p className="text-sm whitespace-pre-wrap mt-1">
                    {fallbackTest.output || "(empty output)"}</p>
                </div>
              )}
            </div>

            <div className="overflow-x-auto mt-4 -mx-5 px-5">
              <table className="w-full min-w-[1020px] text-sm">
                <thead>
                  <tr className="text-left text-xs text-[#777] border-b border-[#E5E7EB]">
                    <th className="py-2 pr-3 font-semibold w-[190px]">Task</th>
                    <th className="py-2 px-2 font-semibold">Model</th>
                    <th className="py-2 px-2 font-semibold">Fallback model</th>
                    <th className="py-2 px-2 font-semibold w-[86px]">Temp.</th>
                    <th className="py-2 px-2 font-semibold w-[104px]">Max tokens</th>
                    <th className="py-2 px-2 font-semibold w-[64px]">On</th>
                    <th className="py-2 px-2 font-semibold w-[190px]">Effective (saved)</th>
                    <th className="py-2 pl-2 font-semibold w-[84px]">Test</th>
                  </tr>
                </thead>
                <tbody>
                  {tasks.map(task => {
                    const c = draft.task_configs[task.id] ?? taskDraft(null);
                    const savedGlobalCfg = globalQ.data?.task_configs?.[task.id];
                    const eff: EffectiveRaw | undefined = isGlobal
                      ? {
                          model: savedGlobalCfg?.model
                            || globalQ.data?.default_model || task.env_default || null,
                          fallback_model: savedGlobalCfg?.fallback_model ?? null,
                          global_fallback_model:
                            globalQ.data?.fallback_model ?? null,
                          enabled: savedGlobalCfg?.enabled ?? true,
                          source: savedGlobalCfg?.model ? "task"
                            : globalQ.data?.default_model ? "global" : "env",
                        }
                      : bizQ.data?.effective?.[task.id];
                    const isOpen = openTask === task.id;
                    const result = testResults[task.id];
                    const testError = testErrors[task.id];
                    const running = testTask.isPending
                      && testTask.variables?.task === task.id;
                    return [
                      <tr key={task.id} className="border-b border-[#E5E7EB]/70 align-top">
                        <td className="py-3 pr-3">
                          <p className="font-medium">{task.label}</p>
                          {task.description && (
                            <p className="text-xs text-[#777] mt-0.5">{task.description}</p>)}
                          <p className="text-[11px] text-[#777] font-mono mt-0.5">{task.id}</p>
                          {task.env_default && (
                            <p className="text-[11px] text-[#777] mt-0.5 truncate"
                              title={task.env_default}>
                              env: <span className="font-mono">{task.env_default}</span></p>)}
                        </td>
                        <td className="py-3 px-2">
                          <ModelPicker
                            value={c.model} models={models} disabled={readOnly}
                            catalogState={catalogState}
                            ariaLabel={`${task.label} model`}
                            placeholder={isGlobal
                              ? (draft.default_model || task.env_default || "Use default")
                              : "Inherit global / env"}
                            onChange={v => setTask(task.id, { model: v })} />
                        </td>
                        <td className="py-3 px-2">
                          <ModelPicker
                            value={c.fallback_model} models={models} disabled={readOnly}
                            catalogState={catalogState}
                            ariaLabel={`${task.label} fallback model`}
                            placeholder="No fallback"
                            onChange={v => setTask(task.id, { fallback_model: v })} />
                        </td>
                        <td className="py-3 px-2">
                          <input className="input !h-9 text-[13px] tabular-nums"
                            type="number" min="0" max="2" step="0.1"
                            value={c.temperature} disabled={readOnly}
                            placeholder="—" aria-label={`${task.label} temperature`}
                            onChange={e => setTask(task.id, { temperature: e.target.value })} />
                        </td>
                        <td className="py-3 px-2">
                          <input className="input !h-9 text-[13px] tabular-nums"
                            type="number" min="1" step="1"
                            value={c.max_tokens} disabled={readOnly}
                            placeholder="—" aria-label={`${task.label} max tokens`}
                            onChange={e => setTask(task.id, { max_tokens: e.target.value })} />
                        </td>
                        <td className="py-3 px-2 pt-4">
                          <Toggle checked={c.enabled} disabled={readOnly}
                            ariaLabel={`${task.label} enabled`}
                            onChange={v => setTask(task.id, { enabled: v })} />
                        </td>
                        <td className="py-3 px-2">
                          {eff?.model
                            ? <p className="font-mono text-[12px] break-all">{eff.model}</p>
                            : <p className="text-[#777]">—</p>}
                          {eff?.fallback_model && (
                            <p className="font-mono text-[11px] text-[#777] break-all mt-0.5">
                              ↳ {eff.fallback_model}</p>)}
                          {eff?.global_fallback_model && (
                            <p className="font-mono text-[11px] text-[#777] break-all mt-0.5"
                              title="Global fallback (last in chain)">
                              ↳↳ {eff.global_fallback_model}</p>)}
                          <p className="mt-1 flex flex-wrap gap-1">
                            <SourceBadge source={eff?.source} />
                            {eff?.enabled === false && (
                              <span className="inline-block px-2 py-0.5 rounded-full text-[11px] font-semibold bg-[#FEE2E2] text-[#B91C1C]">
                                Disabled</span>)}
                          </p>
                        </td>
                        <td className="py-3 pl-2">
                          <button type="button"
                            className="btn-ghost text-[13px] !px-3 !py-1.5 inline-flex items-center gap-1"
                            aria-expanded={isOpen}
                            onClick={() => {
                              setOpenTask(isOpen ? null : task.id);
                              setPrompts(p => p[task.id] ? p : {
                                ...p,
                                [task.id]: "Reply with one short sentence confirming you are working.",
                              });
                            }}>
                            <FlaskConical size={14} /> Test
                          </button>
                        </td>
                      </tr>,
                      isOpen && (
                        <tr key={`${task.id}-test`} className="border-b border-[#E5E7EB]/70 bg-[#F7FAF8]">
                          <td colSpan={8} className="py-3 px-3">
                            <div className="flex flex-wrap items-end gap-3">
                              <div className="flex-1 min-w-[260px]">
                                <label className="block text-[13px] font-medium mb-1.5"
                                  htmlFor={`llm-test-${task.id}`}>
                                  Test prompt — {task.label}
                                </label>
                                <textarea id={`llm-test-${task.id}`} rows={2}
                                  className="input !h-auto py-2 text-sm"
                                  value={prompts[task.id] ?? ""} disabled={readOnly}
                                  onChange={e => setPrompts(p => ({
                                    ...p, [task.id]: e.target.value }))} />
                              </div>
                              {isGlobal && businesses.length > 0 && (
                                <div>
                                  <label className="block text-[13px] font-medium mb-1.5"
                                    htmlFor={`llm-test-biz-${task.id}`}>Run as business</label>
                                  <select id={`llm-test-biz-${task.id}`}
                                    className="input !w-auto !h-9 text-sm"
                                    value={effectiveTestBusiness} disabled={readOnly}
                                    onChange={e => setTestBusinessId(e.target.value)}>
                                    {businesses.map(b => (
                                      <option key={b.id} value={b.id}>{b.name}</option>))}
                                  </select>
                                </div>
                              )}
                              <button type="button" className="btn-primary text-sm inline-flex items-center gap-1.5"
                                disabled={readOnly || running || !effectiveTestBusiness
                                  || !(prompts[task.id] ?? "").trim()}
                                onClick={() => testTask.mutate({
                                  task: task.id,
                                  prompt: (prompts[task.id] ?? "").trim(),
                                  biz: effectiveTestBusiness,
                                })}>
                                {running
                                  ? <Loader2 size={15} className="animate-spin" />
                                  : <Play size={15} />}
                                Run test
                              </button>
                            </div>
                            <p className="text-xs text-[#777] mt-1.5">
                              Uses the saved configuration
                              {dirty ? " — you have unsaved changes, save first to test them" : ""}
                              {" "}and counts toward that business's usage/budget.
                              {!effectiveTestBusiness
                                && " Add a business first — tests run per business."}
                            </p>
                            {testError && (
                              <p className="text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-3 py-2 mt-2"
                                role="alert">{testError}</p>)}
                            {result && !testError && (
                              <div className="mt-2 rounded-xl border border-[#E5E7EB] bg-white px-3 py-2.5">
                                <p className="text-xs text-[#777] tabular-nums">
                                  {result.model && <span className="font-mono">{result.model}</span>}
                                  {result.latency_ms != null && <> · {fmtInt(result.latency_ms)} ms</>}
                                  {result.cost_microusd != null
                                    && <> · {fmtUsdMicro(result.cost_microusd)}</>}
                                  {result.fallback_used && (
                                    <span className="text-[#92400E]">
                                      {" "}· answered via fallback
                                      {result.fallback_from
                                        && <> after {result.fallback_from}</>}
                                      {result.fallback_reason
                                        && <> ({humanize(result.fallback_reason)})</>}
                                    </span>)}
                                </p>
                                <p className="text-sm whitespace-pre-wrap mt-1">
                                  {result.output || "(empty output)"}</p>
                              </div>
                            )}
                          </td>
                        </tr>
                      ),
                    ];
                  })}
                </tbody>
              </table>
            </div>
            {catalogState === "error" && (
              <p className="text-xs text-[#92400E] mt-2">
                Model catalog could not be loaded ({errText(modelsQ.error)}) —
                you can still type any OpenRouter model id manually.</p>
            )}
          </>
        )}
      </section>

      {/* Budget + usage */}
      <section className="card p-5" aria-label="AI budget and usage">
        <h3 className="font-semibold flex items-center gap-2">
          <Wallet size={17} className="text-[#007A38]" /> Budget & usage
          {!isGlobal && scopeBusiness && (
            <span className="text-sm font-normal text-[#777]">· {scopeBusiness.name}</span>)}
        </h3>

        {draft && (
          <div className="grid sm:grid-cols-2 gap-4 mt-4 max-w-xl">
            {!isGlobal && (
              <div>
                <label className="block text-[13px] font-medium mb-1.5"
                  htmlFor="llm-budget-cap">Monthly budget cap (USD)</label>
                <input id="llm-budget-cap" className="input tabular-nums"
                  type="number" min="0" step="0.01"
                  value={draft.monthly_budget_usd} disabled={readOnly}
                  placeholder="0 = no cap"
                  onChange={e => setDraft(d => d
                    ? { ...d, monthly_budget_usd: e.target.value } : d)} />
                <p className="text-xs text-[#777] mt-1">
                  AI calls for this business stop at the cap. 0 or empty = no cap.</p>
              </div>
            )}
            <div>
              <label className="block text-[13px] font-medium mb-1.5"
                htmlFor="llm-budget-alert">
                {isGlobal ? "Default budget alert (%)" : "Budget alert (%)"}</label>
              <input id="llm-budget-alert" className="input tabular-nums"
                type="number" min="0" max="100" step="1"
                value={draft.budget_alert_percent} disabled={readOnly}
                placeholder={isGlobal ? "e.g. 80"
                  : globalQ.data?.budget_alert_percent != null
                    ? `Inherit ${globalQ.data.budget_alert_percent}%` : "e.g. 80"}
                onChange={e => setDraft(d => d
                  ? { ...d, budget_alert_percent: e.target.value } : d)} />
              <p className="text-xs text-[#777] mt-1">
                {isGlobal
                  ? "Businesses without their own alert threshold use this."
                  : "Empty inherits the global alert threshold."}
              </p>
            </div>
          </div>
        )}

        {isGlobal ? (
          <p className="text-sm text-[#555] mt-3">
            Monthly caps and usage are per business — switch to a business
            override above to set its cap and see this month's usage by task and model.
          </p>
        ) : (
          <>
            <div className="mt-4">
              <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
                <span className="font-semibold tabular-nums">
                  {fmtUsdMicro(monthUsageMicro)}</span>
                <span className="text-[#555]">
                  used this month
                  {capMicro && capMicro > 0
                    ? <> of <span className="tabular-nums">{fmtUsdMicro(capMicro)}</span> cap</>
                    : " · no cap set"}
                  {usagePercent != null && capMicro && capMicro > 0
                    && <> · <span className="tabular-nums">{usagePercent.toFixed(1)}%</span></>}
                </span>
                {budgetAlert && (
                  <span className="inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-semibold bg-[#FEF3C7] text-[#92400E]">
                    <AlertTriangle size={12} />
                    {usagePercent != null && usagePercent >= 100
                      ? "Budget reached" : "Budget alert threshold reached"}
                  </span>
                )}
              </div>
              {capMicro != null && capMicro > 0 && usagePercent != null && (
                <div className="h-2.5 rounded-full bg-[#F0F2F1] overflow-hidden mt-2"
                  role="progressbar" aria-label="Monthly AI budget used"
                  aria-valuemin={0} aria-valuemax={100}
                  aria-valuenow={Math.min(100, Math.round(usagePercent))}>
                  <div className={`h-full rounded-full ${
                    usagePercent >= 100 ? "bg-[#DC2626]"
                      : budgetAlert ? "bg-[#D97706]" : "bg-[#00B14F]"}`}
                    style={{ width: `${Math.min(100, Math.max(usagePercent, usagePercent > 0 ? 1 : 0))}%` }} />
                </div>
              )}
              {usageQ.isError && (
                <p className="text-sm text-[#92400E] mt-2">
                  Usage breakdown unavailable: {errText(usageQ.error)}</p>
              )}
            </div>

            <div className="grid lg:grid-cols-2 gap-6 mt-5">
              <UsageBars title="Usage by task" rows={usageQ.data?.by_task ?? []}
                labelOf={r => r.task ? humanize(r.task) : "—"} />
              <UsageBars title="Usage by model" rows={usageQ.data?.by_model ?? []}
                labelOf={r => r.model ?? "—"} />
            </div>

            {(usageQ.data?.logs?.length ?? 0) > 0 && (
              <div className="mt-5">
                <h3 className="text-sm font-semibold mb-2">Recent AI calls</h3>
                <ul className="text-[13px] space-y-1">
                  {(usageQ.data?.logs ?? []).slice(0, 8).map((l, i) => (
                    <li key={l.id ?? i} className="flex flex-wrap justify-between gap-x-3">
                      <span className="min-w-0 truncate">
                        {l.task ? humanize(l.task) : "AI call"}
                        {l.model && <span className="font-mono text-[12px] text-[#777]"> · {l.model}</span>}
                        {l.status && l.status !== "ok" && l.status !== "success"
                          && <span className="text-[#B91C1C]"> · {l.status}
                            {l.error ? ` (${l.error})` : ""}</span>}
                        {l.fallback_from && (
                          <span className="text-[#92400E]">
                            {" "}· fallback after {l.fallback_from}
                            {l.fallback_reason
                              ? ` (${humanize(l.fallback_reason)})` : ""}
                          </span>)}
                      </span>
                      <span className="tabular-nums text-[#555]">
                        {fmtInt(l.total_tokens)} tok · {fmtUsdMicro(l.cost_microusd)}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
      </section>

      {/* Save bar */}
      <div className="card p-4 sticky bottom-4 z-10 shadow-md">
        <div className="flex flex-wrap items-center gap-3">
          <p className="text-sm flex-1 min-w-[200px]">
            {readOnly
              ? "Read-only — AI manage permission is required to save changes."
              : dirty
                ? `Unsaved changes in ${isGlobal ? "global defaults" : scopeBusiness?.name ?? "this business"}.`
                : "All changes saved."}
          </p>
          <button type="button" className="btn-ghost text-sm inline-flex items-center gap-1.5"
            disabled={readOnly || !dirty || save.isPending || !serverDraft}
            onClick={() => {
              if (!serverDraft) return;
              draftCache.current.delete(scope);
              setDraft(serverDraft);
              setBaseline(JSON.stringify(serverDraft));
              setToast(null);
            }}>
            <RotateCcw size={15} /> Reset
          </button>
          <button type="button" className="btn-primary text-sm inline-flex items-center gap-1.5"
            disabled={readOnly || !dirty || save.isPending || !draft
              || validationErrors.length > 0}
            onClick={() => draft && save.mutate({ scope, draft })}>
            {save.isPending
              ? <Loader2 size={15} className="animate-spin" />
              : <Save size={15} />}
            Save {isGlobal ? "global defaults" : "business override"}
          </button>
        </div>
        {validationErrors.length > 0 && (
          <ul className="mt-2 text-sm bg-[#FEE2E2] text-[#B91C1C] rounded-xl px-3 py-2 space-y-0.5"
            role="alert">
            {validationErrors.map(e => <li key={e}>{e}</li>)}
          </ul>
        )}
        {toast && (
          <p role={toast.kind === "error" ? "alert" : "status"}
            className={`mt-2 text-sm rounded-xl px-3 py-2 flex items-center gap-1.5 ${
              toast.kind === "success"
                ? "bg-[#E3FAF5] text-[#007A38]" : "bg-[#FEE2E2] text-[#B91C1C]"}`}>
            {toast.kind === "success"
              ? <CheckCircle2 size={15} /> : <XCircle size={15} />}
            {toast.text}
          </p>
        )}
      </div>
    </div>
  );
}
