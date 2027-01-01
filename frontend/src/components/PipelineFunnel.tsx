import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Check, Plus, X } from "lucide-react";
import { api } from "../lib/api";
import { useAuth } from "../lib/auth";
import { money } from "../lib/money";

export type FunnelPeriod = "7d" | "30d" | "90d" | "365d" | "custom";
type FunnelMode = "current" | "entered";

type PipelineOption = { id: string; name: string; is_default?: boolean };
type FunnelStage = {
  stage_id: string;
  stage_name: string;
  color: string;
  is_won: boolean;
  is_lost: boolean;
  current_count: number;
  entered_in_period: number;
  conversion_to_next_percent: number | null;
  exited_lost: number;
  avg_days_in_stage: number | null;
  mrr_minor: number;
  one_time_minor: number;
  primary_currency: string;
};
type FunnelData = {
  business_name?: string;
  pipeline_name?: string;
  stages: FunnelStage[];
  totals?: {
    current_deals: number;
    entered_in_period: number;
    exited_lost_in_period: number;
    open_mrr_minor: number;
  };
};

export function funnelPeriodQs(period: FunnelPeriod, from: string, to: string) {
  if (period === "custom" && from && to)
    return `date_from=${encodeURIComponent(from)}&date_to=${encodeURIComponent(to)}`;
  return `period=${period === "custom" ? "30d" : period}`;
}

const storageKey = (businessId: string) => `crm-funnel-pipeline:${businessId}`;
function storedPipeline(businessId: string): string {
  try { return localStorage.getItem(storageKey(businessId)) || ""; }
  catch { return ""; }
}
function rememberPipeline(businessId: string, pipelineId: string) {
  try { localStorage.setItem(storageKey(businessId), pipelineId); }
  catch { /* private mode: selection simply is not remembered */ }
}

/** Stage colors are user-editable; only trust a plain hex value, and pick
 *  label text that stays readable on it. */
function stageFill(color: string): string {
  return /^#[0-9a-f]{6}$/i.test(color) ? color : "#9CA3AF";
}
function labelColor(fill: string): string {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(fill.slice(i, i + 2), 16) / 255);
  const lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
  return lum > 0.62 ? "#2E2E2E" : "#FFFFFF";
}

/* ---------------- Pipeline funnel (true tapered funnel) ----------------
 * Hero variant: specific-business dashboard, current snapshot first.
 * Standard variant: All Businesses dashboard (lower) and Reports,
 * entered-in-period first. Widths are proportional to the selected
 * count, with a minimum band width so zero/small stages stay readable
 * (greyed when zero). Clicking a band opens the board filtered to
 * that pipeline + stage. */
