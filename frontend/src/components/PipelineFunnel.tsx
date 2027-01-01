import { useId, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { ArrowDown, Check, Download, Filter, Plus, X } from "lucide-react";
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
type LostSummary = {
  stage_ids: string[];
  stage_name: string | null;
  current_count: number;
  lost_in_period: number;
  won_entered_in_period: number;
  lost_rate_percent: number | null;
  primary_currency: string;
  mrr_minor: number;
  one_time_minor: number;
  top_reasons: { reason_name: string; count: number; percent: number }[];
};
type FunnelData = {
  business_name?: string;
  pipeline_name?: string;
  stages: FunnelStage[];
  lost_summary?: LostSummary;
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

/* ---------------- Stage colours ----------------
 * Vibrant position palette (teal -> green -> lime -> amber -> orange ->
 * violet, then blue/pink/cyan/indigo for longer pipelines). A custom
 * stage colour is respected when it is a real colour; the seeded grey
 * (e.g. "New" #9CA3AF) falls back to the palette so the funnel never
 * renders as grey blocks. Won is always Sellwithmi green, Lost a muted
 * rose. Zero-count stages keep their colour, desaturated and slightly
 * transparent, instead of turning grey/dashed. */
const FUNNEL_PALETTE = [
  "#0E8577", // teal
  "#00A047", // green
  "#4D7C0F", // lime
  "#B45309", // amber
  "#C2410C", // orange
  "#7C3AED", // violet
  "#2563EB", // blue
  "#DB2777", // pink
  "#0E7490", // cyan
  "#4F46E5", // indigo
];
const WON_COLOR = "#00B14F";
const LOST_COLOR = "#A84A5A"; // muted rose

type Rgb = [number, number, number];
function parseHex(color: string): Rgb | null {
  if (!/^#[0-9a-f]{6}$/i.test(color)) return null;
  return [1, 3, 5].map(i => parseInt(color.slice(i, i + 2), 16)) as Rgb;
}
const toHex = ([r, g, b]: Rgb) =>
  `#${[r, g, b].map(v => Math.round(Math.min(255, Math.max(0, v)))
    .toString(16).padStart(2, "0")).join("")}`;
/** Mix `color` toward `target` by `amount` (0..1). */
function mix(color: string, target: Rgb, amount: number): string {
  const rgb = parseHex(color) || [128, 128, 128];
  return toHex(rgb.map((v, i) => v + (target[i] - v) * amount) as Rgb);
}
function luminance([r, g, b]: Rgb): number {
  const [lr, lg, lb] = [r, g, b].map(v => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * lr + 0.7152 * lg + 0.0722 * lb;
}
/** Darken a custom colour until white bold text stays readable on it. */
function readableOnWhite(color: string): string {
  let rgb = parseHex(color) || [128, 128, 128];
  for (let i = 0; i < 8 && 1.05 / (luminance(rgb) + 0.05) < 3.4; i++)
    rgb = rgb.map(v => v * 0.86) as Rgb;
  return toHex(rgb);
}
function isGreyish(color: string): boolean {
  const rgb = parseHex(color);
  return !rgb || Math.max(...rgb) - Math.min(...rgb) <= 24;
}
function stageColor(stage: FunnelStage, index: number): string {
  if (stage.is_won) return WON_COLOR;
  if (stage.is_lost) return LOST_COLOR;
  if (!isGreyish(stage.color)) return readableOnWhite(stage.color);
  return FUNNEL_PALETTE[index % FUNNEL_PALETTE.length];
}
/** Zero stages: same hue, pulled toward grey and darkened a touch so the
 *  white label keeps its contrast at reduced opacity. */
function zeroColor(color: string): string {
  const rgb = parseHex(color) || [128, 128, 128];
  const grey = Math.round(0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]);
  return mix(mix(color, [grey, grey, grey], 0.38), [0, 0, 0], 0.08);
}

/* ---------------- Funnel geometry ----------------
 * One continuous shape: segment i's top width IS segment i-1's bottom
 * width (shared boundary widths), so there are no gaps or detached
 * rectangles. Boundary widths blend the count-proportional width
 * (square-root scaled, with a readable minimum so zero/small stages
 * stay visible but narrower) with an ideal taper profile, and the drop
 * per segment is clamped so a cliff (e.g. 10 leads -> 0) still tapers
 * smoothly instead of collapsing to a thin rectangle. */
const clamp = (v: number, lo: number, hi: number) =>
  Math.min(hi, Math.max(lo, v));

function funnelBoundaries(counts: number[]): number[] {
  const n = counts.length;
  if (n === 0) return [];
  if (n === 1) return [100, 84];
  const maxCount = Math.max(0, ...counts);
  const finalWidth = n === 2 ? 52 : 36;
  if (maxCount === 0)
    return counts.map((_, i) => 100 - (100 - finalWidth) * (i / n))
      .concat(finalWidth);
  const minWidth = 34;
  const desired = counts.map(c =>
    minWidth + (100 - minWidth) * Math.sqrt(c / maxCount));
  const raw = desired.map((d, i) =>
    0.55 * d + 0.45 * (100 - (100 - finalWidth) * (i / n)));
  const scale = raw[0] > 0 ? 100 / raw[0] : 1;
  const minDrop = clamp(36 / n, 2.5, 6);
  const maxDrop = clamp(84 / n, 9, 22);
  const minFinal = n > 9 ? 22 : 30;
  const boundaries = [100];
  for (let i = 1; i < n; i++) {
    const width = clamp(raw[i] * scale,
      boundaries[i - 1] - maxDrop, boundaries[i - 1] - minDrop);
    boundaries.push(Math.max(width, minFinal + (n - i) * minDrop));
  }
  const tipDrop = clamp(6 + 10 * (1 - Math.sqrt(counts[n - 1] / maxCount)),
    minDrop, Math.max(12, maxDrop));
  boundaries.push(Math.max(22, boundaries[n - 1] - tipDrop));
  return boundaries;
}

/* ---------------- Pipeline funnel (continuous tapered funnel) --------
 * Hero variant: specific-business dashboard, current snapshot first.
 * Standard variant: All Businesses dashboard (lower),
 * entered-in-period first. Metrics sit in an aligned right-hand column
 * on desktop and as a compact list under the funnel on mobile; the
 * conversion chip sits on the seam between segments. Clicking a
 * segment opens the board filtered to that pipeline + stage. */
export function FunnelSection({ period, from, to, compact = false, variant = "standard" }: {
  period: FunnelPeriod; from: string; to: string;
  compact?: boolean; variant?: "hero" | "standard";
}) {
  const { me, businessId, setBusinessId } = useAuth();
  const nav = useNavigate();
  const hero = variant === "hero";
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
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
  const allStages = funnel.data?.stages || [];
  /* Lost is never a funnel segment: the funnel ends at Won (anything
     after the first won stage is not part of the funnel either). Lost
     gets its own counter below. */
  const wonIndex = allStages.findIndex(s => s.is_won);
  const stages = allStages
    .slice(0, wonIndex >= 0 ? wonIndex + 1 : undefined)
    .filter(s => !s.is_lost);
  const lostStages = allStages.filter(s => s.is_lost);
  const lost = funnel.data?.lost_summary;
  const lostCurrent = lost?.current_count
    ?? lostStages.reduce((n, s) => n + s.current_count, 0);
  const lostInPeriod = lost?.lost_in_period
    ?? funnel.data?.totals?.exited_lost_in_period ?? 0;
  const showLostCounter = lostStages.length > 0 || lostInPeriod > 0;
  const businessName = funnel.data?.business_name
    || me?.memberships.find(m => m.business_id === funnelBiz)?.business_name || "";
  const countOf = (s: FunnelStage) =>
    mode === "current" ? s.current_count : s.entered_in_period;
  const maxCount = Math.max(0, ...stages.map(countOf));
  const boundaries = funnelBoundaries(stages.map(countOf));
  const totalCurrent = funnel.data?.totals?.current_deals
    ?? stages.reduce((n, s) => n + s.current_count, 0);
  const openStage = (stageId: string) => {
    setBusinessId(funnelBiz);
    nav(`/pipeline?pipeline_id=${activePipeline}&stage_id=${stageId}`);
  };
  const loading = pipelines.isLoading || (!!activePipeline && funnel.isLoading);
  const error = pipelines.error || funnel.error;
  const noPipeline = !pipelines.isLoading && !!pipelines.data && pipelines.data.length === 0;

  const lostCounter = showLostCounter && funnel.data ? (() => {
    const currency = lost?.primary_currency || lostStages[0]?.primary_currency || "EUR";
    const mrr = lost?.mrr_minor
      ?? lostStages.reduce((n, s) => n + s.mrr_minor, 0);
    const oneTime = lost?.one_time_minor
      ?? lostStages.reduce((n, s) => n + s.one_time_minor, 0);
    const rate = lost?.lost_rate_percent;
    const reasons = lost?.top_reasons || [];
    const targetStage = lost?.stage_ids[0] || lostStages[0]?.stage_id;
    const label = `Lost: ${lostCurrent} current, ${lostInPeriod} lost in period` +
      `${rate !== null && rate !== undefined ? `, ${rate}% lost rate` : ""}` +
      `${mrr > 0 ? `, ${money(mrr, currency)} MRR lost` : ""}` +
      `${oneTime > 0 ? `, ${money(oneTime, currency)} one-time lost` : ""}` +
      `${reasons.length ? `. Top reasons: ${reasons.map(r =>
        `${r.reason_name} ${r.count}`).join(", ")}` : ""}` +
      `${targetStage ? ". Open Lost on the pipeline board." : ""}`;
    const inner = <>
      <span className="flex shrink-0 rounded-full bg-[#FEE2E2] p-2 text-[#B91C1C]"
        aria-hidden="true"><X size={16} strokeWidth={3} /></span>
      <span className="min-w-0 flex-1 text-left">
        <span className="flex flex-wrap items-baseline gap-x-2">
          <span className="text-sm font-bold text-[#2E2E2E]">
            {lost?.stage_name || lostStages[0]?.stage_name || "Lost"}</span>
          <span className="text-xl font-extrabold tabular-nums text-[#B91C1C]">
            {lostCurrent}</span>
          <span className="text-xs font-semibold uppercase tracking-wide text-[#777]">
            current</span>
        </span>
        <span className="mt-0.5 block text-[13px] tabular-nums text-[#555]">
          {lostInPeriod} lost in period
          {rate !== null && rate !== undefined &&
            <> · <span className="font-semibold text-[#B91C1C]">{rate}% lost rate</span></>}
          {mrr > 0 && <> · {money(mrr, currency)} MRR lost</>}
          {oneTime > 0 && <> · {money(oneTime, currency)} one-time lost</>}
        </span>
        {reasons.length > 0 &&
          <span className="mt-1 block truncate text-xs text-[#777]"
            title={reasons.map(r => `${r.reason_name}: ${r.count} (${r.percent}%)`).join(" · ")}>
            Top reasons: {reasons.map(r =>
              `${r.reason_name} ${r.count} (${r.percent}%)`).join(" · ")}
          </span>}
      </span>
    </>;
    const cls = `mx-auto mt-4 flex w-full items-center gap-3 rounded-2xl
      border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 ${hero ? "max-w-[980px]" : "max-w-[900px]"}`;
    return targetStage
      ? <button type="button" className={`${cls} transition-colors
          hover:bg-[#FEE2E2] focus-visible:outline-none
          focus-visible:ring-2 focus-visible:ring-[#A84A5A]`}
          aria-label={label} title={label}
          onClick={() => openStage(targetStage)}>{inner}</button>
      : <div className={cls} role="status" aria-label={label}>{inner}</div>;
  })() : null;

  const stat = (label: string, value: string, tone = "text-[#2E2E2E]") =>
    <div key={label} className="min-w-0">
      <div className="text-[10px] font-semibold uppercase tracking-[0.08em]
        text-[#777]">{label}</div>
      <div className={`truncate text-[13px] font-semibold tabular-nums ${tone}`}
        title={value}>{value}</div>
    </div>;

  return <section className={`card ${hero ? "p-5 sm:p-6" : "p-5"}`}
    aria-label={hero ? `${businessName} pipeline funnel` : "Pipeline funnel"}>
    <div className="flex flex-wrap items-start gap-3">
      <span className="hidden shrink-0 rounded-2xl bg-[#E3FAF5] p-2.5
        text-[#007A38] sm:flex" aria-hidden="true">
        <Filter size={20} strokeWidth={2} /></span>
      <div className="min-w-[200px] flex-1">
        <h2 className={`font-bold tracking-tight text-[#2E2E2E] ${
          hero ? "text-lg sm:text-xl" : "text-base"}`}>
          {hero && businessName ? `${businessName} pipeline funnel` : "Pipeline funnel"}</h2>
        <p className="mt-0.5 max-w-xl text-[13px] leading-snug text-[#555]">
          {mode === "current"
            ? "Leads in each stage right now. Entered, conversion and lost use the period above."
            : "Leads that entered each stage in the selected period, with conversion to the next stage."}
          {" "}Click a stage to open it on the board.</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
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
        {!compact && <button className="btn-ghost inline-flex items-center gap-1.5 text-sm"
          disabled={!activePipeline}
          onClick={() => api.download(
            `/api/v1/businesses/${funnelBiz}/analytics/funnel?pipeline_id=${activePipeline}&${qs}&format=csv`,
            "funnel.csv")}>
          <Download size={15} aria-hidden="true" /> Export CSV</button>}
      </div>
    </div>

    <div className="mb-5 mt-4 flex flex-wrap items-center gap-x-4 gap-y-2">
      <div className="flex rounded-full border border-[#E5E7EB] bg-[#F0F2F1] p-1"
        role="group" aria-label="Funnel count mode">
        {([["current", "Current snapshot"], ["entered", "Entered in period"]] as const)
          .map(([value, label]) =>
            <button key={value} aria-pressed={mode === value}
              onClick={() => setMode(value)}
              className={`rounded-full px-3.5 py-1.5 text-[13px] font-semibold
                transition-colors ${mode === value
                  ? "bg-[#00B14F] text-white shadow-sm"
                  : "text-[#555] hover:text-[#2E2E2E]"}`}>
              {label}</button>)}
      </div>
      {funnel.data?.totals && stages.length > 0 && <div
        className="flex flex-wrap gap-1.5 text-xs font-semibold" aria-label="Funnel totals">
        <span className="inline-flex items-center gap-1.5 rounded-full
          bg-[#E3FAF5] px-2.5 py-1 tabular-nums text-[#007A38]">
          <span className="h-1.5 w-1.5 rounded-full bg-[#00B14F]" aria-hidden="true" />
          {totalCurrent} current</span>
        <span className="inline-flex items-center gap-1.5 rounded-full
          bg-[#F0F2F1] px-2.5 py-1 tabular-nums text-[#555]">
          <span className="h-1.5 w-1.5 rounded-full bg-[#0E8577]" aria-hidden="true" />
          {funnel.data.totals.entered_in_period} entered first stage in period</span>
      </div>}
    </div>

    {loading
      ? <div className="mx-auto w-full max-w-[760px]" role="status"
          aria-label="Loading funnel">
          {[100, 86, 72, 58].map(w =>
            <div key={w} aria-hidden="true"
              className="mx-auto h-[62px] animate-pulse bg-[#F0F2F1]"
              style={{ width: `${w}%`,
                clipPath: "polygon(0 0, 100% 0, 92% 100%, 8% 100%)" }} />)}
        </div>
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
          <button className="btn-primary mt-3 text-sm"
            onClick={() => { setBusinessId(funnelBiz); nav("/pipeline"); }}>
            Create a pipeline</button>
        </div>
      : allStages.length === 0
      ? <div className="py-8 text-center">
          <p className="text-sm text-[#555]">This pipeline has no stages yet.</p>
          <button className="btn-primary mt-3 text-sm"
            onClick={() => { setBusinessId(funnelBiz);
              nav(`/pipeline?pipeline_id=${activePipeline}`); }}>
            Open pipeline board</button>
        </div>
      : <>
          {totalCurrent === 0 && maxCount === 0
            ? <div className="mb-4 flex flex-wrap items-center gap-3 rounded-2xl
                border border-[#E5E7EB] bg-[#F0F2F1] px-4 py-3">
                <p className="min-w-[200px] flex-1 text-sm text-[#555]">
                  No leads in this pipeline yet — the stages below are waiting.</p>
                <button className="btn-primary flex items-center gap-1 text-sm"
                  onClick={() => { setBusinessId(funnelBiz);
                    nav(`/pipeline?pipeline_id=${activePipeline}&new=1`); }}>
                  <Plus size={15} /> Add leads</button>
              </div>
            : mode === "entered" && maxCount === 0
            ? <p className="mb-4 text-center text-sm text-[#555]">
                No deals entered this pipeline in the selected period.{" "}
                <button className="font-semibold text-[#007A38]"
                  onClick={() => setMode("current")}>
                  See the current snapshot</button></p>
            : null}
          {stages.length === 0 && <p className="mb-3 text-center text-sm text-[#555]">
            This pipeline has no funnel stages (only Lost) — add stages on the board.</p>}
          {stages.length === 1 && <p className="mb-3 text-center text-xs text-[#777]">
            Single-stage pipeline — add stages on the board to see conversion between them.</p>}

          <div className={`mx-auto w-full ${hero ? "max-w-[980px]" : "max-w-[900px]"}`}>
            {stages.map((s, i) => {
              const count = countOf(s);
              const top = boundaries[i];
              const bottom = boundaries[i + 1];
              const next = stages[i + 1];
              const base = stageColor(s, i);
              const fill = count === 0 ? zeroColor(base) : base;
              const gradientId = `funnel-grad-${uid}-${i}`;
              const conversion = s.conversion_to_next_percent === null
                ? null : `${s.conversion_to_next_percent}%`;
              const otherCount = mode === "current"
                ? s.entered_in_period : s.current_count;
              const mrr = money(s.mrr_minor, s.primary_currency);
              const aria = `${s.stage_name}${s.is_won ? ", won stage" : ""}` +
                `: ${count} ` +
                `${mode === "current" ? "current leads" : "entered in period"}, ` +
                `${s.current_count} current, ${s.entered_in_period} entered in period` +
                `${conversion && next
                  ? `, ${conversion} conversion to ${next.stage_name}` : ""}` +
                `, ${s.exited_lost} lost from this stage in period` +
                `, average ${s.avg_days_in_stage === null ? "unknown" : `${s.avg_days_in_stage} days`} in stage` +
                `, ${mrr} MRR in stage` +
                `${s.one_time_minor > 0
                  ? `, ${money(s.one_time_minor, s.primary_currency)} one-time` : ""}. ` +
                `Open ${s.stage_name} on the pipeline board.`;
              const tooltip = `${s.stage_name}: ${count} ` +
                `${mode === "current" ? "current" : "entered in period"}` +
                `${conversion && next ? ` · ${conversion} → ${next.stage_name}` : ""}` +
                ` · ${s.exited_lost} lost · avg ${
                  s.avg_days_in_stage === null ? "—" : `${s.avg_days_in_stage}d`}` +
                ` · ${mrr} MRR — click to open on the board`;
              const points = `${50 - top / 2},0 ${50 + top / 2},0 ` +
                `${50 + bottom / 2},100 ${50 - bottom / 2},100`;
              return <div key={s.stage_id}
                className="relative grid items-stretch md:grid-cols-[minmax(0,1fr)_248px]
                  md:gap-5 lg:grid-cols-[minmax(0,1fr)_280px]"
                style={{ zIndex: stages.length - i }}>
                <button onClick={() => openStage(s.stage_id)} aria-label={aria}
                  title={tooltip}
                  className={`group relative block w-full text-center
                    transition-transform duration-150 hover:-translate-y-[2px]
                    focus-visible:outline-none ${hero
                      ? "h-[62px] sm:h-[70px]" : "h-[56px] sm:h-[62px]"}`}>
                  <svg className="absolute inset-0 h-full w-full transition-[filter]
                      duration-150 group-hover:[filter:brightness(1.08)_drop-shadow(0_6px_10px_rgba(0,0,0,0.20))]
                      group-focus-visible:[filter:brightness(1.05)_drop-shadow(0_0_5px_rgba(0,177,79,0.95))]"
                    viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
                    <defs>
                      <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                        <stop offset="0%" stopColor={mix(fill, [255, 255, 255], 0.14)} />
                        <stop offset="55%" stopColor={fill} />
                        <stop offset="100%" stopColor={mix(fill, [0, 0, 0], 0.16)} />
                      </linearGradient>
                    </defs>
                    <polygon points={points} fill={`url(#${gradientId})`}
                      opacity={count === 0 ? 0.78 : 1}
                      className="funnel-separator" strokeWidth={2.5}
                      vectorEffect="non-scaling-stroke" />
                  </svg>
                  <span className="relative z-10 mx-auto flex h-full items-center
                      justify-center gap-2.5 px-2 text-white"
                    style={{ width: `${(top + bottom) / 2}%` }}>
                    {s.is_won &&
                      <span className="flex shrink-0 rounded-full bg-white/25 p-1"
                        aria-hidden="true">
                        <Check size={13} strokeWidth={3} /></span>}
                    <span className="min-w-0 truncate text-sm font-bold
                      drop-shadow-sm sm:text-base">{s.stage_name}</span>
                    <span className={`shrink-0 font-extrabold tabular-nums
                      drop-shadow-sm ${hero
                        ? "text-2xl sm:text-[28px]" : "text-xl sm:text-2xl"}`}>
                      {count}</span>
                    {(top + bottom) / 2 > 58 &&
                      <span className="hidden shrink-0 text-[11px] font-semibold
                        uppercase tracking-wide opacity-90 lg:inline">
                        {mode === "current" ? "current" : "entered"}</span>}
                  </span>
                  {conversion && next &&
                    <span aria-hidden="true"
                      className="pointer-events-none absolute bottom-0 left-1/2 z-20
                        inline-flex -translate-x-1/2 translate-y-1/2 items-center
                        gap-0.5 rounded-full border border-[#E5E7EB] bg-white
                        px-2 py-[3px] text-[11px] font-bold tabular-nums
                        text-[#007A38] shadow-sm">
                      <ArrowDown size={11} strokeWidth={3} />{conversion}</span>}
                </button>

                {/* Aligned metrics column (desktop) */}
                <div className="hidden flex-col justify-center border-l
                    border-[#E5E7EB] py-1 pl-5 md:flex"
                  aria-hidden="true">
                  <div className="grid grid-cols-3 gap-x-3 gap-y-1.5">
                    {stat(mode === "current" ? "Entered" : "Current",
                      String(otherCount))}
                    {stat("Conversion", conversion ?? "—",
                      conversion ? "text-[#007A38]" : "text-[#777]")}
                    {stat("Lost", String(s.exited_lost),
                      s.exited_lost > 0 ? "text-[#B91C1C]" : "text-[#777]")}
                    {stat("Avg days",
                      s.avg_days_in_stage === null
                        ? "—" : `${s.avg_days_in_stage}d`)}
                    <div className="col-span-2 min-w-0">
                      <div className="text-[10px] font-semibold uppercase
                        tracking-[0.08em] text-[#777]">MRR</div>
                      <div className="truncate text-[13px] font-semibold
                          tabular-nums text-[#2E2E2E]"
                        title={s.one_time_minor > 0
                          ? `${mrr} MRR + ${money(s.one_time_minor, s.primary_currency)} one-time`
                          : `${mrr} MRR`}>
                        {mrr}
                        {s.one_time_minor > 0 &&
                          <span className="ml-1.5 text-[11px] font-medium text-[#555]">
                            +{money(s.one_time_minor, s.primary_currency)} one-time
                          </span>}
                      </div>
                    </div>
                  </div>
                </div>
              </div>;
            })}

            {/* Compact metrics under the funnel (mobile) */}
            <ul className="mt-4 divide-y divide-[#E5E7EB] md:hidden" aria-hidden="true">
              {stages.map((s, i) => {
                const conversion = s.conversion_to_next_percent === null
                  ? null : `${s.conversion_to_next_percent}%`;
                const next = stages[i + 1];
                return <li key={s.stage_id}
                  className="flex items-baseline gap-2 py-2.5">
                  <span className="h-2.5 w-2.5 shrink-0 translate-y-[1px] rounded-full"
                    style={{ backgroundColor: stageColor(s, i) }} aria-hidden="true" />
                  <span className="w-24 shrink-0 truncate text-sm font-semibold
                    text-[#2E2E2E]">{s.stage_name}</span>
                  <span className="min-w-0 flex-1 text-xs leading-relaxed
                      tabular-nums text-[#555]">
                    {mode === "current"
                      ? `${s.entered_in_period} entered`
                      : `${s.current_count} current`}
                    {conversion && next &&
                      <> · <span className="font-semibold text-[#007A38]">
                        {conversion} → {next.stage_name}</span></>}
                    {" · "}
                    <span className={s.exited_lost > 0
                      ? "font-semibold text-[#B91C1C]" : undefined}>
                      {s.exited_lost} lost</span>
                    {` · avg ${s.avg_days_in_stage === null
                      ? "—" : `${s.avg_days_in_stage}d`}`}
                    {" · "}
                    <span className="font-semibold text-[#2E2E2E]">
                      {money(s.mrr_minor, s.primary_currency)} MRR</span>
                    {s.one_time_minor > 0 &&
                      ` +${money(s.one_time_minor, s.primary_currency)} one-time`}
                  </span>
                </li>;
              })}
            </ul>
          </div>
          {lostCounter}
        </>}
  </section>;
}