export function FunnelSection({ period, from, to, compact = false, variant = "standard" }: {
  period: FunnelPeriod; from: string; to: string;
  compact?: boolean; variant?: "hero" | "standard";
}) {
  const { me, businessId, setBusinessId } = useAuth();
  const nav = useNavigate();
  const hero = variant === "hero";
  const [biz, setBiz] = useState("");
  const [choice, setChoice] = useState<{ businessId: string; pipelineId: string } | null>(null);
  const [mode, setMode] = useState<FunnelMode>(hero ? "current" : "entered");
  const funnelBiz = businessId !== "all" ? businessId
    : (biz || me?.memberships[0]?.business_id || "");

  /* Remember the last pipeline chosen for each business (applied
     synchronously on business switch, so no default-pipeline flash). */
  const pipelineId = choice?.businessId === funnelBiz
    ? choice.pipelineId : storedPipeline(funnelBiz);

  const pipelines = useQuery({
    queryKey: ["pipelines", funnelBiz], enabled: !!funnelBiz,
    queryFn: () => api.get<PipelineOption[]>(`/api/v1/businesses/${funnelBiz}/pipelines`) });
  /* A remembered pipeline may have been deleted: fall back to default/first. */
  const activePipeline = pipelines.data?.find(p => p.id === pipelineId)?.id
    || pipelines.data?.find(p => p.is_default)?.id
    || pipelines.data?.[0]?.id || "";
  const qs = funnelPeriodQs(period, from, to);
  const funnel = useQuery({
    queryKey: ["analytics", "funnel", funnelBiz, activePipeline, qs],
    enabled: !!funnelBiz && !!activePipeline,
    queryFn: () => api.get<FunnelData>(
      `/api/v1/businesses/${funnelBiz}/analytics/funnel?pipeline_id=${activePipeline}&${qs}`) });
  const stages = funnel.data?.stages || [];
  const businessName = funnel.data?.business_name
    || me?.memberships.find(m => m.business_id === funnelBiz)?.business_name || "";
  const countOf = (s: FunnelStage) =>
    mode === "current" ? s.current_count : s.entered_in_period;
  const maxCount = Math.max(0, ...stages.map(countOf));
  const minWidth = hero ? 30 : 26;
  const widthPct = (count: number) =>
    count <= 0 || maxCount <= 0 ? minWidth
      : Math.max(minWidth, (count / maxCount) * 100);
  const totalCurrent = funnel.data?.totals?.current_deals
    ?? stages.reduce((n, s) => n + s.current_count, 0);
  const openStage = (stageId: string) => {
    setBusinessId(funnelBiz);
    nav(`/pipeline?pipeline_id=${activePipeline}&stage_id=${stageId}`);
  };
  const loading = pipelines.isLoading || (!!activePipeline && funnel.isLoading);
  const error = pipelines.error || funnel.error;
  const noPipeline = !pipelines.isLoading && !!pipelines.data && pipelines.data.length === 0;

  return <section className={`card ${hero ? "p-5 sm:p-6" : "p-5"}`}
    aria-label={hero ? `${businessName} pipeline funnel` : "Pipeline funnel"}>
    <div className="flex flex-wrap items-center gap-2 mb-1">
      <div className="flex-1 min-w-[200px]">
        <h2 className={hero ? "text-lg font-semibold" : "font-semibold"}>
          {hero && businessName ? `${businessName} pipeline funnel` : "Pipeline funnel"}</h2>
        <p className="text-xs text-[#777]">
          {mode === "current"
            ? "Leads in each stage right now. Entered, conversion and lost use the period above."
            : "Leads that entered each stage in the selected period, with conversion to the next stage."}
          {" "}Click a stage to open it on the board.</p>
      </div>
      {businessId === "all" && <select aria-label="Funnel business" className="input !w-44"
        value={funnelBiz} onChange={e => setBiz(e.target.value)}>
        {me?.memberships.map(m =>
          <option key={m.business_id} value={m.business_id}>{m.business_name}</option>)}
      </select>}
      <select aria-label="Funnel pipeline" className="input !w-48" value={activePipeline}
        disabled={!pipelines.data?.length}
        onChange={e => {
          setChoice({ businessId: funnelBiz, pipelineId: e.target.value });
          rememberPipeline(funnelBiz, e.target.value);
        }}>
        {pipelines.data?.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
      {!compact && <button className="btn-ghost text-sm" disabled={!activePipeline}
        onClick={() => api.download(
          `/api/v1/businesses/${funnelBiz}/analytics/funnel?pipeline_id=${activePipeline}&${qs}&format=csv`,
          "funnel.csv")}>Export CSV</button>}
    </div>

    <div className="flex flex-wrap items-center gap-2 mt-3 mb-4">
      <div className="flex bg-white border border-[#E5E7EB] rounded-full p-1"
        role="group" aria-label="Funnel count mode">
        {([["current", "Current snapshot"], ["entered", "Entered in period"]] as const)
          .map(([value, label]) =>
            <button key={value} aria-pressed={mode === value}
              onClick={() => setMode(value)}
              className={`px-3 py-1.5 rounded-full text-sm font-semibold ${
                mode === value ? "bg-[#00B14F] text-white" : "text-[#555]"}`}>
              {label}</button>)}
      </div>
      {funnel.data?.totals && stages.length > 0 && <div
        className="flex flex-wrap gap-1.5 text-xs font-semibold" aria-label="Funnel totals">
        <span className="bg-[#E3FAF5] text-[#007A38] rounded-full px-2.5 py-1 tabular-nums">
          {totalCurrent} current</span>
        <span className="bg-[#F0F2F1] rounded-full px-2.5 py-1 tabular-nums">
          {funnel.data.totals.entered_in_period} entered first stage in period</span>
        {funnel.data.totals.exited_lost_in_period > 0 &&
          <span className="bg-[#FEE2E2] text-[#B91C1C] rounded-full px-2.5 py-1 tabular-nums">
            {funnel.data.totals.exited_lost_in_period} lost in period</span>}
      </div>}
    </div>

    {loading
      ? <div className="py-10 text-center text-sm text-[#777]" role="status">
          Loading funnel…</div>
      : error
      ? <div className="py-10 text-center text-sm text-[#B91C1C]" role="alert">
          {error instanceof Error ? error.message : "Could not load the funnel."}</div>
      : !funnelBiz
      ? <p className="py-8 text-center text-sm text-[#555]">
          Select a business to see its pipeline funnel.</p>
      : noPipeline
      ? <div className="py-8 text-center">
          <p className="text-sm text-[#555]">
            No pipeline for {businessName || "this business"} yet. Create one to
            start tracking leads through stages.</p>
          <button className="btn-primary text-sm mt-3"
            onClick={() => { setBusinessId(funnelBiz); nav("/pipeline"); }}>
            Create a pipeline</button>
        </div>
      : stages.length === 0
      ? <div className="py-8 text-center">
          <p className="text-sm text-[#555]">This pipeline has no stages yet.</p>
          <button className="btn-primary text-sm mt-3"
            onClick={() => { setBusinessId(funnelBiz);
              nav(`/pipeline?pipeline_id=${activePipeline}`); }}>
            Open pipeline board</button>
        </div>
      : <>
          {totalCurrent === 0 && maxCount === 0
            ? <div className="mb-4 rounded-2xl bg-[#F0F2F1] px-4 py-3 flex flex-wrap
                items-center gap-3">
                <p className="text-sm text-[#555] flex-1 min-w-[200px]">
                  No leads in this pipeline yet — the stages below are waiting.</p>
                <button className="btn-primary text-sm flex items-center gap-1"
                  onClick={() => { setBusinessId(funnelBiz);
                    nav(`/pipeline?pipeline_id=${activePipeline}&new=1`); }}>
                  <Plus size={15} /> Add leads</button>
              </div>
            : mode === "entered" && maxCount === 0
            ? <p className="mb-4 text-sm text-[#555] text-center">
                No deals entered this pipeline in the selected period.{" "}
                <button className="font-semibold text-[#007A38]"
                  onClick={() => setMode("current")}>
                  See the current snapshot</button></p>
            : null}
          {stages.length === 1 && <p className="mb-3 text-xs text-[#777] text-center">
            Single-stage pipeline — add stages on the board to see conversion between them.</p>}

          <div className={`mx-auto w-full ${hero ? "max-w-[920px]" : "max-w-[820px]"}`}>
            {stages.map((s, i) => {
              const count = countOf(s);
              const top = widthPct(count);
              const next = stages[i + 1];
              const bottom = next ? widthPct(countOf(next))
                : stages.length === 1 ? top : Math.max(minWidth, top * 0.85);
              const fill = count === 0 ? "#E5E7EB" : stageFill(s.color);
              const text = count === 0 ? "#555555" : labelColor(fill);
              const conversion = s.conversion_to_next_percent === null
                ? null : `${s.conversion_to_next_percent}%`;
              const aria = `${s.stage_name}${s.is_won ? ", won stage" : ""}` +
                `${s.is_lost ? ", lost stage" : ""}: ${count} ` +
                `${mode === "current" ? "current leads" : "entered in period"}, ` +
                `${s.current_count} current, ${s.entered_in_period} entered in period` +
                `${conversion ? `, ${conversion} conversion to next stage` : ""}` +
                `, ${s.exited_lost} lost from this stage in period` +
                `, average ${s.avg_days_in_stage === null ? "unknown" : `${s.avg_days_in_stage} days`} in stage` +
                `, ${money(s.mrr_minor, s.primary_currency)} MRR in stage. ` +
                `Open ${s.stage_name} on the pipeline board.`;
              return <div key={s.stage_id} className={i > 0 ? "mt-1.5" : ""}>
                <button onClick={() => openStage(s.stage_id)} aria-label={aria}
                  title={`Open ${s.stage_name} on the board`}
                  className="group block w-full rounded-2xl text-center
                    focus-visible:outline-none focus-visible:ring-2
                    focus-visible:ring-[#00B14F] focus-visible:ring-offset-2">
                  <span className={`relative block w-full ${hero ? "h-[68px]" : "h-[56px]"}`}>
                    <svg className="absolute inset-0 h-full w-full
                        transition-opacity group-hover:opacity-85"
                      viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                      {s.is_lost && count > 0 && <defs>
                        <pattern id={`funnel-lost-${s.stage_id}`} width="6" height="6"
                          patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
                          <rect width="6" height="6" fill={fill} />
                          <rect width="2.5" height="6" fill="#2E2E2E" opacity="0.28" />
                        </pattern></defs>}
                      <polygon
                        points={`${50 - top / 2},0 ${50 + top / 2},0 ` +
                          `${50 + bottom / 2},100 ${50 - bottom / 2},100`}
                        fill={s.is_lost && count > 0
                          ? `url(#funnel-lost-${s.stage_id})` : fill}
                        stroke={count === 0 ? "#C9C9C9" : fill}
                        strokeWidth={count === 0 ? 1 : 0.5}
                        strokeDasharray={count === 0 ? "3 2" : undefined}
                        vectorEffect="non-scaling-stroke" />
                    </svg>
                    <span className="relative z-10 flex h-full items-center
                        justify-center gap-2 px-3" style={{ color: text }}>
                      {s.is_won && <Check size={16} aria-hidden="true" className="shrink-0" />}
                      {s.is_lost && <X size={16} aria-hidden="true" className="shrink-0" />}
                      <span className={`min-w-0 truncate font-semibold ${
                        hero ? "text-sm sm:text-base" : "text-sm"}`}>{s.stage_name}</span>
                      <span className={`shrink-0 font-semibold tabular-nums ${
                        hero ? "text-2xl" : "text-xl"}`}>{count}</span>
                      <span className="hidden shrink-0 text-xs font-medium opacity-90 sm:inline">
                        {mode === "current" ? "current leads" : "entered"}</span>
                    </span>
                  </span>
                  <span className="mt-1 flex flex-wrap items-center justify-center
                      gap-x-3 gap-y-0.5 px-2 text-xs text-[#555] tabular-nums">
                    <span>{mode === "current"
                      ? `${s.entered_in_period} entered in period`
                      : `${s.current_count} current`}</span>
                    {conversion && next && <span className="rounded-full bg-[#E3FAF5]
                        px-2 py-0.5 font-semibold text-[#007A38]">
                      {conversion} → {next.stage_name}</span>}
                    {s.exited_lost > 0 && <span className="font-semibold text-[#B91C1C]">
                      {s.exited_lost} lost</span>}
                    <span className="text-[#777]">
                      avg {s.avg_days_in_stage === null ? "—" : `${s.avg_days_in_stage}d`}</span>
                    <span className="font-semibold text-[#2E2E2E]">
                      {money(s.mrr_minor, s.primary_currency)} MRR</span>
                    {s.one_time_minor > 0 && <span>
                      {money(s.one_time_minor, s.primary_currency)} one-time</span>}
                  </span>
                </button>
              </div>;
            })}
          </div>
        </>}
  </section>;
}
